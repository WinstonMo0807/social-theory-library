import json
from copy import deepcopy
from pathlib import Path

import pytest

from catalog.services.research import increment_review as review
from .test_scope_evidence import analyze, guard


def test_intervals_are_anchored_to_the_unfiltered_draft_ledger():
    assert review.arrivals({"old":1,"restored":2,"fresh":3},{"old","restored","fresh","held"},
                           {"old":0,"restored":0,"removed":0})=={"fresh"}
    with pytest.raises(ValueError,match="unavailable_draft"):
        review.arrivals({"hidden":1},set(),{})


def test_query_consumes_only_known_prefixes_and_preserves_exact_spacing():
    assert review.parse("")==(1,None,"")
    assert review.parse(" #近三次  #发言待核 #原话  A   B ")==(3,"speaker","#原话  A   B")
    assert review.parse("#同段异用 #近六次")==(6,"different","")
    assert review.parse("词 #限定待查")==(1,None,"词 #限定待查")
    for bad in ("#近一次 #近三次","#提示补读 #发言待核"):
        with pytest.raises(ValueError,match="duplicate"):
            review.parse(bad)


def test_only_adjacent_initial_notes_can_be_added_as_context():
    record=dict(coverage=[dict(id=i,label=k) for i,k in enumerate(
        ["自我修正","限定","异议","引述","论点","限定","论点"])])
    assert list(review.adjacent(record,{2,4}))==[(1,"限定"),(5,"限定")]
    assert list(review.adjacent(record,{1,3}))==[(0,"自我修正"),(2,"异议")]
    with pytest.raises(ValueError,match="wrong_parents"):
        list(review.adjacent(record,{7}))


def assessments(view,record):
    return {uid:dict(record=record["id"],voice="未明",hold=False,publication_eligible=False,
                     retrieval_eligible=False,reasons=[]) for uid in view.entries}


def test_cross_page_parent_and_context_are_retained_without_becoming_new_evidence():
    view,row,_=analyze(dict(范围=""),dict(释义="其他稿",限定=[],举例=[]))
    original=deepcopy(row)
    uid,other=view.entries
    findings=assessments(view,row)
    def fetch(tag=None,term=""):
        return list(review.cards(view,[row],findings,{uid},tag,term,guard))
    card,=fetch("neighbour","人口外流")
    assert "邻句" in card["text"] and "其他稿" not in card["text"]
    refs={p["id"]:p for p,_ in card["evidence"]}
    assert len(refs)==len(card["evidence"]) and len(refs[row["coverage"][1]["id"]]["segments"])==2
    assert row["coverage"][2]["id"] in refs
    assert all(x["ref"]["id"] in refs for x in view.entries[uid]["selected"])
    assert fetch("blank")==fetch("limit")==fetch("revisit")==fetch()==[card]
    assert fetch("response")==fetch("speaker")==fetch(None,"其他稿")==[]
    assert row==original and not view.entries[uid]["unit"]["speaker_verified"]
    for unsafe in (dict(hold=True),dict(publication_eligible=True),dict(retrieval_eligible=True),
                   dict(voice="作者"),dict(record=other)):
        findings[uid]=dict(assessments(view,row)[uid],**unsafe)
        with pytest.raises(ValueError,match="wrong_finding"):
            fetch()


def test_scope_outside_support_peer_roles_and_unselected_draft():
    view,row,_=analyze(dict(范围="",限定=[],举例=[]),dict(依据=["1"],限定=[],反证=["2"],举例=[]))
    a,b=view.entries
    findings=assessments(view,row)
    def read(tag):
        return list(review.cards(view,[row],findings,{a},tag,"",guard))
    one,=read("different")
    assert "同一选段" in one["text"] and "原句" in one["text"] and "范围措辞" in one["text"]
    assert read("limit")==[one] and not read("response")
    with pytest.raises(ValueError,match="outside_view"):
        list(review.cards(view,[row],findings,{b,"hidden"},None,"",guard))


def test_reporting_and_response_are_separate_from_qualifications():
    view,row,audit=analyze(dict(限定=[],举例=[]))
    uid,=view.entries
    node=dict(audit.batches[0][0],tags=[])
    copied=deepcopy(row)
    finding=assessments(view,row)[uid]
    copied["coverage"][0]["label"]="引述"
    flags,detail,_=review.concerns(view,copied,node,dict(finding,reasons=["reported"]))
    assert {"speaker","divergent"}<=flags and detail
    copied["coverage"][0]["label"]="自我修正"
    flags,_,_=review.concerns(view,copied,node,finding)
    assert "response" in flags and "limit" not in flags
    rows=[(i,set(tags)) for i,tags in enumerate([[],["outside"],["response"],["divergent"],["outside"]])]
    assert [i for i,_ in review.review_order(rows)]==[3,2,1,4,0]


@pytest.fixture
def app(monkeypatch):
    root=Path(__file__).resolve().parents[2]
    for path in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/path))
    import increment_desk
    return increment_desk


def test_history_uses_private_complete_suffix_only(app,tmp_path):
    path=tmp_path/"updates"
    assert app.recent(path,1)==[]
    entry=lambda i:json.dumps(dict(at=i,heads=["a"*64]*3,checkpoint=f"{i:064x}"))+"\n"
    path.write_text("z"*45000+"\n"+"".join(entry(i) for i in range(1,10)))
    path.chmod(0o600)
    assert [r["at"] for r in app.recent(path,6)]==[9,8,7,6,5,4,3]
    link=tmp_path/"alias"
    link.symlink_to(path)
    with pytest.raises(ValueError,match="invalid_history"):
        app.recent(link,1)
    with pytest.raises(ValueError,match="invalid_history"):
        app.recent(path,2)
    for data in ("{}\n",entry(5)[:-1],entry(3)+entry(1),entry(4).replace("aa","xy")):
        path.write_text(data)
        with pytest.raises(ValueError):
            app.recent(path,1)


def test_invalid_revision_or_incomplete_previous_inventory_is_rejected(app,monkeypatch):
    index=dict(volumes={"a":dict(revision="one")},heads=["source","knowledge","layout"],
               generation="g",code="c",version="v",publication=False,academic_acceptance=None)
    head=dict(checkpoint="old",heads=index["heads"])
    result=dict(version=app.book_review.KNOWLEDGE,generation="g",units={"a":1})
    report=dict(result=result,version=result["version"],source="source",state="private_only",
                counts=dict(active=1,drafts=1))
    monkeypatch.setattr(app,"artifact",{"old":index,"knowledge":report}.__getitem__)
    assert app.previous(head,index,{"a":"one"})=={"a":1}
    for change in (dict(code="new"),dict(generation="new"),dict(volumes={"a":dict(revision="new")})):
        with pytest.raises(ValueError,match="changed_edition"):
            app.previous(head,dict(index,**change),{"a":"one"})
    report["counts"]["drafts"]=2
    with pytest.raises(ValueError,match="wrong_baseline"):
        app.previous(head,index,{"a":"one"})
