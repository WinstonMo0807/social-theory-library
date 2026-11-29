"""Opt-in candidate configuration, using installed Hermes' supported extra_body paths.

This configures the agent before a session starts. The HTTP observer remains
byte-transparent. Nothing here edits the installed Hermes or native defaults.
"""
import json
from pathlib import Path


def apply_output_budget(profile, budget, capacity):
    if budget is None:
        return None  # Keep the original experiment unchanged unless explicitly opted in.
    if type(budget) is not int or not 1 <= budget <= 8192:
        raise ValueError("候选显式输出预算须为1–8192整数。")
    if type(capacity) is not int or capacity < 64000:
        raise ValueError("候选预算需要已核实的至少64000上下文容量。")
    model = profile["model"]
    # extra_body does not populate agent.max_tokens, so reserve input headroom
    # with the supported absolute compaction trigger. At 65536/8192 this is
    # 48742, matching the installed compressor's small-window 85% cap with
    # an explicit output reservation. A large single tool result can still overflow.
    threshold = (capacity - budget) * 85 // 100
    profile["custom_providers"] = [{
        "name": "stl-candidate", "base_url": model["base_url"],
        "model": model["default"], "api_mode": "chat_completions",
        "key_env": "OPENAI_API_KEY", "extra_body": {"max_tokens": budget},
    }]
    profile["auxiliary"] = {"compression": {
        "provider": "custom", "model": model["default"],
        "base_url": model["base_url"], "api_mode": "chat_completions",
        "key_env": "OPENAI_API_KEY", "context_length": capacity,
        "fallback_chain": [], "extra_body": {"max_tokens": budget},
    }}
    profile["compression"] = {"threshold_tokens": threshold}
    return {
        "contract": "stl-hermes-explicit-output-budget-v1",
        "model": model["default"], "base_url": model["base_url"],
        "context_capacity": capacity, "main_max_tokens": budget,
        "compression_max_tokens": budget, "compression_threshold_tokens": threshold,
        "agent_max_tokens_reservation": None,
        "retry_policy": "SDK extra_body keeps the same fixed cap on automatic retries",
        "mechanism": "candidate profile custom_providers and auxiliary.compression extra_body",
    }


def require_output_budget_lineage(parent, policy):
    """A frozen session cannot silently adopt this new experiment condition."""
    if not parent or parent["mode"] != "resume":
        return
    previous = json.loads(Path(parent["path"]).read_text()).get("output_budget")
    if previous != policy:
        raise ValueError("原会话冻结的输出预算条件不同；保留父回执并显式建立恢复子会话，不能冒称同会话已采用新预算。")


def configure_work_class(profile, parent, *, background):
    """Send candidate compilation through the native background queue."""
    work_class = "background" if background else "online"
    if parent and parent["mode"] == "resume":
        previous = json.loads(Path(parent["path"]).read_bytes()).get("work_class", "online")
        if previous != work_class:
            raise ValueError("原会话冻结的调度类别不同，请保留回执并从明确的新条件接续。")
    if background:
        profile["model"].setdefault("default_headers", {})["X-STL-Work-Class"] = work_class
    return work_class
