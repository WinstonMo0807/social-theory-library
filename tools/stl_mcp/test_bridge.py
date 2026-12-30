import json
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from bridge import Bridge, domain_bundle, SSH_BOOTSTRAP


class JournalChecks(unittest.TestCase):
    def test_fixed_bundle_works_without_installed_modules_and_preserves_first_command(self):
        import subprocess
        import sys
        probe = "__name__ = 'bundle_test';" + SSH_BOOTSTRAP + """
from book_workspace import PAGE_CATALOG
assert 'book_workspace' in ACTIONS and 'scholar_profile' in PAGE_CATALOG
assert CONFIG['fixture'] == 'local'
assert sys.stdin.readline().strip() == 'first-request'
"""
        with tempfile.TemporaryDirectory() as directory:
            subprocess.run([sys.executable, "-I", "-c", probe], cwd=directory, check=True,
                           input=domain_bundle({"fixture": "local"}) + b"first-request\n", timeout=10)

    def test_plan_survives_restart_and_reuses_same_operation_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps({"host": "unused", "identity_file": "unused", "container": "unused", "actor_id": 1, "token_version": 0, "allowed_work_ids": [], "required_sections": ["evidence"]}))
            bridge = Bridge(path)
            bridge.call = lambda *args: {"ok": True, "results": []}
            requirements = [{"section": "evidence", "state": "pending", "reason": "合成数据尚未核查"}]
            plan = bridge.prepare([{"key": "one", "kind": "editorial"}], requirements)
            restarted = Bridge(path)
            digest, stored = restarted.plan(plan["plan_id"])
            self.assertEqual(digest, plan["plan_digest"])
            request_id = stored["operations"][0]["request_id"]
            captured = []
            restarted.call = lambda action, args: captured.append(args) or {"ok": True}
            restarted.save(plan["plan_id"], digest)
            restarted.save(plan["plan_id"], digest)
            self.assertEqual([args["operations"][0]["request_id"] for args in captured], [request_id, request_id])
            with self.assertRaises(ValueError):
                restarted.save(plan["plan_id"], "changed")
            with self.assertRaises(ValueError):
                bridge.prepare([{"key": "one"}], [])

    def test_scope_mode_is_only_taken_from_validated_trusted_config(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            config = {"host": "unused", "identity_file": "unused", "container": "unused", "actor_id": 1,
                      "token_version": 0, "allowed_work_ids": [], "work_scope": "catalog"}
            path.write_text(json.dumps(config))
            self.assertEqual(Bridge(path).domain_config["work_scope"], "catalog")
            config["work_scope"] = "catlog"
            path.write_text(json.dumps(config))
            with self.assertRaises(ValueError):
                Bridge(path)

    def test_v2_model_allowlist_survives_trusted_bridge_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            config = {"host": "unused", "identity_file": "unused", "container": "unused", "actor_id": 1,
                "token_version": 0, "allowed_work_ids": [], "allowed_model_artifacts": ["verified-fixture-artifact"],
                "required_sections": ["evidence", "knowledge"]}
            path.write_text(json.dumps(config))
            self.assertEqual(Bridge(path).domain_config["allowed_model_artifacts"], ["verified-fixture-artifact"])
            self.assertEqual(Bridge(path).domain_config["required_sections"], ["evidence", "knowledge"])
            config["allowed_model_artifacts"] = "tool-supplied-not-a-trusted-list"
            path.write_text(json.dumps(config))
            with self.assertRaises(ValueError):
                Bridge(path)


if __name__ == "__main__":
    unittest.main()
