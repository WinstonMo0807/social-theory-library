"""Full-source, fixed-size role assignments and versioned explanation receipts."""
from copy import deepcopy
from dataclasses import replace

import pytest

from catalog.services.research import chapter_arguments as ca, argument_steps as steps
from .test_chapter_arguments import example,read,answer,digest,volume


def chain(book,w,v,extra="限定",*,question="如何？",why="适用条件有差异"):
    req = steps.screen(book,w,"m",v)
    ids = ca.labels(w,v)
    roles = {k:("只作背景" if i==1 else "限定") for i,k in enumerate(ids) if i!=w.anchor}
    first = answer(req,dict(问题=question,释义="公开表决与意见分歧",发言="未明",范围="案例",待查="",逐句=roles))
    calls = [first]
    for req in steps.reasons(book,w,"m",v,first):
        detail = {k:dict(作用=extra,原意="适用场景",发言="未明",理由=why) for k in req[2]["待查编号"]}
        calls.append(answer(req,detail))
    return calls


def test_full_source_in_each_step_no_leak_or_quota():
    book = volume(*[f"原句{i}。" for i in range(16)])
    refs = tuple(book.evidence([(i,0,len(p.text))]) for i,p in enumerate(book.pages,1))
    w = ca.Passage(book.snapshot,"group",4,0,0,refs,("a","b")*8,frozenset([refs[0]["id"]]),("draft",))
    for v in range(2):
        calls = chain(book,w,v)
        req = steps.screen(book,w,"m",v)
        packets = list(steps.reasons(book,w,"m",v,calls[0]))
        assert len(packets)==5 and len(calls)==6
        for _,_,body,_,limit in packets:
            assert body["原文"]==req[2]["原文"] and body["中心句"]==req[2]["中心句"]
            assert set(body)=={"待查编号","中心句","原文"} and len(body["待查编号"])<=3 and limit<=720
            assert "公开表决" not in str(body)
        data,source,decisions = steps.read(book,w,"m",v,calls)
        assert len(data["联系"])==14 and len(decisions)==15
        assert len(source["receipts"])==6
        with pytest.raises(ValueError):
            steps.read(book,w,"m",v,[calls[0],*reversed(calls[1:])])


@pytest.mark.parametrize("extra,why,q,state",[
    ("限定","确有限定","什么","机器提议"),("反证","不可比较","什么","作用有分歧"),
    ("待核","不清楚","什么","作用有分歧"),("限定","","什么","表述不全"),("限定","条件","","表述不全")])
def test_no_edge_without_two_grounded_decisions(extra,why,q,state):
    b,w = example()
    rows = [chain(b,w,v,extra,question=q,why=why) for v in range(2)]
    entry = ca.summary(b,w,"m",rows)
    assert all(x[0]==[1,"只作背景",None,"只作背景"] and x[1][-1]==state for x in entry["decisions"])
    assert bool(entry["links"])==(state=="机器提议")
    assert "answers" not in entry and "公开表决" not in str(entry)
    for packet in entry["steps"]:
        for a,h in packet:
            for off in (a,h):
                assert ca.project(b,w,"m",rows,withdrawn={off}) is None
    changed,_ = ca.project(b,w,"m",rows,withdrawn={w.refs[1]["id"]})
    assert not changed.graph.nodes


@pytest.mark.parametrize("fault",["missing","extra","self","partial","role","swap","chain","repeat","wrong_group"])
def test_fail_closed_when_a_step_does_not_replay(fault):
    b,w = example()
    calls = deepcopy(chain(b,w,0))
    if fault=="missing":
        del calls[0]["reply"]["逐句"]["12"]
    elif fault=="extra":
        calls[0]["reply"]["逐句"]["99"]="限定"
    elif fault=="self":
        calls[0]["reply"]["逐句"]["11"]="限定"
    elif fault=="partial":
        calls.pop()
    elif fault=="role":
        calls[1]["reply"]["13"]["作用"]="承继"
    elif fault=="swap":
        calls[1]=chain(b,w,1)[1]
    elif fault=="chain":
        calls[0]["reply"]["范围"]="另一本书"
    elif fault=="repeat":
        calls.append(calls[-1])
    else:
        w = replace(w,group="other")
    with pytest.raises(ValueError):
        steps.read(b,w,"m",0,calls)


def test_legacy_and_staged_readings_cannot_form_a_pair():
    b,w = example()
    with pytest.raises(ValueError,match="mixed_protocol"):
        ca.summary(b,w,"m",[read(b,w,0),chain(b,w,1)])
    staged = ca.summary(b,w,"m",[chain(b,w,0),chain(b,w,1)])
    r = dict(scope={},register="i",books={"e":[staged]},version=steps.VERSION,
             publication=False,academic_acceptance=None)
    h = dict(scope={},register="i",checkpoint=digest(r),state=steps.VERSION)
    assert ca.available(h,{},"i",lambda _:r)==r
    r["version"]=ca.VERSION
    with pytest.raises(ValueError,match="mixed_protocol"):
        ca.available(dict(h,state=ca.VERSION,checkpoint=digest(r)),{},"i",lambda _:r)
