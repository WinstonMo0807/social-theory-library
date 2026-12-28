import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import weknora_control as wk


class ControlTest(unittest.TestCase):
    def test_critical_pressure_is_audited_before_launch(self):
        with tempfile.TemporaryDirectory() as d, patch.object(wk, "ROOT", Path(d)):
            (Path(d)/"agents").mkdir()
            with patch.object(wk.subprocess,"check_output",return_value=b"4"), patch.object(wk,"launch") as launch:
                with self.assertRaises(RuntimeError):
                    wk.control("start")
                launch.assert_not_called()
            event = json.loads((Path(d)/"operations.jsonl").read_text())
            self.assertEqual((event["action"],event["error"]),("start","RuntimeError"))

    def test_loading_reader_is_never_ready(self):
        with tempfile.TemporaryDirectory() as d, patch.object(wk,"ROOT",Path(d)), \
             patch.object(wk,"jobs",return_value={"reader":12345}), \
             patch.object(wk,"probe",return_value=False), patch.object(wk.subprocess,"run") as ps:
            ps.return_value.stdout = "12345 1.2 2048"
            for action, state in [("start","starting"),("status","failed"),("stop","stopping")]:
                report = wk.snapshot(action)
                self.assertFalse(report["ready"])
                reader = next(r for r in report["services"] if r["name"]=="reader")
                self.assertEqual(reader["state"], state)
                self.assertEqual(reader["rss"], 2097152)


if __name__=="__main__":
    unittest.main()
