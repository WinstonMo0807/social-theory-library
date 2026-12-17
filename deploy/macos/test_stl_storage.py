"""Offline concurrency check. No network, no mount syscall, no live data."""
from pathlib import Path
import multiprocessing as mp
import tempfile
import time
import unittest
from unittest.mock import patch
import stl_storage as storage


def contender(folder):
    root = Path(folder)
    events = root / "mounts"

    def table():
        return {str(root / "storage" / v): (storage.SOURCE + v, "nfs")
                for v in events.read_text().splitlines()}

    def attach(root, volume):
        time.sleep(0.02)
        with events.open("a") as log:
            print(volume, file=log)

    with patch.object(storage, "mounts", table), patch.object(storage, "mount_one", attach):
        storage.mounted(root)


class TestStorage(unittest.TestCase):
    def test_concurrent(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "run").mkdir()
            (root / "mounts").touch()
            jobs = [mp.get_context("spawn").Process(target=contender, args=(d,)) for _ in range(10)]
            for job in jobs:
                job.start()
            for job in jobs:
                job.join(15)
                self.assertEqual(job.exitcode, 0)
            self.assertEqual((root / "mounts").read_text().splitlines(), list(storage.VOLUMES))

    def test_wrong_source(self):
        with patch.object(storage, "mounts", return_value={"/test/storage/public": ("other", "nfs")}):
            with self.assertRaises(RuntimeError):
                storage.missing(Path("/test"))

    def test_do_not_cover_files(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            path = root / "storage" / "public"
            path.mkdir(parents=True)
            (path / "file").touch()
            with patch.object(storage.subprocess, "run") as run:
                with self.assertRaises(RuntimeError):
                    storage.mount_one(root, "public")
                run.assert_not_called()

    def test_retry(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "run").mkdir()
            with patch.object(storage, "missing", side_effect=[["incoming"], ["incoming"], []]), \
                 patch.object(storage, "mount_one", side_effect=[OSError(), None]) as attach, \
                 patch.object(storage.time, "sleep") as pause:
                storage.mounted(root)
                self.assertEqual(attach.call_count, 2)
                pause.assert_called_once_with(2)


if __name__ == "__main__":
    unittest.main()
