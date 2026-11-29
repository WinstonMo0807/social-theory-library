"""Sampling is opt-in, preserved by profiles, and observed on the actual wire."""
import json
from dataclasses import replace

import httpx
import pytest

from common.ai_runtime import AIRuntimeProfileError, validate_runtime_profile
from ingestion.services.ai_client import AIClient, AIConfigurationError
from tests.test_ai_client import config, SCHEMA


SAMPLING = {"top_p": .8, "top_k": 20, "min_p": 0,
            "presence_penalty": 1.5, "repetition_penalty": 1.0}


def profile(reasoning, provider="openai_compatible"):
    return validate_runtime_profile({"key": "sampling-contract", "capability": "curation_reasoning",
        "provider": provider, "model": "fixture", "temperature": .7, "reasoning": reasoning})


@pytest.mark.parametrize("method", ["structured", "generate", "stream"])
def test_profile_sampling_reaches_http_without_touching_messages_or_budget(method):
    reasoning = profile({"json_mode": "json_schema", "sampling": SAMPLING}).reasoning
    observed = []

    def handler(request):
        observed.append(json.loads(request.content))
        if method == "stream":
            return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n')
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"proposals": []}'},
                                                     "finish_reason": "stop"}]})

    client = AIClient(replace(config(), reasoning=reasoning, temperature=.7, max_output_tokens=512),
                      transport=httpx.MockTransport(handler))
    if method == "structured":
        client.generate_json(task="fixture", system_prompt="Read all evidence.", document_text="source",
                             schema=SCHEMA, prompt_version="fixture")
    elif method == "stream":
        assert ''.join(client.stream(messages=[{"role": "user", "content": "source"}])) == "ok"
    else:
        client.generate(messages=[{"role": "user", "content": "source"}])
    assert len(observed) == 1
    payload = observed[0]
    assert {key: payload[key] for key in SAMPLING} == SAMPLING
    assert payload["temperature"] == .7 and payload["max_tokens"] == 512
    assert "source" in payload["messages"][-1]["content"]
    assert "sampling" not in payload
    if method == "structured":
        assert payload["response_format"]["json_schema"]["schema"] == SCHEMA


def test_absent_sampling_keeps_legacy_wire_even_with_previously_ignored_scalar_keys():
    base = AIClient(config())
    legacy = AIClient(replace(config(), reasoning={"top_p": .8, "presence_penalty": 1.5}))
    arguments = dict(model="fixture", messages=[{"role": "user", "content": "source"}], schema=SCHEMA, task="fixture")
    assert base._request_payload(**arguments) == legacy._request_payload(**arguments)


@pytest.mark.parametrize("sampling", [None, [], {"temperature": .7}, {"top_k": True}, {"top_k": 20.5},
    {"top_k": 10**1000}, {"presence_penalty": "1.5"}, {"presence_penalty": 2.1},
    {"top_p": 0}, {"min_p": -1}, {"repetition_penalty": 0}, {"top_p": float("nan")},
    {"frequency_penalty": float("inf")}, {"max_tokens": 1000}])
def test_invalid_sampling_fails_at_profile_and_client_before_network(sampling):
    with pytest.raises(AIRuntimeProfileError):
        profile({"sampling": sampling})
    requests = []
    client = AIClient(replace(config(), reasoning={"sampling": sampling}),
        transport=httpx.MockTransport(lambda request: requests.append(request)))
    with pytest.raises(AIConfigurationError):
        client.generate(messages=[{"role": "user", "content": "source"}])
    assert requests == []


def test_sampling_cannot_be_silently_lost_at_reasoning_storage_limit():
    preceding = {f"legacy_{index}": index for index in range(11)}
    value = profile({**preceding, "sampling": SAMPLING})
    assert value.reasoning == {**preceding, "sampling": SAMPLING}
    with pytest.raises(AIRuntimeProfileError, match="12"):
        profile({**preceding, "legacy_11": 11, "sampling": SAMPLING})


def test_sampling_does_not_assume_ollama_option_semantics():
    with pytest.raises(AIRuntimeProfileError):
        profile({"sampling": SAMPLING}, provider="ollama")


def test_sampling_changes_compilation_identity():
    from catalog.services.intelligence_provider import identity
    original = replace(config(), reasoning={"json_mode": "json_schema"})
    candidate = replace(original, reasoning={**original.reasoning, "sampling": SAMPLING})
    assert identity(original) != identity(candidate)
