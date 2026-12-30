"""Isolated upgrade tests. Never start services or contact either endpoint."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import update_book_mcp as update


class UpdateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.before = {}
        self.after = {}
        for name, digest in update.BASE.items():
            if digest:
                (self.folder / name).write_bytes(b"original\r\n")
                self.before[name] = b"original\r\n"
            else:
                self.before[name] = None
            self.after[name] = b"test upgrade\n"
        (self.folder / "private.txt").write_bytes(b"untouched")

    def test_upgrade_and_explicit_rollback(self):
        restart = Mock()
        update.switch(self.folder, self.before, self.after, restart)
        self.assertEqual(update.files(self.folder), self.after)
        update.switch(self.folder, self.after, self.before, restart)
        self.assertEqual(update.files(self.folder), self.before)
        self.assertEqual((self.folder / "private.txt").read_bytes(), b"untouched")
        self.assertEqual(restart.call_count, 2)

    def test_failed_activation_restarts_previous_release(self):
        restart = Mock(side_effect=[RuntimeError("failed smoke check"), None])
        with self.assertRaisesRegex(RuntimeError, "failed smoke check"):
            update.switch(self.folder, self.before, self.after, restart)
        self.assertEqual(update.files(self.folder), self.before)
        self.assertEqual(restart.call_count, 2)

    def test_concurrent_change_is_kept_and_earlier_copies_reverted(self):
        (self.folder / "book_workspace.py").write_bytes(b"other update")
        restart = Mock()
        with self.assertRaisesRegex(RuntimeError, "book_workspace.py"):
            update.switch(self.folder, self.before, self.after, restart)
        self.assertEqual(update.files(self.folder), {**self.before, "book_workspace.py": b"other update"})
        restart.assert_not_called()

    def test_checkout_endings_and_local_drift(self):
        base = {name: update.digest(value) for name, value in self.before.items()}
        normalized = {name: value and value.replace(b"\r\n", b"\n") for name, value in self.before.items()}
        with patch.object(update, "BASE", base):
            update.verify_base(normalized)
            for name in base:
                with self.subTest(name=name), self.assertRaisesRegex(RuntimeError, name):
                    update.verify_base({**normalized, name: b"unexpected local edits"})

    def test_exact_launcher_and_pid(self):
        result = subprocess.CompletedProcess([], 0, f"  {update.ROOT / 'ops/public_mcp.py'}\n  pid = 473\n")
        with patch.object(subprocess, "run", return_value=result):
            self.assertEqual(update.job_pid("dummy"), 473)
            result.stdout = result.stdout.replace(".py", ".py.old")
            with self.assertRaises(RuntimeError):
                update.job_pid("dummy")

    def test_only_one_domain_may_own_the_service(self):
        with patch.object(update.os, "getuid", return_value=501, create=True):
            for pids in ([None, None], [0, None], [23, 55]):
                with patch.object(update, "job_pid", side_effect=pids), self.assertRaises(RuntimeError):
                    update.target_job()
            with patch.object(update, "job_pid", side_effect=[23, None]):
                self.assertEqual(update.target_job(), "system/" + update.SERVICE)
            with patch.object(update, "job_pid", side_effect=[None, 55]):
                self.assertEqual(update.target_job(), "gui/501/" + update.SERVICE)


if __name__ == "__main__":
    unittest.main()
