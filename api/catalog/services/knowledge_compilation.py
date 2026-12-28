"""Incremental source subscriptions and interactive-agent stage receipts.

Provider and agent execution share the same immutable inputs, chapter cache,
validators and ChangeSet writer. Agent work is explicit, never a fake Provider.
"""
import json
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid5
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from catalog import models as m
from catalog.services.knowledge_core import require_editor, page_content, page_metadata
from catalog.services.knowledge_sources import current_structure, digest, require_revision_access


class AgentStagePending(Exception):
    pass


def run_configuration(run):
    from catalog.services.intelligence_provider import configuration
    if run.execution_mode == "provider":
        return configuration(run.profile_key)
    return SimpleNamespace(enabled=True, provider="interactive_agent", model="session_unspecified",
        profile_key="interactive-agent", base_url="", reasoning="", capability="curation_reasoning",
        max_input_chars=20000, max_output_tokens=4096, temperature=0, timeout=300)


def affected_pages(revision, subscription=None):
    revisions = m.DocumentRevision.objects.filter(asset__edition_id=revision.asset.edition_id).values("pk")
    from catalog.services.knowledge_workspace import general_work_links
    work = revision.asset.edition.work_id
    links = m.KnowledgeBlockDependency.objects
    general = general_work_links(links.filter(source_id=work)).values("page_id")
    related = links.filter(source_type="document_revision", source_id__in=revisions).values("page_id")
    scope = Q(pk__in=related) | Q(pk__in=general) | Q(work_id=work, dependencies__isnull=True)
    if subscription:
        scope |= Q(compilation_sources=subscription)
    pages = set(m.KnowledgePage.objects.filter(scope).values_list("pk", flat=True))
    frontier = pages
    while frontier:
        links = m.KnowledgeBlockDependency.objects.filter(
            source_type="knowledge_page", source_id__in=frontier, stale=True)
        frontier = set(links.values_list("page_id", flat=True)) - pages
        pages.update(frontier)
    return m.KnowledgePage.objects.filter(pk__in=pages).order_by("pk")


def wiki_context(page, blocks):
    """Preserve editorial originals. Only eligible blocks may enter a model packet."""
    from catalog.services.editorial_blocks import block_references
    from catalog.services.knowledge_workspace import block_dependency_state, reference_sources
    from collections import defaultdict
    indexed = defaultdict(set)
    for block_id, kind, key in page.dependencies.values_list("block_id", "source_type", "source_id"):
        indexed[str(block_id)].add((kind, key))
    included, omitted = [], []
    for block in blocks:
        key = str(block["id"])
        refs = [ref for ref in block_references(block)
                if ref["type"] in {"assertion", "anchor", "knowledge_page", "span"}]
        expected = [set(reference_sources(ref)) for ref in refs]
        missing = any(not links or not links <= indexed[key] for links in expected)
        if missing or (indexed[key] and not block_dependency_state(page, key)["eligible"]):
            omitted.append(key)
        else:
            included.append(block)
    return included, omitted


def check_wiki_packet(packet):
    """Recheck before dispatch and before accepting any answer, including cache hits."""
    from collections import defaultdict
    expected = defaultdict(list)
    for row in packet["existing_blocks"]:
        expected[row["page_id"]].append(row["block"])
    for page_id, requested in expected.items():
        page = m.KnowledgePage.objects.filter(pk=page_id).first()
        if page:
            ids = {block["id"] for block in requested}
            current = [block for block in page_content(page)[0] if block["id"] in ids]
            if requested == current and not wiki_context(page, current)[1]:
                continue
        raise ValidationError("编纂引用的段落或依据已变化，请按当前来源重新编纂。")


BATCH_SIZE = 30


def _target_batches(versions):
    """Internal receipt only. Client-supplied targets keep their original limit."""
    return {"size": BATCH_SIZE, "count": len(versions),
            "ids": digest([key for key, _ in versions]),
            "groups": [digest(versions[i:i+BATCH_SIZE]) for i in range(0, len(versions), BATCH_SIZE)]}


def _batch_scope(run):
    receipt = run.scope["wiki_target_batches"]
    subscription = m.KnowledgeCompilation.objects.filter(
        pk=run.scope["compilation_id"], enabled=True, latest_run=run,
        edition_id=run.edition_id).first()
    if not subscription:
        raise ValidationError("编纂任务已过期。")
    ids = [str(pk) for pk in affected_pages(run.document_revision, subscription).values_list("pk", flat=True)]
    if (receipt["size"] != BATCH_SIZE or len(ids) != receipt["count"] or digest(ids) != receipt["ids"]
            or len(receipt["groups"]) != (len(ids)+BATCH_SIZE-1)//BATCH_SIZE):
        raise ValidationError("需要更新的知识页范围已改变，请重新核对任务。")
    return ids


def target_groups(run):
    """Read one group at a time and check its exact membership and editorial versions."""
    if "wiki_target_batches" not in run.scope:
        yield list(m.KnowledgePage.objects.filter(pk__in=run.scope.get("target_page_ids", [])).order_by("pk"))
        return
    ids = _batch_scope(run)
    yield from _checked_groups(ids, run.scope["wiki_target_batches"])


def _checked_groups(ids, receipt):
    for i, expected in enumerate(receipt["groups"]):
        keys = ids[i*BATCH_SIZE:(i+1)*BATCH_SIZE]
        pages = list(m.KnowledgePage.objects.filter(pk__in=keys).order_by("pk"))
        if digest([(str(p.pk), _page_version(p)) for p in pages]) != expected:
            raise ValidationError("编纂目标或依据已变化，请保留已处理回执并重新接续。")
        yield pages


def check_target_batches(run):
    if "wiki_target_batches" in run.scope:
        for _ in target_groups(run):
            pass


def check_queued_context(artifact):
    """Recheck queued material at handoff and on completion, including late replies."""
    from catalog.services.intelligence import _guard
    run = artifact.run
    if run.scope.get("compilation_id"):
        _guard(run)
    if artifact.stage == 6 and artifact.unit.startswith("page:"):
        check_wiki_packet(artifact.input_manifest)
        if "wiki_target_batches" in run.scope:
            _batch_scope(run)


def _page_version(page):
    blocks = page_content(page)[0]
    _, omitted = wiki_context(page, blocks)
    dependencies = [(str(block), kind, str(key), fingerprint, stale)
        for block, kind, key, fingerprint, stale in page.dependencies.order_by(
            "block_id", "source_type", "source_id").values_list(
            "block_id", "source_type", "source_id", "source_hash", "stale")]
    return digest({"blocks":blocks, "metadata":page_metadata(page, draft=True),
                   "dependencies":dependencies, "omitted":omitted})


@transaction.atomic
def configure(revision, actor, *, enabled=True, scope=None, profile_key="", execution_mode="provider", target_page_ids=()):
    require_editor(actor)
    require_revision_access(revision, actor, editorial=True)
    if execution_mode not in {"provider", "agent"} or type(enabled) is not bool:
        raise ValidationError("编纂执行方式或启用状态无效。")
    from catalog.services.intelligence import validate_scope
    scope = validate_scope(revision, scope)
    if not isinstance(target_page_ids, (list, tuple)) or len(target_page_ids) > 30:
        raise ValidationError("每部文献最多指定30个专题或知识页。")
    from catalog.services.intelligence_changes import uuid_value
    ids = {uuid_value(key) for key in target_page_ids}
    pages = list(m.KnowledgePage.objects.filter(pk__in=ids))
    if len(pages) != len(ids):
        raise ValidationError("目标知识页不存在。")
    subscription, _ = m.KnowledgeCompilation.objects.select_for_update().get_or_create(
        edition=revision.asset.edition, defaults={"updated_by":actor})
    subscription.enabled, subscription.scope = enabled, scope
    subscription.profile_key, subscription.execution_mode = profile_key, execution_mode
    subscription.updated_by = actor
    subscription.next_refresh_at, subscription.refresh_failures = None, 0
    subscription.save()
    subscription.target_pages.set(pages)
    if enabled:
        reconcile(revision, subscription=subscription)
    elif subscription.latest_run_id:
        from catalog.services.intelligence import control_run
        if subscription.latest_run.status not in {"succeeded", "empty", "partial", "canceled"}:
            control_run(subscription.latest_run_id, actor, "cancel")
    subscription.refresh_from_db()
    return subscription


def request_page_refresh(page_ids, *, edited=False):
    from django.db.models import Exists, OuterRef
    from catalog.services.knowledge_workspace import general_work_links
    links = m.KnowledgeBlockDependency.objects.filter(page_id__in=page_ids)
    if not edited and links.filter(stale=True).exists():
        # A human edit can concern the whole page. A source withdrawal concerns
        # only the blocks with broken dependencies, not every neighbour.
        touched = m.KnowledgeBlockDependency.objects.filter(
            page_id=OuterRef("page_id"), block_id=OuterRef("block_id"), stale=True)
        links = links.filter(Exists(touched))
    works = general_work_links(links).values("source_id")
    own_works = m.KnowledgePage.objects.filter(pk__in=page_ids, work__isnull=False,
                                               dependencies__isnull=True).values("work_id")
    revisions = links.filter(source_type="document_revision").values("source_id")
    editions = m.DocumentRevision.objects.filter(pk__in=revisions).values("asset__edition_id")
    rows = m.KnowledgeCompilation.objects.filter(enabled=True).filter(
        Q(target_pages__in=page_ids) | Q(edition_id__in=editions)
        | Q(edition__work_id__in=works) | Q(edition__work_id__in=own_works)).distinct()
    ids = list(rows.values_list("pk", flat=True))
    if not ids:
        return
    m.KnowledgeCompilation.objects.filter(pk__in=ids).update(pending_refresh=True, next_refresh_at=None, refresh_failures=0)
    def dispatch():
        from catalog.intelligence_tasks import refresh_compilations
        try:
            refresh_compilations.apply_async(queue="intelligence")
        except Exception:
            # The durable flag is drained by the existing beat/queue machinery.
            m.KnowledgeCompilation.objects.filter(pk__in=ids).update(last_error={
                "code":"queue_unavailable", "message":"更新已记录，等待执行队列恢复。"})
    transaction.on_commit(dispatch)


def reconcile_pending():
    from catalog.services.knowledge_automation import (
        recover_interrupted_runs, recover_new_sources, resume_configured_sources, resume_resource_waiters,
    )
    recover_interrupted_runs()
    recover_new_sources()
    resume_configured_sources()
    resume_resource_waiters()
    due = Q(next_refresh_at__isnull=True) | Q(next_refresh_at__lte=timezone.now())
    ids = list(m.KnowledgeCompilation.objects.filter(due, enabled=True, pending_refresh=True).order_by("updated_at", "pk").values_list("pk", flat=True)[:30])
    for key in ids:
        try:
            with transaction.atomic():
                # Overlapping beat/delivery recovery must not wait behind a
                # source already being edited or reconciled by another worker.
                subscription = m.KnowledgeCompilation.objects.select_for_update(skip_locked=True).filter(pk=key).first()
                if (not subscription or not subscription.enabled or not subscription.pending_refresh
                        or subscription.next_refresh_at and subscription.next_refresh_at > timezone.now()):
                    continue
                revision = subscription.latest_run.document_revision if subscription.latest_run_id else subscription.edition.active_catalog_revision.document_revision
                published = subscription.edition.active_catalog_revision
                if (published and published.document_revision_id and published.document_revision.asset_id != revision.asset_id
                        and published.document_revision.created_at > revision.created_at):
                    revision = published.document_revision
                revision = m.DocumentRevision.objects.filter(asset=revision.asset, is_active=True).first() or revision
                from catalog.services.knowledge_workspace import _unavailable_revisions
                if _unavailable_revisions(m.DocumentRevision.objects.filter(pk=revision.pk)).exists():
                    raise ValidationError("原文已退出当前馆藏，自动接续暂停。")
                reconcile(revision, retry=True)
                m.KnowledgeCompilation.objects.filter(pk=key).update(pending_refresh=False, last_error={},
                    next_refresh_at=None, refresh_failures=0, updated_at=timezone.now())
        except Exception as exc:
            failures = min(10, m.KnowledgeCompilation.objects.get(pk=key).refresh_failures + 1)
            m.KnowledgeCompilation.objects.filter(pk=key).update(last_error={
                "code":type(exc).__name__, "message":"编纂接续失败，原产物保留；将在退避后重试，其他来源继续处理。"},
                refresh_failures=failures, next_refresh_at=timezone.now()+timedelta(seconds=min(3600, 60*2**(failures-1))),
                updated_at=timezone.now())


@transaction.atomic
def reconcile(revision, *, subscription=None, retry=False):
    from catalog.services.intelligence import create_run, control_run, SOURCE_SELECTION_VERSION
    from catalog.services.intelligence_provider import identity, configuration
    subscription = m.KnowledgeCompilation.objects.select_for_update(of=("self",)).filter(
        edition_id=revision.asset.edition_id, enabled=True).select_related("updated_by", "latest_run").first()
    if not subscription:
        return None
    require_editor(subscription.updated_by)
    require_revision_access(revision, subscription.updated_by, editorial=True)
    structure = current_structure(revision, prepare=True)
    targets = affected_pages(revision, subscription).iterator(chunk_size=BATCH_SIZE)
    # Page edits affect compilation, not chapter analysis. Input hashes for each
    # chapter and Wiki block remain independent within the shared run cache.
    page_versions = [(str(p.pk), _page_version(p)) for p in targets]
    config = configuration(subscription.profile_key) if subscription.execution_mode == "provider" else None
    key = digest([str(revision.pk), structure.input_hash, SOURCE_SELECTION_VERSION, subscription.scope, page_versions,
        subscription.execution_mode, identity(config) if config else "interactive-agent-v1"])
    previous = subscription.latest_run
    if previous and subscription.requested_hash == key:
        if retry and previous.status in {"failed", "waiting_configuration", "waiting_resource", "waiting_executor", "canceled"}:
            control_run(previous.pk, subscription.updated_by, "resume")
        return previous
    if previous and previous.status not in {"succeeded", "partial", "empty", "canceled", "failed"}:
        control_run(previous.pk, subscription.updated_by, "cancel")
    plan = _target_batches(page_versions) if len(page_versions) > BATCH_SIZE else None
    ids = ([str(pk) for pk in subscription.target_pages.order_by("pk").values_list("pk", flat=True)]
           if plan else [pk for pk, _ in page_versions])
    scope = {**subscription.scope, "target_page_ids":ids, "compilation_id":str(subscription.pk)}
    # Returning to an earlier state after withdrawal is a new review, not an
    # instruction to silently reuse a completed or cancelled request.
    request = uuid5(subscription.pk, f"{previous.pk}:{key}" if previous else key)
    run = create_run(revision, subscription.updated_by, request_id=request, scope=scope,
        profile_key=subscription.profile_key, execution_mode=subscription.execution_mode, wiki_target_batches=plan)
    subscription.latest_run, subscription.requested_hash = run, key
    subscription.save(update_fields=["latest_run", "requested_hash", "updated_at"])
    return run


def queue_agent_stage(run, stage, unit, data, prompt, schema, config, key, lease):
    from catalog.services.intelligence import _guard
    from catalog.services.intelligence_provider import identity, PROMPT_VERSION, artifact_version
    with transaction.atomic():
        _guard(run, lease, lock=True)
        m.CurationArtifact.objects.update_or_create(run=run, stage=stage, unit=unit, defaults={
            "cache_key":key, "schema_version":artifact_version(stage, unit), "status":"waiting_agent",
            "input_manifest":data, "output":{}, "output_hash":"", "model_identity":identity(config),
            "execution_request":{"prompt":prompt, "schema":schema, "run_version":run.version},
            "usage":{"model_calls":0, "agent_responses":0}})
        m.CurationRun.objects.filter(pk=run.pk, version=run.version).update(status="waiting_agent", stage=stage,
            error={"code":"waiting_agent", "message":"原文窗口已准备，等待本次代理提交编纂结果；未调用配置中的模型。"})
    raise AgentStagePending()


def agent_packet(artifact, actor):
    require_editor(actor)
    run = artifact.run
    require_revision_access(run.document_revision, actor, editorial=True)
    if (run.execution_mode != "agent" or run.status == "canceled"
            or artifact.status != "waiting_agent"
            or artifact.execution_request.get("run_version") != run.version):
        raise ValidationError("此编纂窗口已失效。")
    check_queued_context(artifact)
    return {"artifact_id":str(artifact.pk), "run_id":str(run.pk), "run_version":run.version,
        "input_hash":artifact.cache_key, "stage":artifact.stage, "unit":artifact.unit,
        "prompt":artifact.execution_request["prompt"], "schema":artifact.execution_request["schema"],
        "input":artifact.input_manifest, "status":artifact.status}


@transaction.atomic
def submit_agent_result(artifact_id, actor, *, input_hash, run_version, output, executor_label):
    require_editor(actor)
    original = m.CurationArtifact.objects.get(pk=artifact_id)
    run = m.CurationRun.objects.select_for_update().get(pk=original.run_id)
    artifact = m.CurationArtifact.objects.select_for_update().get(pk=artifact_id)
    require_revision_access(run.document_revision, actor, editorial=True)
    if (run.execution_mode != "agent" or input_hash != artifact.cache_key
            or run_version != artifact.execution_request.get("run_version")):
        raise ValidationError("结果不属于此窗口和版本。")
    if artifact.status in {"succeeded", "empty"}:
        if artifact.output_hash != digest(output):
            raise ValidationError("此窗口已有不同的完成回执。")
        return artifact
    agent_packet(artifact, actor)
    structure = current_structure(run.document_revision)
    if not structure or structure.pk != run.structure_id:
        raise ValidationError("原文结构已更新，旧窗口不能提交。")
    if artifact.status != "waiting_agent" or not isinstance(executor_label, str) or not executor_label.strip() or len(executor_label) > 160:
        raise ValidationError("窗口状态或代理执行标识无效。")
    if len(json.dumps(output, ensure_ascii=False).encode("utf-8")) > 100000:
        raise ValidationError("单窗口产物过大。")
    from ingestion.services.ai_client import _validate_schema, AIInvalidOutput
    from catalog.services.intelligence_remote import validate_result
    try:
        _validate_schema(output, artifact.execution_request["schema"])
    except AIInvalidOutput as exc:
        raise ValidationError(str(exc)) from exc
    validate_result(artifact, output)
    artifact.output, artifact.output_hash = output, digest(output)
    artifact.status = "empty" if artifact.stage == 2 and not output.get("entities") and not output.get("assertions") else "succeeded"
    artifact.executor_id = executor_label.strip()
    artifact.model_identity = {**artifact.model_identity, "executor_label":executor_label.strip()}
    artifact.usage = {"model_calls":0, "agent_responses":1, "tokens":None, "cost":None}
    artifact.error = {}
    artifact.save()
    run.version += 1
    run.status, run.error = "waiting", {}
    run.save(update_fields=["version", "status", "error", "updated_at"])
    from catalog.services.intelligence import schedule
    schedule(run)
    return artifact


def compilation_data(subscription, actor):
    require_editor(actor)
    run = subscription.latest_run
    if run:
        require_revision_access(run.document_revision, actor, editorial=True)
    waiting = run.artifacts.filter(status="waiting_agent").order_by("stage", "created_at").first() if run else None
    changeset = m.ChangeSet.objects.filter(run=run).first() if run else None
    coverage = {key:value for key,value in run.coverage.items() if key not in {"included_nodes", "excluded_pages"}} if run else {}
    if run:
        start, end = run.scope.get("start", 1), run.scope.get("end", run.document_revision.asset.page_count)
        coverage["missing_text_pages"] = [p for p in coverage.get("missing_text_pages", []) if start <= p <= end]
    return {"id":str(subscription.pk), "edition_id":str(subscription.edition_id),
        "work_id":str(subscription.edition.work_id), "title":subscription.edition.work.title,
        "enabled":subscription.enabled, "execution_mode":subscription.execution_mode,
        "pending_refresh":subscription.pending_refresh, "refresh_error":subscription.last_error,
        "next_refresh_at":subscription.next_refresh_at, "refresh_failures":subscription.refresh_failures,
        "scope":subscription.scope, "profile_key":subscription.profile_key,
        "target_page_ids":[str(key) for key in subscription.target_pages.values_list("pk", flat=True)],
        "run_id":str(run.pk) if run else None, "status":run.status if run else "waiting",
        "plan_version":run.plan_version if run else None,
        "stage":run.stage if run else 1,
        "coverage":coverage,
        "excluded_page_count":len(run.coverage.get("excluded_pages", [])) if run else 0, "error":run.error if run else {},
        "waiting_artifact_id":str(waiting.pk) if waiting else None,
        "changeset_id":str(changeset.pk) if changeset else None,
        "updated_at":subscription.updated_at}
