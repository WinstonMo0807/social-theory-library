"""Private research pipeline invariants. All evidence in this file is artificial."""
import copy
from pathlib import Path
import sys
from uuid import uuid4

import pytest

from catalog.services.knowledge_sources import digest
from catalog.services.retrieval import theory_compiler as tc, research_review as desk
from catalog.services.retrieval.theory_graph import TheoryGraph
from catalog.services.retrieval.weknora import Unavailable

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"evals/weknora"))
from theory_export import export
from theory_jobs import Archive
from theory_review import score, summarize


def sources():
    item=dict(edition=str(uuid4()),work=str(uuid4()),revision="current",asset=str(uuid4()),
              rev=str(uuid4()),title="标本研究")
    cards=[]
    for n,body in enumerate(("只有持续记录材料才能辨认标本的差异。","记录材料的分类不能代替对标本的比较。"),1):
        text="前句。"+body
        loc=dict(anchor_id=str(uuid4()),edition_id=item["edition"],asset_id=item["asset"],
                 document_revision_id=item["rev"],content_hash=digest(text),exact=text,
                 segments=[dict(page_number=n,start=0,end=len(text),exact=text,content_hash=digest(text))])
        card=dict(doc=str(uuid4()),page=n,at=3,exact=body,terms=["标本","材料"])
        row=dict(id=card["doc"],source_revision="current",text=text)
        cards.append(tc.bind(item,card,row,loc))
    return dict(edition=item,authors=[],cards=cards,policy=tc.VERSION)


def output():
    return dict(title="怎样辨认样本？",check="分类依据是什么？",blocks=[
        dict(i=1,term="凭空归纳",voice="未明",role="限制",claim="差异的辨认以持续记录为条件。"),
        dict(i=2,term="分类",voice="引述",role="比较",claim="分类不能替代比较。")])


def test_reject_stale_or_forged_and_keep_distinct_work_senses():
    one,two=sources(),sources()
    packets=[one,two]
    pages=[tc.article(x,output(),"local") for x in packets]
    assert pages[0]["entries"][0]["term_source"]=="extractor"
    assert pages[0]["entries"][1]["term_source"]=="verbatim"
    scope={v["edition"]["edition"]:"current" for v in packets}
    graph=TheoryGraph(packets,pages,scope)
    assert "凭空归纳" not in graph.terms
    assert len(graph.pages)==2 and len(graph.cards)==4
    assert not any(e["relation"] in ("influence","same_concept") for e in graph.edges)
    assert graph.candidates("标本的材料如何分类",scope)
    with pytest.raises(Unavailable):
        graph.candidates("标本的材料如何分类",{})
    assert not graph.candidates("火星赤道沙丘",scope)
    desk_data,wiki=export(graph,[x["edition"] for x in packets],"trial")
    assert len(wiki)==2 and all(w["status"]=="draft" for w in wiki)
    assert len(desk_data["blocks"])==3
    old_pairs={b["id"] for b in desk_data["blocks"] if b["depends"]}
    adjusted,_=export(graph,[x["edition"] for x in packets],"trial",existing_pairs=old_pairs)
    assert adjusted==desk_data
    held,_=export(graph,[x["edition"] for x in packets],"trial",existing_pairs=set())
    assert len(held["blocks"])==2
    page=pages[0]
    for key in [page["id"],page["version"],page["entries"][1]["id"],page["dependencies"][0]]:
        visible=TheoryGraph(packets,pages,scope,[key])
        assert page["edition"] not in visible.pages
        assert not any(e["src"]=="wiki:"+page["id"] for e in visible.edges)
    obsolete=TheoryGraph(packets,pages,{page["edition"]:"new"})
    assert obsolete.nodes=={} and not obsolete.candidates("标本",obsolete.scope)
    bad=copy.deepcopy(pages)
    bad[0]["entries"][1]["text"]="改写"
    with pytest.raises(Unavailable):
        TheoryGraph(packets,bad,scope)
    bad=copy.deepcopy(packets)
    bad[0]["cards"][0]["exact"]="异文"
    with pytest.raises(Unavailable):
        TheoryGraph(bad,[],scope)


@pytest.mark.parametrize("field,value",[("i",1),("voice","作者"),("role","影响"),("claim","")])
def test_invalid_attribution_or_claim(field,value):
    raw=output()
    raw["blocks"][1][field]=value
    with pytest.raises(Unavailable):
        tc.article(sources(),raw,"local")


def test_short_fragments_and_page_evidence():
    page="前句。\n只有记录连续，\n才可以核查下一行的原文。"
    start=page.index("只有")
    body=page[start:page.index("，")+1]
    assert list(tc.with_boundary([("id",body,1,0,start)],{1:page}))[0][1]=="。"+body
    with pytest.raises(Unavailable):
        list(tc.with_boundary([("id",body,1,0,start+1)],{1:page}))
    item=sources()["edition"]
    loc=dict(anchor_id=str(uuid4()),edition_id=item["edition"],asset_id=item["asset"],
             document_revision_id=item["rev"],content_hash=digest(body),exact=body,
             segments=[dict(page_number=1,start=start,end=start+len(body),exact=body,content_hash=digest(body))])
    row=dict(id="doc",text=body,source_revision="current")
    card=dict(doc="doc",at=start,page=1,exact=page[start:])
    with pytest.raises(Unavailable):
        tc.bind(item,card,row,loc)
    bound=tc.bind(item,card,row,loc,page_text=page)
    assert bound["offset"]==start and bound["end"]==len(page) and bound["page_digest"]==digest(page)
    assert not desk.live_proofs({"x":bound},{},[])


def test_resume_and_corruption(tmp_path):
    dest=tmp_path/"private"
    called=[]
    key=tc.identity(["test"])
    with Archive(dest) as jobs:
        def build():
            called.append(True)
            return {"v":1}
        for _ in range(2):
            assert jobs.step("trial",key,build,lambda:None)=={"v":1}
        assert called==[True]
        with pytest.raises(Unavailable):
            jobs.get("../escape")
        (dest/"PAUSE").touch()
        with pytest.raises(InterruptedError):
            jobs.step("trial",tc.identity("other"),build,lambda:None)
        (dest/(key+".json")).write_text('{"key":"changed"}')
        with pytest.raises(Unavailable):
            jobs.get(key)


def test_work_not_edition_or_correct_claim():
    result={"arms":{k:["a","b"] for k in "ABCD"}}
    texts={"a":dict(edition="2",work="w",body="同名"),"b":dict(edition="3",work="x",body="无关")}
    items=[dict(edition="1",work="w"),dict(edition="3",work="x")]
    target=dict(indices=[0],terms=["标本","材料"])
    scores=score(result,texts,target,items)
    assert scores["A"]["work"]==1 and scores["A"]["edition"] is None and scores["A"]["cue"] is None
    assert summarize([dict(kind="one",scores=scores)],"one")["pairs"]["CD"]["ties"]==1
    target["indices"]=[0,1]
    assert score(result,texts,target,items)["A"]["work"]==2
    target["indices"]=[]
    assert score(result,texts,target,items)["A"]["work"] is None
