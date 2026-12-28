"""Scope and evidence regressions. These fixtures do not estimate academic relevance."""
from dataclasses import asdict,replace
import json
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import Mock

import httpx
import pytest
from django.core.exceptions import PermissionDenied
from django.contrib.auth.models import AnonymousUser

from catalog import models as m
from catalog.services.discovery_projection import discovery_candidates
from catalog.services.knowledge_sources import create_anchor, digest, locator_payload
from catalog.services.retrieval import weknora as wk
from catalog.services.retrieval.weknora_import import ingest
from catalog.services.retrieval.weknora_study import study_packet, wiki_draft
from tests.test_discovery_sessions_v308 import fixture_source


@pytest.fixture
def book(db):
    ed,asset,spans,docs=fixture_source(2)
    revision=docs[0].document_revision
    for span,doc in zip(spans,docs):
        m.RevisionPage.objects.create(document_revision=revision,page_number=span.page_number,
            text=span.original_text,content_hash=digest(span.original_text),text_source="native")
        anchor=create_anchor(revision,[dict(page_number=span.page_number,start=0,end=len(doc.text))])
        m.KnowledgeLegacyMapping.objects.create(source_type="discovery_document",source_id=doc.pk,
            target_type="anchor",target_id=anchor.pk,quality="verified_text")
    g=docs[0].generation
    from catalog.services.retrieval.coverage import receipt_values
    from django.utils.timezone import now
    wk.DiscoverySourceState.objects.create(
        source_type="edition", source_id=ed.pk, generation=g,
        source_revision=docs[0].source_revision, expected_count=len(docs), completed_count=len(docs),
        indexed_at=now(), **receipt_values(ed, g, docs[0].source_revision))
    scopes=[docs[0].scope_token]
    return ed,asset,docs,g,scopes


def test_cross_page_rechunk_preserves_citation_and_old_reader(book):
    ed,asset,docs,g,scopes=book
    revision=docs[0].document_revision
    anchor=create_anchor(revision,[dict(page_number=1,start=2,end=5),dict(page_number=2,start=0,end=3)])
    loc=locator_payload(anchor)
    text=docs[0].text[2:5]+"\n"+docs[1].text[:3]
    doc=docs[0]
    doc.text=text
    one=wk.Source.checked(doc,loc)
    doc.pk=uuid4()
    two=wk.Source.checked(doc,loc)
    assert one.anchor==two.anchor and one.document!=two.document
    assert [s["page_number"] for s in one.segments]==[1,2]
    assert str(anchor.pk) in loc["reader_url"] and str(revision.pk) in loc["reader_url"]
    doc.text=text.replace("\n","")
    with pytest.raises(wk.Unavailable):wk.Source.checked(doc,loc)


def test_publication_withdrawal_and_private_scope(book,reader_user):
    ed,asset,docs,g,scopes=book
    sources=wk.approved(g,scopes,["public"],{})
    ids=[s.anchor for s,t in sources.values()]
    with pytest.raises(PermissionDenied):study_packet(AnonymousUser(),ids,[ed.pk])
    with pytest.raises(wk.Unavailable):study_packet(reader_user,ids,[ed.pk,uuid4()])
    packet=study_packet(reader_user,ids,[ed.pk])
    assert not packet["implies_agreement"] and packet["assertions"]==[]
    with pytest.raises(wk.Unavailable):wk.approved(g,scopes,[],{})
    asset.access_status="private"
    asset.save(update_fields=["access_status"])
    with pytest.raises(wk.Unavailable):wk.approved(g,scopes,["public"],{})
    with pytest.raises(wk.Unavailable):study_packet(reader_user,ids,[ed.pk])


def test_scoped_recall_uses_only_bound_ids_and_never_trusts_backend_text(book):
    ed,asset,docs,g,scopes=book
    sources=wk.approved(g,scopes,["public"],{})
    s,text=next(iter(sources.values()))
    chosen=str(uuid4())
    hit=dict(knowledge_id=chosen,id="chunk",content=text,start_at=0,end_at=len(text),chunk_type="text")
    def server(request):
        assert request.url.host=="127.0.0.1"
        payload=json.loads(request.content)
        assert payload["knowledge_ids"]==[chosen]
        assert payload["disable_vector_match"] and "rerank" not in payload
        assert payload["query_text"]=="一个人访问六次"
        return httpx.Response(200,json={"success":True,"data":[hit]})
    cli=wk.Standard(str(uuid4()),{},transport=httpx.MockTransport(server))
    bindings={chosen:dict(source=asdict(s),chunk="chunk")}
    def read():return cli.search("一个人访问六次",bindings,10,mode="keyword")
    assert read()[0]["id"]==s.document
    for field,value in [("knowledge_id",str(uuid4())),("id","other"),("content","信任积累"),("start_at",3)]:
        old=hit[field];hit[field]=value
        with pytest.raises(wk.Unavailable):read()
        hit[field]=old
    bindings.clear()
    with pytest.raises(wk.Unavailable):read()


def test_no_reimport_and_ambiguous_timeout(book,tmp_path):
    ed,asset,docs,g,scopes=book
    sources=wk.approved(g,scopes,["public"],{})
    key=next(iter(sources))
    s,text=sources[key]
    client=SimpleNamespace(kb=str(uuid4()))
    data=[]
    knowledge=str(uuid4())
    def request(method,path,**kwargs):
        if method=="POST":
            data.append(dict(id=knowledge,title=kwargs["json"]["title"]))
            raise TimeoutError
        if path.startswith("chunks/"):
            return dict(total=1,data=[dict(id="chunk",knowledge_id=knowledge,knowledge_base_id=client.kb,
                index_status="ready",is_enabled=True,chunk_type="text",content_revision=0,
                start_at=0,end_at=len(text),content=text)])
        return dict(total=len(data),data=data)
    client.request=request
    tmp_path.chmod(0o700)
    def run():return ingest(client,g,{key:sources[key]},tmp_path/"receipt.json")
    with pytest.raises(TimeoutError):run()
    assert run()==run() and len(data)==1
    proposal=wiki_draft("history",{key:sources[key]},run(),g)
    assert proposal["status"]=="draft" and text not in proposal["content"]
    assert s.anchor in proposal["content"] and "影响关系" in proposal["title"]
    with pytest.raises(wk.Unavailable):wk.bind({key:(replace(s,revision=str(uuid4())),text)},run(),g)
    with pytest.raises(wk.Unavailable):ingest(client,g,{key:(replace(s,access="private"),text)},tmp_path/"x.json")


def test_provider_hook_and_legacy_fallback(book,tmp_path,settings,monkeypatch):
    ed,asset,docs,g,scopes=book
    sources=wk.approved(g,scopes,["public"],{})
    kb=str(uuid4())
    bindings={k:dict(source=asdict(s),knowledge=str(uuid4()),chunk=str(uuid4())) for k,(s,t) in sources.items()}
    path=tmp_path/"manifest"
    path.write_text(json.dumps(dict(kb=kb,model=g.config_snapshot["embedding_artifact"],
        version=1,generation=str(g.pk),bindings=bindings)))
    settings.STL_WEKNORA_RECALL=dict(kb=kb,manifest=str(path),read_key="test")
    ref={"id":str(docs[0].pk),"source_revision":docs[0].source_revision}
    provider=Mock(return_value=[ref])
    legacy=Mock(return_value={"hits":[ref]})
    monkeypatch.setattr(wk.Standard,"search",provider)
    monkeypatch.setattr("catalog.services.discovery_projection.meili",legacy)
    def execute():
        return discovery_candidates("原话","passages",{"_keyword_only":True},["public"])
    candidate = execute()
    assert candidate["index_uid"]=="weknora:"+kb
    assert candidate["sparse"][0]["text"] == docs[0].text
    assert provider.call_count==1 and legacy.call_count==0
    provider.side_effect=httpx.ReadTimeout("stub")
    result=execute()
    assert "weknora_fallback" in [v["code"] for v in result["warnings"]]
    assert result["sparse"][0]["id"]==ref["id"] and result["index_uid"]==g.uid
    assert candidate["sparse"] == result["sparse"]
    assert set(candidate) == set(result)
    path.write_text("{}")
    assert execute()["index_uid"]==g.uid and provider.call_count==2


def test_withdrawn_source_cannot_be_reused_from_receipt(book, tmp_path):
    ed, asset, docs, g, scopes = book
    sources = wk.approved(g, scopes, ["public"], {})
    with pytest.raises(wk.Unavailable):
        wk.approved(g, scopes, ["public"], {}, sample=[docs[0].pk, uuid4()])
    kb = str(uuid4())
    rows = {k: dict(source=asdict(s), knowledge=str(uuid4()), chunk=str(uuid4()))
            for k, (s, _) in sources.items()}
    receipt = dict(kb=kb, version=1, generation=str(g.pk), bindings=rows,
                   model=g.config_snapshot["embedding_artifact"])
    assert wiki_draft("experience", sources, receipt, g)["status"] == "draft"
    asset.access_status = "private"
    asset.save(update_fields=["access_status"])
    with pytest.raises(wk.Unavailable):
        wiki_draft("experience", sources, receipt, g)
    tmp_path.chmod(0o700)
    client = SimpleNamespace(kb=kb, request=Mock())
    with pytest.raises(wk.Unavailable):
        ingest(client, g, sources, tmp_path/"receipt.json")
    client.request.assert_not_called()


def test_study_keeps_qualifying_evidence_and_rechecks_status(book, reader_user):
    ed, asset, docs, g, scopes = book
    ids = [s.anchor for s, _ in wk.approved(g, scopes, ["public"], {}).values()]
    statement = m.Assertion.objects.create(
        status="published", text="访问次数相同", predicate="compares",
        conditions={"unit": "户", "actor_continuity": "待核"})
    m.AssertionSource.objects.create(assertion=statement, work=ed.work, edition=ed,
                                     document_revision=docs[0].document_revision)
    for anchor, stance in zip(ids, ["supports", "qualifies"]):
        m.AssertionEvidence.objects.create(assertion=statement, anchor_id=anchor, stance=stance)
    def resolve(selection):
        return study_packet(reader_user, selection, [ed.pk])["assertions"]
    assert resolve(ids[:1]) == []
    result, = resolve(ids)
    assert result["conditions"] == statement.conditions
    assert {r["stance"] for r in result["evidence"]} == {"supports", "qualifies"}
    statement.status = "withdrawn"
    statement.save(update_fields=["status"])
    assert resolve(ids) == []


def test_incomplete_receipt_never_contacts_provider(book,monkeypatch):
    ed,asset,docs,g,scopes=book
    assert len(wk.scope_plan(g,scopes,["public"])) == 2
    monkeypatch.setattr(wk,"BATCH",1)
    assert len(wk.approved(g,scopes,["public"],{})) == 2
    wk.DiscoverySourceState.objects.filter(generation=g).update(expected_count=3)
    with pytest.raises(wk.Unavailable):
        wk.approved(g,scopes,["public"],{})
    # Explicit offline sample has no effect on production eligibility.
    assert len(wk.approved(g,scopes,["public"],{},sample=[docs[0].pk])) == 1
