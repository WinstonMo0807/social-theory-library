"""Exercise the actual package runner with a simulated Mac and no installed application."""
from decimal import Decimal
import json
from pathlib import Path
from types import SimpleNamespace
import sys

import pytest


@pytest.mark.parametrize("state", ["quiet","swapout","warning"])
def test_packaged_review_uses_current_writes_and_pressure(monkeypatch,tmp_path,state):
    root = Path(__file__).resolve().parents[2]
    for folder in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/folder))
    from contexts import session
    from scholar import verify_desk

    tmp_path.chmod(0o700)
    probe = session.Probe(lambda:1,lambda:Decimal("6100"),lambda:True,lambda:(7900,0))
    monkeypatch.setattr(session,"BASE",tmp_path)
    monkeypatch.setattr(session,"Probe",lambda:probe)
    monkeypatch.setitem(sys.modules,"readonly",SimpleNamespace(g=object()))

    class Single(session.TrialGuard):
        def __enter__(self):
            self.check()
            return self

        def __exit__(self,*_):
            self.done.set()

    monkeypatch.setattr(session,"TrialGuard",Single)
    def exercise(check,store,study,folder):
        assert folder.parent==tmp_path and study=="unit"
        assert probe.used==6100 and probe.limit==7124
        probe.next_poll=0
        if state=="swapout":
            probe.activity=lambda:(7900,64*2**20)
        if state=="warning":
            probe.level=lambda:2
        check()
        return {"counts":{"requests":1}}

    if state=="quiet":
        verify_desk.packaged("unit",exercise)
    else:
        with pytest.raises(InterruptedError):
            verify_desk.packaged("unit",exercise)
    folder, = tmp_path.glob("scholar-desk-*")
    if state=="quiet":
        assert json.loads((folder/"metrics.json").read_bytes())["counts"]=={"requests":1}
    else:
        assert not (folder/"metrics.json").exists()
        row=json.loads((folder/"samples.jsonl").read_bytes())
        assert row["status"]=="paused" and row["room_mib"]==7900
        if state=="swapout":
            assert row["cause"]=="recent_writes" and row["total_out_bytes"]==64*2**20
        else:
            assert row["reason"]=="pressure" and row["pressure"]==2
