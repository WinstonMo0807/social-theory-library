"""Candidate-only config and installed Hermes -> real SDK -> mock wire checks.

Set STL_TEST_HERMES_SOURCE and STL_TEST_HERMES_PYTHON for the installed-contract
checks. Every child has a temporary profile; socket connections are forbidden.
"""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from hermes_output_budget import apply_output_budget, configure_work_class, require_output_budget_lineage

MODEL = "Qwen3.5-9B-4bit"  # Fixture identity, not a claim that 9B is capacity-verified.
URL = "http://127.0.0.1:18934/v1"


def profile():
    return {"model": {"default": MODEL, "provider": "custom", "base_url": URL,
                      "api_mode": "chat_completions", "context_length": 65536}}


class CandidateBudget(unittest.TestCase):
    def test_opt_in_only_and_native_range(self):
        original = profile()
        unchanged = copy.deepcopy(original)
        self.assertIsNone(apply_output_budget(unchanged, None, 65536))
        self.assertEqual(unchanged, original)
        for invalid in [True, 0, -1, 8193, 16384, "8192", 8192.0]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                apply_output_budget(profile(), invalid, 65536)

    def test_work_class_reserved_for_explicit_new_condition(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'parent.json'
            path.write_text('{}')  # Previous receipts predate explicit work_class.
            parent = {'mode': 'resume', 'path': str(path)}
            cfg = profile()
            self.assertEqual(configure_work_class(cfg, parent, background=False), 'online')
            self.assertNotIn('default_headers', cfg['model'])
            with self.assertRaises(ValueError):
                configure_work_class(cfg, parent, background=True)
            cfg['model']['default_headers'] = {'X-Fixture': 'keep'}
            self.assertEqual(configure_work_class(cfg, None, background=True), 'background')
            self.assertEqual(cfg['model']['default_headers'], {'X-Fixture': 'keep', 'X-STL-Work-Class': 'background'})
            path.write_text('{"work_class":"background"}')
            configure_work_class(cfg, parent, background=True)
            with self.assertRaises(ValueError):
                configure_work_class(profile(), parent, background=False)

    def test_frozen_session_requires_same_condition(self):
        policy = apply_output_budget(profile(), 8192, 65536)
        self.assertEqual(policy["compression_threshold_tokens"], 48742)
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "parent.json"
            path.write_text(json.dumps({"run_id": "original"}))
            parent = {"mode": "resume", "path": str(path)}
            with self.assertRaises(ValueError):
                require_output_budget_lineage(parent, policy)
            self.assertEqual(json.loads(path.read_text()), {"run_id": "original"})
            require_output_budget_lineage(parent, None)
            path.write_text(json.dumps({"output_budget": policy}))
            require_output_budget_lineage(parent, policy)
            with self.assertRaises(ValueError):
                require_output_budget_lineage(parent, None)
            changed = dict(policy, model="different-model")
            with self.assertRaises(ValueError):
                require_output_budget_lineage(parent, changed)
            require_output_budget_lineage({"mode": "new_session_recovery"}, changed)


@unittest.skipUnless(os.environ.get("STL_TEST_HERMES_SOURCE") and os.environ.get("STL_TEST_HERMES_PYTHON"),
                     "explicit installed Hermes fixture paths required")
class InstalledBudget(unittest.TestCase):
    def probe(self, condition):
        with TemporaryDirectory(prefix="stl-hermes-budget-test-") as temporary:
            env = {k: os.environ[k] for k in ("PATH", "LANG", "TMPDIR") if k in os.environ}
            env.update(HERMES_HOME=temporary, HOME=temporary, HERMES_DISABLE_LAZY_INSTALLS="1",
                       OPENAI_API_KEY="offline-fixture", OPENAI_BASE_URL=URL,
                       PYTHONPATH=os.environ["STL_TEST_HERMES_SOURCE"])
            result = subprocess.run([os.environ["STL_TEST_HERMES_PYTHON"], str(Path(__file__).resolve()),
                                     "--installed-probe", condition], env=env, text=True,
                                    capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

    def test_default_truncation_retry_and_aux_omission(self):
        result = self.probe("default")
        self.assertEqual(result["wire_caps"], [None, 8192, None])
        self.assertTrue(result["partial_summary_rejected"])
        self.assertEqual(result["compression_threshold"], 55705)

    def test_installed_main_and_aux_send_background_on_the_wire(self):
        self.assertEqual(self.probe("background-headers")["wire_work_classes"], ["background", "background"])

    def test_explicit_main_retry_and_actual_aux_wire(self):
        result = self.probe("explicit")
        self.assertEqual(result["wire_caps"], [8192, 8192, 8192, 8192])
        self.assertEqual(result["internal_retry_caps"], [8192, 32768])
        self.assertEqual(result["compression_threshold"], 48742)
        self.assertEqual(result["aux_text"], "fixture summary")
        self.assertEqual(result["task_route"], ["custom", MODEL, URL])

    def test_partial_aux_summary_still_rejected_at_explicit_cap(self):
        result = self.probe("explicit-length")
        self.assertEqual(result["wire_caps"], [8192, 8192, 8192, 8192])
        self.assertTrue(result["partial_summary_rejected"])


def installed_probe(condition):
    """Exercise installed config, main kwargs, summary call and SDK serialization.

    Only aux client construction is substituted with an SDK using MockTransport;
    task config resolution, summary validation and both request builders are real.
    """
    import time
    from types import SimpleNamespace
    from unittest.mock import patch
    cfg = profile()
    policy = apply_output_budget(cfg, None if condition == "default" else 8192, 65536)
    configure_work_class(cfg, None, background=(condition == "background-headers"))
    home = Path(os.environ["HERMES_HOME"])
    (home / "config.yaml").write_text(json.dumps(cfg))
    (home / ".env").touch()
    with patch("socket.socket.connect", side_effect=AssertionError("offline test forbids network")):
        import httpx
        from openai import OpenAI
        from hermes_cli.config import load_config_readonly, get_compatible_custom_providers
        from hermes_cli.runtime_provider import resolve_runtime_provider
        from agent.agent_init import _merge_custom_provider_extra_body
        from agent.transports.chat_completions import ChatCompletionsTransport
        from agent.turn_truncation import boosted_output_cap
        from run_agent import AIAgent
        from providers import get_provider_profile
        from agent import auxiliary_client as aux
        from agent.context_compressor import ContextCompressor
        from agent.auxiliary_task_config import session_auxiliary_scope
        if condition == "background-headers":
            from run_agent import AIAgent
            agent = SimpleNamespace(api_mode="chat_completions", _client_kwargs={})
            AIAgent._apply_user_default_headers(agent)
            headers = [agent._client_kwargs["default_headers"], aux._endpoint_default_headers(URL, "custom")]
            observed = []
            def accept(request):
                observed.append(request.headers.get("x-stl-work-class"))
                return httpx.Response(200, json={"id": "fixture", "choices": []})
            for resolved in headers:
                with OpenAI(api_key="fixture", base_url=URL, default_headers=resolved, max_retries=0,
                        http_client=httpx.Client(transport=httpx.MockTransport(accept))) as client:
                    client.chat.completions.create(model=MODEL, messages=[{"role": "user", "content": "fixture"}])
            print(json.dumps({"wire_work_classes": observed}))
            return

        captures = []
        finish = "stop" if condition == "explicit" else "length"

        def wire(request):
            body = json.loads(request.content)
            captures.append(body)
            if body.get("stream"):
                chunks = [
                    {"id": "fixture", "object": "chat.completion.chunk", "created": 0, "model": MODEL,
                     "choices": [{"index": 0, "delta": {"role": "assistant", "content": "fixture summary"},
                                  "finish_reason": None}]},
                    {"id": "fixture", "object": "chat.completion.chunk", "created": 0, "model": MODEL,
                     "choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
                     "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}},
                ]
                data = "".join("data: " + json.dumps(chunk) + "\n\n" for chunk in chunks) + "data: [DONE]\n\n"
                return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=data.encode())
            return httpx.Response(200, json={"id": "fixture", "object": "chat.completion", "created": 0,
                "model": MODEL, "choices": [{"index": 0, "message": {"role": "assistant", "content": "fixture"},
                                             "finish_reason": "stop"}]})

        with OpenAI(api_key="offline-fixture", base_url=URL, max_retries=0,
                    http_client=httpx.Client(transport=httpx.MockTransport(wire), trust_env=False)) as client:
            runtime = resolve_runtime_provider(requested="custom", explicit_base_url=URL, target_model=MODEL)
            agent = SimpleNamespace(provider="custom", model=MODEL, base_url=URL, api_mode="chat_completions",
                                    request_overrides=runtime.get("request_overrides"), max_tokens=None)
            _merge_custom_provider_extra_body(agent, get_compatible_custom_providers(load_config_readonly()))
            retry_cap, retry_caps = None, []
            for attempt in range(3 if policy else 2):
                kwargs = ChatCompletionsTransport().build_kwargs(MODEL, [{"role": "user", "content": "fixture"}],
                    provider_name="custom", provider_profile=get_provider_profile("custom"),
                    base_url=URL, max_tokens=None, max_tokens_param_fn=lambda n: {"max_tokens": n},
                    ephemeral_max_output_tokens=retry_cap, request_overrides=agent.request_overrides)
                client.chat.completions.create(**kwargs)
                if attempt < (2 if policy else 1):
                    # The installed extractor sees only top-level kwargs, not
                    # extra_body. Exercise the actual retry computation, too.
                    requested = AIAgent._requested_output_cap_from_api_kwargs(kwargs)
                    retry_cap = boosted_output_cap(agent, requested, attempt + 1)
                    retry_caps.append(retry_cap)
            compressor = ContextCompressor(MODEL, base_url=URL, api_key="offline-fixture", provider="custom",
                api_mode="chat_completions", config_context_length=65536, quiet_mode=True,
                threshold_tokens_cap=cfg.get("compression", {}).get("threshold_tokens"))
            rejected, summary, route = False, None, None

            def sdk_client(*args, **kwargs):
                nonlocal route
                route = [kwargs["resolved_provider"], kwargs["resolved_model"], kwargs["resolved_base_url"]]
                return client, MODEL, "custom", "custom"

            with session_auxiliary_scope(cfg.get("auxiliary", {})), patch.object(aux, "_resolve_call_client", sdk_client):
                try:
                    summary = compressor._call_summary_llm("fixture compression prompt", time.monotonic())
                except RuntimeError as exc:
                    if "truncated" not in str(exc):
                        raise
                    rejected = True
            assert captures[-1]["messages"] == [{"role": "user", "content": "fixture compression prompt"}]
            assert all(body["model"] == MODEL for body in captures)
            assert all("max_completion_tokens" not in body and "max_output_tokens" not in body for body in captures)
            print(json.dumps({"wire_caps": [body.get("max_tokens") for body in captures],
                "internal_retry_caps": retry_caps, "partial_summary_rejected": rejected, "aux_text": summary,
                "compression_threshold": compressor.threshold_tokens, "task_route": route}))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--installed-probe"]:
        installed_probe(sys.argv[2])
    else:
        unittest.main()
