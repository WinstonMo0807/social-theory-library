from pathlib import Path

import pytest


@pytest.fixture
def first(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for d in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/d))
    from books import first_packets
    return first_packets


def packet_rows():
    runs = [["elsewhere"],["a","b","c"],[],["d","e","f","g"]]
    queue = dict(runs=[dict(packets=[{"input":v} for v in batch]) for batch in runs])
    group = dict(stage="first",runs=[1,2,3],counts={"packets":7})
    return queue,group


def test_unopened_scan_checks_last_handle_but_never_visits_foreign_group(first):
    queue,group = packet_rows()
    calls = []
    assert first.empty(queue,group,{"elsewhere":1},lambda:calls.append(True))
    assert len(calls)==7
    assert not first.empty(queue,group,{"g":{}},lambda:None)
    assert not first.empty(queue,group,{"a":False},lambda:None)


def test_private_or_legacy_receipts_force_authorized_replay(first):
    from catalog.services.research import compilation_receipts as journal
    queue,group = packet_rows()
    private = journal.private_key("e")
    for key in ("e",private):
        assert not first.empty(queue,group,journal.Branch({key:{"input":"e"}}),lambda:None)
    with pytest.raises(ValueError,match="conflicting_answer"):
        first.empty(queue,group,journal.Branch({"e":1,private:2}),lambda:None)


def test_paused_or_incomplete_orphan_scan_does_not_allow_inference(first):
    queue,group = packet_rows()
    def pause():
        raise InterruptedError()
    with pytest.raises(InterruptedError):
        first.empty(queue,group,{},pause)
    group["counts"]["packets"]-=1
    with pytest.raises(ValueError,match="missing_first_input"):
        first.empty(queue,group,{},lambda:None)


def test_first_four_preserve_order_including_across_empty_intervals(first):
    queue,group = packet_rows()
    rows = first.unfinished(queue,group,{"replies":{"a":"1","d":"2"}})
    assert [(i,j,p["input"]) for i,j,p in rows]==[(1,1,"b"),(1,2,"c"),(3,1,"e"),(3,2,"f")]


def test_prior_work_must_be_in_a_different_group(first):
    part = dict(entry=dict(bindings=[["key"]]),summary=dict(counts=dict(second=1)))
    group = dict(stage="first",counts=dict(second=0,packets=4))
    assert first.continuation(part,group)
    for counts in [dict(second=1,packets=4),dict(second=0,packets=3)]:
        assert not first.continuation(part,dict(group,counts=counts))
    assert not first.continuation(part,dict(group,stage="second"))
    assert not first.continuation(dict(part,entry=dict(bindings=[])),group)
    assert not first.continuation(dict(part,summary=dict(counts=dict(second=0))),group)


def test_no_shortcut_for_mixed_or_completed_work(first):
    _,group = packet_rows()
    part = dict(entry={"bindings":[]},summary={"counts":{"first":0}})
    assert first.eligible(part,group)
    assert not first.eligible(part,dict(group,stage="review"))
    assert not first.eligible(part,dict(group,counts={"packets":3}))
    part["entry"]["bindings"]=[[1,2]]
    assert not first.eligible(part,group)
    assert not first.pristine(None,part,0,None,None)
    part["entry"]["bindings"]=[]
    part["summary"]["counts"]["first"]=1
    assert not first.pristine(None,part,0,None,None)
