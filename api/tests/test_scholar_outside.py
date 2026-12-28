"""Invented positions only. No votes in the actual study."""
from pathlib import Path

import pytest


@pytest.fixture
def audit(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for folder in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/folder))
    from scholar import outside
    return outside


def inputs(audit):
    def loc(i):
        return dict(anchor=str(i),edition="v",revision="r",asset="f",checksum="same",
                    segments=[dict(page_number=i,start=3,end=8,content_hash=str(i))])
    refs = {str(i):loc(i) for i in range(1,13)}
    refs["alias"] = dict(refs["1"],anchor="other")
    refs["revised"] = dict(refs["1"],anchor="rev",revision="r2")
    arms = {k:["1"] for k in audit.study.ARMS}
    arms["A"].append("2")
    traces = {k:(list(refs),["alias","2","3","4","5","6"]) for k in arms}
    traces["C"][1].append("7")
    traces["B"][0].remove("7")
    return refs,arms,traces


def test_all_arms_contribute_to_exclusion_and_stratum(audit):
    refs,arms,traces = inputs(audit)
    docs,draws,counts = audit.draw("seal","q",refs,arms,traces)
    assert set(docs).isdisjoint(("1","2","alias"))
    assert counts==dict(considered=13,in_original=2,before_shortlist=6,after_shortlist=5)
    assert [d["size"] for d in draws]==[6,6,5,5]
    assert all(d["sample"]==2 and len(d["paths"])==5 for d in draws)
    for raw,short in traces.values():
        raw.reverse()
        short.reverse()
    assert audit.draw("seal","q",refs,arms,traces)==(docs,draws,counts)
    sample = audit.ticket("salt","q",refs,docs,{"v":"s"})
    for row in sample["candidates"]:
        assert not {"paths","stratum","rank","group","arm","doc"} & row.keys()
        assert row["relevance_grade"] is row["source"] is None and row["adjudicated"] is False
        assert row["segment_hashes"] and row["source_revision"]=="s"


def test_revised_interval_and_a_partial_overlap_are_not_the_identical_old_position(audit):
    refs,arms,traces = inputs(audit)
    refs["7"]["segments"] = [dict(page_number=1,start=4,end=9,content_hash="x")]
    refs["revised"]["segments"].append(dict(page_number=2,start=0,end=2,content_hash="tail"))
    traces = {k:(["1","2","7","revised"],["1","2","7"]) for k in arms}
    docs,draws,counts = audit.draw("seal","q",refs,arms,traces)
    assert docs==["revised","7"] and counts["considered"]==4
    assert all(d["size"]==d["sample"]==1 for d in draws)
    ticket = audit.ticket("salt","q",refs,docs,{"v":"s"})
    assert sorted(len(r["segments"]) for r in ticket["candidates"])==[1,2]
    with pytest.raises(ValueError):
        audit.ticket("salt","q",refs,docs,{})


@pytest.mark.parametrize("broken",["arm","outside","alias","hash","page"])
def test_inconsistent_evidence_cannot_be_silently_dropped(audit,broken):
    refs,arms,traces = inputs(audit)
    if broken=="arm":
        arms.pop("A")
    if broken=="outside":
        traces["B"][1].append("7")
    if broken=="alias":
        refs["8"]["anchor"] = "1"
    if broken=="hash":
        refs["alias"]["checksum"] = "different"
    if broken=="page":
        refs["3"]["segments"][0]["page_number"] = False
    with pytest.raises(ValueError):
        audit.draw("seal","q",refs,arms,traces)
