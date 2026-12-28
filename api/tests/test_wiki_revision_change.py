"""Actual publication, workspace and compilation paths against isolated revisions."""
from copy import deepcopy
from uuid import uuid4

import pytest
from rest_framework.exceptions import ValidationError

from catalog import models as m
from catalog.services import knowledge_compilation as jobs, knowledge_workspace as ws
from catalog.services.knowledge_core import export_page, page_content
from catalog.services.knowledge_public import assertion_data, page_data, validate_page_publication
from catalog.services.knowledge_sources import locator, create_anchor
from tests.test_wiki_dependency_visibility import block, claim, page, titles
from tests.test_weknora_standard import book


def direct(anchor):
    return dict(id=str(uuid4()),type="analysis",text="须逐字核对的段落",
                references=[dict(type="anchor",id=str(anchor.pk))])


def related(book):
    ed,asset,docs,_,_=book
    revision=docs[0].document_revision
    a=create_anchor(revision,[dict(page_number=1,start=0,end=3),dict(page_number=2,start=1,end=6)])
    statement=claim("须回查的主张")
    m.AssertionSource.objects.create(assertion=statement,edition=ed,work=ed.work,document_revision=revision)
    m.AssertionEvidence.objects.create(assertion=statement,anchor=a,stance="qualifies")
    original=page(block(statement,"论述"))
    nested=page(block(original,"依赖全文的论证"))
    explicit=page(direct(a))
    parent=page(block(nested,"引自专题"),block(explicit,"原书直接引文"),block(claim("单独"),"独立观点"))
    for obj in (original,nested,explicit,parent):
        ws.sync_dependencies(obj)
    return revision,a,statement,original,nested,explicit,parent


def replace(revision):
    asset=revision.asset
    ed=asset.edition
    old=ed.active_catalog_revision
    old.status="superseded"
    old.save(update_fields=["status"])
    revision.is_active=False
    revision.save(update_fields=["is_active"])
    replacement=m.DocumentRevision.objects.create(asset=asset,revision=revision.revision+1,
        source_checksum=asset.sha256,text_checksum="e"*64)
    current=m.CatalogPublicationRevision.objects.create(edition=ed,revision=old.revision+1,status="active",
        metadata_ready=True,fulltext_ready=True,reader_asset=asset,document_revision=replacement,
        snapshot=old.snapshot,content_fingerprint=uuid4().hex)
    ed.active_catalog_revision=current
    ed.save(update_fields=["active_catalog_revision"])
    return replacement


def test_replacement_hides_only_current_dependents_and_retains_history(book,reader_user,admin_user):
    revision,anchor,statement,original,nested,explicit,parent=related(book)
    untouched=deepcopy(parent.body_blocks)
    assert titles(parent)==["引自专题","原书直接引文","独立观点"]
    exact=locator(anchor,reader_user)["exact"]
    replace(revision)
    assert titles(parent)==["独立观点"]
    assert not titles(original) and not titles(nested) and not titles(explicit)
    assert "引自专题" not in str(export_page(parent,reader_user))
    assert page_data(parent,admin_user,draft=True)["blocks"]==untouched
    assert locator(anchor,reader_user)["exact"]==exact
    assert assertion_data(statement,reader_user)["evidence"][0]["locator"]["exact"]==exact
    for obj in (parent,explicit,original):
        with pytest.raises(ValidationError):
            validate_page_publication(obj,admin_user)
    parent.refresh_from_db()
    assert parent.body_blocks==untouched


def test_invalidation_reaches_anchor_only_and_page_only_subscriptions(book,admin_user,monkeypatch):
    revision,anchor,statement,original,nested,explicit,parent=related(book)
    sub=m.KnowledgeCompilation.objects.create(edition=revision.asset.edition,updated_by=admin_user)
    replacement=replace(revision)
    refresh=jobs.request_page_refresh
    calls=[]
    def capture(ids):
        calls.append(set(ids))
        refresh(ids)
    monkeypatch.setattr(jobs,"request_page_refresh",capture)
    for _ in range(2):
        ws.invalidate_source("work",revision.asset.edition.work_id)
    assert calls==[{p.pk for p in (original,nested,explicit,parent)}]
    assert explicit.dependencies.filter(stale=True,source_type="document_revision").exists()
    assert parent.dependencies.filter(stale=True).count()==2
    sub.refresh_from_db()
    assert sub.pending_refresh
    assert {p.pk for p in (original,nested,explicit,parent)} <= set(jobs.affected_pages(replacement,sub).values_list("pk",flat=True))
    assert not ws.block_dependency_state(explicit,explicit.body_blocks[0]["id"])["eligible"]
    assert ws.block_dependency_state(parent,parent.body_blocks[-1]["id"])["eligible"]


def test_unavailable_public_material_is_neither_anonymous_nor_a_draft_write(book,reader_user):
    rev,anchor,statement,original,nested,explicit,parent=related(book)
    for state in ("registered","private","restricted"):
        m.Asset.objects.filter(pk=rev.asset_id).update(access_status=state)
        assert titles(parent)==["独立观点"] and not titles(original) and not titles(explicit)
        visible=page_data(parent,reader_user)["blocks"]
        assert len(visible)==(3 if state=="registered" else 1)
    m.Asset.objects.filter(pk=rev.asset_id).update(access_status="public")
    assert len(titles(parent))==3


def test_mismatched_attribution_never_activates_a_foreign_revision(book):
    revision,anchor,statement,original,nested,explicit,parent=related(book)
    another=m.Work.objects.create(title="另一作品")
    statement.sources.update(work=another)
    assert titles(parent)==["原书直接引文","独立观点"]
    assert not titles(original)


def test_dependency_refresh_changes_request_when_only_an_external_assertion_changed(book,admin_user,monkeypatch):
    from catalog.services import intelligence
    revision=book[2][0].document_revision
    statement=claim("另一部作品的论点")
    leaf=page(block(statement,"比较依据"))
    top=page(block(leaf,"原文不变的比较"))
    ws.sync_dependencies(leaf)
    ws.sync_dependencies(top)
    monkeypatch.setattr(intelligence,"schedule",lambda _:None)
    monkeypatch.setattr(jobs,"current_structure",lambda *a,**k:type("Structure",(),{"input_hash":"same"})())
    sub=m.KnowledgeCompilation.objects.create(edition=revision.asset.edition,execution_mode="agent",
        scope={"mode":"whole"},updated_by=admin_user)
    sub.target_pages.add(top)
    before=jobs.reconcile(revision)
    assert jobs.reconcile(revision)==before
    m.CurationRun.objects.filter(pk=before.pk).update(status="succeeded")
    statement.status="withdrawn"
    statement.save(update_fields=["status"])
    ws.invalidate_source("assertion",statement.pk)
    after=jobs.reconcile(revision)
    assert after.pk!=before.pk and jobs.reconcile(revision).pk==after.pk
    assert set(after.scope["target_page_ids"])=={str(top.pk)}
    assert m.CurationRun.objects.count()==2
    statement.status="published"
    statement.save(update_fields=["status"])
    ws.sync_dependencies(leaf)
    ws.sync_dependencies(top)
    resumed=jobs.reconcile(revision)
    assert resumed.pk not in {before.pk,after.pk} and jobs.reconcile(revision).pk==resumed.pk


def test_anchor_only_subscription_responds_to_the_real_withdrawal_handler(book,admin_user):
    from ingestion.services.publication import _withdraw_edition
    rev=book[2][0].document_revision
    anchor=create_anchor(rev,[dict(page_number=1,start=0,end=3)])
    sub=m.KnowledgeCompilation.objects.create(edition=book[0],updated_by=admin_user)
    direct_page=page(direct(anchor))
    ws.sync_dependencies(direct_page)
    _withdraw_edition(book[0],actor=admin_user)
    sub.refresh_from_db()
    assert sub.pending_refresh
    assert direct_page.dependencies.get(source_type="document_revision").stale
    ws.sync_dependencies(direct_page)
    assert direct_page.dependencies.get(source_type="document_revision").stale
    assert jobs.wiki_context(direct_page,direct_page.body_blocks)==([],[direct_page.body_blocks[0]["id"]])


@pytest.mark.parametrize("invalid",["unverified","missing","combined_hash"])
def test_graph_and_public_page_require_all_verified_segments(book,invalid):
    from catalog.services.retrieval import knowledge_graph as graph
    from catalog.services.knowledge_sources import digest
    rev,anchor,statement,original,nested,explicit,parent=related(book)
    ids=[anchor.pk]
    assert len(graph._complete_parts(ids,["public"]))==2
    extra=m.EvidenceAnchor.objects.create(document_revision=rev,
        content_hash="0"*64 if invalid=="combined_hash" else anchor.content_hash,
        validation="pending" if invalid=="unverified" else "verified_text",fingerprint=digest(invalid))
    if invalid!="missing":
        for segment in anchor.segments.all():
            m.EvidenceSegment.objects.create(anchor=extra,page=segment.page,order=segment.order,
                start=segment.start,end=segment.end,content_hash=segment.content_hash)
    m.AssertionEvidence.objects.create(assertion=statement,anchor=extra,stance="opposes")
    assert not graph._complete_parts(ids+[extra.pk],["public"])
    assert titles(parent)==["原书直接引文","独立观点"]
    assert not titles(original)
    ws.sync_dependencies(original)
    assert not jobs.wiki_context(original,original.body_blocks)[0]


def test_unavailable_context_is_never_sent_and_a_late_change_stops_acceptance(book,admin_user,monkeypatch):
    from types import SimpleNamespace
    from catalog.services import intelligence
    from tests.test_compilation_plan import config
    rev,anchor,statement,original,nested,explicit,parent=related(book)
    scope={"target_page_ids":[str(parent.pk)]}
    run=m.CurationRun.objects.create(work=book[0].work,edition=book[0],document_revision=rev,
        created_by=admin_user,request_id=uuid4(),plan_version=2,scope=scope)
    proposals=[dict(id=str(uuid4()),kind="assertion",payload=dict(text="新材料",evidence=[]),dependencies=[])]
    packets=[]
    def model(run,stage,unit,data,*args,**kwargs):
        if unit.startswith("page:page:"):
            packets.append(data)
            if len(packets)==1:
                statement.status="withdrawn"
                statement.save(update_fields=["status"])
        return SimpleNamespace(pk=uuid4(),output={"patches":[]})
    monkeypatch.setattr(intelligence,"_model_artifact",model)
    with pytest.raises(ValidationError,match="依据已变化"):
        intelligence.compile_wiki(run,proposals,config(),None)
    assert not intelligence.compile_wiki(run,proposals,config(),None)
    assert len(packets)==2 and len(packets[0]["existing_blocks"])==3
    assert packets[1]["omitted_context_blocks"]==[parent.body_blocks[0]["id"]]
    assert "引自专题" not in str(packets[1])
    assert [r["block"]["text"] for r in packets[1]["existing_blocks"]]==["原书直接引文","独立观点"]
    unsynced=page(block(statement,"漏建依赖的引文"))
    assert not jobs.wiki_context(unsynced,unsynced.body_blocks)[0]


def test_active_file_loses_the_catalog_pointer_without_changing_the_original(book,reader_user):
    revision,anchor,statement,original,nested,explicit,parent=related(book)
    ed=book[0]
    old=ed.active_catalog_revision
    old.status="superseded"
    old.save(update_fields=["status"])
    asset=m.Asset.objects.create(edition=ed,kind="normalized",status="ready",validation_status="valid",
        sha256=uuid4().hex*2,access_status="public",page_count=2,file="synthetic/another-file.pdf")
    replacement=m.DocumentRevision.objects.create(asset=asset,revision=1,
        source_checksum=asset.sha256,text_checksum="f"*64)
    ed.active_catalog_revision=m.CatalogPublicationRevision.objects.create(edition=ed,revision=old.revision+1,
        status="active",metadata_ready=True,fulltext_ready=True,reader_asset=asset,
        document_revision=replacement,snapshot=old.snapshot,content_fingerprint=uuid4().hex)
    ed.save(update_fields=["active_catalog_revision"])
    revision.refresh_from_db()
    assert revision.is_active and locator(anchor,reader_user)["exact"]
    assert titles(parent)==["独立观点"]
    assert not ws.block_dependency_state(explicit,explicit.body_blocks[0]["id"])["eligible"]
    assert not jobs.wiki_context(explicit,explicit.body_blocks)[0]
    ws.invalidate_source("work",ed.work_id)
    ws.sync_dependencies(explicit)
    assert explicit.dependencies.get(source_type="document_revision").stale
    assert len(jobs.wiki_context(parent,parent.body_blocks)[0])==1


def test_retired_subscription_keeps_retry_state_without_invoking_a_provider(book,admin_user,monkeypatch):
    from catalog.services import knowledge_automation as auto
    for name in ("recover_interrupted_runs","recover_new_sources","resume_configured_sources","resume_resource_waiters"):
        monkeypatch.setattr(auto,name,lambda:None)
    sub=m.KnowledgeCompilation.objects.create(edition=book[0],updated_by=admin_user,pending_refresh=True)
    m.Edition.objects.filter(pk=book[0].pk).update(state="withdrawn")
    calls=[]
    monkeypatch.setattr(jobs,"reconcile",lambda *a,**kw:calls.append(True))
    jobs.reconcile_pending()
    sub.refresh_from_db()
    assert not calls and sub.pending_refresh and sub.refresh_failures==1 and sub.next_refresh_at
    assert sub.last_error["code"]=="ValidationError" and not sub.latest_run_id
    jobs.reconcile_pending()
    assert not calls


def test_prefetched_visibility_cannot_pair_a_public_work_with_another_revision(book):
    from catalog.services.retrieval.knowledge_graph import _visible_statements
    from tests.test_discovery_sessions_v308 import fixture_source
    revision,anchor,statement,original,nested,explicit,parent=related(book)
    other=fixture_source(1)[0]
    records=m.Assertion.objects.filter(pk=statement.pk)
    assert _visible_statements(records,{})==[statement]
    statement.sources.update(work=other.work,edition=other)
    assert not _visible_statements(records,{}) and not titles(original)
    ws.sync_dependencies(original)
    assert not jobs.wiki_context(original,original.body_blocks)[0]
