"""A native response cannot be accepted under a different generation artifact."""
from dataclasses import replace
import json

import httpx
import pytest

from ingestion.services.ai_client import AIClient, AIInvalidOutput, AIConfigurationError
from tests.test_ai_client import config, SCHEMA


@pytest.mark.parametrize("identity", [None, {}, {"artifact_id": "old-runtime"}, "invalid"])
def test_native_generation_identity_is_sent_and_wrong_response_rejected(identity):
    calls = []
    def respond(request):
        calls.append(json.loads(request.content))
        return httpx.Response(200, json={"stl_identity": identity,
            "choices": [{"finish_reason": "stop", "message": {"content": '{"proposals":[]}'}}]})
    client = AIClient(replace(config(), reasoning={"expected_artifact": "fixed-native-runtime"}),
        transport=httpx.MockTransport(respond))
    with pytest.raises(AIInvalidOutput, match="产物身份"):
        client.generate_json(task="candidate", system_prompt="候选", document_text="原文",
            schema=SCHEMA, prompt_version="fixture", strict=True)
    assert len(calls) == 1 and calls[0]["expected_artifact"] == "fixed-native-runtime"


def test_matching_identity_accepts_original_schema_and_usage():
    client = AIClient(replace(config(), reasoning={"expected_artifact": "fixed-native-runtime"}),
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={
            "stl_identity": {"artifact_id": "fixed-native-runtime"},
            "choices": [{"finish_reason": "stop", "message": {"content": '{"proposals":[]}'}}],
            "usage": {"completion_tokens": 5}})))
    result = client.generate_json(task="candidate", system_prompt="候选", document_text="原文",
        schema=SCHEMA, prompt_version="fixture", strict=True)
    assert result.data == {"proposals": []} and result.usage == {"completion_tokens": 5}


@pytest.mark.parametrize("expected", [None, "", False, 12])
def test_invalid_explicit_pin_is_rejected_before_network(expected):
    client = AIClient(replace(config(), reasoning={"expected_artifact": expected}),
        transport=httpx.MockTransport(lambda request: pytest.fail("Invalid identity reached network")))
    with pytest.raises(AIConfigurationError):
        client.generate_json(task="candidate", system_prompt="候选", document_text="原文",
            schema=SCHEMA, prompt_version="fixture", strict=True)
