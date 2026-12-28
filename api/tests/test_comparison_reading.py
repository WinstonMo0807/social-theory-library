from types import SimpleNamespace
from pathlib import Path
import json
import pytest

from catalog.services.retrieval import comparison_reading as cr, edition_comparison as route
from .test_argument_return import anchor
from .test_academic_reading import guard,volume

QUESTION = cr.Comparison("社会结构","市场中的职业分化如何形成？","家庭关系是否受到限制？")


def fixture():
    return volume("社会结构的职业分化形成于市场。","社会结构的家庭关系。",
                  "社会结构并不能用于解释一切。","市场与社会结构。","经济结构。")


def collect(book):
    choices = cr.Candidates(QUESTION)
    for p in book.pages:
        for row in cr.ar.scan((p.number,p.key,p.text,p.checksum),book.source,[QUESTION.word],choices.keys):
            choices.offer(row)
    return choices


def contexts(book):
    return [dict(cr.ar.bind(book,row,"test"),side=side) for side,row in collect(book).select()]


def test_facet_retrieval_preserves_the_distinction_and_is_private():
    book = fixture()
    rows = contexts(book)
    assert [r["side"] for r in rows]==["first","second","limits"]
    assert [r["line"]["segments"][0]["page_number"] for r in rows]==[1,2,3]
    notes = cr.projection(rows,{"e":book})
    assert len(notes.notes)==3 and not notes.graph.collection(kind="reading_lead")
    assert all(word not in str(notes.graph.nodes) for word in QUESTION.prompts)
    for r in rows:
        for source in [r["line"],*r["mentions"],*(v["ref"] for v in r["signs"])]:
            other = cr.projection(rows,{"e":book},withdrawn=[source["id"]])
            assert len(other.notes)==2
            assert set(notes.graph.nodes)-set(other.graph.nodes)==notes.graph.affected([source["id"]])


@pytest.mark.parametrize("what",["cue","word","context","promotion"])
def test_attached_evidence_is_not_substitutable(what):
    book = fixture()
    rows = contexts(book)
    if what=="cue":
        rows[-1]["signs"]=[]
    elif what=="word":
        rows[-1]["mentions"]=rows[0]["mentions"]
    elif what=="context":
        rows[0]["line"]=rows[1]["line"]
    else:
        rows[0]["publication_eligible"]=True
    with pytest.raises(ValueError):
        cr.projection(rows,{"e":book})


def test_stream_is_bounded_and_can_decline_either_slot():
    book = volume(*(["社会结构受到限制，家庭关系不能解释。"]*1500))
    choices = collect(book)
    assert choices.count==1500 and max(map(len,choices.best.values()))<=3
    assert [k for k,_ in choices.select()]==["second","limits"]
    assert not list(collect(volume("社会结构。")).select())


@pytest.mark.parametrize("bad", [("词","问题一","问题二"),("术语","同问","同问"),
                                 ("术语","问题",""),("术语","问题\0","问题乙")])
def test_no_implicit_question(bad):
    with pytest.raises(ValueError):
        cr.Comparison(*bad)


@pytest.mark.parametrize("state",["denied","wrong_revision","withdrawn","ranker","ok"])
def test_no_eviction_or_hidden_retry(monkeypatch,state):
    log=[]
    src = dict(edition="e",rev="r",revision="v",asset="a")
    scope = ("reader",["registered"],{"doc":{"info":{"source":src}}})
    generation = SimpleNamespace(pk="g",config_snapshot=dict(embedding_artifact="embed",reranker_artifact="rank"))
    def authorized(*args):
        if state=="denied" or (state=="withdrawn" and "notes" in log):
            raise PermissionError
        return scope
    def retrieve(q,u,ed,shelf,g,auth,send,encode,limit):
        log.append("rank")
        assert limit==32 and q.original==q.recall_text==QUESTION.original and ed==("e",)
        if state=="ranker":
            raise RuntimeError
        return [dict(id=k,anchor_id=k,text=str(k),source_revision="v") for k in range(32)]
    def locators(rows,statuses):
        return {r["id"]:dict(edition_id="e",document_revision_id="old" if state=="wrong_revision" else "r",
                asset_id="a",exact=r["text"],segments=[dict(page_number=1,start=0,end=1,content_hash="h")])
                for r in rows}
    def supplement(q,u,ed,anchors,check):
        assert len(anchors)==3
        log.append("notes")
        return {"contexts":[{"id":-1}]}
    monkeypatch.setattr(route.eq,"scope_check",authorized)
    monkeypatch.setattr(route.eq,"retrieve",retrieve)
    monkeypatch.setattr(route,"current_source_locators",locators)
    monkeypatch.setattr(cr,"supplement",supplement)
    def run():
        return route.retrieve(QUESTION,"user",["e"],{},generation,guard,None,None,guard)
    if state=="ok":
        result = run()
        assert result["order"]==list(map(str,range(32)))
        assert [r["id"] for r in result["rows"]]==list(range(20))
        assert log==["rank","notes"]
    else:
        with pytest.raises({"ranker":RuntimeError,"wrong_revision":ValueError}.get(state,PermissionError)):
            run()
        assert log.count("rank")==int(state!="denied")
        assert log.count("notes")==int(state=="withdrawn")


def test_foreign_seed_never_scans(monkeypatch):
    book=fixture()
    monkeypatch.setattr(cr.ar,"live_scope",lambda *_:("u",["registered"],[book.source]))
    wrong = dict(anchor(book,1),asset="external")
    with pytest.raises(ValueError,match="wrong_anchor"):
        cr.supplement(QUESTION,"u",["e"],[wrong],guard)


def test_paired_roles_are_independent_and_take_one_receipt(monkeypatch,tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    import blind_review as br
    entry = dict(id="sample")
    full = dict(role="direct",**dict.fromkeys(br.CHECKS,True))
    incomplete = dict(full,conditions_checked=False)
    pair = dict(id=entry["id"],seconds=9.5,first=full,second=dict(incomplete,role="counter"))
    receipt = br.decision(entry,pair,br.COMPARISON)
    assert receipt["study"]==br.COMPARISON and not receipt["adjudicated"]
    assert receipt["first"]["role"]=="direct" and receipt["second"]["role"]=="counter"
    for change in (dict(first=incomplete),dict(second=incomplete),dict(first=dict(full,text="forbidden")),
                   dict(role="direct"),dict(seconds=0),dict(id="other"),dict(second=None)):
        with pytest.raises(ValueError):
            br.decision(entry,dict(pair,**change),br.COMPARISON)
    with pytest.raises(ValueError):
        br.decision(entry,pair,br.RETURN)
    path = tmp_path/"local"
    path.touch(mode=0o600)
    changed = dict(receipt,second=dict(full,role="qualifies"))
    with path.open("a") as f:
        for item in (receipt,changed):
            print(json.dumps(item),file=f)
    mine = {}
    assert br.progress(path,br.COMPARISON,{"sample":0},latest=mine)=={"sample"}
    assert mine=={"sample":changed} and len(path.read_text().splitlines())==2
    with pytest.raises(ValueError):
        br.progress(path,br.RETURN,{"sample":0})


def test_comparison_prompts_must_match_pinned_queue(monkeypatch,tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    import blind_review as br
    folder = tmp_path/"private"
    folder.mkdir(mode=0o700)
    (folder/"comparison-1").mkdir(mode=0o700)
    keys = [str(i) for i in range(24)]
    scope = {str(i):"v" for i in range(58)}
    packet = dict(prompts={k:QUESTION.original for k in keys},scope=scope,
        items=[dict(question=k,candidates=[dict(edition="0",source_revision="v")]) for k in keys])
    focus = {k:dict(word=QUESTION.word,questions=list(QUESTION.prompts)) for k in keys}
    records = {br.COMPARISON:packet,br.PROMPTS:dict(focus="parts"),"parts":focus}
    monkeypatch.setattr(br,"BASE",folder)
    monkeypatch.setattr(br,"read",lambda _,stamp:records[stamp])
    monkeypatch.setattr(br,"edition_scope_records",lambda _:[(k,v,None) for k,v in scope.items()])
    _,queue,_ = br.select_queue("comparison",["public"])
    assert all("第一问" in v and "第二问" in v for v,_ in queue)
    focus["12"]["questions"].reverse()
    with pytest.raises(ValueError):
        br.select_queue("comparison",["public"])


def test_live_page_scan_does_not_return_on_mid_read_withdrawal(db,reader_user):
    from catalog.models import RevisionPage
    from tests.test_discovery_sessions_v308 import fixture_source
    ed,asset,spans,docs=fixture_source(2)
    for span in spans:
        RevisionPage.objects.create(document_revision=docs[0].document_revision,page_number=span.page_number,
            text=span.original_text,content_hash=cr.digest(span.original_text),text_source="native")
    q = cr.Comparison("夹具","来自何处？","何为正式修订？")
    result = cr.supplement(q,reader_user,[str(ed.pk)],[],guard)
    assert result["matches"]==result["pages"]==2
    assert [v["side"] for v in result["contexts"]]==["first","second"]
    assert result["unfilled"]==["limits"]
    def withdraw(item,statuses,check):
        book=cr.authorized_volume(item,statuses,check,raw_only=True)
        asset.access_status="private"
        asset.save(update_fields=["access_status"])
        return book
    with pytest.raises(ValueError):
        cr.supplement(q,reader_user,[str(ed.pk)],[],guard,open_book=withdraw)
    with pytest.raises(ValueError):
        cr.supplement(q,reader_user,[str(ed.pk)],[],guard)


def test_anonymous_reading_with_dual_roles_uses_private_history(db,admin_user,reader_user,monkeypatch,tmp_path):
    from catalog.models import Work
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    import blind_review as br
    work=Work.objects.create(title="夹具",document_type="book")
    base = tmp_path/"local"
    base.mkdir(mode=0o700)
    monkeypatch.setattr(br,"BASE",base)
    queue = [("问题",dict(id=k,segments=[[1,0,2]])) for k in ("a","b")]
    monkeypatch.setattr(br,"select_queue",lambda *args:(br.COMPARISON,queue,{}))
    monkeypatch.setattr(br,"rebound",lambda *args:dict(work_id=work.pk,exact="原文",page_url="fixture"))
    request = dict(study="comparison",index=0)
    with pytest.raises(PermissionError):
        br.open_item(reader_user,request)
    assert not br.open_item(admin_user,request)["previouslyRead"] and not list(base.iterdir())
    answer = dict(id="a",seconds=12,first=dict(role="direct",**dict.fromkeys(br.CHECKS,True)),
                  second=dict(role="context",**dict.fromkeys(br.CHECKS,False)))
    for _ in range(2):
        row = br.open_item(admin_user,dict(request,decision=answer))
        assert row["completed"]==1 and row["saved"] and "第一问 直接回答" in row["myReading"]
    assert br.open_item(admin_user,{"study":"comparison"})["index"]==1
    history, = base.iterdir()
    assert len(history.read_text().splitlines())==1
    assert not ("问题" in history.read_text() or "原文" in history.read_text())
    answer["second"]["role"]="qualifies"
    row = br.open_item(admin_user,dict(request,decision=answer))
    assert len(history.read_text().splitlines())==2 and "第二问 限定" in row["myReading"]
