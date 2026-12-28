from copy import deepcopy
import json
from pathlib import Path

import pytest

from catalog.services.retrieval import argument_return as ar
from .test_academic_reading import volume, guard


def research():
    book = volume("所谓社区关系，是指村落内部的互动。", "社会网络的研究。", "社区关系只有在特定条件下才会持续。",
                  "社区关系的建立。", "社区关系不能解释所有现象。")
    query = "“社区关系”的互动如何持续？"
    words = ar.forms(query)
    keys = set(ar.terms(query))-set(ar.terms(" ".join(words)))
    rows = [r for p in book.pages for r in ar.scan((p.number,p.key,p.text,p.checksum),book.source,words,keys)]
    return book,dict(scope=("u",["public"],[book.source]),editions=["e"],words=words,rows=rows,fingerprint="request")


def anchor(book,n):
    return dict(edition="e",asset="a",revision=book.source["rev"],segments=[dict(page_number=n,start=0,end=4)])


def test_complement_does_not_hide_or_reorder_the_seed():
    book,data = research()
    anchors = [anchor(book,1)]
    saved = deepcopy(anchors)
    selected = ar.select(data,anchors)
    assert saved==anchors
    pages = [r["hit"]["page"] for r in selected]
    assert len(set(pages))==len(pages)==3 and 1 not in pages
    assert any(r["purpose"]=="limits" and r["signals"] for r in selected)
    for r in selected:
        ref = ar.bind(book,r,data["fingerprint"])
        assert book.verify(ref["mentions"][0])==["社区关系"]
        assert not ref["publication_eligible"] and ref["state"]=="unreviewed"
        assert all(book.verify(v["ref"])[0] in book.verify(ref["line"])[0] for v in ref["signs"])
    assert ar.select(data,anchors)==selected


def test_empty_seeds_and_single_sentence_do_not_manufacture_objections():
    book,data = research()
    data["rows"] = [r for r in data["rows"] if r["page"]==4]
    hit, = ar.select(data,[])
    assert hit["purpose"]=="question"
    assert ar.select(data,[anchor(book,4)])==[]
    assert ar.select(dict(data,rows=[]),[])==[]


@pytest.mark.parametrize("field,value",[("edition","hidden"),("revision","past"),("asset","wrong")])
def test_authorization_precedes_any_followup(field,value):
    book,data = research()
    bad = anchor(book,1)
    bad[field] = value
    with pytest.raises(ValueError):
        ar.select(data,[bad])


def test_no_foreign_or_substituted_source():
    book,data = research()
    row = ar.select(data,[])[0]
    for k,v in (("line","changed"),("checksum","changed"),("pk","moved"),("matches",[["伪造",0]])):
        altered = deepcopy(row)
        altered["hit"][k]=v
        with pytest.raises(ValueError):
            ar.bind(book,altered,"key")
    with pytest.raises(ValueError):
        list(ar.scan((1,"key","正文","stale"),book.source,["正文"],set()))


def test_changes_in_access_before_delivery_fail_closed(monkeypatch):
    book,data = research()
    snapshots = iter([data["scope"],("u",[],[])])
    monkeypatch.setattr(ar,"live_scope",lambda user,editions:next(snapshots))
    with pytest.raises(ValueError,match="scope_changed"):
        ar.expand("u",data,[],guard,open_book=lambda *args:book)


@pytest.mark.parametrize("phrase",["", "一", "a"*65, "   ", "3", "\0隐私"])
def test_no_implicit_expansion(phrase):
    with pytest.raises(ValueError):
        ar.forms("只查现有原词",[phrase])
    assert ar.forms("“概念一”是否与“概念二”相同？")==["概念一","概念二"]


def test_progress_counts_only_distinct_valid_individual_reads(monkeypatch,tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    import blind_review as br
    path = tmp_path/"receipts"
    ids = {"one":0,"two":1}
    assert br.progress(path,br.RETURN,ids)==set()
    item = dict(id="one",study=br.RETURN,role="direct",state="individual",adjudicated=False,
                seconds=8,**dict.fromkeys(br.CHECKS,True))
    def emit(*rows):
        with path.open("a") as f:
            for row in rows:
                print(json.dumps(row),file=f)
    path.touch(mode=0o600)
    emit(item,item)
    assert br.progress(path,br.RETURN,ids)=={"one"}
    emit(dict(item,id="two",role="context",conditions_checked=False))
    assert br.progress(path,br.RETURN,ids)==set(ids)
    for i,change in enumerate([dict(id="unknown"),dict(seconds=False),dict(study=br.PAIRED),
                               dict(adjudicated=True),dict(conditions_checked=False),dict(role="skip")]):
        path = tmp_path/str(i)
        path.touch(mode=0o600)
        emit(dict(item,**change))
        with pytest.raises(ValueError):
            br.progress(path,br.RETURN,ids)


def test_queue_scope_and_identifier_before_query(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    import return_desk as rd
    monkeypatch.setattr(rd.ctx,"access",lambda user:None)
    monkeypatch.setattr(rd.ctx,"verify_directory",lambda base:None)
    monkeypatch.setattr(rd.ctx,"guard",lambda:lambda force:None)
    monkeypatch.setattr(rd.ctx,"artifact",lambda _:{"books":{"e":{},"f":{},"g":{}}})
    monkeypatch.setattr(rd.ctx,"authorized",lambda *args:pytest.fail("invalid scope reached database"))
    request = dict(context=True,role="return",query="原词")
    for scope in (["foreign"],["e","e"],["e","f","g"],[{}],None):
        with pytest.raises(ValueError):
            rd.search("u",dict(request,editions=scope))
    with pytest.raises(ValueError):
        rd.search("u",dict(request,decision=True))
