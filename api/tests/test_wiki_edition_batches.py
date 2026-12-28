"""Edition-specific dependencies and serial compilation of one large change."""
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from rest_framework.exceptions import ValidationError

from catalog import models as m
from catalog.services import intelligence, knowledge_compilation as jobs, knowledge_workspace as ws
from catalog.services.knowledge_public import page_data
from catalog.services.knowledge_sources import create_anchor, digest
from tests.test_compilation_plan import config
from tests.test_wiki_dependency_visibility import page, block, claim
from tests.test_wiki_revision_change import direct, related
from tests.test_weknora_standard import book


def second(work):
    ed = m.Edition.objects.create(work=work, state="published")
    asset = m.Asset.objects.create(edition=ed, kind="normalized", status="ready", validation_status="valid",
        access_status="public", file="synthetic/b.pdf", page_count=1, sha256=uuid4().hex*2)
    revision = m.DocumentRevision.objects.create(asset=asset, revision=1, source_checksum=asset.sha256,
        text_checksum="f"*64)
    text = "同一作品的乙版原文"
    m.RevisionPage.objects.create(document_revision=revision, page_number=1,
        text_source="native", text=text, content_hash=digest(text))
    ed.active_catalog_revision = m.CatalogPublicationRevision.objects.create(edition=ed, revision=1,
        status="active", metadata_ready=True, fulltext_ready=True, reader_asset=asset,
        document_revision=revision, snapshot={}, content_fingerprint=uuid4().hex)
    ed.save(update_fields=["active_catalog_revision"])
    anchor = create_anchor(revision, [dict(page_number=1,start=0,end=4)])
    statement = claim("乙版特有的限定")
    m.AssertionSource.objects.create(assertion=statement, work=work, edition=ed, document_revision=revision)
    m.AssertionEvidence.objects.create(assertion=statement, anchor=anchor, stance="qualifies")
    return ed, revision, anchor, statement


def test_sibling_does_not_expire_when_one_edition_is_withdrawn(book,admin_user):
    from ingestion.services.publication import _withdraw_edition
    rev,a,first,original,*_ = related(book)
    ed,other,anchor,second_claim = second(book[0].work)
    pair = block(first,"双版本")
    pair["references"] += block(second_claim,"另版")["references"]
    mixed = page(block(first,"仅甲"),block(second_claim,"仅乙"),direct(anchor),pair)
    mixed.work = ed.work
    mixed.save(update_fields=["work"])
    independent = page(block(second_claim,"独立的乙版页"))
    backlink = page(block(independent,"只转引乙版"))
    for p in (mixed,independent,backlink):
        ws.sync_dependencies(p)
    assert independent not in jobs.affected_pages(rev)
    assert independent in jobs.affected_pages(other)
    assert original not in jobs.affected_pages(other)
    _withdraw_edition(book[0], actor=admin_user)
    assert [ws.block_dependency_state(mixed,b["id"])["eligible"] for b in mixed.body_blocks] == [False,True,True,False]
    assert page_data(mixed,None)["blocks"] == mixed.body_blocks[1:3]
    assert jobs.wiki_context(mixed,mixed.body_blocks)[0] == mixed.body_blocks[1:3]
    assert not independent.dependencies.filter(stale=True).exists()
    assert not backlink.dependencies.filter(stale=True).exists()
    assert ws.block_dependency_state(backlink,backlink.body_blocks[0]["id"])["eligible"]
    assert not any(row["stale"] for row in ws.page_workspace(independent,admin_user)["dependencies"])
    m.Work.objects.filter(pk=ed.work_id).update(title="更正书名")
    assert not ws.block_dependency_state(independent,independent.body_blocks[0]["id"])["eligible"]
    ws.invalidate_source("work",ed.work_id)
    assert independent.dependencies.get(source_type="work").stale and backlink.dependencies.get().stale


def test_explicit_work_and_same_work_edition_citation_have_different_scopes(book,admin_user):
    ed,other,anchor,statement = second(book[0].work)
    both = block(statement,"涉及全书和具体版本")
    both["references"].append({"type":"work","id":str(ed.work_id)})
    p = page(block(statement,"本版"),both)
    ws.sync_dependencies(p)
    m.Edition.objects.filter(pk=book[0].pk).update(state="withdrawn")
    assert ws.block_dependency_state(p,p.body_blocks[0]["id"])["eligible"]
    assert not ws.block_dependency_state(p,p.body_blocks[1]["id"])["eligible"]
    ws.invalidate_source("work",ed.work_id)
    assert list(p.dependencies.filter(stale=True).values_list("block_id",flat=True)) == [UUID(both["id"])]


def test_subscription_does_not_wake_for_a_sibling_page(book,admin_user):
    rev,_,_,first,*_ = related(book)
    ed,other,anchor,statement = second(book[0].work)
    sub = m.KnowledgeCompilation.objects.create(edition=ed,updated_by=admin_user)
    another = page(block(statement,"单独乙版"))
    ws.sync_dependencies(another)
    ws.sync_dependencies(first)
    jobs.request_page_refresh([first.pk])
    sub.refresh_from_db()
    assert not sub.pending_refresh
    shared_page = page(first.body_blocks[0],another.body_blocks[0])
    ws.sync_dependencies(shared_page)
    m.Edition.objects.filter(pk=book[0].pk).update(state="withdrawn")
    ws.invalidate_source("work",book[0].work_id)
    sub.refresh_from_db()
    assert not sub.pending_refresh
    jobs.request_page_refresh([another.pk])
    sub.refresh_from_db()
    assert sub.pending_refresh


def many(book,admin_user,monkeypatch,count=61):
    rev = book[2][0].document_revision
    m.KnowledgeCompilation.objects.create(edition=book[0],updated_by=admin_user,execution_mode="agent",
                                           scope={"mode":"whole"})
    monkeypatch.setattr(intelligence,"schedule",lambda run:None)
    monkeypatch.setattr(jobs,"current_structure",lambda *a,**k:SimpleNamespace(input_hash="fixed"))
    pages = [page(direct(create_anchor(rev,[dict(page_number=1,start=0,end=3)]))) for _ in range(count)]
    for obj in pages:
        ws.sync_dependencies(obj)
    return rev, sorted(pages,key=lambda p:p.pk)


def proposals():
    return [dict(id=str(uuid4()), kind="assertion", payload=dict(text="新证据",evidence=[]), dependencies=[])]


def test_many_automatic_pages_do_not_raise_the_manual_limit(book,admin_user,monkeypatch):
    rev,ordered = many(book,admin_user,monkeypatch)
    ids = [str(p.pk) for p in ordered]
    with pytest.raises(ValidationError):
        jobs.configure(rev,admin_user,target_page_ids=ids[:31])
    with pytest.raises(ValidationError):
        intelligence.validate_scope(rev,{"mode":"whole","target_page_ids":ids[:31]})
    run = jobs.reconcile(rev)
    assert run.pk == jobs.reconcile(rev).pk
    assert len(run.scope["target_page_ids"]) <= 30
    seen = []
    def fake_model(run,stage,unit,data,*args,**kw):
        if unit.startswith("page:page:"):
            seen.append(data["existing_blocks"][0]["page_id"])
        return SimpleNamespace(pk=uuid4(),output={"patches":[]})
    monkeypatch.setattr(intelligence,"_model_artifact",fake_model)
    intelligence.compile_wiki(run,proposals(),config(),None)
    assert seen == ids
    assert m.CurationRun.objects.count() == 1


def test_batch_resume_reuses_real_receipts_after_an_interruption(book,admin_user,monkeypatch):
    rev,ordered = many(book,admin_user,monkeypatch)
    run = jobs.reconcile(rev)
    assert [len(group) for group in jobs.target_groups(run)] == [30,30,1]
    assert not run.scope["target_page_ids"]
    with pytest.raises(ValidationError):
        intelligence.validate_scope(rev,dict(run.scope))
    requests = []
    submitted = proposals()
    def answer(run,stage,unit,data,prompt,schema,config,key,lease):
        if unit.startswith("page:page:"):
            identifier = data["existing_blocks"][0]["page_id"]
            if len(requests)==30 and not interrupted:
                interrupted.append(True)
                raise InterruptedError
            requests.append(identifier)
        output = dict(covered_assertion_ids=[a["id"] for a in data["assertions"]],patches=[])
        intelligence._save_artifact(run,stage,unit,data,output,config=config,cache_key=key)
        raise jobs.AgentStagePending()
    interrupted = []
    original = intelligence._model_artifact
    def resume(run,stage,unit,*args,**kwargs):
        try:
            return original(run,stage,unit,*args,**kwargs)
        except jobs.AgentStagePending:
            return run.artifacts.get(stage=stage,unit=unit)
    monkeypatch.setattr(jobs,"queue_agent_stage",answer)
    monkeypatch.setattr(intelligence,"_model_artifact",resume)
    with pytest.raises(InterruptedError):
        intelligence.compile_wiki(run,submitted,config(),None)
    assert not run.artifacts.filter(unit="wiki").exists()
    previous = set(run.artifacts.values_list("pk","output_hash"))
    assert len(previous)==31
    again = jobs.reconcile(rev)
    assert run.pk==again.pk
    assert intelligence.compile_wiki(again,submitted,config(),None)==[]
    assert requests == [str(p.pk) for p in ordered]
    assert previous <= set(run.artifacts.values_list("pk","output_hash"))
    assert run.artifacts.filter(unit="wiki").exists()


def test_pending_group_and_already_read_group_both_reject_a_changed_page(book,admin_user,monkeypatch):
    rev,ordered = many(book,admin_user,monkeypatch,31)
    run = jobs.reconcile(rev)
    stream = jobs.target_groups(run)
    assert len(next(stream))==30
    m.KnowledgePage.objects.filter(pk=ordered[-1].pk).update(title="末页已修改")
    with pytest.raises(ValidationError):
        next(stream)
    m.CurationRun.objects.filter(pk=run.pk).update(status="succeeded")
    new = jobs.reconcile(rev)
    assert new.pk!=run.pk
    with pytest.raises(ValidationError):
        jobs.check_target_batches(run)
    def model(run,stage,unit,data,*a,**kw):
        if unit==f"page:page:{ordered[-1].pk}:0":
            m.KnowledgePage.objects.filter(pk=ordered[0].pk).update(title="先前已完成页的新标题")
        return SimpleNamespace(pk=uuid4(),output={"patches":[]})
    monkeypatch.setattr(intelligence,"_model_artifact",model)
    with pytest.raises(ValidationError,match="目标或依据"):
        intelligence.compile_wiki(new,proposals(),config(),None)
    assert not new.artifacts.filter(unit="wiki").exists()


def test_waiting_agent_rechecks_actual_evidence_at_handoff(book,admin_user,monkeypatch):
    rev,ordered=many(book,admin_user,monkeypatch,1)
    run=jobs.reconcile(rev)
    p=ordered[0]
    data=dict(existing_blocks=[dict(page_id=str(p.pk),block=p.body_blocks[0])])
    artifact=m.CurationArtifact.objects.create(run=run,stage=6,unit=f"page:page:{p.pk}:0",
        status="waiting_agent",input_manifest=data,execution_request=dict(run_version=run.version,prompt="only",schema={}))
    assert jobs.agent_packet(artifact,admin_user)["input"]==data
    p.dependencies.update(stale=True)
    with pytest.raises(ValidationError,match="依据已变化"):
        jobs.agent_packet(artifact,admin_user)
    assert not m.ChangeSet.objects.exists()


def test_scope_changes_before_execution_never_expand_the_frozen_set(book,admin_user,monkeypatch):
    rev,ordered=many(book,admin_user,monkeypatch,31)
    run=jobs.reconcile(rev)
    newcomer=page(direct(create_anchor(rev,[dict(page_number=1,start=0,end=6)])))
    ws.sync_dependencies(newcomer)
    with pytest.raises(ValidationError,match="范围已改变"):
        list(jobs.target_groups(run))
