from pathlib import Path
from unittest.mock import Mock

import pytest


@pytest.fixture
def planner(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from books import reading_round
    return reading_round


def group(n, root=1, done=0, first=10, issues=None, kind="chapter"):
    stage = "first" if first<10 else "second" if done<10 else "review"
    return dict(book=n,root=root,group=f"{n}-{root}",lines=10,first=first,second=done,
                need_first=10-first,need_second=first-done,issues=issues or [],stage=stage,kind=kind)


def test_every_open_edition_once_with_manual_gaps_preserved(planner):
    groups = [group(i,first=i%9) for i in range(1,59)]
    groups[41] = group(42,done=9)
    groups.append(group(42,2,first=0))
    gaps = [[42,1,"input",2,3,"manual"]]
    rows,blocked,manual = planner.choose(groups,[],[],gaps,{})
    assert len(rows)==len({r["book"] for r in rows})==58 and not blocked
    assert rows[0]["book"] in planner.PILOT and rows[1]["book"] not in planner.PILOT
    assert manual==[[42,1,1]] and next(r for r in rows if r["book"]==42)["root"]==2
    rows,blocked,manual = planner.choose(groups[:-1],[],[],gaps,{})
    assert blocked==[42] and len(rows)==57 and manual==[[42,1,1]]
    assert groups[41]["stage"]=="second" and groups[41]["need_second"]==1


def test_printed_opening_or_prior_reading_precedes_unrelated_group(planner):
    pilot = [group(4,root=1,first=7),group(4,root=2,done=10),group(4,root=3),group(4,root=4)]
    positions = {(4,2):([3,5],[12,2]),(4,3):([12,2],[15,2])}
    def select(rows,openings=(),pos=positions):
        return planner.choose(rows,openings,[],[],pos)[0][0]
    assert select(pilot)==dict(pilot[2],reason="adjacent",previous="4-2")
    assert select(pilot,[pilot[3]])["root"]==4
    assert select(pilot[:3]+[group(4,4,done=3)])["reason"]=="started"
    # A single missing character invalidates the inference of adjacency.
    broken = dict(positions)
    broken[4,3] = ([12,3],[15,2])
    assert select(pilot,pos=broken)["root"]==1
    flagged = [*pilot[:2],group(4,3,issues=["image_gap"]),pilot[3]]
    assert select(flagged)["root"]==1
    assert select([flagged[2]])["issues"]==["image_gap"]
    assert select([group(4,kind="unassigned")])["kind"]=="unassigned"


def test_recovery_uses_original_row_without_scheduling_same_edition_twice(planner):
    ordinary = [group(4),group(6),group(35)]
    repair = dict(ordinary[1],repair=[["prior",4,6,"split"]])
    rows,_,_ = planner.choose(ordinary,[],[repair],[],{})
    assert rows[0]==dict(repair,reason="recovery") and len(rows)==3
    with pytest.raises(ValueError,match="inactive_group"):
        planner.choose(ordinary,[],[dict(repair,group="outside")],[],{})
    with pytest.raises(ValueError,match="inactive_group"):
        planner.choose(ordinary,[],[repair,repair],[],{})
    with pytest.raises(ValueError,match="bad_manual_range"):
        planner.choose(ordinary,[],[],[[6,1,"prior",4,6,"manual"]],{})


def test_health_change_stops_before_each_new_call(planner):
    from books.shelf_session import BatchBudget
    parent = Mock()
    gate = Mock(side_effect=[None,InterruptedError("site_health_pending")])
    local = BatchBudget(parent,lambda:1,ready=gate)
    local.before_request(0)
    local.after_receipt(1)
    with pytest.raises(InterruptedError,match="site_health_pending"):
        local.before_request(1)
    assert gate.call_count==2 and local.calls==1
    with pytest.raises(ValueError,match="batch_size"):
        local.before_request(2)
    assert gate.call_count==2


def test_disallow_moved_or_missing_review(planner,monkeypatch):
    with pytest.raises(ValueError,match="missing_audit"):
        planner.focus({},[],{}, {},Mock(),Mock(),Mock(),None)
    prepare = Mock()
    monkeypatch.setattr(planner.body_priority,"focus",prepare)
    receipt = {"books":{}}
    plan = dict(source=planner.key(receipt),resume=None,knowledge="x",layout="y")
    audit = dict(source="old")
    with pytest.raises(ValueError,match="stale_audit"):
        planner.focus(plan,[],{},receipt,lambda _:audit,Mock(),Mock(),planner.key(audit))
    prepare.assert_not_called()
