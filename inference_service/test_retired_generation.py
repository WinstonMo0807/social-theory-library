"""A configured alias must be rejected before the model backend receives a request."""
import unittest
from unittest.mock import Mock

from native_runtime import NativeRuntime
from runtime import InferenceError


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
