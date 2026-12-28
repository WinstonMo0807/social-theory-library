"""Wiki editorial notes on the actual selected spans. No login or model."""
from copy import deepcopy

import pytest

from catalog.services.academic_reading import digest
from catalog.services.research import worksheet_evidence as notes
from .test_ordered_compilation import setup, bind, guard
from .test_ordered_wiki import Journal, Native, send


def fixture():
    book,rows,packet,item=setup()
    book.source["access"]="public"
    first=dict(item,范围="对象：村落没有；条件：未明")
    second=dict(item,释义="只用收齐的档案时仍应另核边界。",范围="",依据=["1"],限定=["2"],举例=[])
    record=bind(book,rows,packet,first,second)
    sheet=notes.wiki.ReadingPage(book,[record],0,guard)
    labels={p["id"]:p["label"] for p in record["coverage"]}
    findings={e["unit"]["id"]:dict(notes.attribution.inspect(book,e,labels,None),
                                   record=record["id"],section=0) for e in record["entries"]}
    return book,[record],sheet,findings,set(sheet.blocks)


def render(args, off=(), check=guard):
    return notes.project(*args,check,withdrawn=off)


def test_shared_clauses_are_one_source_and_keep_the_two_distinct_roles():
    args=fixture()
    book,records,sheet,findings,visible=args
    base=deepcopy(sheet.render())
    a,b=sheet.blocks
    findings[a]["reasons"]=["reported"]
    r=render(args)
    groups=r.graph.collection(kind="shared_excerpt")
    assert len(groups)==2 and all(row["parents"]==[a,b] for row in groups)
    assert all(sorted(role for _,role in row["roles"])==["qualifies","supports"] for row in groups)
    assert all(r.graph.backlinks(g["refs"][0])[-1]==g for g in groups)
    body=r.page["draft"]["content"]
    assert body.count(notes.NOTICE)==1 and body.count(notes.worksheet_review.NOTICE)==1
    assert "初读引述，稿件建议作者" in body and "条件 · 原稿标为未明" in body
    assert "第 2 页" in body and "位置只供回读" in body
    assert all(body.count(block)==1 for block in sheet.blocks.values())
    assert r.page["spec"]==base["spec"] and sheet.render()==base
    assert not r.page["draft"]["publication_eligible"] and not r.page["draft"]["retrieval_eligible"]
    assert render(args).page==r.page


@pytest.mark.parametrize("why",["layout","heading","withdrawn","finding","scope"])
def test_no_hidden_count_backlink_label_or_scope_when_one_draft_is_gone(why):
    args=fixture()
    _,_,sheet,findings,visible=args
    a,b=sheet.blocks
    reference=render(args)
    off=set()
    if why=="layout": visible.remove(a)
    if why=="heading": findings[a]["hold"]=True
    if why=="withdrawn": off.add(a)
    if why=="finding": off.add(digest(findings[a]))
    if why=="scope": off.add(reference.scope[a]["id"])
    r=render(args,off)
    body=r.page["draft"]["content"]
    key=sheet.blocks[a].split("核读编号 ")[-1]
    assert key not in body and notes.NOTICE not in body and sheet.blocks[b] in body
    assert r.graph.nodes.keys()==r.scope.keys()=={b}
    assert r.graph.backlinks(a)==[] and [row[0] for row in r.page["draft"]["dependencies"]]==[b]
    assert "对象" not in body and "范围 · 未写明" in body


def test_link_dispute_does_not_suppress_either_independent_quote():
    args=fixture()
    result=render(args)
    first,other=result.graph.collection(kind="shared_excerpt")
    removed=render(args,{first["id"]})
    assert removed.graph.collection(kind="shared_excerpt")==[other]
    assert removed.scope==result.scope and result.page!=removed.page
    assert render(args).page==result.page


def test_revoked_context_and_return_under_existing_history_with_lost_ack():
    args=fixture()
    data=render(args)
    page=data.page
    record=args[1][0]
    for k in (record["context"][-1]["id"],record["source"]["response"],args[0].source["asset"]):
        removed=render(args,{k})
        assert not removed.graph.nodes and not removed.scope
        assert "https://" not in removed.page["draft"]["content"]
    j,n=Journal(),Native()
    assert send(n,j,page)=="written"
    n.interrupt=True
    with pytest.raises(TimeoutError):
        send(n,j,removed.page)
    n.interrupt=False
    assert send(n,j,removed.page)=="recovered" and send(n,j,removed.page)=="complete"
    assert send(n,j,render(args).page)=="written" and len(n.rows)==3


@pytest.mark.parametrize("fault",["owner","wrong_source","missing_unit","changed_block","authority","late_hold",
                                  "visibility","wrong_section","manual"])
def test_no_private_or_forged_entry_and_no_change_mid_render(fault):
    args=fixture()
    book,records,sheet,findings,visible=args
    a,b=sheet.blocks
    held=set()
    def check():
        if fault=="late_hold": held.add(a)
        if fault=="visibility": visible.discard(a)
    if fault=="owner": records[0]["entries"][0]["unit"]["owner"]="someone"
    if fault=="wrong_source": findings[a]["record"]="another"
    if fault=="missing_unit": del findings[a]
    if fault=="changed_block": sheet.blocks[a]+="额外判断"
    if fault=="wrong_section": findings[a]["section"]=2
    if fault=="manual": sheet.spec["page_metadata"]["origin"]="manual"
    if fault=="authority": book.source["access"]="registered"
    calls=[]
    def advance():
        if calls:check()
        calls.append(1)
    with pytest.raises(ValueError):
        render(args,held,advance)


@pytest.fixture
def pilot(monkeypatch):
    from pathlib import Path
    root=Path(__file__).resolve().parents[2]
    for folder in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/folder))
    from books import worksheet_annotation
    return worksheet_annotation


def ten(pilot):
    from .test_worksheet_overlap import example
    pages,journal,remote=example(pilot.old)
    pilot.cycle.write_series(pages,journal,remote,guard)
    update=deepcopy(pages[9])
    draft=update["draft"]
    draft["content"]+="\n\n> 核对各处限定。"
    draft["revision"]=digest([draft["content"],draft["dependencies"]])
    return pages+[update],pilot.Next(journal,Journal()),remote


def test_annotation_acknowledgment_loss_keeps_ten_prior_versions(pilot):
    pages,j,r=ten(pilot)
    assert pilot.verified(r.kb,pages,j)==10
    original=deepcopy(r.rows)
    r.interrupt=True
    with pytest.raises(TimeoutError):
        pilot.cycle.write_series(pages,j,r,guard)
    assert len(r.rows)==11 and pilot.verified(r.kb,pages,j)==10
    r.interrupt=False
    assert pilot.cycle.write_series(pages,j,r,guard)==["recovered","complete"]
    assert pilot.cycle.write_series(pages,j,r,guard)==["complete","complete"]
    assert len(r.rows)==11 and r.rows[:10]==original
    assert pilot.verified(r.kb,pages,j)==11
    for n in (True,0,1,5,8,10,12):
        with pytest.raises(RuntimeError):
            j.put(n,"intent",{})


@pytest.mark.parametrize("fault",["lost","extra","withdrawn","page","changed","publication","manual"])
def test_annotation_rejects_foreign_or_wrong_scope(pilot,fault):
    pages,j,r=ten(pilot)
    last=pages[-1]
    d=last["draft"]
    if fault=="manual":r.rows[-1]["last_edit_source"]="manual"
    if fault=="changed":r.rows[2]["content"]="别处"
    if fault=="publication":d["publication_eligible"]=True
    if fault=="extra":d["dependencies"].append(["unknown","stamp"])
    if fault=="withdrawn":d["dependencies"]=d["dependencies"][:-1]
    if fault=="page":last["spec"]["slug"]="stl-d2-auto-"+"0"*24
    if fault=="lost":j.following.put(11,"verified",{"version":11})
    d["revision"]=digest([d["content"],d["dependencies"]])
    with pytest.raises((ValueError,RuntimeError)):
        pilot.verified(r.kb,pages,j)
        pilot.cycle.write_series(pages,j,r,guard)
    assert len(r.rows)==10


def test_only_allow_exact_update_and_use_protected_vue(pilot):
    pages,j,r=ten(pilot)
    c=object.__new__(pilot.Client)
    spec=pages[-1]["spec"]
    c.pages,c.slug,c.calls=pages,spec["slug"],0
    for n in (True,0,1,6,9,11):
        with pytest.raises(RuntimeError):
            c.apply(spec,pages[-1]["draft"]["content"],n)
    with pytest.raises(RuntimeError):
        c.apply(spec,"another",10)
    c.calls=1
    with pytest.raises(RuntimeError):
        c.apply(spec,pages[-1]["draft"]["content"],10)
    script=pilot.driver()
    assert "page.version===job.versions.length" in script and "job.annotations.every" in script
    assert "refresh++;return route.abort()" in script and "if(u.origin!==base)" in script
