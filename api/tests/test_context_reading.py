from copy import deepcopy
from dataclasses import replace
import json

import pytest

from catalog.services.retrieval import context_reading as cr
from .test_academic_reading import digest,guard,volume
from .test_continuous_reading import family,answer
from .test_ordered_compilation import setup,oc
from .test_argument_ranges import inputs


def fixture():
    old,_,_,model=setup()
    raw=volume("若干工人仍是学徒，学徒需要寄宿。另据档案，学徒来自沿海。", "寄宿仅限于未成年者。")
    book=type(raw)(old.source,raw.pages,[])
    params=inputs(book)
    _,_,rows=next(family(book))
    job,=params[3]["runs"][0]["packets"]
    packet=oc.Packet(0,0,0,len(rows),job["input"],digest("first"),
                     tuple((r.proof["id"],"论点") for r in rows))
    one=dict(model,问题="何时寄宿？",释义="第一种机器推演",限定=[],举例=[],依据=["2"])
    two=dict(one,释义="第二种机器推演")
    three=dict(one,释义="第三种机器推演",依据=["4"])
    req=oc.request(book,rows,0,2,"m")
    record=oc.bind(book,rows,packet,0,2,"m",answer(req,dict(判断=[one,two,three],待查="")))
    view=oc.project(book,[record])
    items=list(cr.paths.find(*params,[record],view,guard,radius=1))
    group,=cr.groups(book,items,guard)
    proofs={k:p for item in items for k,p in item.points.items()}
    return book,items,group,proofs


def raw(plan,roles=("limit","other")):
    req,(rs,vs,ids)=plan
    return answer(req,{key:dict(作用=next(k for k,v in rs.items() if v==roles[i]),
                                发言=next(k for k,v in vs.items() if v=="unknown")) for key,i in ids.items()})


def test_two_orders_same_original_three_hypotheses_no_model_prose():
    book,items,group,proofs=fixture()
    assert len(group.bases)==2 and list(map(len,group.links))==[2,1]
    assert list(cr.groups(book,reversed(items),guard))==[group]
    plans=cr.requests(book,"m",group,proofs)
    a,b=[req[2] for req,table in plans]
    assert a["原句"]==b["原句"] and a["旁句号"]==b["旁句号"]==3
    assert a["摘录"]["1"]==b["摘录"]["2"]==[[1,"学徒需要寄宿。"]]
    assert a["作用表"]["1"]==b["作用表"]["6"]
    assert "机器推演" not in json.dumps(plans,ensure_ascii=False)
    answers=[raw(p) for p in plans]
    results=list(cr.bind(book,"m",group,proofs,answers))
    assert len(results)==3 and all(r["role_agrees"] and r["voice_agrees"] for r in results)
    assert [r["opinions"][0][0] for r in results]==["limit","limit","other"]
    assert all(not r["publication_eligible"] and not r["retrieval_eligible"] and
               not r["speaker_verified"] for r in results)
    for off in [group.target,group.bases[1][0][1],book.source["revision"],book.pages[0].key,digest(answers[1])]:
        assert not list(cr.bind(book,"m",group,proofs,answers,[off]))
    assert list(cr.bind(book,"m",group,proofs,answers,[results[0]["link"]]))==results[1:]


def test_ambiguous_and_untrusted_comparisons_stay_separate():
    book,items,group,proofs=fixture()
    a,b=cr.requests(book,"m",group,proofs)
    results=list(cr.bind(book,"m",group,proofs,[raw(a),raw(b,("unclear","other"))]))
    assert [r["role_agrees"] for r in results]==[False,False,True]
    assert results[0]["opinions"][1]==["unclear","unknown"]
    for malformed in [[raw(a)],[raw(b),raw(a)],[raw(a),answer(b[0],{})],
                      [raw(a),answer(b[0],{"1":{},"2":{}})]]:
        with pytest.raises(ValueError):
            list(cr.bind(book,"m",group,proofs,malformed))
    for damaged in ([items[0],items[0]],deepcopy(items)):
        if len(damaged)>2:
            damaged[0].source["state"]="reviewed"
        with pytest.raises(ValueError):
            list(cr.groups(book,damaged,guard))
    with pytest.raises(ValueError):
        cr.requests(book,"m",group,{**proofs,group.target:proofs[group.bridge[0]]})


def test_large_context_remains_unjudged_and_no_self_comparison(monkeypatch):
    book,_,group,proofs=fixture()
    monkeypatch.setattr(cr,"MAX_BYTES",16)
    assert not cr.requests(book,"m",group,proofs)
    with pytest.raises(ValueError):
        cr.schedule(book,"m","k",["甲。","乙。"],1,[[[1,"甲。"]]])
    with pytest.raises(ValueError):
        cr.schedule(book,"m","k",["甲。","乙。"],1,[[[2,"甲。"]]])
    k=replace(group,bridge=(group.bridge[0],group.target))
    with pytest.raises(ValueError):
        cr.requests(book,"m",k,proofs)
