"""Structural synthetic checks, not real Hermes/model acceptance."""
import unittest
from unittest.mock import patch

from candidate_endpoint import loopback_url, candidate_token
from domain import machine_provenance, reject_formal_commands
from evaluation import grouped_manifest, evaluate
from hermes_candidate import require_verified_capacity


def sample(key, works, **values):
    return {"id": key, "task": "attribution", "origin": "human_reviewed", "review_event_id": "fixture",
        "reviewer_id": "fixture", "source_revision_ids": ["fixture-source"], "work_ids": works,
        "codebook": {"id": "test-only", "version": "1"}, "gold": "unknown", "export_authorized": True,
        "private_material": False, **values}


class CandidateContract(unittest.TestCase):
    def test_hermes_requires_completed_capacity_for_the_current_artifact(self):
        health = {"capacity_verified": False, "backend_context_capacity": 65536,
                  "max_completed_prompt_tokens": 200, "models": {"generation": {"artifact_id": "fixture"}}}
        with self.assertRaises(ValueError):
            require_verified_capacity(health, "fixture")
        health.update(capacity_verified=True, max_completed_prompt_tokens=63016)
        require_verified_capacity(health, "fixture")
        with self.assertRaises(ValueError):
            require_verified_capacity(health, "different-model")

    def test_loopback_only_and_no_production_credential_fallback(self):
        self.assertEqual(loopback_url("http://127.0.0.1:18932/mcp", "/mcp"), "http://127.0.0.1:18932/mcp")
        for value in ("https://books.winstonmo.com/mcp", "http://127.0.0.1:1@remote/mcp", "http://127.0.0.1:1/mcp?url=remote"):
            with self.assertRaises(ValueError):
                loopback_url(value, "/mcp")
        with patch.dict("os.environ", {"STL_MCP_TOKEN": "production-fixture"}, clear=True):
            with self.assertRaises(ValueError):
                candidate_token()

    def test_machine_cannot_assert_review_or_omit_execution_identity(self):
        with self.assertRaises(PermissionError):
            reject_formal_commands({"proposals": [{"review_status": "confirmed"}]})
        with self.assertRaises(ValueError):
            machine_provenance({"model_artifact": "fixture"})

    def test_translated_duplicate_and_cross_book_tasks_share_component(self):
        rows = [sample("a", ["book-a"], translation_groups=["tr"]),
                sample("b", ["book-b"], translation_groups=["tr"]),
                sample("c", ["book-b", "book-c"], duplicate_groups=["dup"]),
                sample("d", ["book-d"], duplicate_groups=["dup"])]
        manifest = grouped_manifest(rows, salt="fixture")
        self.assertEqual(len(manifest["groups"]), 1)
        rows[0]["split"] = "development"
        rows[3]["split"] = "heldout"
        with self.assertRaises(ValueError):
            grouped_manifest(rows, salt="fixture")

    def test_rejection_does_not_inflate_retained_accuracy_or_citation_support(self):
        rows = [sample("a", ["book-a"], split="development"), sample("b", ["book-b"], split="development")]
        manifest = grouped_manifest(rows, salt="fixture")
        common = {"origin": "model_run", "run_id": "fixture", "model_artifact": "fixture", "prompt_version": "1",
            "codebook": rows[0]["codebook"], "environment": "synthetic", "source_revision_ids": ["fixture-source"],
            "format_valid": True, "schema_valid": True, "spans_valid": True}
        report = evaluate(rows, [{**common, "id": "a", "rejected": True, "rejection_reason": "不足"},
            {**common, "id": "b", "prediction": "wrong"}], manifest, split="development")
        result = report["tasks"]["attribution"]
        self.assertEqual(result["retained_coverage"], .5)
        self.assertEqual(result["retained_error_rate"], 1)
        self.assertIsNone(result["citation_support_rate"])


if __name__ == "__main__":
    unittest.main()
