"""File/timeout recovery regression; no Hermes, model, MCP, or PostgreSQL process."""
import json
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import hermes_candidate as runner
from serve_candidate import prepare_configuration, trusted_domain


class CandidateResume(unittest.TestCase):
    def test_generator_transition_keeps_explicit_authorization_and_honors_revocation(self):
        config = {"actor_id":"fixture", "token_version":2, "allowed_work_ids":["work"],
            "required_sections":["evidence"], "model_artifact":"new", "allowed_model_artifacts":["old", "new"]}
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            journal = root / "journal.sqlite3"
            journal.write_bytes(b"existing-plan-fixture")
            prepare_configuration(root, trusted_domain(config), "fixture-token", "127.0.0.1:18932", now=100)
            self.assertEqual(json.loads((root / "domain.json").read_text())["allowed_model_artifacts"], ["old", "new"])
            config["allowed_model_artifacts"] = ["new"]
            receipt = prepare_configuration(root, trusted_domain(config), "fixture-token", "127.0.0.1:18932", now=200)
            self.assertEqual(json.loads((root / "domain.json").read_text())["allowed_model_artifacts"], ["new"])
            lineage = json.loads(Path(receipt["path"]).read_text())
            self.assertEqual(lineage["previous"]["domain"]["allowed_model_artifacts"], ["old", "new"])
            self.assertEqual(journal.read_bytes(), b"existing-plan-fixture")
        for values in ([], ["old"], "new", [None], ["new"] * 9):
            with self.subTest(values=values), self.assertRaises(ValueError):
                trusted_domain({**config, "allowed_model_artifacts":values})
        del config["allowed_model_artifacts"]
        self.assertEqual(trusted_domain(config)["allowed_model_artifacts"], ["new"])

    def test_direct_tools_do_not_claim_to_refresh_an_old_frozen_session(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            report = root / 'old.report.json'
            parent = {'mode': 'resume', 'path': str(report)}
            with patch.object(runner, 'DIRECTORY', root):
                for enabled in ('auto', 'off'):
                    ref = runner.write_receipt(root, 'profile', {'next_profile': {
                        'tools': {'tool_search': {'enabled': enabled}}}})
                    report.write_text(json.dumps({'profile_lineage': ref}))
                    if enabled == 'auto':
                        with self.assertRaisesRegex(ValueError, '冻结'):
                            runner.require_direct_tools_lineage(parent)
                    else:
                        runner.require_direct_tools_lineage(parent)
                        ref['sha256'] = 'changed'
                        report.write_text(json.dumps({'profile_lineage': ref}))
                        with self.assertRaisesRegex(ValueError, '摘要'):
                            runner.require_direct_tools_lineage(parent)
                runner.require_direct_tools_lineage({'mode': 'new_session_recovery'})

    def test_timeout_keeps_original_plan_and_writes_unknown_outcome_receipt(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "hermes"
            (source / "hermes_cli").mkdir(parents=True)
            (source / "hermes_cli/main.py").touch()
            python = root / "python"
            python.touch()
            journal = root / "mcp-journal"
            journal.mkdir()
            with sqlite3.connect(journal / "journal.sqlite3") as db:
                db.execute("CREATE TABLE plans(id TEXT, fingerprint TEXT, created REAL)")
                db.execute("INSERT INTO plans VALUES('original-plan','original-digest',1)")
            task = root / "task.txt"
            task.write_text("Read the original receipt before resuming.")
            config = {"hermes_source": str(source), "hermes_python": str(python), "hermes_revision": "fixture-revision",
                "model": "fixture", "model_api_url": "http://127.0.0.1:8093/v1", "mcp_url": "http://127.0.0.1:18932/mcp",
                "model_artifact": "fixture-artifact"}
            effects = [subprocess.CompletedProcess([], 0, stdout="fixture-revision\n"), subprocess.TimeoutExpired("fixture", 960)]
            (root / "isolated").mkdir()
            parent = root / "isolated/original.report.json"
            parent.write_text(json.dumps({"run_id": "original-run", "observed_session_ids": ["original-session"]}))
            original_parent = parent.read_bytes()
            with patch.object(runner, "DIRECTORY", root / "isolated"), patch.object(runner, "configuration", return_value=config), \
                    patch.object(runner, "dependency_python", return_value=python), \
                    patch.object(runner, "live_model", return_value=(65536, "fixture-token")), \
                    patch.object(runner, "candidate_token", return_value="fixture-token"), \
                    patch.object(runner.subprocess, "run", side_effect=effects) as mocked, \
                    patch.dict("os.environ", {"STL_MCP_STATE_DIR": str(journal)}):
                report = runner.run(root / "mcp-config.json", task, resume="original-session", parent_report=parent)
            self.assertTrue(report["timed_out"])
            self.assertIsNone(report["exit_code"])
            self.assertEqual(report["journal_plans_before"], report["journal_plans_after"])
            self.assertEqual(report["journal_plans_after"][0]["plan_id"], "original-plan")
            self.assertEqual(report["acceptance"], "outcome_unknown_read_original_receipt")
            saved = json.loads((root / "isolated" / (report["run_id"] + ".report.json")).read_text())
            self.assertEqual(saved, report)
            self.assertIn("original-plan", mocked.call_args.kwargs["input"].decode())
            self.assertIn("original-session", mocked.call_args.args[0])
            self.assertNotIn("--run-budget", mocked.call_args.args[0])
            self.assertNotIn("--no-restore-cwd", mocked.call_args.args[0])
            profile = json.loads((root / "isolated/profile/config.yaml").read_text())
            self.assertEqual(profile["agent"]["run_budget_seconds"], 900)
            self.assertEqual(profile["mcp_servers"]["stl-candidate"]["tools"],
                {"include": runner.TOOLS, "resources": False, "prompts": False})
            self.assertEqual(parent.read_bytes(), original_parent)
            self.assertEqual(report["parent"]["run_id"], "original-run")
            self.assertEqual(report["observed_session_ids"], [])  # A timeout cannot invent an observed session.

    def test_authorization_expiry_and_rotation_preserve_lineage_and_journal(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            journal = root / "journal.sqlite3"
            journal.write_bytes(b"original-ledger-fixture")
            trusted = {"actor_id": "fixture", "token_version": 2, "allowed_work_ids": ["fixture-work"]}
            first = prepare_configuration(root, trusted, "fixture-token-a", "127.0.0.1:18932", now=100)
            original_auth = (root / "auth.json").read_bytes()
            second = prepare_configuration(root, trusted, "fixture-token-a", "127.0.0.1:18932", now=200)
            self.assertEqual((root / "auth.json").read_bytes(), original_auth)
            self.assertEqual(json.loads(Path(second["path"]).read_text())["change"], "unchanged_restart")
            renewed = prepare_configuration(root, trusted, "fixture-token-a", "127.0.0.1:18932", now=90000)
            renewal = json.loads(Path(renewed["path"]).read_text())
            self.assertEqual(renewal["change"], "expired_renewed")
            self.assertEqual(renewal["previous"]["expires_at"], 86500)
            rotated = prepare_configuration(root, trusted, "fixture-token-b", "127.0.0.1:18932", now=90001)
            self.assertEqual(json.loads(Path(rotated["path"]).read_text())["change"], "token_rotated")
            self.assertTrue(Path(first["path"]).is_file())
            self.assertEqual(journal.read_bytes(), b"original-ledger-fixture")
            for path in (root / "c-receipts").glob("*.json"):
                self.assertNotIn("fixture-token-", path.read_text())

    def test_session_replacement_requires_parent_and_explicit_reason(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            parent = root / "old.report.json"
            parent.write_text(json.dumps({"run_id": "old-run", "observed_session_ids": ["real-session"]}))
            with patch.object(runner, "DIRECTORY", root):
                with self.assertRaises(ValueError):
                    runner.parent_lineage(None, "real-session", None)
                with self.assertRaises(ValueError):
                    runner.parent_lineage(parent, "invented-session", None)
                with self.assertRaises(ValueError):
                    runner.parent_lineage(parent, None, None)
                lineage = runner.parent_lineage(parent, None, "old candidate session unavailable")
                self.assertEqual(lineage["mode"], "new_session_recovery")
                self.assertEqual(lineage["run_id"], "old-run")


if __name__ == "__main__":
    unittest.main()
