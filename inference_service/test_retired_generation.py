"""A configured alias must be rejected before the model backend receives a request."""
import unittest
from unittest.mock import Mock

from native_runtime import NativeRuntime
from runtime import InferenceError, Runtime


class RetiredGenerationTest(unittest.TestCase):
    def test_chat_and_stream_block_the_installed_model_behind_an_alias(self):
        runtime = NativeRuntime.__new__(NativeRuntime)
        runtime.error = ""
        runtime.models = {"generation": {"model": "mlx/Qwen3.5-4B", "backend_id": "local-alias", "artifact_id": "immutable"}}
        runtime.post = Mock()
        for call in (runtime.chat, runtime.chat_stream):
            with self.assertRaises(InferenceError) as rejected:
                result = call({"model": "local-alias"})
                if hasattr(result, "__next__"):
                    next(result)
            self.assertEqual(rejected.exception.code, "model_disabled")
        runtime.post.assert_not_called()

    def test_offline_and_native_retrieval_reject_retired_manifest_before_loading(self):
        for backend in (Runtime, NativeRuntime):
            service = backend.__new__(backend)
            service.error = ""
            for role in ("embedding", "reranker"):
                service.models = {role: {"repo_id": "local/model-4b", "model": "local/model-4b", "artifact_id": "pinned"}}
                with self.subTest(backend=backend.__name__, role=role), self.assertRaises(InferenceError) as rejected:
                    service.require(role, "pinned")
                self.assertEqual(rejected.exception.code, "model_disabled")

    def test_optional_deep_retrieval_rejects_retired_manifest_before_loading(self):
        service = Runtime.__new__(Runtime)
        service.deep_error = ""
        service.deep_models = {role: {"repo_id": "local/4B", "artifact_id": "pinned"} for role in ("embedding", "reranker", "context")}
        for action in (lambda: service.require_deep(), lambda: service.organize_context(hits=[]), lambda: service.deep_embed(["查询"], "query", "pinned", "")):
            with self.assertRaises(InferenceError) as rejected:
                action()
            self.assertEqual(rejected.exception.code, "model_disabled")
