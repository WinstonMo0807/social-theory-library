from copy import deepcopy

import pytest

from catalog.services.academic_reading import digest
from catalog.services.retrieval import argument_comparison as ac
from .test_academic_reading import volume,guard
from .test_argument_ranges import inputs
from .test_continuous_reading import family,answer
from .test_ordered_compilation import oc,setup
from .test_section_notebook import section


@pytest.mark.parametrize("after,result",[
    (None,"unchecked"),([],"unsupported"),(["a","b"],"same"),(["c","a","b"],"added"),
    (["a","d"],"partial"),(["c"],"within"),(["d"],"other"),(["d","c"],"mixed")])
def test_roles_are_not_sentence_ids(after,result):
    assert ac.basis_change(["a","b"],after,dict(a=1,b=1,c=1,d=2))==result


def test_one_source_multiple_readings_and_local_withdrawal():
    book,args,u,v,rev=section()
    params=(*args[:4],*args[5:])
    original,=ac.passages(*params)
    data,refs,near=original
    assert not near and len(data["sentences"])==3 and len(data["clauses"])==4
    assert data["proposals"][u]["movement"]=="unsupported"
    assert data["proposals"][v]["movement"]=="unchecked"
    assert data["proposals"][u]["before"]==data["proposals"][v]["before"]==[data["clauses"][1]]
    assert data["shared"]=={data["clauses"][1]:[u,v]}
    assert all(not data[k] for k in ("speaker_verified","publication_eligible","retrieval_eligible"))
    assert book.verify(refs[data["clauses"][2]])==["部分村落没","有档案。"]
    for dep in [rev["id"],rev["response"],rev["input"]]:
        updated,=ac.passages(*params,withdrawn=[dep])
        assert updated[0]["proposals"][u]["after"] is None
        assert updated[0]["proposals"][v]==data["proposals"][v]
    for dep in (v,data["proposals"][v]["block"]):
        updated,=ac.passages(*params,withdrawn=[dep])
        assert not updated[0]["shared"] and set(updated[0]["proposals"])=={u}
    for dep in (book.source["rev"],book.pages[1].key,book.snapshot,data["clauses"][2],data["record"]):
        assert not list(ac.passages(*params,withdrawn=[dep]))
    assert list(ac.passages(*params))==[original]


def test_rebound_clauses_and_unverified_role_changes_are_rejected():
    b,args,u,v,op=section()
    for change in ("order","prior","unit","promotion"):
        wrong=deepcopy(op)
        if change=="order":
            wrong["rows"].reverse()
        elif change=="prior":
            wrong["rows"][1]["previous"]="opposes"
        elif change=="unit":
            wrong["unit"]=v
        else:
            wrong["publication_eligible"]=True
        wrong["id"]=digest({k:v for k,v in wrong.items() if k!="id"})
        with pytest.raises(ValueError):
            ac.compare(b,args[5][0],args[6],{u:wrong})


def test_context_cannot_extend_support_or_cross_a_missing_link():
    base,_,_,template=setup()
    raw=volume("起点。前文。另有说法。这里应当保留古迹。有人反对。地点不详。后文。")
    book=type(raw)(dict(base.source,pages=1),raw.pages,[])
    _,_,rows=next(family(book))
    params=inputs(book)
    job,=params[3]["runs"][0]["packets"]
    packet=oc.Packet(0,0,0,len(rows),job["input"],digest("old"),tuple((r.proof["id"],"论点") for r in rows))
    item=dict(template,问题="如何处理古迹？",释义="应当保留古迹。",依据=["1"],举例=[],限定=[],范围="")
    req=oc.request(book,rows,3,4,"m")
    record=oc.bind(book,rows,packet,3,4,"m",answer(req,dict(判断=[item],待查="")))
    args=(*params[:4],[record],oc.project(book,[record]),{},guard)
    data,refs,near=next(ac.passages(*args))
    assert [n for n,k in near]==[-3,-2,-1,1,2,3]
    assert len(data["clauses"])==1 and set(data["clauses"]).isdisjoint(k for n,k in near)
    spot=rows[1].proof["id"]
    newer,_,less=next(ac.passages(*args,withdrawn=[spot]))
    assert data==newer and [n for n,k in less]==[-1,1,2,3]
    assert not list(ac.passages(*args,withdrawn=[rows[2].proof["id"]]))
