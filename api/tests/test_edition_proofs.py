from copy import deepcopy

import pytest

from catalog.services.academic_reading import digest
from catalog.services.retrieval import edition_proofs as ep
from .test_academic_reading import volume,guard
from .test_wording_passages import named


def sample():
    v=volume("这句结束。本文所谓","的例子是所谓“家庭”。其他。")
    v.source.update(access="public",scope="scope",text_hash="text")
    row=named(v,2)
    info=dict(text_hash="text",source=v.source,expected=3)
    locs={}
    part=[]
    for anchor,n,a,b in [("a",1,0,len(v.pages[0].text)),("b",2,0,6),("c",2,4,len(v.pages[1].text))]:
        text=v.pages[n-1].text[a:b]
        part.append(["window-"+anchor,n,a,b,anchor,digest(text),"model-input"])
        segment=dict(page_number=n,start=a,end=b,validation="verified_text",offset_unit="unicode_code_point",exact=text)
        locs[anchor]=dict(anchor_id=anchor,document_revision_id="rev",work_id="w",edition_id="e",asset_id="a",
                          content_hash=digest([text]),exact=text,segments=[segment])
    plan=dict(source_complete=True,info=info,groups=[dict(id=digest([info,part]),rows=part)])
    return v,[row],plan,locs


def test_minimum_continuous_cover_and_explicit_whitespace():
    windows=[(0,3,"short"),(0,6,"alpha"),(4,10,"beta"),(11,20,"last")]
    result=ep.pieces(12,1,14,windows)
    assert result==([["alpha",1,6],["beta",6,10],["last",11,14]],[[12,10,11]])
    assert ep.pieces(12,1,14,windows[::-1])==result
    assert ep.pieces(12,1,10,[])==([],[[12,1,10]])


def test_cross_page_multi_anchor_and_reversible_hold():
    v,rows,plan,locs=sample()
    p=ep.compile_book(v,plan,rows,guard)
    render=lambda off: ep.Projection(p,rows,v,locs,guard,off)
    view=render([])
    block,=view.backlinks("a")
    assert view.backlinks("b")==view.backlinks("c")==[block]
    draft=view.draft(block)
    context=draft["sources"][draft["focus"]]["roles"]["context"]
    assert len(context["parts"])==3
    assert context["segments"]==["本文所谓","的例子是所谓“家庭”。"]
    assert not draft["speaker_verified"] and not draft["publication_eligible"]
    for source in ("a","b","c","rev","ed-v","scope",rows[0]["origin"],context["evidence"]):
        assert render([source]).draft(block) is None
    assert render([]).draft(block)==draft
    # Different technical window identifiers cannot change a citation.
    group=plan["groups"][0]
    group["rows"][0][0]="new-id"
    group["id"]=digest([plan["info"],group["rows"]])
    assert ep.compile_book(v,plan,rows,guard)==p


@pytest.mark.parametrize("fault",["missing","wrong_edition","wrong_revision","ocr","offset","ineligible","withdrawn"])
def test_anchor_drift_fails_closed(fault):
    v,rows,plan,locs=sample()
    p=ep.compile_book(v,plan,rows,guard)
    if fault=="missing":
        locs.pop("a")
    elif fault=="wrong_edition":
        locs["a"]["edition_id"]="other"
    elif fault=="wrong_revision":
        locs["a"]["document_revision_id"]="other"
    elif fault=="ocr":
        locs["a"]["exact"]+="改"
    elif fault=="offset":
        locs["a"]["segments"][0]["end"]-=1
    elif fault=="ineligible":
        locs["a"]["segments"][0]["validation"]="pending"
    else:
        locs={}
    assert not ep.Projection(p,rows,v,locs,guard).graph.nodes


def test_no_gap_substitution_or_spliced_receipt():
    v,rows,plan,locs=sample()
    packet=ep.compile_book(v,plan,rows,guard)
    context=packet["proofs"][rows[0]["roles"]["context"][0]]
    context["parts"][0][1]+=1
    with pytest.raises(ValueError):
        ep.Projection(packet,rows,v,locs,guard)
    smaller=deepcopy(plan)
    smaller["info"]["expected"]-=1
    group=smaller["groups"][0]
    group["rows"].pop(0)
    group["id"]=digest([smaller["info"],group["rows"]])
    packet=ep.compile_book(v,smaller,rows,guard)
    assert packet["proofs"][rows[0]["roles"]["context"][0]]["missing"]
    assert not ep.Projection(packet,rows,v,locs,guard).graph.nodes


@pytest.mark.parametrize("gap",["　","\n"," \t ","另","\u200b"])
def test_only_page_verified_whitespace_may_bridge(gap):
    from catalog.services.retrieval.page_witness import PageProjection
    v=volume("开头"+gap+"结束")
    v.source.update(access="public",scope="scope",text_hash="text")
    text=v.pages[0].text
    spans=[[1,0,len(text)]]
    evidence=v.evidence(spans)["id"]
    record=dict(origin="origin",term="term",speech=None,roles={"context":[evidence,spans]},kind="wording_location",
                edition="e",flags=[],state="machine_candidate",publication_eligible=False,retrieval_eligible=False,
                parents=[],refs=[evidence])
    rows=[dict(record,id=digest(record))]
    info=dict(source=v.source,text_hash="text",expected=2)
    part=[]
    locs={}
    for anchor,a,b in (("first",0,2),("last",2+len(gap),len(text))):
        body=text[a:b]
        s=dict(page_number=1,start=a,end=b,validation="verified_text",offset_unit="unicode_code_point",exact=body)
        locs[anchor]=dict(anchor_id=anchor,document_revision_id="rev",work_id="w",edition_id="e",asset_id="a",
                          segments=[s],content_hash=digest([body]),exact=body)
        part.append([anchor,1,a,b,anchor,digest(body),"hash"])
    plan=dict(source_complete=True,info=info,groups=[dict(id=digest([info,part]),rows=part)])
    p=ep.compile_book(v,plan,rows,guard)
    assert not ep.Projection(p,rows,v,locs,guard).graph.nodes
    view=PageProjection(p,rows,v,locs,guard)
    if not gap.isspace():
        assert not view.graph.nodes
        return
    block,=view.backlinks("first")
    detail=view.draft(block)["sources"][rows[0]["id"]]["roles"]["context"]
    stamp,=detail["page_sources"]
    assert detail["segments"]==[text] and stamp["checksum"]==digest(gap)
    assert stamp["kind"]=="revision_page_whitespace"
    for key in ("first","last",stamp["page_id"],stamp["id"],"rev",evidence):
        assert not PageProjection(p,rows,v,locs,guard,[key]).graph.nodes
    locs.pop("last")
    assert not PageProjection(p,rows,v,locs,guard).graph.nodes
