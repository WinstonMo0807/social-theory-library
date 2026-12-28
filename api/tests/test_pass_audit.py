from pathlib import Path

import pytest


@pytest.fixture
def trace(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for d in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/d))
    from books.pass_audit import trace
    return trace


def test_nested_failures_count_each_pending_sentence_once(trace):
    states = {(3,11):"truncated",(3,7):"truncated",(3,5):"complete",(5,7):"pending",(7,11):"complete"}
    counts,gaps = trace(3,11,lambda i,j,_:states[i,j],lambda:None)
    assert gaps==[(5,7,"split")]
    assert counts["truncated_requests"]==2 and counts["recovered"]==counts["complete"]==6
    assert counts["pending"]==counts["after_failure"]==2


def test_proactive_cut_is_not_failure(trace):
    def checkpoint(i,j,retry):
        assert not retry
        return "planned" if j-i>4 else "complete" if i==0 else "pending"
    counts,gaps = trace(0,8,checkpoint,lambda:None)
    assert counts["truncated_requests"]==counts["after_failure"]==counts["recovered"]==0
    assert counts["planned_requests"]==1 and gaps==[(4,8,"open")]


@pytest.mark.parametrize("retry,complete,label",[("truncated",0,"manual"),("pending",0,"retry"),("complete",1,None)])
def test_single_sentence_second_failure_is_not_requeued_forever(trace,retry,complete,label):
    counts,gaps = trace(7,8,lambda i,j,again:retry if again else "truncated",lambda:None)
    assert counts["complete"]==complete and counts["blocked_single"]==int(label=="manual")
    assert gaps==([(7,8,label)] if label else [])


def test_context_is_not_a_new_reading_or_a_direct_citation(trace):
    from books.pass_audit import unused
    refs = [{"id":k} for k in ("preceding","direct","background","following")]
    record = dict(context=refs,coverage=[
        dict(id="direct",uses=[["draft","supports","clause"]]),
        dict(id="background",uses=[])])
    assert unused([record])=={"background":refs[2]}
    with pytest.raises(ValueError,match="ambiguous_unselected"):
        unused([record,record])


def test_anomaly_and_usage_are_independent(trace):
    from books.pass_audit import uses_by_status
    row = dict(entries=[dict(unit=dict(id="draft"),selected=[
        dict(parent=dict(id="bad"),role="basis",ref=dict(id="part")),
        dict(parent=dict(id="bad"),role="limit",ref=dict(id="another")),
    ])],coverage=[
        dict(id="bad",state="原文异常",label="原文异常",
             uses=[["draft","basis","part"],["draft","limit","another"]]),
        dict(id="unknown",state="原文异常",label="原文异常",uses=[]),
        dict(id="background",state="仅语境初判",label="语境",uses=[]),
    ])
    assert uses_by_status(row)==dict(selected=1,not_selected=2,flagged_selected=1,
                                     flagged_unselected=1,flagged_drafts=1)
    row["coverage"][0]["uses"][1][1] = "basis"
    with pytest.raises(ValueError,match="inconsistent_usage"):
        uses_by_status(row)


def test_guard_called_on_each_child(trace):
    calls=[]
    def stop():
        if len(calls)==2:
            raise InterruptedError
        calls.append(True)
    with pytest.raises(InterruptedError):
        trace(0,8,lambda i,j,_:"truncated" if j-i==8 else "pending",stop)
