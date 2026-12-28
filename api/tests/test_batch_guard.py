from decimal import Decimal
import json
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def live(tmp_path,monkeypatch):
    root=Path(__file__).resolve().parents[2]
    for folder in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/folder))
    from contexts import batch_guard as bg
    tmp_path.chmod(0o700)
    state=SimpleNamespace(level=1,t=77,room=8000,used=Decimal("6200"),written=0,allow=True,checks=0)
    def read():
        state.checks+=1
        return state.level
    monkeypatch.setattr(bg,"time",SimpleNamespace(time=lambda:state.t))
    probe=bg.session.Probe(read,lambda:state.used,lambda:state.allow,lambda:(state.room,state.written))
    return state,probe,bg.BatchGuard(tmp_path,"unit",read=probe.read),bg


def test_all_checks_even_when_grouped(live,tmp_path,monkeypatch):
    s,p,g,bg=live
    monkeypatch.setattr(g.thread,"join",lambda:None)
    for _ in range(300):
        g.check()
    s.used-=100
    s.room-=700
    p.next_poll=0
    g.check()
    s.t+=1
    s.written=128
    p.next_poll=0
    g.check()
    g.__exit__(None,None,None)
    row=json.loads((tmp_path/bg.SUMMARY).read_bytes())
    assert row["checks"]==s.checks==303 and row["rows"]==2
    assert len((tmp_path/"sampled-levels.tsv").read_text().splitlines())==2
    assert row["low_room_mib"]==7300 and row["high_room_mib"]==8000
    assert row["start_swap_mib"]=="6200" and row["end_swap_mib"]=="6100" and row["out_bytes"]==128


@pytest.mark.parametrize("reason",["warning","critical","unknown","operator","headroom","recent","growth"])
def test_same_second_never_hides_a_stop(live,tmp_path,reason):
    s,p,g,bg=live
    g.check()
    if reason=="operator":
        s.allow=False
    elif reason=="headroom":
        s.room=2000
    elif reason=="recent":
        s.written=64*2**20
    elif reason=="growth":
        s.used+=1024
    else:
        s.level={"warning":2,"critical":4,"unknown":None}[reason]
    p.next_poll=0
    with pytest.raises(InterruptedError):
        g.check()
    s.level=1
    with pytest.raises(InterruptedError,match="paused"):
        g.check()
    assert g.paused.is_set() and s.checks==2 and not (tmp_path/bg.SUMMARY).exists()
    samples=(tmp_path/"sampled-levels.tsv").read_text().splitlines()
    assert len(samples)==2 and samples[-1].split()[1:] == (tmp_path/"gates.tsv").read_text().split()[1:]


def test_log_failure_preserves_pause(live,tmp_path,monkeypatch):
    s,p,g,bg=live
    write=bg.session.TrialGuard.log
    def fail(self,name,value):
        if name=="sampled-levels.tsv":
            raise OSError
        write(self,name,value)
    monkeypatch.setattr(bg.session.TrialGuard,"log",fail)
    with pytest.raises(InterruptedError):
        g.check()
    assert g.paused.is_set() and "unavailable" in (tmp_path/"gates.tsv").read_text()


@pytest.mark.parametrize("level,memory,expected",[
    ("normal",16896*2**20,None),("normal",16896*2**20+1,"headroom"),
    ("normal",None,"unavailable"),("warning",12*2**30,"pressure"),
    ("critical",20*2**30,"pressure"),("unexpected",1,"unavailable"),
    ("normal",True,"unavailable")])
def test_retain_deciding_sample_without_weakening_gate(live,tmp_path,level,memory,expected):
    from books.argument_length import room_for_model
    *_,bg=live
    sample=dict(pressure=level,memory=memory,other="ignored",swap=1234567890)
    gate=bg.observed_gate(room_for_model,tmp_path)
    assert gate(sample)==room_for_model(sample)==(expected is None)
    path=tmp_path/"scan-reserve.jsonl"
    if expected is None:
        assert not path.exists()
        return
    line=path.read_text()
    row=json.loads(line)
    assert "unexpected" not in line and "ignored" not in line and "swap" not in line
    assert row["reason"]==expected and row["limit_mib"]==7680
    if expected=="headroom":
        assert row["room_mib"]==7679


def test_do_not_start_when_storage_is_unavailable(live,tmp_path,monkeypatch):
    *_,bg=live
    def broken(*args):
        raise OSError()
    monkeypatch.setattr(bg.session.desk,"append",broken)
    with pytest.raises(InterruptedError):
        bg.observed_gate(lambda _:False,tmp_path)({"memory":23*2**30,"pressure":"normal"})
