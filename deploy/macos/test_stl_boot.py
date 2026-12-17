"""Validate generated service settings without loading a launchd job."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import plistlib
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

import httpx
import stl_boot_health as health
import stl_boot_install as install
from stl_boot_health import ROLES, PREFIX


class TestSystemJobs(unittest.TestCase):
    def test_system_jobs(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            agents = folder / "agents"
            agents.mkdir()
            (folder / "daemons").mkdir()
            for role in ROLES:
                name = PREFIX + role
                (agents / (name + ".plist")).write_bytes(plistlib.dumps({
                    "Label": name, "RunAtLoad": True,
                    "ProgramArguments": ["/usr/bin/python3", "service.py", role],
                }))
            with patch.object(install, "AGENTS", agents):
                jobs = install.build(folder)
            self.assertEqual(len(jobs), 29)
            self.assertEqual(jobs[install.HEALTH]["StartInterval"], 180)
            for name, data in jobs.items():
                self.assertNotEqual(data["UserName"], "root")
                self.assertTrue(data["RunAtLoad"])
                self.assertNotIn("LimitLoadToSessionType", data)
                self.assertEqual(data["EnvironmentVariables"]["HOME"], str(Path.home()))
                self.assertNotIn("StandardOutPath", data)
                self.assertNotIn("StandardErrorPath", data)
            self.assertNotIn("com.winston.stl-runtime", jobs)
            self.assertFalse(any("acceptance" in name or "rollback" in name for name in jobs))


class TestBootChecks(unittest.TestCase):
    def test_reader_does_not_depend_on_directory_listing(self):
        checks = dict(lan="ok", public="pending", mounts="ok", nas="PermissionError")
        report = {"verified_at": {"models": "earlier"}}
        outcome = dict(pdf="ok", in_book_search="ok", reader="ok")
        with patch.object(health, "child", return_value=outcome) as child:
            health.check_boot_features(report, checks)
            health.check_boot_features(report, checks)
            child.assert_called_once_with("reader", 50)
        self.assertEqual(checks["pdf"], "ok")
        self.assertEqual(checks["nas"], "PermissionError")
        self.assertIn("reader", report["verified_at"])

    def test_missing_mount_blocks_reading(self):
        checks = dict(lan="ok", public="ok", mounts="ValueError", nas="pending")
        with patch.object(health, "child") as child:
            health.check_boot_features({"verified_at": {"models": "earlier"}}, checks)
            child.assert_not_called()
        self.assertEqual(checks["pdf"], "pending")

    def test_search_runs_even_if_pdf_fails(self):
        def respond(request):
            if request.url.path.endswith("/file/"):
                return httpx.Response(403)
            return httpx.Response(200, json={"matches": [{"page_index": 36}]})

        with httpx.Client(base_url="https://invalid.test", transport=httpx.MockTransport(respond)) as client:
            checks = health.read_asset(client, "asset", 36, "phrase")
        self.assertEqual(checks, {"pdf": "HTTP403", "in_book_search": "ok"})

    def test_public_probe_independent_of_lan_and_directory_listing(self):
        checks = dict(lan="pending", public="ok", mounts="ok", nas="PermissionError")
        report = {"verified_at": {"models": "earlier"}}
        output = io.StringIO()
        with patch.object(health, "reader", return_value=({"pdf": "ok", "in_book_search": "ok"}, "ok")) as reader, \
                redirect_stdout(output):
            self.assertEqual(health.run_child("public_reader"), 0)
            reader.assert_called_once_with(public=True)
        completed = SimpleNamespace(returncode=0, stdout=output.getvalue())
        with patch.object(health.subprocess, "run", return_value=completed) as child:
            health.check_boot_features(report, checks)
            child.assert_called_once()
        self.assertEqual(checks["public_pdf"], "ok")
        self.assertEqual(checks["public_in_book_search"], "ok")
        self.assertEqual(checks["pdf"], "pending")
        self.assertNotIn("reader", report["verified_at"])

    def test_logout_error_preserves_file_and_search_evidence(self):
        output = io.StringIO()
        with patch.object(health, "reader", return_value=({"pdf": "HTTP403", "in_book_search": "ok"}, "HTTP500")), \
                redirect_stdout(output):
            self.assertEqual(health.run_child("reader"), 1)
        self.assertEqual(json.loads(output.getvalue()), {
            "reader": "LogoutFailed", "pdf": "HTTP403", "in_book_search": "ok"})

    def test_partial_pdf_is_not_a_pass(self):
        def respond(request):
            if request.url.path.endswith("/file/"):
                return httpx.Response(206, headers={"Content-Range": "bytes 0-4095/9000"}, content=b"%PDF-")
            return httpx.Response(200, json={"matches": [{"page_index": 36}]})

        with httpx.Client(base_url="https://invalid.test", transport=httpx.MockTransport(respond)) as client:
            checks = health.read_asset(client, "asset", 36, "phrase")
        self.assertEqual(checks, {"pdf": "ValueError", "in_book_search": "ok"})

    def test_retry_is_limited_and_last_result_is_kept(self):
        checks = dict(lan="ok", public="pending", mounts="ok", nas="PermissionError")
        report = {"verified_at": {"models": "earlier"}}
        outcome = dict(pdf="HTTP500", in_book_search="ok", reader="ValueError")
        with patch.object(health, "child", return_value=outcome) as child:
            health.check_boot_features(report, checks.copy())
            health.check_boot_features(report, checks)
            child.assert_called_once()
        self.assertEqual(checks["reader"], "pending")
        self.assertEqual(report["reader_attempt"]["pdf"], "HTTP500")
        self.assertNotIn("reader", report["verified_at"])

    def test_storage_error_exposes_only_class(self):
        out = io.StringIO()
        with patch.object(health, "storage", side_effect=PermissionError("sensitive")), redirect_stdout(out):
            self.assertEqual(health.run_child("storage"), 1)
        self.assertEqual(json.loads(out.getvalue()), {"storage": "PermissionError"})
        with patch.object(health.subprocess, "run", return_value=SimpleNamespace(returncode=1, stdout=out.getvalue())):
            self.assertEqual(health.child_results("storage", 15), {"storage": "PermissionError"})

    def test_console_login_during_probe_then_logout(self):
        report = {"domain": "system", "console_login": False}
        with patch.object(health.os, "stat", side_effect=[SimpleNamespace(st_uid=n) for n in (0, 501, 0)]):
            self.assertTrue(health.before_login(report))
            self.assertFalse(health.before_login(report))
            self.assertFalse(health.before_login(report))

    def test_before_login_snapshot_survives_login(self):
        def probe(report, domain):
            report.update(domain=domain, ok=True, before_login=not report.get("done"), done=True)

        with tempfile.TemporaryDirectory() as folder, patch.object(health, "REPORTS", Path(folder)), \
                patch.object(health.sys, "argv", ["check", "--handover", "old"]), \
                patch.object(health.os, "umask"), patch.object(health, "probe", probe), \
                patch.object(health.subprocess, "check_output", return_value="boot"), redirect_stdout(io.StringIO()):
            for _ in range(2):
                with self.assertRaises(SystemExit) as e:
                    health.main()
                self.assertEqual(e.exception.code, 0)
            self.assertTrue(json.loads((Path(folder) / "boot.before-login.json").read_text())["before_login"])
            self.assertFalse(json.loads((Path(folder) / "latest.json").read_text())["before_login"])


if __name__ == "__main__":
    unittest.main()
