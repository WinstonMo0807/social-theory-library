from copy import deepcopy

import pytest

from catalog.services.academic_reading import digest
from catalog.services.retrieval import ordered_compilation as oc
from catalog.services.retrieval import ordered_recall as rr
from .test_academic_reading import guard,volume
from .test_continuous_reading import family,answer


def setup():
    book=volume("只有档案齐备，才能比较收入。部分村落没","有档案。另一种解释是人口外流。")
    book=type(book)(dict(book.source,asset="00000000-0000-4000-8000-000000000001",
                         rev="00000000-0000-4000-8000-000000000002"),book.pages,[])
    _,_,rows=next(family(book))
    first=oc.cr.request(book,rows,0,len(rows),"m")
    packet=oc.Packet(0,0,0,len(rows),first[0],digest("reply"),tuple(
        (r.proof["id"],label) for r,label in zip(rows,["论点","限定","异议"],strict=True)))
    unit=dict(类别="理论限定",问题="什么条件下可比？",释义="比较收入需要完整档案。",范围="村落",
              发言="作者",语气="肯定",依据=["2"],限定=["1"],反证=[],修正=[],举例=["3"])
    return book,rows,packet,unit


def bind(book,rows,packet,*items):
    req=oc.request(book,rows,0,len(rows),"m")
    return oc.bind(book,rows,packet,0,len(rows),"m",answer(req,dict(判断=list(items),待查="")))


def test_keep_same_sentence_different_roles_and_cross_page_example():
    b,rows,p,item=setup()
    result=bind(b,rows,p,item)
    entry,=result["entries"]
    unit=entry["unit"]
    direct,limit,example=entry["selected"]
    assert direct["parent"]==limit["parent"]
    assert direct["role"]=="supports" and limit["role"]=="qualifies"
    assert b.verify(limit["ref"])==["只有档案齐备，"]
    assert b.verify(example["ref"])==["部分村落没","有档案。"]
    assert unit["voice"]=="未明" and unit["suggested_voice"]=="作者"
    assert rows[2].proof["id"] in unit["revisit"]
    assert result["coverage"][2]["state"]=="待补读"
    view=oc.project(b,[result])
    assert not view.graph.collection(kind="reading_lead")
    assert len(view.graph.collection(kind="relation"))==3
    assert view.graph.backlinks(limit["ref"]["id"])
    assert "比较收入" in view.markdown([unit["id"]])
    assert not unit["publication_eligible"] and not unit["speaker_verified"]


def test_conflicting_readings_share_evidence_without_counting_it_twice():
    b,rows,p,item=setup()
    other=dict(item,释义="档案仍可能不足。",语气="不确定",限定=[],举例=[])
    result=bind(b,rows,p,item,other)
    view=oc.project(b,[result])
    assert len(view.graph.collection(kind="引据"))==3
    first,second=[e["unit"]["id"] for e in result["entries"]]
    for k in [first,result["entries"][0]["selected"][1]["ref"]["id"]]:
        kept=oc.project(b,[result],[k])
        assert second in kept.graph.nodes and first not in kept.graph.nodes
    for k in [p.handle,p.receipt,b.pages[-1].key,b.source["rev"],result["source"]["response"],
              rows[2].proof["id"],result["id"],result["entries"][1]["selected"][0]["ref"]["id"]]:
        assert not oc.project(b,[result],[k]).graph.nodes
    assert view.graph.nodes==oc.project(b,[result]).graph.nodes
    broken=deepcopy(result)
    broken["entries"][0]["unit"]["voice"]="作者"
    with pytest.raises(ValueError):
        oc.project(b,[broken])


@pytest.mark.parametrize("bad,why",[
    (dict(限定=["2"]),"same_clause"),(dict(反证=["999"]),"codes"),(dict(发言="馆方"),"category"),
    (dict(问题=""),"missing_basis"),(dict(依据=[]),"missing_basis"),(dict(修正=[1]),"codes"),
    (dict(额外="正文"),"fields"),(dict(范围="上"*56),"text")])
def test_keep_failed_units_separate_from_their_siblings(bad,why):
    b,rows,p,item=setup()
    result=bind(b,rows,p,item,dict(item,**bad),item)
    assert result["holds"]==[[1,why],[2,"repeated"]]
    assert len(result["entries"])==1
    assert len(result["coverage"])==len(rows)


def test_empty_answer_does_not_mean_no_material():
    b,rows,p,item=setup()
    result=bind(b,rows,p)
    assert not result["entries"] and all(v["state"]=="待补读" for v in result["coverage"])
    assert not oc.project(b,[result]).graph.nodes
    with pytest.raises(ValueError):
        bind(b,list(reversed(rows)),p,item)
    req=oc.request(b,rows,0,len(rows),"m")
    with pytest.raises(ValueError):
        oc.bind(b,rows,p,0,len(rows),"m",dict(answer(req,{}),model="wrong"))


def test_prompt_contains_no_first_reading_judgements_and_cross_packet_citations_fail():
    b,rows,p,item=setup()
    req=oc.request(b,rows,0,1,"m")
    assert [r[0] for r in req[2]["原文"]]==["1","2"]
    assert req[2]["后文"] and not {"初判","提纲","模型判断"}.intersection(req[2])
    result=oc.bind(b,rows,p,0,1,"m",answer(req,dict(判断=[item],待查="")))
    assert result["holds"]==[[0,"codes"]]
    assert len(result["coverage"])==1


def test_single_sentence_retry_retains_whole_evidence_and_separate_history():
    b,rows,p,item=setup()
    old=oc.request(b,rows,0,1,"m")
    retry=oc.retry_request(b,rows,0,1,"m")
    assert old[0]!=retry[0] and old[2:4]==retry[2:4]
    assert old[-1]<retry[-1]<=1200
    body=dict(判断=[dict(item,举例=[])],待查="")
    normal=oc.bind(b,rows,p,0,1,"m",answer(old,body))
    saved=oc.bind(b,rows,p,0,1,"m",answer(retry,body))
    assert "retry_of" not in normal["source"] and saved["source"]["retry_of"]==old[0]
    assert saved["id"]!=normal["id"] and saved["context"]==normal["context"]
    assert saved["entries"][0]["selected"]==normal["entries"][0]["selected"]
    assert not oc.project(b,[saved],[old[0]]).notes
    assert len(oc.project(b,[saved]).notes)>0
    assert not oc.project(b,[normal],[retry[0]]).graph.collection(kind="reading_lead")


def test_single_sentence_retry_rejects_mixed_inputs_and_multiple_sentences():
    b,rows,p,item=setup()
    old=oc.request(b,rows,0,1,"m")
    retry=oc.retry_request(b,rows,0,1,"m")
    body=dict(判断=[dict(item,举例=[])],待查="")
    with pytest.raises(ValueError,match="single_sentence_required"):
        oc.retry_request(b,rows,0,2,"m")
    for req in [dict(answer(retry,body),input=old[0]),dict(answer(old,body),input=retry[0]),
                answer(oc.retry_request(b,rows,1,2,"m"),body)]:
        with pytest.raises(ValueError,match="wrong_reply"):
            oc.bind(b,rows,p,0,1,"m",req)


def test_phrase_path_reaches_a_different_work_only_through_source_words():
    b,rows,p,item=setup()
    result=bind(b,rows,p,item)
    unit=result["entries"][0]["unit"]
    view=oc.project(b,[result])
    source=rr.origins(b,view,set(),guard)
    probe,=source.probes.values()
    assert probe.word=="比较收入"
    dest=volume("只有在资料齐备时才能比较收入，例外必须说明。")
    dest=type(dest)(dict(dest.source,work="work-b",edition="other",rev="book-b"),dest.pages,[])
    hits,_,graph=rr.trace([source],dest,guard)
    assert hits and all(v["record"]["direction"]=="across" for v in hits)
    assert not rr.trace([source],b,guard)[0]
    for hit in hits:
        row=hit["record"]
        assert dest.verify(hit["word"])==["比较收入"]
        assert row["id"] in graph.affected([unit["id"]])
        assert row["meaning"]=="unverified" and not row["retrieval_eligible"]
        assert not rr.trace([source],dest,guard,withdrawn=[hit["line"]["id"]])[0]
    for off in (probe.ref["id"],unit["id"],b.source["edition"],dest.source["rev"]):
        assert not rr.trace([source],dest,guard,withdrawn=[off])[0]
    assert not rr.trace([],dest,guard)[0]


def test_never_lookup_a_hallucinated_or_generic_term():
    candidate=dict(question="成员资格与会费如何关联？",statement="会员资格不能决定会费。")
    assert not rr.proposals("如何区分两种解释？",candidate,set())
    assert not rr.proposals("会费收取标准",candidate,set())
    assert rr.proposals("会费收取标准",candidate,{"会费"})=={"会费":(0,2)}
    assert not rr.proposals("explanation",dict(question="explain",statement="explan"),set())
