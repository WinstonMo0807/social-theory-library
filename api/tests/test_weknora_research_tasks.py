"""Candidate allocation, scoped proof reuse and invalidation on the isolated desk."""
from dataclasses import replace
from pathlib import Path
import sys

import pytest
from tests.test_weknora_standard import book
from django.db import DatabaseError
from catalog.services.retrieval import pipeline, profiles, search, locators, knowledge_graph
from catalog.services.retrieval.budget import RequestBudget
from catalog.services.retrieval.ranking import seats
from catalog.services.retrieval.research_review import project
from catalog.services.retrieval.wiki_match import block_score, probes, ranked_blocks

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "evals/weknora"))
from research_replay import evidence_groups, mentions, ingest_prose, register
from research_matrix import design


def passage(n, via=False):
    row = {"id":str(n), "source_revision":"one", "text":"original",
           "locator":{"document_revision_id":"rev","segments":[
                {"pdf_page":n,"start":2,"end":6,"content_hash":"a"*64}]}}
    if via:
        row["paths"] = [{"kind":"wiki","page_id":"test"}]
    return row


@pytest.mark.parametrize("limit",[24,32])
def test_duplicate_subsets(limit):
    base = [passage(n) for n in range(1,121)]
    for mask in range(256):
        indices = [limit-7+i for i in range(8) if mask & (1<<i)] + [1]
        rows,n = seats(base,[passage(i,True) for i in indices],limit)
        assert n == limit
        assert [r["id"] for r in rows] == [r["id"] for r in base]
        assert {int(r["id"]) for r in rows if r.get("paths")} == set(indices)
        assert all("paths" not in r for r in base)


def test_pool_unique_promotion_and_capacity():
    for k in (0,1,4,8,24,32):
        for n in (0,3,8,31,46,120):
            for j in range(11):
                base = [passage(i+1) for i in range(n)]
                extra = [passage(i+1,True) for i in range(j)] + [passage(200+i,True) for i in range(j)]
                rows,size = seats(base,extra+extra,k)
                keys = [r["id"] for r in rows]
                assert len(keys)==len(set(keys))
                assert size==min(k, n+min(8,len(set(keys))-n))
                assert len(set(keys[:size])-set(str(i+1)for i in range(n)))<=8


def test_charge_only_valid_new_evidence():
    b = RequestBudget({})
    base = [passage(i+1) for i in range(120)]
    primary,aux = b.passages(base,[passage(32,True),passage(32,True),passage(300,True)],120,32)
    assert len(primary)==119 and len(aux)==2
    assert len(b.state['evidence'])==120 and len(b.state["auxiliary"])==1
    b.passages(base,aux,120,32)
    assert len(b.state['evidence'])==120 and len(b.state["auxiliary"])==1


@pytest.mark.parametrize("mode",["disabled","empty","unavailable","scope","quote","baseline","stale"])
def test_no_usable_knowledge_does_not_charge_base(monkeypatch,settings,mode):
    from catalog.services import discovery_projection as dp, discovery_sessions as sessions
    from catalog.services.retrieval import published_leads
    from contextlib import nullcontext
    settings.MAC_KNOWLEDGE_AUXILIARY_ENABLED = mode!="disabled"
    settings.MAC_INTELLIGENCE_ENABLED = False
    monkeypatch.setattr(dp,"discovery_candidates",lambda *a,**kw:{
        "sparse":[passage(i+1)for i in range(120)],"version":"v"})
    monkeypatch.setattr(dp,"validate_discovery_results",lambda channel,rows,*a,**kw:
                        [r for r in rows if r["id"]!="501"])
    monkeypatch.setattr(locators,"attach_locators",lambda rows:rows)
    monkeypatch.setattr(knowledge_graph,"enrich_paths",lambda rows,refs:rows)
    monkeypatch.setattr(search.transaction,"atomic",nullcontext)
    monkeypatch.setattr(sessions,"_rerank",lambda q,rows,*a,**kw:(rows,[]))
    def fallback(*a,**kw):
        assert mode in {"empty","unavailable","stale"}
        if mode=="unavailable":
            raise DatabaseError()
        return ([passage(501,True)] if mode=="stale" else []),{}
    monkeypatch.setattr(published_leads,"recall",fallback)
    filters = {"scope":{"search_scope":"body"},"baseline":{"_baseline":True}}.get(mode,{})
    result = search.retrieve_channel('“原文”' if mode=="quote" else '研究问题',"passages",filters,["public"],limit=120)
    assert [r["id"]for r in result["rows"]]==[str(i+1) for i in range(120)]
    assert result["retrieval"]["auxiliary_evidence"]==0
    assert bool(result["warnings"]) == (mode=="unavailable")
    assert {"ranking_ms","knowledge_graph_ms","source_validation_ms"} <= result["retrieval"]["timings"].keys()


def test_profile_reaches_actual_channel(monkeypatch):
    profile = profiles.RETRIEVAL_PROFILES["viewpoint"]
    monkeypatch.setitem(profiles.RETRIEVAL_PROFILES,"viewpoint",replace(profile,rerank_top_k_override=12))
    called = {}
    def backend(*args, **kw):
        called.update(kw)
        return {"rows":[],"warnings":[]}
    monkeypatch.setattr(search,"retrieve_channel",backend)
    pipeline.unified_retrieve("question",profile="viewpoint",filters={"phase_rerank_limit":100})
    assert called["request_context"]["phase_rerank_limit"]==12


def test_wiki_terms_distinct_in_same_block():
    q = "村里青年外出后还要分担亲属的责任吗"
    assert block_score(q,probes(q),"村庄",{"text":"青年就业和亲属责任"})>0
    assert not block_score(q,probes(q),"",{"text":"青年","other":"亲属责任"})
    assert block_score("exact",(),"",{"text":"Exact"})==80


@pytest.mark.django_db
def test_wiki_query_prioritizes_content_before_limit():
    from catalog.models import KnowledgePage
    for i in range(32):
        KnowledgePage.objects.create(title="parent",slug=f"p{i}",body_blocks=[
            {"id":"b","text":"migration"}],status="published")
    wanted=KnowledgePage.objects.create(title="reading",slug="wanted",status="published",
                        body_blocks=[{"id":"ok","text":"parent across borders migration economics"}])
    meta={}
    pairs=ranked_blocks(KnowledgePage.objects.filter(status="published"),
                        "parent migration economics",meta)
    assert pairs[0][0]==wanted and meta["truncated"]


def test_evidence_withdrawal_and_cycle():
    pair=[dict(id=k,title=k,text=k,refs=[k],kind="compare",state="machine_draft",depends=parents)
          for k,parents in [("a",[]),("b",["a"]),("c",["d"]),("d",["c"])]]
    full={k:k for k in "abcd"}
    assert [x["id"]for x in project(pair,full)]==["a","b"]
    assert not project(pair,full,["a"])
    assert not project(pair,{"b":"b"})
    assert evidence_groups({"a":3},[["a","b"]]) is None
    assert evidence_groups({"a":3,"b":1},[["a","b"]]) is False
    assert evidence_groups({"a":3,"b":1},[["a","b"],["a"]]) is True


def test_snapshot_and_missing_arm(tmp_path):
    rows = [{"edition":k,"work":k,"title":"同名"}for k in "ab"]
    def check(): pass
    with pytest.raises(InterruptedError):
        register(tmp_path,rows,check,stop_at=1)
    assert register(tmp_path,rows,check)["added"]==1
    assert register(tmp_path,rows,check)["added"]==0
    assert mentions("见《同名》",rows)[0]["kind"]=="ambiguous"
    assert ingest_prose("见[[source]]",{})["markers"][0]["status"]=="missing"
    matrix = design(["a","b"],["a"],False)
    assert matrix["S1"]["state"]=="no_approved_material"
    assert matrix["W0"]["state"]=="incomplete_index"
    assert all(cell["score"] is None for cell in matrix.values())



@pytest.mark.django_db
def test_live_wiki_question_source_and_withdrawal(book):
    from uuid import uuid4
    from catalog import models as m
    from catalog.services.knowledge_workspace import sync_dependencies

    edition, asset, docs, generation, scopes = book
    anchor = str(m.KnowledgeLegacyMapping.objects.get(
        source_type="discovery_document", source_id=docs[0].pk, target_type="anchor").target_id)
    block = {"id":str(uuid4()),"type":"analysis","text":"一户的收入与外出务工",
             "references":[{"type":"anchor","id":anchor}]}
    page = m.KnowledgePage.objects.create(work=edition.work,slug="test-desk",
        title="工作地点",status="published",body_blocks=[block])
    sync_dependencies(page,[block])

    def recall(q, allowed=scopes):
        return knowledge_graph._wiki_recall(q,["public"],generation=generation,scopes=allowed,
                                             filters={},limit=10)[0]
    meta = {}
    assert ranked_blocks(m.KnowledgePage.objects.filter(pk=page.pk), "外出以后谁安排家中收入",meta), meta
    scoped = knowledge_graph._scope_documents(generation,scopes,{},["public"])
    assert scoped.count()==len(docs)
    assert knowledge_graph._wiki_block_parts(page,block,scoped,["public"])
    rows = recall("外出以后谁安排家中收入")
    assert rows and rows[0]["id"]==str(docs[0].pk) and "text" not in rows[0]
    assert recall(anchor) and not recall(anchor,[])
    page.dependencies.filter(source_type="anchor").update(stale=True)
    assert not recall(anchor)
    page.dependencies.filter(source_type="anchor").update(stale=False)
    assert recall(anchor)
    page.status="draft"
    page.save(update_fields=["status"])
    assert not recall(anchor)


@pytest.mark.django_db
def test_literal_rejects_replaced_or_missing_scope(book):
    from catalog.services.retrieval.exact_reading import literal
    edition,asset,docs,generation,scopes=book
    phrase=docs[0].text[:8]
    scope={str(edition.pk):docs[0].source_revision}
    assert literal(phrase,scope,["public"])["rows"][0]["text"].startswith(phrase)
    with pytest.raises(ValueError):
        literal(phrase,{str(edition.pk):"old"},["public"])
    with pytest.raises(ValueError):
        literal(phrase,scope,[])
