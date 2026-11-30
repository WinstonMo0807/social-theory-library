from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from common.model_policy import retired_generation_model
from common.remote_worker_client import RemoteAIWorkerClient, RemoteWorkerClientError
from catalog.services.discovery_inference import DiscoveryInferenceError
from catalog.services.retrieval.answer import _model


@pytest.mark.parametrize("model, retired", [
    ("Qwen3.5-4B-MLX", True), ("catalog/4.0B", True), ("qwen-14b", False), ("test-0.4b", False),
])
def test_retired_model_size(model, retired):
    assert retired_generation_model(model) is retired


def test_remote_worker_checks_pinned_identity_before_transport():
    client = RemoteAIWorkerClient.__new__(RemoteAIWorkerClient)
    client.config = SimpleNamespace(model="alias", model_revision="local/qwen-4b")
    client.model_client = Mock()
    with pytest.raises(RemoteWorkerClientError) as exc:
        client._model_post("completion", {"model": "alias"})
    assert exc.value.code == "model_disabled" and not exc.value.retryable
    client.model_client.post.assert_not_called()


def test_research_blocks_retired_model_before_budget_or_evidence_transport():
    generation = SimpleNamespace(config_snapshot={"generation_model": "Qwen-4B"})
    with pytest.raises(DiscoveryInferenceError) as exc:
        _model("answer", "", [], {"generation": generation, "generation_artifact": "pinned"}, None)
    assert exc.value.code == "model_disabled"
