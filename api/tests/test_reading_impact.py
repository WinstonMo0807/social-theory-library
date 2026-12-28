from types import SimpleNamespace
import pytest
from catalog.services.research.reading_impact import ReadingImpact


def row(u,*pids):
    return dict(unit=u,version="v",state="machine_draft",
                evidence=[dict(excerpt=p,role="basis") for p in pids])


def material(rows,context):
    entries={r["unit"]:dict(unit={"id":r["unit"]},
             selected=[dict(ref={"id":p["excerpt"]},parent={"id":p["excerpt"]},role=p["role"])
                       for p in r["evidence"]]) for r in rows}
    return SimpleNamespace(entries=entries),[dict(entries=list(entries.values()),context=[{"id":p} for p in context])]


def test_draft_in_multiple_questions_and_other_paths_to_the_same_excerpt():
    a,b,c=row("a","x","shared"),row("b","shared"),row("c","w")
    items={"first":[a,b,c],"again":[a],"none":[]}
    index=ReadingImpact(items,lambda:None)
    view,left=material([a,c],["x","shared","w","z"])
    other,right=material([b],["shared"])
    view.entries.update(other.entries)
    index.bind(view,left+right)
    assert index.reach(lambda:None)==dict(x=2,shared=2,w=2,z=2)
    affected=index.impact({"x"})
    assert affected["first"]==dict(cited=1,context_only=1,remaining=1,lost=2,shared=1)
    assert affected["again"]==dict(cited=1,context_only=0,remaining=0,lost=2,shared=0)
    assert index.impact({"z"})["first"]["context_only"]==2
    assert index.impact({"x","shared"})["first"]==dict(cited=2,context_only=1,remaining=0,lost=3,shared=0)
    assert not index.impact(set()) and items["first"]==[a,b,c]


@pytest.mark.parametrize("case",["duplicate","conflict","role","approval","rebound","unknown","missing",
                                 "denied","unknown_uid","unknown_source","mutated","duplicated_excerpt"])
def test_invalid_basis_cannot_be_reported_as_an_empty_effect(case):
    a=row("a","x")
    q={"q":[a]}
    if case=="duplicate": q["q"].append(a)
    if case=="conflict": q["other"]=[dict(a,version="earlier")]
    if case=="approval": a["state"]="released"
    if case=="duplicated_excerpt": a["evidence"]*=2
    with pytest.raises((ValueError,PermissionError)):
        index=ReadingImpact(q,lambda:None)
        if case=="missing":
            index.impact(set())
            return
        if case=="role": a["evidence"][0]["role"]="other"
        if case=="unknown_uid": a["unit"]="foreign"
        index.bind(*material([a],[] if case=="unknown_source" else ["x"]))
        if case=="rebound": index.bind(*material([a],["x"]))
        if case=="unknown": index.impact({"elsewhere"})
        if case=="denied":
            def revoke(): raise PermissionError()
            index.current=revoke
            index.reach(lambda:None)
        if case=="mutated":
            off={"x"}
            index.current=off.clear
            index.impact(off)
