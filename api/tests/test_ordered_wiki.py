"""Incremental, private, versioned D2 working pages."""
from copy import deepcopy

import pytest

from catalog.services.academic_reading import digest
from catalog.services.retrieval import ordered_wiki as wiki, wiki_updates
from .test_citation_changes import Journal, Native
from .test_ordered_compilation import setup, bind


def fixture():
    book,rows,packet,raw=setup()
    book.source["access"]="public"
    other=dict(raw,释义="档案仍可能不足。",语气="不确定",限定=[],举例=[],范围="")
    record=bind(book,rows,packet,raw,other)
    return book,record


def page():
    book,record=fixture()
    result=wiki.ReadingPage(book,[record],0,lambda:None)
    return result,record["entries"][0]["selected"][1]["ref"]["id"]


def send(r,j,projection):
    return wiki_updates.synchronize(projection,j,r,lambda:digest([r.kb,projection]))


def test_incremental_revision_preserves_independent_claim_and_recovers_after_lost_ack():
    view,ref=page()
    original=view.render()
    j,r=Journal(),Native()
    assert send(r,j,original)=="written"
    assert send(r,j,original)=="complete"
    body=original["draft"]["content"]
    assert "待核限定" in body and "第 2 页" in body and "第 1 页" in body
    assert "未写明" in body and "模型建议为作者" in body and "只有档案齐备，" not in body
    held=view.render([ref])
    assert held["spec"]==original["spec"] and len(held["draft"]["dependencies"])==1
    assert "档案仍可能不足" in held["draft"]["content"] and "比较收入需要完整档案" not in held["draft"]["content"]
    assert held["draft"]["content"].split("### ")[1]==body.split("### ")[-1]
    r.interrupt=True
    with pytest.raises(TimeoutError):
        send(r,j,held)
    r.interrupt=False
    assert len(r.rows)==2 and send(r,j,held)=="recovered"
    assert send(r,j,held)=="complete" and len(r.rows)==2
    assert send(r,j,original)=="written" and len(r.rows)==3
    assert r.rows[-1]["content"]==body and "档案" not in str(j.entries)
    assert send(r,j,original)=="complete"


def test_context_and_source_changes_are_not_ignored():
    b,rec=fixture()
    view=wiki.ReadingPage(b,[rec],0,lambda:None)
    assert view.render(["unrelated"])==view.render()
    for source in [rec["context"][-1]["id"], b.pages[-1].key, b.source["rev"], rec["source"]["initial"],
                   rec["entries"][0]["selected"][0]["ref"]["id"],rec["source"]["model"]]:
        v=view.render([source])["draft"]
        assert not v["dependencies"] and "https://" not in v["content"] and "作者" not in v["content"]
    for access in ["registered","private",None]:
        b.source["access"]=access
        with pytest.raises(ValueError,match="unavailable_source"):
            wiki.ReadingPage(b,[rec],0,lambda:None)


@pytest.mark.parametrize("problem",["manual","deleted","history","metadata","foreign","missing","different","race"])
def test_no_history_rewrite_or_recreation(problem):
    v,ref=page()
    j,r=Journal(),Native()
    send(r,j,v.render())
    send(r,j,v.render([ref]))
    if problem=="manual":
        r.rows[-1]["last_edit_source"]="user"
    if problem=="deleted":
        r.rows.clear()
    if problem=="history":
        r.rows[0]["content"]="edited"
    if problem=="metadata":
        r.rows[-1]["page_metadata"]={}
    if problem=="foreign":
        r.kb="other"
    if problem=="missing":
        j.entries.pop((1,"intent"))
    if problem=="different":
        j.entries[1,"verified"]["proof"]="modified"
    expected=deepcopy(r.rows)
    original=v.render()
    with pytest.raises(ValueError):
        if problem=="race":
            pins=iter([digest([r.kb,original])]*3+["revoked"])
            wiki_updates.synchronize(original,j,r,lambda:next(pins))
        else:
            send(r,j,original)
    assert r.rows==expected


def test_uncertain_write_is_recovered_before_adopting_a_newer_update():
    v,ref=page()
    j,r=Journal(),Native()
    r.interrupt=True
    with pytest.raises(TimeoutError):
        send(r,j,v.render())
    r.interrupt=False
    assert send(r,j,v.render([ref]))=="recovered" and len(r.rows)==1
    assert send(r,j,v.render([ref]))=="written" and len(r.rows)==2
    assert send(r,j,v.render([ref]))=="complete"


def test_pending_intent_cannot_be_redirected_to_another_plan():
    v,ref=page()
    j,r=Journal(),Native()
    send(r,j,v.render())
    held=v.render([ref])
    pins=iter([digest([r.kb,held])]*3+["revoked"])
    with pytest.raises(ValueError):
        wiki_updates.synchronize(held,j,r,lambda:next(pins))
    assert j.read(2,"intent") and len(r.rows)==1
    with pytest.raises(ValueError):
        send(r,j,v.render())
    assert send(r,j,held)=="written"


def test_regrouping_only_uses_the_original_packet_model_and_position():
    b,rec=fixture()
    marker=rec["source"]["initial"]
    queue=dict(model="m",snapshot=b.snapshot,runs=[dict(packets=[]) for _ in range(15)])
    queue["runs"][10]["packets"].append({"input":marker})
    sheet,=wiki.pages(b,[rec],queue,"甲[[链接]]<img>",lambda:None)
    assert "区间 11 " in sheet.render()["draft"]["content"] and "第 2 组" in sheet.spec["title"]
    assert "[[" not in sheet.heading and "<img>" not in sheet.heading
    for invalid in (dict(queue,model="different"),dict(queue,snapshot="old"),
                    dict(queue,runs=queue["runs"]*2)):
        with pytest.raises(ValueError):
            list(wiki.pages(b,[rec],invalid,"",lambda:None))


def test_even_matching_content_cannot_substitute_the_local_dependency_list():
    v,_=page()
    j,r=Journal(),Native()
    draft=v.render()
    send(r,j,draft)
    change=draft["draft"]
    change["dependencies"]=change["dependencies"][:-1]
    change["revision"]=digest([change["content"],change["dependencies"]])
    with pytest.raises(ValueError,match="ambiguous_revision"):
        send(r,j,draft)
    assert len(r.rows)==1
