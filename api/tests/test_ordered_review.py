from copy import deepcopy

import pytest

from catalog.services.academic_reading import digest
from catalog.services.retrieval import ordered_review as rv
from catalog.services.retrieval import review_cues as pointers
from .test_continuous_reading import answer
from .test_ordered_compilation import setup,bind,guard


def sample(**kwargs):
    book,rows,packet,item=setup()
    record=bind(book,rows,packet,dict(item,**kwargs))
    entry,=record["entries"]
    return book,record,entry


def reading(book,record,entry,**updates):
    req,key,parts=rv.prepare(book,record,entry,"m")
    assert list(parts)==["1","2","3","4"]
    results=dict(分句={"1":"B","2":"A","3":"F","4":"G"},判读="部分相符",发言身份="未明",
                 语气="肯定",发言位置="无",范围位置="1")
    results.update(updates)
    for name,table in [("判读","判读表"),("发言身份","发言表"),("语气","语气表")]:
        values={v:k for k,v in req[2][table].items()}
        results[name]=values.get(results[name],results[name])
    return answer(req,results)


def test_mask_previous_role_voice_question_and_range():
    b,r,e=sample()
    _,r2,e2=sample(问题="第二次问题",发言="译者",语气="否定",范围="隐去的范围",依据=["3"],举例=[],限定=[])
    req,_,_=rv.prepare(b,r,e,"m")
    other,_,_=rv.prepare(b,r2,e2,"m")
    assert req==other
    data=req[2]
    assert set(data)=={"待查说法","判读表","判读含义","分句表","发言表","语气表","前文","正文","后文"}
    assert len(data["正文"])==4 and data["正文"][2][2]=="部分村落没有档案。"
    assert data["正文"][-1][2]=="另一种解释是人口外流。"
    assert data["待查说法"]==e["unit"]["statement"]
    _,r3,e3=sample(释义="另一种判断。")
    assert rv.prepare(b,r3,e3,"m")[0][0]!=req[0]


def test_grade_and_disagreement_never_overwrite_or_promote():
    b,r,e=sample(范围="",限定=[],依据=["1","2"])
    saved=deepcopy(r)
    raw=reading(b,r,e)
    rvw=rv.bind(b,r,e,"m",raw)
    assert r==saved and {"changed_role","new_restriction","scope_to_read","changed_voice","check_meaning"}<=set(rvw["flags"])
    assert rvw["rows"][0]["previous"]=="supports" and rvw["rows"][0]["role"]=="qualifies"
    assert rvw["rows"][3]["previous"] is None
    assert rvw["rows"][0]["scope"] and not rvw["speaker_verified"]
    assert not rvw["publication_eligible"] and not rvw["retrieval_eligible"]
    assert b.verify(rvw["rows"][2]["ref"])==["部分村落没","有档案。"]
    assert rvw["approval"]=="unreviewed"


def test_reviewer_can_reject_every_clause():
    b,r,e=sample()
    roles={str(j):"H" for j in range(1,5)}
    a=rv.bind(b,r,e,"m",reading(b,r,e,分句=roles,判读="依据不足"))
    assert "no_direct_basis" in a["flags"]
    assert "inconsistent" not in a["flags"]
    z=rv.bind(b,r,e,"m",reading(b,r,e,分句=roles,判读="原意相符"))
    assert "inconsistent" in z["flags"]


@pytest.mark.parametrize("bad",[
    {"分句":{"1":"A"}},{"分句":dict(zip("1234","XABC"))},{"条目":"额外"},
    {"发言位置":"-1"},{"语气":"确认"},{"判读":"通过"},{"范围位置":"5"}])
def test_no_omissions_unknown_labels_or_foreign_anchor(bad):
    b,r,e=sample()
    with pytest.raises(ValueError):
        rv.bind(b,r,e,"m",reading(b,r,e,**bad))


def test_replay_needs_original_review_and_live_revision():
    b,r,e=sample()
    raw=reading(b,r,e)
    comp=rv.bind(b,r,e,"m",raw)
    uid=e["unit"]["id"]
    entry={uid:[raw["input"],digest(raw),comp["id"]]}
    load=lambda *_:raw
    args=(b,[r],entry,"m",load,guard)
    assert rv.reopen(*args)=={uid:comp}
    for k in (b.source["rev"],b.source["revision"],b.pages[-1].key,comp["id"],raw["input"],digest(raw),
              r["id"],uid,r["source"]["input"],comp["rows"][-1]["ref"]["id"]):
        assert not rv.reopen(*args,withdrawn=[k])
    assert rv.reopen(*args)=={uid:comp}
    with pytest.raises(ValueError):
        rv.reopen(b,[r],entry,"m",lambda *_:dict(raw,reply={}),guard)
    with pytest.raises(ValueError):
        rv.reopen(b,[],entry,"m",load,guard)
    with pytest.raises(ValueError):
        rv.reopen(type(b)(dict(b.source,revision="another"),b.pages,[]),[r],entry,"m",load,guard)
    with pytest.raises(ValueError):
        rv.reopen(
            b,[r],{uid:[raw["input"],digest(raw),"wrong"]},"m",load,guard)


def test_swapping_key_does_not_swap_meaning():
    b,r,e=sample()
    req,key,parts=rv.prepare(b,r,e,"m")
    rev,table=rv.schedule(b,"m",[v["id"] for v in r["context"]],e["unit"]["statement"],
                          req[2]["正文"],invert=True)
    raw=reading(b,r,e)
    swapped=deepcopy(raw["reply"])
    swapped["分句"]={k:chr(ord("I")-(ord(v)-ord("A"))) for k,v in swapped["分句"].items()}
    for field,name in [("判读","判读表"),("发言身份","发言表"),("语气","语气表")]:
        swapped[field]=str(len(req[2][name])+1-int(swapped[field]))
    assert rv.decode(req,key,"m",raw)==rv.decode(rev,table,"m",answer(rev,swapped))
    with pytest.raises(ValueError):
        rv.decode(rev,table,"m",raw)


def test_adjacent_sentences_are_context_only_even_for_a_recovered_request():
    b,rows,packet,item=setup()
    req=rv.oc.retry_request(b,rows,1,2,"m")
    raw=dict(判断=[dict(item,依据=["1"],限定=[],举例=[])],待查="")
    r=rv.oc.bind(b,rows,packet,1,2,"m",answer(req,raw))
    e,=r["entries"]
    q,_,parts=rv.prepare(b,r,e,"m")
    assert q[2]["前文"] and q[2]["后文"] and list(parts)==["1"]
    assert q[2]["正文"][0][2]=="部分村落没有档案。"
    reply=answer(q,dict(判读="3",发言身份="8",语气="2",分句={"1":"D"},发言位置="无",范围位置="无"))
    judgment=rv.bind(b,r,e,"m",reply)
    assert judgment["grade"]=="明确相反" and judgment["rows"][0]["role"]=="opposes"
    assert r["source"]["retry_of"] in judgment["dependencies"]
    assert set(ref["id"] for ref in r["context"])<=set(judgment["dependencies"])
    reply["reply"]["发言位置"]="2"
    with pytest.raises(ValueError,match="review_fields"):
        rv.bind(b,r,e,"m",reply)


def test_identical_wording_can_share_a_call_without_merging_hypotheses():
    b,rows,p,item=setup()
    r=bind(b,rows,p,item,dict(item,问题="例外如何处理？",发言="行动者"))
    x,y=r["entries"]
    raw=reading(b,r,x)
    a=rv.bind(b,r,x,"m",raw)
    z=rv.bind(b,r,y,"m",raw)
    assert a["id"]!=z["id"] and a["response"]==z["response"]
    index={v["unit"]:[v["input"],v["response"],v["id"]] for v in (a,z)}
    args=(b,[r],index,"m",lambda *_:raw,guard)
    assert rv.reopen(*args,withdrawn=[a["unit"]])=={z["unit"]:z}
    assert not rv.reopen(*args,withdrawn=[a["input"]])


def test_shared_originals_never_merge_the_statements():
    b,rows,p,item=setup()
    r=bind(b,rows,p,item,dict(item,释义="留有其他理解。"),
           dict(item,限定=[],依据=["1","2"]),dict(item,依据=["3"],举例=[]))
    ids=[e["unit"]["id"] for e in r["entries"]]
    uses=pointers.direct_basis(r)
    assert len(uses)==len(ids)==4
    assert list(pointers.also_used(uses,ids[0]))==[(ids[1],1,True),(ids[2],1,False)]
    assert not list(pointers.also_used(uses,ids[-1]))
    assert len(rv.oc.project(b,[r],[ids[0]]).notes)>0


def test_exact_language_can_cross_a_page_without_becoming_a_verdict():
    from .test_academic_reading import volume
    from .test_continuous_reading import family
    book=volume("我们认为，只有","在船只到达后，才会公布名单。可惜记录不全。")
    _,_,rows=next(family(book))
    refs=[row.proof for row in rows]
    meta=dict(context=refs,coverage=[dict(id=refs[0]["id"])])
    r=dict(meta,id=digest(meta))
    notes=pointers.check_words(book,r)
    condition=next(row for row in notes if row["kind"]=="condition")
    assert book.verify(condition["ref"])==["只有","在"]
    assert not condition["adjacent"]
    assert all(row["meaning"]=="unverified" and not row["speaker_verified"]
               and not row["retrieval_eligible"] and not row["publication_eligible"] for row in notes)
    assert not [x for x in pointers.offsets("作者并没有说所有人都赞成。") if x[0]=="actor"]
    with pytest.raises(ValueError):
        pointers.check_words(book,dict(r,context=[]))
