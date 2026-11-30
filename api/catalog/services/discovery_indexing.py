"""Resumable, revision-guarded projection jobs using the existing job ledger."""
from __future__ import annotations

from datetime import timedelta
from contextlib import contextmanager
import logging
import math
import json
import threading
import time
from uuid import UUID, uuid4, uuid5

import httpx
from django.conf import settings
from django.db import connection, transaction
from django.db.models import Exists, F, OuterRef, Q, Subquery
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from catalog.discovery_index_models import DiscoveryDocument, DiscoverySourceState
from catalog.models import SemanticIndexVersion
from catalog.services.discovery_inference import chunk_text, embed_texts, inference_health, DiscoveryInferenceError
from catalog.services.discovery_projection import meili, active_generation, DiscoveryIndexError
from catalog.services.discovery_sources import SOURCE_TYPES, edition_revision, fingerprint, get_source, iter_source_headers, source_queryset, source_units
from catalog.services.contribution_projection import contribution_projection
from ingestion.models import AuditEvent, ProcessingJob

logger = logging.getLogger(__name__)
JOB_TYPE = "discovery_index"
OPEN = ("pending", "running")
RUNNING_STALLED_SECONDS = 15 * 60
QUEUED_STALLED_SECONDS = 60 * 60
_LOCAL_LOCK = threading.RLock()


@contextmanager
def index_writer():
    """One writer across workers, redelivery and reconciliation.

    PostgreSQL releases the session advisory lock if a worker dies. Do not hold
    a database transaction across model or Meilisearch calls. The local lock is
    only for non-PostgreSQL development environments.
    """
    acquired = False
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(%s, %s)", [308, 1701])
            acquired = bool(cursor.fetchone()[0])
    else:
        acquired = _LOCAL_LOCK.acquire(blocking=False)
    try:
        yield acquired
    finally:
        if acquired:
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_advisory_unlock(%s, %s)", [308, 1701])
            else:
                _LOCAL_LOCK.release()


def _guard_job(job, **updates):
    """Every delayed completion/checkpoint uses the claimed task identity."""
    updates["updated_at"] = timezone.now()
    changed = ProcessingJob.objects.filter(pk=job.pk, task_id=job.task_id, status="running").update(**updates)
    if not changed:
        raise DiscoveryIndexError("superseded", "任务已被更新，旧任务不再写回。")
    for key, value in updates.items():
        setattr(job, key, value)


def enabled():
    return bool(getattr(settings, "DISCOVERY_ENABLED", False))


def wait_index_task(payload, timeout=300):
    task_id = payload.get("taskUid")
    if task_id is None:
        raise DiscoveryIndexError("missing_task", "索引服务未返回可核对的写入任务。")
    deadline = time.monotonic() + timeout
    # Short cooperative waits still need another poll after the initial
    # enqueued response; sleeping for their whole budget guarantees a timeout.
    poll_interval = min(.1 if timeout <= 5 else 1.0, max(.01, timeout / 10))
    while time.monotonic() < deadline:
        try:
            result = meili("GET", f"/tasks/{task_id}", timeout=min(10, max(.001, deadline - time.monotonic())))
        except DiscoveryIndexError as exc:
            cause = exc.__cause__
            if not (isinstance(cause, httpx.ReadTimeout) or
                    isinstance(cause, httpx.HTTPStatusError) and cause.response.status_code == 408):
                raise
            # The accepted task may still complete. Poll its identity without
            # submitting another write or spending a source retry.
            time.sleep(min(poll_interval, max(0, deadline - time.monotonic())))
            continue
        if result.get("status") == "succeeded":
            return result
        if result.get("status") in {"failed", "canceled"}:
            raise DiscoveryIndexError("write_failed", "索引写入失败，原有效版本仍保留。")
        time.sleep(min(poll_interval, max(0, deadline - time.monotonic())))
    raise DiscoveryIndexError("write_timeout", "索引写入尚未完成，请在处理中心重试。")


def ensure_index(generation, *, extra_filterable=(), persist_configuration=True):
    # Index creation is idempotent. The unique name never addresses an old index.
    try:
        meili("GET", f"/indexes/{generation.uid}")
    except DiscoveryIndexError as exc:
        if exc.code != "index_missing":
            raise
        wait_index_task(meili("POST", "/indexes", {"uid": generation.uid, "primaryKey": "id"}))
    scope_fields = ["body_text", "notes_text", "topics_text"] if generation.config_snapshot.get("scope_fields_version") == 1 else []
    desired = {"searchableAttributes": ["title", "aliases", "authors", "normalized_text", "context_text", *scope_fields],
        "displayedAttributes": ["*"],
        "filterableAttributes": ["id", "channel", "source_type", "source_id", "source_revision", "scope_token", "access_status", "input_hash", "language", *extra_filterable],
        "pagination": {"maxTotalHits": 10000},
        "embedders": {"discovery": {"source": "userProvided", "dimensions": int(generation.dimensions or 384)}}}
    wait_index_task(meili("PATCH", f"/indexes/{generation.uid}/settings", desired))
    if persist_configuration:
        generation.validation_details = {**(generation.validation_details or {}), "context_fields_version":1, "index_configured":True}
        generation.save(update_fields=["validation_details","updated_at"])


def _dispatch(job_id, task_id, *, countdown=0):
    from catalog.discovery_index_tasks import process_discovery_index_job
    try:
        process_discovery_index_job.apply_async(args=[str(job_id)], task_id=task_id,
            countdown=countdown,
            queue=getattr(settings, "DISCOVERY_INDEX_TASK_QUEUE", "discovery_index"))
    except Exception as exc:
        ProcessingJob.objects.filter(pk=job_id, task_id=task_id, status="pending").update(status="failed",
            error_code="queue_unavailable", error_kind="retryable", error_message="任务未能进入索引队列，请重试。",
            attempt=F("attempt") + 1, updated_at=timezone.now(), finished_at=timezone.now())
        logger.warning("Discovery index dispatch failed: %s", type(exc).__name__)


def _enqueue_job(job, *, countdown=0):
    task_id = str(uuid4())
    job.task_id, job.status = task_id, "pending"
    job.error_message, job.error_code, job.error_kind = "", "", ""
    job.started_at, job.finished_at = None, None
    job.save(update_fields=["task_id", "status", "error_message", "error_code", "error_kind", "started_at", "finished_at", "updated_at"])
    transaction.on_commit(lambda: _dispatch(job.pk, task_id, countdown=countdown))


def _reader_query_active():
    from catalog.discovery_models import DiscoverySearchSession
    from catalog.services.discovery_sessions import STALE_MINUTES
    now = timezone.now()
    active = Q()
    for status, minutes in STALE_MINUTES.items():
        active |= Q(status=status, updated_at__gt=now - timedelta(minutes=minutes))
    return DiscoverySearchSession.objects.filter(active, expires_at__gt=now).exists()


@transaction.atomic
def request_rebuild(actor=None, *, activate=True):
    if not enabled():
        raise DiscoveryIndexError("disabled", "本地检索服务尚未启用。")
    # A database row lock serializes admin double-clicks across API processes.
    from catalog.models import SiteSetting
    lock, _ = SiteSetting.objects.get_or_create(key="discovery_build_lock", defaults={"value": {}})
    SiteSetting.objects.select_for_update().get(pk=lock.pk)
    existing = ProcessingJob.objects.filter(job_type=JOB_TYPE, status__in=(*OPEN, "paused"), stats__action="build").first()
    if existing:
        return existing
    job = ProcessingJob.objects.create(job_type=JOB_TYPE, created_by=actor, engine="discovery-3.0.8",
                                       stats={"action": "build", "activate": activate})
    _enqueue_job(job)
    return job


@transaction.atomic
def retry_job(job_id, *, actor=None):
    job = ProcessingJob.objects.select_for_update().filter(pk=job_id, job_type=JOB_TYPE).first()
    if not job or job.status not in {"failed", "paused"}:
        raise DiscoveryIndexError("not_retryable", "该任务当前不能重试。")
    if job.stats.get("action") == "restore_projection":
        raise DiscoveryIndexError("maintenance_restore", "此任务是丢失索引的维护恢复，请使用相同 restore_missing_discovery_index 命令继续保留的批次游标。")
    before = {"status": job.status, "error_code": job.error_code, "error_message": job.error_message,
              "attempt": job.attempt, "active_unit": job.stats.get("active_unit"), "completed_units": job.stats.get("completed_units", 0)}
    # Retrying retains the same source/generation identity and successful chunks.
    job.attempt = 0
    if job.stats.get("action") == "source":
        generation = SemanticIndexVersion.discovery_objects.filter(pk=job.stats.get("generation_id"),
            status__in=["building", "ready", "active"]).first()
        header = get_source(job.stats["source_type"], job.stats["source_id"])[1]
        if not generation or not header or header["source_revision"] != job.stats["source_revision"]:
            raise DiscoveryIndexError("superseded", "该任务对应的资料已更新或版本已停用，请等待最新资料重新排队。")
    job.save(update_fields=["attempt"])
    _enqueue_job(job)
    if job.stats.get("action") == "source":
        # A retry is an active continuation of the same source identity. Keep
        # the historical failure on the ProcessingJob, but do not leave the
        # source-state panel showing a terminal error while this delivery is
        # pending or running.
        DiscoverySourceState.objects.filter(generation_id=job.stats.get("generation_id"),
            source_type=job.stats.get("source_type"), source_id=job.stats.get("source_id"),
            job_id=job.pk).update(error="", updated_at=timezone.now())
    AuditEvent.objects.create(actor=actor, action="discovery.retry_from_checkpoint", object_type="processing_job", object_id=str(job.pk),
        before=before, after={"status": job.status, "task_id": job.task_id})
    return job


def _prepare_generation(job):
    existing_id = job.stats.get("generation_id")
    if existing_id:
        return SemanticIndexVersion.discovery_objects.get(pk=existing_id)
    try:
        health = inference_health()
    except DiscoveryInferenceError:
        health = {}
    if health.get('backend')=='omlx-mlx-native':
        import hashlib
        manifest=health.get('manifest') or {}
        actual=hashlib.sha256(json.dumps({k:v for k,v in manifest.items() if k!='manifest_hash'},sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
        if manifest.get('contract_version')!='stl.mac-intelligence.v1' or actual!=health.get('manifest_hash') or actual!=manifest.get('manifest_hash'):
            raise DiscoveryIndexError('artifact_mismatch','原生模型清单校验失败。')
    models = health.get("models", {})
    embedding, reranker = models.get("embedding", {}), models.get("reranker", {})
    with transaction.atomic():
        current = ProcessingJob.objects.select_for_update().filter(pk=job.pk, task_id=job.task_id, status="running").first()
        if not current:
            raise DiscoveryIndexError("superseded", "建立任务已更新。")
        embedding_dimensions = int(embedding.get("dimensions") or getattr(settings, "DISCOVERY_EMBEDDING_DIMENSIONS", 384))
        if not 1 <= embedding_dimensions <= 4096:
            raise DiscoveryInferenceError("invalid_response", "向量模型维度不在允许范围内。")
        source_projection = job.stats.get("projection_version",2)
        if type(source_projection) is not int or source_projection not in {2,3}:
            raise DiscoveryIndexError("unsupported_projection","不支持的原文投影版本。")
        generation = SemanticIndexVersion.discovery_objects.create(index_family="discovery",
            uid="discovery_v308_" + uuid4().hex, provider=health.get("backend", "local_onnx_user_provided"),
            model_repo_id=embedding.get("model", "keyword-only"), model_revision=embedding.get("revision", "unconfigured"), dimensions=embedding_dimensions,
            pooling=health.get("pooling", "masked_mean_l2"),
            document_template=health.get("document_template", "passage: {title}\n{normalized_text}"),
            config_snapshot={"embedding_artifact": embedding.get("artifact_id", ""), "reranker_artifact": reranker.get("artifact_id", ""),
                "generation_artifact": models.get("generation",{}).get("artifact_id", ""),
                "pipeline": health.get("pipeline"), "normalization": health.get("normalization"), "context_fields_version":1,
                "native_manifest":health.get("manifest"),"native_manifest_hash":health.get("manifest_hash"),
                "document_input_version": 2 if health.get("document_input") == "raw_context_and_text" else 1,
                "model_chunking": health.get("document_input") == "raw_context_and_text",
                "source_projection_version":source_projection,
                "chunk_tokens": 320, "overlap_tokens": 40, "dimensions": embedding_dimensions, "scope_fields_version": 1,
                "activate": False if health.get("backend")=="omlx-mlx-native" else job.stats.get("activate", True)})
        _guard_job(job, stats={**job.stats, "generation_id": str(generation.pk)})
    return generation


def _with_current_structure(editions):
    from catalog.models import DocumentOutlineRevision, DocumentStructure
    active_outline = DocumentOutlineRevision.objects.filter(
        document_revision_id=OuterRef("document_revision_id"), is_active=True)
    structures = DocumentStructure.objects.filter(
        document_revision_id=OuterRef("active_catalog_revision__document_revision_id")
    ).filter(Q(outline_revision__is_active=True) | (Q(outline_revision__isnull=True) & ~Exists(active_outline)))
    return editions.annotate(current_structure_id=Subquery(structures.order_by("-created_at").values("pk")[:1]))


def schedule_sources(generation, *, max_queued=8, source_keys=None, cleanup=True):
    """Scan fingerprints only; heavy per-source work stays bounded in its queue."""
    if not SemanticIndexVersion.discovery_objects.filter(pk=generation.pk, status__in=["building", "ready", "active"]).exists():
        return 0
    checkpoint = None
    if source_keys is None:
        from catalog.services.retrieval.source_schedule import scan_window
        generation.refresh_from_db(fields=["status", "validation_details"])
        window = scan_window(generation)
        if window is not None:
            source_keys, checkpoint = window
    state_query = DiscoverySourceState.objects.filter(generation=generation)
    if source_keys is not None:
        selected = Q(pk__in=[])
        for kind, ids in source_keys.items():
            selected |= Q(source_type=kind, source_id__in=ids)
        state_query = state_query.filter(selected)
    current = set()
    slots = max(0, max_queued - ProcessingJob.objects.filter(job_type=JOB_TYPE, status__in=OPEN,
                    stats__action="source").count())
    pending = 0
    states = {(row.source_type, str(row.source_id)): row for row in
              state_query.select_related("job").iterator(chunk_size=200)}
    vector_pending={(kind,str(identity)) for kind,identity in DiscoveryDocument.objects.filter(
        generation=generation,keyword_ready=True,vector_ready=False).values_list('source_type','source_id').distinct()} \
        if generation.config_snapshot.get('native_manifest') and not getattr(settings, "DISCOVERY_INDEX_KEYWORD_ONLY", False) else set()
    # Small published knowledge records become ready without a corpus re-encode.
    for kind in (*SOURCE_TYPES[1:], "edition"):
        if source_keys is not None and not source_keys.get(kind):
            continue
        native_editions = kind == "edition" and generation.config_snapshot.get("native_manifest")
        if native_editions:
            editions = source_queryset(kind)
            if source_keys is not None:
                editions = editions.filter(pk__in=source_keys[kind])
            headers = iter_source_headers(kind, queryset=_with_current_structure(editions))
        elif source_keys is not None:
            headers = iter_source_headers(kind, queryset=source_queryset(kind).filter(pk__in=source_keys[kind]))
        else:
            headers = iter_source_headers(kind)
        for source, header in headers:
            current.add((kind, str(source.pk)))
            state = states.get((kind, str(source.pk)))
            if state is None:
                state, _ = DiscoverySourceState.objects.get_or_create(generation=generation, source_type=kind, source_id=source.pk)
                states[(kind, str(source.pk))] = state
            if native_editions and source.current_structure_id and state.job_id:
                job_structure = state.job.stats.get("structure_id")
                if (job_structure or state.job.status == "succeeded") and job_structure != str(source.current_structure_id):
                    pending += 1
                    if slots:
                        request_source_reindex(source.active_catalog_revision.document_revision, generation=generation)
                        slots -= 1
                    continue
            if (state.source_revision == header["source_revision"] and state.indexed_at and not state.error
                    and state.completed_count == state.expected_count
                    and (kind,str(source.pk)) not in vector_pending):
                continue
            pending += 1
            # A manually requested logical update owns this source until it
            # finishes. The older fingerprint coordinator must not displace it.
            if state and state.job_id and ProcessingJob.objects.filter(pk=state.job_id, status__in=OPEN,
                    stats__source_revision=header["source_revision"]).exists():
                continue
            key = fingerprint([str(generation.pk), kind, str(source.pk), header["source_revision"]])
            job = ProcessingJob.objects.filter(pk=state.job_id,
                stats__source_revision=header["source_revision"]).first() if state and state.job_id else None
            if job is None:
                job = ProcessingJob.objects.filter(idempotency_key="discovery:" + key).first()
            if job and job.status in OPEN:
                continue
            if job and job.status == "failed" and job.error_kind == "manual_intervention":
                continue
            if (job and job.status == "failed" and job.finished_at and
                    job.finished_at + timedelta(seconds=min(1800, 60 * (2 ** job.attempt))) > timezone.now()):
                continue
            restored = bool(job and job.status == "canceled" and job.error_code == "superseded"
                            and job.stats.get("action") == "source")
            if not slots and job is None and source_keys is not None and not cleanup:
                # Keep a durable admission marker for this new publication.
                # Historical ProcessingJobs retain their own outcome/diagnostic.
                DiscoverySourceState.objects.filter(pk=state.pk, job_id=state.job_id).update(
                    job=None, indexed_at=None, updated_at=timezone.now())
            if not slots or (job and not restored and (job.attempt >= job.max_attempts or job.status == "canceled")):
                continue
            with transaction.atomic():
                if not SemanticIndexVersion.discovery_objects.select_for_update().filter(
                        pk=generation.pk, status__in=["building", "ready", "active"]).exists():
                    return pending
                if job is None:
                    job, _ = ProcessingJob.objects.get_or_create(idempotency_key="discovery:" + key,
                        defaults={"job_type": JOB_TYPE, "edition_id": source.pk if kind == "edition" else None,
                            "asset_id": header.get("asset_id"), "engine": "discovery-3.0.8",
                            "stats": {"action": "source", "generation_id": str(generation.pk), "source_type": kind,
                                      "source_id": str(source.pk), "source_revision": header["source_revision"]}})
                job = ProcessingJob.objects.select_for_update().get(pk=job.pk)
                if job.status in OPEN and job.task_id:
                    continue
                restored = (job.status == "canceled" and job.error_code == "superseded"
                            and job.stats.get("action") == "source")
                if job.status == "canceled" and not restored:
                    continue
                if job.status == "succeeded" or restored:
                    fresh = get_source(kind, source.pk)[1]
                    if (not fresh or fresh["source_revision"] != header["source_revision"]
                            or job.stats.get("generation_id") != str(generation.pk)
                            or job.stats.get("source_type") != kind
                            or job.stats.get("source_id") != str(source.pk)
                            or job.stats.get("source_revision") != header["source_revision"]):
                        continue
                    # Withdrawal can delete derived rows while their old unit
                    # checkpoint survives. Replay units, retaining existing ready
                    # chunks via _write_chunk's idempotent completion check.
                    job.attempt = 0
                    job.stats = {**job.stats, "completed_units": 0}
                    job.stats.pop("semantic_waiting", None)
                    job.save(update_fields=["attempt", "stats"])
                _enqueue_job(job)
                state.job = job
                state.save(update_fields=["job", "updated_at"])
            slots -= 1
    # Withdrawals disappear at the read boundary immediately. Remove only this
    # generation's derived documents after Meilisearch confirms deletion.
    for state in states.values():
        if not cleanup:
            break
        if (state.source_type, str(state.source_id)) in current:
            continue
        # Read-time source validation already hides withdrawals. Their physical
        # vector cleanup can wait while an interactive question is running.
        if _reader_query_active():
            return pending  # Retry this bounded window after the reader finishes.
        remove_source(generation, state.source_type, state.source_id)
        state.delete()
    if checkpoint is not None:
        with transaction.atomic():
            current_generation = SemanticIndexVersion.discovery_objects.select_for_update().get(pk=generation.pk)
            if current_generation.status == "active":
                current_generation.validation_details = {**current_generation.validation_details, "source_scan": checkpoint}
                current_generation.save(update_fields=["validation_details", "updated_at"])
    return pending


def remove_source(generation, kind, source_id, *, keep_revision=None):
    docs = DiscoveryDocument.objects.filter(generation=generation, source_type=kind, source_id=source_id)
    if keep_revision:
        docs = docs.exclude(source_revision=keep_revision)
    filters = [f"source_type = {json.dumps(kind)}", f"source_id = {json.dumps(str(source_id))}"]
    if keep_revision:
        filters.append(f"source_revision != {json.dumps(keep_revision)}")
    if getattr(settings, "STL_DEEP_RETRIEVAL_ENABLED", False):
        from catalog.services.retrieval.deep_index import remove_source as remove_deep_source
        remove_deep_source([*filters, f"baseline_generation = {json.dumps(str(generation.pk))}"])
    while True:
        # The canonical row may already have cascaded its SQL projections.
        # Enumerate the external source too, so orphaned Meili IDs cannot block
        # count verification or survive a deletion indefinitely.
        result = meili("POST", f"/indexes/{generation.uid}/search", {"q": "", "filter": filters,
            "limit": 200, "attributesToRetrieve": ["id"]})
        ids = [str(row["id"]) for row in result.get("hits", [])]
        if not ids:
            docs.delete()
            break
        wait_index_task(meili("POST", f"/indexes/{generation.uid}/documents/delete-batch", ids))
        DiscoveryDocument.objects.filter(pk__in=ids).delete()


def _is_current(job, generation, header):
    generation_current = SemanticIndexVersion.discovery_objects.filter(
        pk=generation.pk, status__in=["building", "ready", "active"])
    owner_current = DiscoverySourceState.objects.filter(generation=generation, source_type=job.stats["source_type"],
        source_id=job.stats["source_id"], job_id=job.pk)
    job_current = ProcessingJob.objects.filter(Exists(generation_current), Exists(owner_current),
        pk=job.pk, task_id=job.task_id, status="running")
    if job.stats["source_type"] == "edition":
        # Check ownership and publication in one statement, on every guard
        # invocation. No cached permission/revision survives between chunks.
        row = source_queryset("edition").filter(Exists(job_current), pk=job.stats["source_id"]).order_by("pk").values_list(
            "active_catalog_revision_id", "active_catalog_revision__document_revision_id",
            "active_catalog_revision__document_revision__text_checksum", "active_catalog_revision__reader_asset__access_status").first()
        return bool(row and edition_revision(*row) == header["source_revision"])
    if not job_current.exists():
        return False
    fresh = get_source(job.stats["source_type"], job.stats["source_id"])[1]
    return bool(fresh and fresh["source_revision"] == header["source_revision"])


def raw_keyword_slices(text, title=""):
    """Raw code-point windows, independent of model/tokenizer availability."""
    for start in range(0, len(text), 200):
        end = min(len(text), start + 240)
        raw = text[start:end]
        if raw.strip():
            yield {"start": start, "end": end, "text": raw, "normalized_text": raw,
                "embedding_text": f"passage: {title}\n{raw}", "token_count": 0,
                "quality_flags": ["raw_codepoint_window", "token_count_unknown"]}
        if end == len(text):
            break


def _commit_keyword_batch(job, generation, header, batch):
    if not batch:
        return
    if not _is_current(job, generation, header):
        raise DiscoveryIndexError("superseded", "来源已变化，停止旧批次写入。")
    task = meili("POST", f"/indexes/{generation.uid}/documents", batch)
    if task.get("taskUid") is None:
        raise DiscoveryIndexError("missing_task", "索引服务未返回可核对的写入任务。")
    # A slow Meilisearch task outlives the worker slice. Persist its receipt so
    # the next delivery checks that task instead of resubmitting the same batch.
    _guard_job(job, stats={**job.stats, "keyword_write": {"task_uid": task["taskUid"],
        "documents": {row["id"]: row["input_hash"] for row in batch}}})
    _finish_keyword_write(job, generation, header)
    batch.clear()


def _finish_keyword_write(job, generation, header):
    pending = job.stats.get("keyword_write")
    if not pending:
        return
    if not _is_current(job, generation, header):
        raise DiscoveryIndexError("superseded", "来源已变化，不再接收旧索引回执。")
    try:
        wait_index_task({"taskUid": pending["task_uid"]}, timeout=min(5, max(1, settings.DISCOVERY_INDEX_SLICE_SECONDS // 4)))
    except DiscoveryIndexError as exc:
        if exc.code == "write_failed":
            # Retain the failed receipt for diagnostics; an explicit retry may
            # submit a new task. A timeout keeps the pending receipt unchanged.
            _guard_job(job, stats={**{k:v for k,v in job.stats.items() if k != "keyword_write"},
                "last_keyword_write": {**pending, "status": "failed"}})
        raise
    with transaction.atomic():
        ProcessingJob.objects.select_for_update().get(pk=job.pk)
        if not _is_current(job, generation, header):
            raise DiscoveryIndexError("superseded", "来源已变化，旧批次不标记就绪。")
        docs = DiscoveryDocument.objects.filter(pk__in=pending["documents"], generation=generation,
            source_type=header["source_type"], source_id=header["source_id"], source_revision=header["source_revision"])
        if {str(key):value for key,value in docs.values_list("pk", "input_hash")} != pending["documents"]:
            raise DiscoveryIndexError("superseded", "索引回执与当前原文批次不一致，不标记就绪。")
        docs.update(keyword_ready=True, indexed_at=timezone.now())
        _guard_job(job, stats={**{k:v for k,v in job.stats.items() if k != "keyword_write"},
            "last_keyword_write": {"task_uid": pending["task_uid"], "status": "succeeded", "count": len(pending["documents"])}})


def _valid_cached_vector(raw, dimensions):
    if isinstance(raw, dict):
        raw = (raw.get("embeddings") or [None])[0]
    if (isinstance(raw,list) and len(raw)==dimensions
            and all(type(v) in {int,float} and math.isfinite(v) for v in raw)
            and .995 < sum(v*v for v in raw) < 1.005):
        return raw
    return None


def _retire_obsolete_windows(generation, obsolete, current):
    # A restored external index may still contain a window whose SQL readiness
    # was cleared before recovery. Visit each obsolete identity exactly once.
    after = None
    while True:
        batch = obsolete if after is None else obsolete.filter(pk__gt=after)
        ids = list(batch.order_by("pk").values_list("pk", flat=True)[:200])
        if not ids:
            return
        if not current():
            raise DiscoveryIndexError("superseded", "来源已更新，停止旧片段清理。")
        wait_index_task(meili("POST", f"/indexes/{generation.uid}/documents/delete-batch", list(map(str, ids))))
        obsolete.filter(pk__in=ids).update(keyword_ready=False, vector_ready=False)
        after = ids[-1]


def _cached_native_vectors(generation, batch):
    """Reuse acknowledged vectors for byte-identical input and model artifacts."""
    hashes = {doc.input_hash for doc,_ in batch}
    previous = DiscoveryDocument.objects.filter(input_hash__in=hashes,vector_ready=True,
        generation__dimensions=generation.dimensions,
        generation__config_snapshot__embedding_artifact=generation.config_snapshot["embedding_artifact"]
        ).filter(Q(generation=generation) | Q(generation__status__in=["active", "ready", "retired"])
        ).select_related("generation").order_by("-indexed_at", "pk")[:len(hashes)*4]
    by_index,selected = {},set()
    for doc in previous:
        if doc.input_hash in selected:continue
        selected.add(doc.input_hash)
        by_index.setdefault(doc.generation.uid,{})[str(doc.pk)]=doc.input_hash
    cached = {}
    for uid,ids in by_index.items():
        try:
            saved = meili("POST",f"/indexes/{uid}/documents/fetch",{"ids":list(ids),"retrieveVectors":True})
        except DiscoveryIndexError as exc:
            logger.warning("Previous vector cache unavailable (%s); encode original inputs",exc.code)
            continue
        for row in saved.get("results",[]):
            vector = _valid_cached_vector(row.get("_vectors",{}).get("discovery"),int(generation.dimensions))
            expected = ids.get(str(row.get("id")))
            if expected and row.get("input_hash") == expected and vector is not None:
                cached[expected] = vector
    return cached


def _finish_semantic_write(job,generation,header):
    pending=job.stats.get('semantic_write')
    if not pending: return
    if not _is_current(job,generation,header):
        raise DiscoveryIndexError('superseded','来源变化，停止旧向量回执。')
    try:
        wait_index_task({'taskUid':pending['task_uid']},timeout=min(5, max(1, settings.DISCOVERY_INDEX_SLICE_SECONDS // 4)))
    except DiscoveryIndexError as exc:
        if exc.code=='write_failed':
            _guard_job(job,stats={**{k:v for k,v in job.stats.items() if k!='semantic_write'},
                'last_semantic_write':{**pending,'status':'failed'}})
        raise
    with transaction.atomic():
        ProcessingJob.objects.select_for_update().get(pk=job.pk)
        if not _is_current(job,generation,header):
            raise DiscoveryIndexError('superseded','来源变化，旧向量不标记就绪。')
        docs=DiscoveryDocument.objects.filter(pk__in=pending['documents'],generation=generation,
            source_type=header['source_type'],source_id=header['source_id'],source_revision=header['source_revision'],keyword_ready=True)
        if {str(pk):digest for pk,digest in docs.values_list('pk','input_hash')}!=pending['documents']:
            raise DiscoveryIndexError('superseded','向量回执与当前输入不符。')
        docs.update(vector_ready=True)
        _guard_job(job,stats={**{k:v for k,v in job.stats.items() if k!='semantic_write'},
            'last_semantic_write':{'task_uid':pending['task_uid'],'status':'succeeded','count':len(pending['documents'])}})


def _commit_semantic_batch(job, generation, header, batch):
    if not batch: return
    _finish_semantic_write(job,generation,header)
    if not _is_current(job,generation,header):
        raise DiscoveryIndexError('superseded','来源或任务已更新。')
    identifiers=[str(doc.pk) for doc,_ in batch]
    if DiscoveryDocument.objects.filter(pk__in=identifiers,keyword_ready=True).count()!=len(identifiers):
        raise DiscoveryIndexError('incomplete','关键词尚未确认，不能提交向量。')
    cached=_cached_native_vectors(generation,batch)
    missing=[(i,text) for i,(doc,text) in enumerate(batch) if doc.input_hash not in cached]
    vectors=[cached.get(doc.input_hash) for doc,_ in batch]
    # The gateway splits by actual tokenizer max_length * batch <= 4096.
    # Keep client payloads <= 8 as a second independent bound.
    for offset in range(0,len(missing),8):
        items=missing[offset:offset+8]
        if not _is_current(job,generation,header):
            raise DiscoveryIndexError('superseded','模型调用前来源已变化。')
        encoded=embed_texts([text for _,text in items],expected_artifact=generation.config_snapshot['embedding_artifact'],
            expected_dimensions=int(generation.dimensions),background=True)['vectors']
        for (index,_),vector in zip(items,encoded): vectors[index]=vector
    if not _is_current(job,generation,header):
        raise DiscoveryIndexError('superseded','模型调用期间来源已变化。')
    task=meili('PUT',f'/indexes/{generation.uid}/documents',
        [{'id':key,'_vectors':{'discovery':vector}} for key,vector in zip(identifiers,vectors)])
    if task.get('taskUid') is None:
        raise DiscoveryIndexError('missing_task','向量服务没有返回写入回执。')
    _guard_job(job,stats={**job.stats,'semantic_write':{'task_uid':task['taskUid'],
        'documents':{str(doc.pk):doc.input_hash for doc,_ in batch}},
        'semantic_cache_reused':job.stats.get('semantic_cache_reused',0)+len(batch)-len(missing),
        'semantic_encoded':job.stats.get('semantic_encoded',0)+len(missing)})
    _finish_semantic_write(job,generation,header)
    for document,_ in batch:
        document.vector_ready=True
        _write_deep_projection(job,document)
    batch.clear()


def _chunk_id(generation, header, unit_id, start, end, layout=""):
    return uuid5(generation.pk, f"{header['source_type']}:{header['source_id']}:{header['source_revision']}:{unit_id}:{start}:{end}{layout}")


def _write_chunk(job, generation, header, unit, child, *, contributions=None, keyword_batch=None, semantic_batch=None, batch_size=20):
    from catalog.services.retrieval.contextual import CONTEXT_VERSION, passage_context, embedding_input
    context = passage_context(header, unit["metadata"]) if header["channel"] == "passages" else ""
    layout = f":context-{CONTEXT_VERSION}" if context else ""
    identifier = _chunk_id(generation, header, unit["unit_id"], child["start"], child["end"], layout)
    if context and not generation.config_snapshot.get("native_manifest"):
        child = {**child, "embedding_text": embedding_input(context, child["text"],
            version=generation.config_snapshot.get("document_input_version", 1))}
    input_hash = fingerprint([generation.config_snapshot["embedding_artifact"], child["embedding_text"]])
    if not _is_current(job, generation, header):
        raise DiscoveryIndexError("superseded", "资料已更新，旧任务已停止；新版本会重新排队。")
    payload = {**{key: value for key, value in header.items() if key != "text"}, **unit["metadata"], "unit_id": unit["unit_id"],
               "quality_flags": list(dict.fromkeys([*unit["metadata"].get("quality_flags", []), *child.get("quality_flags", [])]))}
    if context:
        payload.update(context_text=context, context_version=CONTEXT_VERSION,
                       context_hash=fingerprint(context), context_source="bibliography_and_document_structure")
    if contributions is not None:
        payload.update(contributions.for_range(header["asset_id"], header["document_revision_id"], unit["metadata"].get("pdf_page")), responsibility_projection=1)
    defaults = {"generation": generation, "channel": header["channel"], "source_type": header["source_type"],
        "source_id": header["source_id"], "source_revision": header["source_revision"], "scope_token": header["scope_token"],
        "edition_id": header.get("edition_id"), "document_revision_id": header.get("document_revision_id"),
        "access_status": header["access_status"], "input_hash": input_hash, "text": child["text"],
        "normalized_text": child["normalized_text"], "token_count": child["token_count"],
        "start_offset": child["start"], "end_offset": child["end"], "payload": payload}
    existing = DiscoveryDocument.objects.filter(pk=identifier, keyword_ready=True).first()
    if (existing and existing.input_hash == input_hash and existing.payload == payload
            and existing.text == child["text"] and existing.normalized_text == child["normalized_text"]):
        if existing.vector_ready:
            _write_deep_projection(job, existing)
        elif semantic_batch is not None:
            semantic_batch.append((existing, child["embedding_text"]))
            if len(semantic_batch) >= batch_size:
                _commit_keyword_batch(job, generation, header, keyword_batch)
                _commit_semantic_batch(job, generation, header, semantic_batch)
        elif generation.config_snapshot.get("embedding_artifact") and not job.stats.get("semantic_waiting"):
            _write_single_vector(job, generation, header, existing, child["embedding_text"])
        return
    _guard_job(job, stats={**job.stats, "active_unit": {"unit_id": unit["unit_id"],
        "pdf_page": unit["metadata"].get("pdf_page"), "start_offset": child["start"], "end_offset": child["end"]}})
    # Changed payloads require new acknowledgments even at the same stable offsets.
    defaults.update(keyword_ready=False, vector_ready=False, indexed_at=None)
    document, _ = DiscoveryDocument.objects.update_or_create(pk=identifier, defaults=defaults)
    if document.channel == "passages":
        from catalog.services.retrieval.locators import index_anchor
        index_anchor(document)
    search_doc = {"id": str(identifier), "channel": header["channel"], "source_type": header["source_type"],
        "source_id": header["source_id"], "source_revision": header["source_revision"], "scope_token": header["scope_token"],
        "access_status": header["access_status"], "input_hash": input_hash, "title": header["title"],
        "aliases": header.get("aliases", []), "authors": payload.get("authors", []),
        "normalized_text": child["normalized_text"], "context_text": context,
        "language": payload.get("language") or header.get("language", "unknown"),
        "_vectors": {"discovery": []}}
    spine = {key: payload[key] for key in (
        "projection_layout", "structure_id", "node_id", "node_kind", "node_segment_id",
        "node_segment_ids", "chapter_path", "section_title", "pdf_page", "printed_page",
        "source_start_offset", "source_end_offset", "unit_hash", "context_version",
    ) if key in payload}
    if spine:
        # Keep tree coordinates in the search projection for diagnostics and
        # future clients. Django still rehydrates and validates every source.
        search_doc["spine"] = spine
    if generation.config_snapshot.get("scope_fields_version") == 1:
        from catalog.services.discovery_scope import chunk_fields
        search_doc.update(chunk_fields(header, unit, child))
    if keyword_batch is not None:
        # Bounded keyword-only writes amortize the external indexing task. SQL
        # readiness is committed only after Meilisearch confirms the whole batch.
        keyword_batch.append(search_doc)
        if semantic_batch is not None:
            semantic_batch.append((document, child["embedding_text"]))
        if len(keyword_batch) >= batch_size or (semantic_batch is not None and len(semantic_batch) >= batch_size):
            _commit_keyword_batch(job, generation, header, keyword_batch)
            _commit_semantic_batch(job, generation, header, semantic_batch)
        return
    wait_index_task(meili("POST", f"/indexes/{generation.uid}/documents", [search_doc]))
    # Ready is evidence of a successful external task, never merely a dispatched write.
    with transaction.atomic():
        ProcessingJob.objects.select_for_update().get(pk=job.pk)
        if not _is_current(job, generation, header):
            raise DiscoveryIndexError("superseded", "资料或任务已更新，旧写入不会标记为完成。")
        DiscoveryDocument.objects.filter(pk=document.pk).update(keyword_ready=True, indexed_at=timezone.now())
    document.keyword_ready = True
    # Keyword commit precedes every model call. Model outages do not undo it.
    if not generation.config_snapshot.get("embedding_artifact") or job.stats.get("semantic_waiting"):
        return
    _write_single_vector(job, generation, header, document, child["embedding_text"])


def _write_single_vector(job, generation, header, document, text):
    try:
        _commit_semantic_batch(job, generation, header, [(document, text)])
    except DiscoveryInferenceError as exc:
        _guard_job(job, stats={**job.stats, "semantic_waiting": {
            "code": exc.code, "message": "关键词已可用，语义索引等待模型。"}})



def _write_deep_projection(job, document):
    if not getattr(settings, "STL_DEEP_RETRIEVAL_ENABLED", False):
        return
    from catalog.services.retrieval.deep_index import project_document
    try:
        project_document(document)
    except (DiscoveryIndexError, DiscoveryInferenceError) as exc:
        # Optional deep model failure cannot discard a completed E5 write.
        # Keep an actionable receipt; discovery_deep_index resumes by input hash.
        logger.warning("Deep projection pending for document %s: %s", document.pk, exc.code)
        _guard_job(job, stats={**job.stats, "deep_index_pending": {
            "document_id": str(document.pk), "code": exc.code,
            "message": "基础索引已保留，深度投影待补写。"}})


def request_source_reindex(revision, *, keyword_only=False, generation=None):
    """Target one published source; existing projections remain until completion."""
    from catalog.models import DocumentRevision
    from catalog.services.knowledge_sources import current_structure

    generation = generation or active_generation()
    with transaction.atomic():
        revision = DocumentRevision.objects.select_for_update().get(pk=revision.pk)
        source, header = get_source("edition", revision.asset.edition_id)
        if not generation or not header or header.get("document_revision_id") != str(revision.pk):
            raise DiscoveryIndexError("source_not_published", "请先发布此正文修订并准备索引，再更新关键词。")
        if not SemanticIndexVersion.discovery_objects.select_for_update().filter(
                pk=generation.pk, status__in=["building", "ready", "active"]).exists():
            raise DiscoveryIndexError("superseded", "索引代次已停止，来源更新不再入队。")
        structure = current_structure(revision, prepare=True)
        projection_version = generation.config_snapshot.get("source_projection_version", 2)
        layout = f"logical-node-v{projection_version}"
        key = fingerprint([str(generation.pk), header["source_revision"], str(structure.pk),
                           "keyword" if keyword_only else "hybrid", "context-v1", layout])
        job,created=ProcessingJob.objects.get_or_create(idempotency_key="logical-index:"+key,defaults={
            "job_type":JOB_TYPE,"edition":source,"asset":revision.asset,"engine":layout,
            "stats":{"action":"source","generation_id":str(generation.pk),"source_type":"edition",
                "source_id":str(source.pk),"source_revision":header["source_revision"],"structure_id":str(structure.pk),"projection_version":projection_version}})
        job = ProcessingJob.objects.select_for_update().get(pk=job.pk)
        state, _ = DiscoverySourceState.objects.select_for_update().get_or_create(
            generation=generation, source_type="edition", source_id=source.pk)
        needs_vectors = (
            not keyword_only and generation.config_snapshot.get("embedding_artifact")
            and (not state.coverage_verified_at or state.expected_count == 0
                 or state.keyword_count < state.expected_count or state.vector_count != state.keyword_count)
        )
        reclaim = job.status == "succeeded" and (state.job_id != job.pk or not state.indexed_at or needs_vectors)
        if reclaim:
            # Replay units under the same job. Matching keyword and vector writes are reused.
            job.stats = {**job.stats, "completed_units": 0}
            if not keyword_only:
                job.stats.pop("semantic_waiting", None)
        if created or reclaim or job.status in {"failed", "canceled"}:
            if keyword_only:
                job.stats = {**job.stats, "semantic_waiting": {"code":"keyword_only","message":"本次仅更新关键词，语义状态独立保留。"}}
            job.attempt = 0
            job.save()
            _enqueue_job(job)
        if state.job_id != job.pk or job.status != "succeeded":
            state.job, state.indexed_at = job, None
            state.save(update_fields=["job", "indexed_at", "updated_at"])
    return job


def process_source(job, generation):
    if getattr(settings, "DISCOVERY_INDEX_KEYWORD_ONLY", False) and not job.stats.get("semantic_waiting"):
        _guard_job(job, stats={**job.stats, "semantic_waiting": {"code": "keyword_worker",
            "message": "此执行器仅准备关键词，向量等待已配置的语义计算节点。"}})
    elif not getattr(settings, "DISCOVERY_INDEX_KEYWORD_ONLY", False):
        waiting = job.stats.get("semantic_waiting") or {}
        if waiting.get("code") == "keyword_worker":
            # A semantic worker may take over a source after the keyword-only
            # pass. Upgrade only that executor marker. Resource pressure and
            # model errors remain durable waits for their normal retry path.
            _guard_job(job, stats={key: value for key, value in job.stats.items()
                if key != "semantic_waiting"})
    kind, source_id = job.stats["source_type"], job.stats["source_id"]
    source, header = get_source(kind, source_id)
    if not header or header["source_revision"] != job.stats["source_revision"]:
        raise DiscoveryIndexError("superseded", "资料已更新或撤下，旧任务已停止。")
    if not _is_current(job, generation, header):
        raise DiscoveryIndexError("superseded", "索引任务归属已更新，旧任务已停止。")
    if _reader_query_active():
        return False  # Do not prepare structure or index settings ahead of a reader.
    _finish_keyword_write(job, generation, header)
    _finish_semantic_write(job, generation, header)
    contributions = contribution_projection(source, access_statuses=[header["access_status"]]) if kind == "edition" else None
    state, _ = DiscoverySourceState.objects.get_or_create(generation=generation, source_type=kind, source_id=source_id)
    # Cooperative slice: finish/acknowledge the current write before yielding.
    # Slow database or Meilisearch calls can exceed this budget; it is not a timeout.
    deadline = time.monotonic() + max(1, int(settings.DISCOVERY_INDEX_SLICE_SECONDS))
    structure_id = job.stats.get("structure_id")
    if "projection_version" not in job.stats:
        # A running v1 job resumes its original unit ledger. New jobs use v2;
        # deploying code alone never restarts an entire collection index.
        _guard_job(job, stats={**job.stats, "projection_version":1 if structure_id and job.stats.get("completed_units") else generation.config_snapshot.get("source_projection_version",2)})
    projection_version = job.stats["projection_version"]
    if kind == "edition" and not structure_id:
        from catalog.services.knowledge_sources import current_structure
        try:
            structure = current_structure(source.active_catalog_revision.document_revision,prepare=True)
        except ValidationError as exc:
            detail = "；".join(str(value) for value in exc.detail) if isinstance(exc.detail, list) else str(exc.detail)
            raise DiscoveryIndexError("source_structure_unavailable",
                f"{detail} 请在正文处理核对来源并保存新修订；已有有效索引与历史引用保留。") from exc
        structure_id = str(structure.pk)
        _guard_job(job,stats={**job.stats,"structure_id":structure_id,"completed_units":0})
    if not (generation.validation_details or {}).get("index_configured") and not generation.config_snapshot.get("index_configured"):
        ensure_index(generation)
    completed_units = int(job.stats.get("completed_units", 0))
    finished_units = completed_units
    # Tokenizer and fixed-window generations can acknowledge the same bounded
    # search writes. Chunking and model inputs remain generation-specific.
    keyword_batch = []
    semantic_batch = [] if generation.config_snapshot.get("embedding_artifact") and not job.stats.get("semantic_waiting") else None
    batch_size = max(20, min(64, settings.DISCOVERY_INDEX_SLICE_SECONDS * 3))
    cursor = job.stats.get("unit_cursor") or {}
    resume = (structure_id and cursor.get("structure") == structure_id and cursor.get("version") == projection_version
              and cursor.get("index") in {completed_units, completed_units - 1})
    options = {"start_segment": cursor["segment"]} if resume else {}
    units = source_units(kind, source, header, structure_id=structure_id, projection_version=projection_version, **options)
    for unit_index, unit in enumerate(units, start=cursor["index"] if resume else 0):
        if unit_index < completed_units:
            continue
        # Yield at a durable source-unit boundary. Interactive questions and
        # indexing share the same bounded inference process on the NAS.
        if _reader_query_active():
            return False
        checkpoint = {"unit_cursor": {"structure": structure_id, "version": projection_version,
            "index": unit_index, "segment": unit["start_segment"]}} if structure_id and "start_segment" in unit else {}
        if generation.config_snapshot.get("model_chunking"):
            _guard_job(job, stats={**job.stats, "active_unit": {"unit_id": unit["unit_id"],
                "pdf_page": unit["metadata"].get("pdf_page"), "start_offset": None, "end_offset": None}})
        # Canonical spans/pages remain intact; a pathological page is partitioned
        # into exact original windows before tokenizer requests, with offsets kept.
        for base in range(0, len(unit["text"]), 60000):
            original = unit["text"][base:base + 60000]
            children = {"chunks": raw_keyword_slices(original, header["title"])}
            if generation.config_snapshot.get("model_chunking"):
                # Tokenization is cheap and required even for a keyword-only
                # worker: a generation cannot change segmentation after a retry.
                # Failure leaves the current source-unit checkpoint intact.
                title=header['title']
                if generation.config_snapshot.get('native_manifest'):
                    from catalog.services.retrieval.contextual import passage_context
                    title=passage_context(header,unit['metadata'])
                children = chunk_text(original, title,
                    max_tokens=generation.config_snapshot.get("chunk_tokens", 320),
                    overlap_tokens=generation.config_snapshot.get("overlap_tokens", 40),
                    expected_artifact=generation.config_snapshot.get("embedding_artifact", ""))
            for child in children["chunks"]:
                child = {**child, "start": child["start"] + base, "end": child["end"] + base}
                _write_chunk(job, generation, header, unit, child, contributions=contributions,
                    keyword_batch=keyword_batch, semantic_batch=semantic_batch, batch_size=batch_size)
                if time.monotonic() > deadline:
                    _commit_keyword_batch(job, generation, header, keyword_batch)
                    _commit_semantic_batch(job, generation, header, semantic_batch)
                    # Completed children are durable; replay only the current unit.
                    _guard_job(job, stats={**job.stats, **checkpoint, "completed_units": unit_index})
                    return False
        # A checkpoint never advances over an unacknowledged keyword write.
        # OCR often has one short line per unit. Keep a bounded multi-document
        # batch across those units, and checkpoint only acknowledged writes.
        finished_units = unit_index + 1
        if not keyword_batch and not semantic_batch:
            _guard_job(job, stats={**job.stats, **checkpoint, "completed_units": finished_units, "active_unit": None})
    _commit_keyword_batch(job, generation, header, keyword_batch)
    _commit_semantic_batch(job, generation, header, semantic_batch)
    _guard_job(job, stats={**job.stats, "completed_units": finished_units, "active_unit": None})
    if not _is_current(job, generation, header):
        raise DiscoveryIndexError("superseded", "资料已更新，旧任务不再回写完成状态。")
    docs = DiscoveryDocument.objects.filter(generation=generation, source_type=kind, source_id=source_id, source_revision=header["source_revision"])
    if structure_id:
        docs = docs.filter(payload__structure_id=structure_id, payload__context_version=1,
            payload__projection_layout=f"logical-node-v{projection_version}")
    elif kind != "edition" and not generation.config_snapshot.get("model_chunking"):
        # Earlier writers could split the same immutable metadata at other
        # offsets. Only current, acknowledged windows can complete the source.
        text = header.get("text", "")
        current_ids = {_chunk_id(generation, header, str(source.pk), base + part["start"], base + part["end"])
                       for base in range(0, len(text), 60000)
                       for part in raw_keyword_slices(text[base:base + 60000])}
        current_docs = docs.filter(pk__in=current_ids)
        if current_docs.filter(keyword_ready=True).count() != len(current_ids):
            _guard_job(job, stats={**job.stats, "completed_units": 0})
            raise DiscoveryIndexError("incomplete", "当前来源仍有片段缺少写入回执。")
        obsolete = docs.exclude(pk__in=current_ids)
        _retire_obsolete_windows(generation, obsolete, lambda: _is_current(job, generation, header))
        docs = current_docs
    expected, completed = docs.count(), docs.filter(keyword_ready=True).count()
    if kind == "edition" and not expected:
        raise DiscoveryIndexError("text_missing", "该文件尚无可用原文文字，请检查文字处理结果后重试。")
    if expected != completed:
        raise DiscoveryIndexError("incomplete", "部分文字尚未完成索引，可重试继续。")
    if structure_id:
        # Retire only after the replacement is complete. Keep SQL identities for
        # historical feedback and source mappings instead of deleting references.
        old = DiscoveryDocument.objects.filter(generation=generation,source_type=kind,source_id=source_id,
            source_revision=header["source_revision"]).filter(
                Q(payload__structure_id__isnull=True) | ~Q(payload__structure_id=structure_id)
                | Q(payload__context_version__isnull=True) | ~Q(payload__context_version=1)
                | ~Q(payload__projection_layout=f"logical-node-v{projection_version}"))
        # A logical resegmentation does not invalidate vectors for the same
        # published text. Keep those searchable until the new slices have vectors.
        # Source withdrawal/revision checks still apply to every returned row.
        if docs.filter(vector_ready=True).count() != expected:
            old = old.filter(vector_ready=False)
        _retire_obsolete_windows(generation, old, lambda: _is_current(job, generation, header))
    remove_source(generation, kind, source_id, keep_revision=header["source_revision"])
    with transaction.atomic():
        ProcessingJob.objects.select_for_update().get(pk=job.pk)
        if not _is_current(job, generation, header):
            raise DiscoveryIndexError("superseded", "资料已更新，旧任务不再回写完成状态。")
        _guard_job(job, stats={**job.stats, "documents": completed})
        receipt = {}
        if kind == "edition":
            from catalog.services.retrieval.coverage import receipt_values
            receipt = receipt_values(source, generation, header["source_revision"]) or {}
        DiscoverySourceState.objects.filter(pk=state.pk, job_id=job.pk).update(
            source_revision=header["source_revision"], expected_count=expected, completed_count=completed,
            indexed_at=timezone.now(), error="", updated_at=timezone.now(), **receipt)
    return True


def activate_generation(generation):
    with index_writer() as acquired:
        if not acquired:
            raise DiscoveryIndexError("writer_busy", "索引任务正在写入，请稍后再切换。")
        return _activate_generation(generation)


def deactivate_generation(generation):
    """Keep derived rows while making a 3.0.7 application rollback readable."""
    with index_writer() as acquired:
        if not acquired:
            raise DiscoveryIndexError("writer_busy", "索引任务正在写入，请先停止新增索引任务再回退。")
        with transaction.atomic():
            from catalog.models import SiteSetting
            lock, _ = SiteSetting.objects.get_or_create(key="discovery_build_lock", defaults={"value": {}})
            SiteSetting.objects.select_for_update().get(pk=lock.pk)
            generation = SemanticIndexVersion.discovery_objects.select_for_update().get(pk=generation.pk)
            if generation.status in {"building", "ready", "active"}:
                generation.status = "retired"
                generation.save(update_fields=["status", "updated_at"])
            ProcessingJob.objects.filter(job_type=JOB_TYPE, stats__generation_id=str(generation.pk),
                status__in=[*OPEN, "paused"]).update(status="canceled", error_code="application_rollback",
                    error_message="应用已回退；派生索引和已完成资料保留。", finished_at=timezone.now(), updated_at=timezone.now())
            return generation


def verify_current_sources(generation):
    states = {(row.source_type, str(row.source_id)): row for row in
              DiscoverySourceState.objects.filter(generation=generation).select_related("job")}
    current = set()
    for kind in SOURCE_TYPES:
        for source, header in iter_source_headers(kind):
            key = (kind, str(source.pk))
            current.add(key)
            state = states.get(key)
            if (state is None or state.source_revision != header["source_revision"] or not state.indexed_at
                    or state.error or state.completed_count != state.expected_count):
                raise DiscoveryIndexError("source_changed", "来源已更新或尚未处理完成，请等待协调任务更新后再切换。")
            if kind == "edition" and generation.config_snapshot.get("native_manifest"):
                from catalog.services.knowledge_sources import current_structure
                structure = current_structure(source.active_catalog_revision.document_revision)
                if (not structure or not state.job_id or state.job.status != "succeeded"
                        or state.job.stats.get("structure_id") != str(structure.pk)):
                    raise DiscoveryIndexError("source_changed", "正文章节已更新，请等待当前结构索引完成。")
    if generation.config_snapshot.get('embedding_artifact'):
        documents=DiscoveryDocument.objects.filter(generation=generation,keyword_ready=True)
        if documents.filter(vector_ready=False).exists():
            raise DiscoveryIndexError('vector_pending','当前来源仍有向量待完成，暂不能切换代次。')
        health=inference_health()
        available=health.get('models',{})
        for role in ('embedding','reranker'):
            if available.get(role,{}).get('artifact_id')!=generation.config_snapshot.get(role+'_artifact'):
                raise DiscoveryIndexError('artifact_mismatch','服务模型与待切换索引不一致。')
        if health.get('embedding_dimensions')!=generation.dimensions:
            raise DiscoveryIndexError('artifact_mismatch','服务向量维度与索引不一致。')
    if set(states) != current:
        raise DiscoveryIndexError("source_changed", "部分来源已撤下，请等待协调任务清理派生索引后再切换。")


@transaction.atomic
def _activate_generation(generation):
    # Lock one stable row so concurrent builds cannot create two active versions.
    from catalog.models import SiteSetting
    lock, _ = SiteSetting.objects.get_or_create(key="discovery_build_lock", defaults={"value": {}})
    SiteSetting.objects.select_for_update().get(pk=lock.pk)
    generation = SemanticIndexVersion.discovery_objects.select_for_update().get(pk=generation.pk)
    if generation.status not in {"ready", "retired"}:
        raise DiscoveryIndexError("not_ready", "该索引版本尚未准备好。")
    verify_current_sources(generation)
    stats = meili("GET", f"/indexes/{generation.uid}/stats")
    actual_count = DiscoveryDocument.objects.filter(generation=generation, keyword_ready=True).count()
    if stats.get("isIndexing") or stats.get("numberOfDocuments") != actual_count:
        raise DiscoveryIndexError("count_mismatch", "索引写入数量未核对完成，保留当前版本。")
    SemanticIndexVersion.discovery_objects.filter(status="active").exclude(pk=generation.pk).update(status="retired")
    generation.status, generation.activated_at = "active", timezone.now()
    generation.document_count = generation.expected_document_count = actual_count
    generation.save(update_fields=["status", "activated_at", "document_count", "expected_document_count", "updated_at"])
    return generation


def finish_builds():
    for generation in SemanticIndexVersion.discovery_objects.filter(Q(config_snapshot__index_configured=True) | Q(validation_details__index_configured=True),status__in=["building", "ready"]):
        pending = schedule_sources(generation)
        if pending:
            if generation.status == "ready":
                generation.status = "building"
                generation.save(update_fields=["status", "updated_at"])
                ProcessingJob.objects.filter(job_type=JOB_TYPE, stats__action="build",
                    stats__generation_id=str(generation.pk), status="succeeded").update(
                        status="running", progress=5, finished_at=None, updated_at=timezone.now())
            sources = DiscoverySourceState.objects.filter(generation=generation)
            total = sources.count()
            failed = sources.filter(job__status="failed", job__attempt__gte=F("job__max_attempts")).count()
            coordinators = ProcessingJob.objects.filter(job_type=JOB_TYPE, stats__action="build",
                stats__generation_id=str(generation.pk), status__in=["running", "paused"])
            for coordinator in coordinators:
                ProcessingJob.objects.filter(pk=coordinator.pk, task_id=coordinator.task_id, status__in=["running", "paused"]).update(
                    status="paused" if failed else "running", progress=min(95, max(5, int((total - pending) * 90 / max(total, 1)))),
                    stats={**coordinator.stats, "pending_sources": pending, "blocked_sources": failed},
                    error_message="部分来源多次失败，请重试对应任务后继续。" if failed else "", updated_at=timezone.now())
            continue
        if generation.config_snapshot.get('native_manifest') and DiscoveryDocument.objects.filter(generation=generation,keyword_ready=True,vector_ready=False).exists():
            continue
        if generation.config_snapshot.get("native_manifest"):
            try:
                verify_current_sources(generation)
            except (DiscoveryIndexError, DiscoveryInferenceError):
                if generation.status == "ready":
                    generation.status = "building"
                    generation.validation_details = {**(generation.validation_details or {}), "all_current_sources_complete": False}
                    generation.save(update_fields=["status", "validation_details", "updated_at"])
                continue
        count = DiscoveryDocument.objects.filter(generation=generation, keyword_ready=True).count()
        stats = meili("GET", f"/indexes/{generation.uid}/stats")
        if stats.get("isIndexing") or stats.get("numberOfDocuments") != count:
            continue
        generation.document_count = generation.expected_document_count = count
        generation.status, generation.error_message = "ready", ""
        generation.validation_details = {**(generation.validation_details or {}), "all_current_sources_complete": True, "meili_document_count": count,
                                         "verified_at": timezone.now().isoformat()}
        generation.save()
        if generation.config_snapshot.get("activate"):
            activate_generation(generation)
        ProcessingJob.objects.filter(job_type=JOB_TYPE, stats__action="build", stats__generation_id=str(generation.pk),
                                     status__in=["running", "paused"]).update(
            status="succeeded", progress=100, finished_at=timezone.now(), error_code="", error_kind="", error_message="")


def run_job(job_id, task_id):
    if _reader_query_active():
        if ProcessingJob.objects.filter(pk=job_id, task_id=task_id, status="pending").exists():
            _dispatch(job_id, task_id, countdown=20)
        return
    with index_writer() as acquired:
        if not acquired:
            if ProcessingJob.objects.filter(pk=job_id, task_id=task_id, status="pending").exists():
                _dispatch(job_id, task_id, countdown=15)
            return
        return _run_job(job_id, task_id)


def _run_job(job_id, task_id):
    with transaction.atomic():
        job = ProcessingJob.objects.select_for_update().filter(pk=job_id, task_id=task_id, status="pending", job_type=JOB_TYPE).first()
        if not job:
            return
        job.status, job.started_at = "running", timezone.now()
        fields = ["status", "started_at", "updated_at"]
        if job.error_code in {"waiting_model", "waiting_index"}:
            job.stats = {**job.stats, "last_wait": {"code": job.error_code, "message": job.error_message,
                         "task_id": job.task_id, "observed_at": job.updated_at.isoformat()}}
            job.error_code, job.error_kind, job.error_message = "", "", ""
            fields.extend(["stats", "error_code", "error_kind", "error_message"])
        job.save(update_fields=fields)
    generation = None
    try:
        if job.stats["action"] == "build":
            generation = _prepare_generation(job)
            ensure_index(generation)
            if not ProcessingJob.objects.filter(pk=job.pk, task_id=task_id, status="running").exists():
                raise DiscoveryIndexError("superseded", "建立任务已更新，旧任务已停止。")
            generation.validation_details = {**(generation.validation_details or {}), "index_configured": True}
            generation.save(update_fields=["validation_details", "updated_at"])
            schedule_sources(generation)
            # Coordinator is settled by finish_builds; no long-running poll task.
            _guard_job(job, progress=5)
        else:
            generation = SemanticIndexVersion.discovery_objects.get(pk=job.stats["generation_id"])
            completed = process_source(job, generation)
            if not completed:
                with transaction.atomic():
                    current = ProcessingJob.objects.select_for_update().filter(pk=job.pk, task_id=task_id, status="running").first()
                    if current:
                        _enqueue_job(current, countdown=20)
                return
            ProcessingJob.objects.filter(pk=job.pk, task_id=task_id, status="running").update(
                status="succeeded", progress=100, finished_at=timezone.now(), error_code="", error_kind="", error_message="")
        finish_builds()
    except Exception as exc:
        raw_code = getattr(exc, "code", None)
        code = raw_code if isinstance(raw_code, str) and raw_code else type(exc).__name__.lower()
        if code == "write_timeout" and (job.stats.get("keyword_write") or job.stats.get("semantic_write")):
            with transaction.atomic():
                current = ProcessingJob.objects.select_for_update().filter(pk=job.pk, task_id=task_id, status="running").first()
                if current:
                    _enqueue_job(current, countdown=30)
                    ProcessingJob.objects.filter(pk=current.pk, task_id=current.task_id, status="pending").update(
                        error_code="waiting_index", error_message="检索服务正在确认本批写入，已保留回执，稍后自动接续。")
            return
        model_wait_codes = {"inference_busy", "resource_pressure", "resource_unavailable"}
        if generation is not None and generation.config_snapshot.get("native_manifest"):
            # The native gateway evicts the embedding model after its idle TTL
            # and reports model_missing while it is safe to reload it. Keep the
            # source in a durable wait instead of converting that state into a
            # permanent source failure.
            model_wait_codes.update({"model_missing", "generation_unavailable", "model_load_failed"})
        if code in model_wait_codes:
            # Reader reranking shares one bounded CPU model process. Admission
            # pressure is a queued wait, not a permanent indexing failure. The
            # native gateway reports both its explicit busy response and HTTP
            # 429 capacity pressure as these retryable conditions.
            with transaction.atomic():
                current = ProcessingJob.objects.select_for_update().filter(pk=job.pk, task_id=task_id, status="running").first()
                if current:
                    next_id = str(uuid4())
                    _guard_job(current, status="pending", task_id=next_id,
                        error_code="waiting_model", error_message="本地模型正在处理其他请求，索引将自动继续。")
                    delay = 60 if code in {"resource_pressure", "resource_unavailable"} else 20
                    transaction.on_commit(lambda: _dispatch(job.pk, next_id, countdown=delay))
            return
        superseded = code == "superseded"
        message = str(exc) if isinstance(exc, (DiscoveryIndexError, DiscoveryInferenceError)) else f"索引任务失败：{type(exc).__name__}。已完成文字保留，请重试或查看服务日志。"
        changed = ProcessingJob.objects.filter(pk=job.pk, task_id=task_id, status="running").update(
            status="canceled" if superseded else "failed", error_code=code, error_message=message[:500],
            error_kind="manual_intervention" if code == "source_structure_unavailable" else "retryable",
            attempt=job.attempt + 1, finished_at=timezone.now())
        if changed and job.stats.get("action") == "source":
            DiscoverySourceState.objects.filter(generation_id=job.stats["generation_id"], source_type=job.stats["source_type"],
                source_id=job.stats["source_id"], job_id=job.pk).update(error=message[:500])
        logger.warning("Discovery job %s failed: %s", job.pk, type(exc).__name__)


def reconcile():
    if not enabled():
        return {"enabled": False}
    if _reader_query_active():
        return {"deferred": "reader_query_active"}
    with index_writer() as acquired:
        if not acquired:
            return {"busy": True}
        return _reconcile()


def discovery_recovery_window(job):
    if job.stats.get("action") == "build" and job.stats.get("generation_id") and job.progress >= 5:
        return job.updated_at, None
    return job.updated_at, RUNNING_STALLED_SECONDS if job.status == "running" else QUEUED_STALLED_SECONDS


def recover_interrupted_job(job_id):
    # Never replace a live writer, even if its model call has taken unusually long.
    with index_writer() as acquired:
        if not acquired:
            raise DiscoveryIndexError("writer_busy", "索引处理服务仍持有写入锁，请继续等待并核对服务状态。")
        with transaction.atomic():
            job = ProcessingJob.objects.select_for_update().get(pk=job_id, job_type=JOB_TYPE)
            last, seconds = discovery_recovery_window(job)
            if job.status not in OPEN or seconds is None or last + timedelta(seconds=seconds) > timezone.now():
                raise DiscoveryIndexError("active", "任务已恢复活动或正在正常等待来源，请重新读取。")
            if job.attempt >= job.max_attempts or job.status == "running" and job.attempt + 1 >= job.max_attempts:
                raise DiscoveryIndexError("exhausted", "已到恢复次数边界，请等待原恢复结果后明确重试。")
            if job.stats.get("action") == "source":
                try:
                    generation_id = UUID(str(job.stats.get("generation_id")))
                    source_id = UUID(str(job.stats.get("source_id")))
                except ValueError as exc:
                    raise DiscoveryIndexError("invalid_source", "原任务的来源标识不完整，请从索引维护入口核对。") from exc
                source_type = job.stats.get("source_type")
                if source_type not in SOURCE_TYPES or not job.stats.get("source_revision"):
                    raise DiscoveryIndexError("invalid_source", "原任务的来源类型或修订缺失，请从索引维护入口核对。")
                generation = SemanticIndexVersion.discovery_objects.filter(pk=generation_id, status__in=["building", "ready", "active"]).first()
                header = get_source(source_type, source_id)[1]
                state = DiscoverySourceState.objects.filter(generation=generation, source_type=source_type, source_id=source_id, job=job).first()
                if not generation or not state or not header or header["source_revision"] != job.stats["source_revision"]:
                    raise DiscoveryIndexError("superseded", "原索引来源、修订或任务归属已变化，请查看当前材料的处理任务。")
            elif job.stats.get("action") != "build":
                raise DiscoveryIndexError("unknown_action", "无法核对原索引任务用途，请从索引维护入口检查。")
            elif job.stats.get("generation_id"):
                try:
                    generation_id = UUID(str(job.stats["generation_id"]))
                except ValueError as exc:
                    raise DiscoveryIndexError("invalid_source", "原任务的索引代际标识不完整，请核对原任务。") from exc
                if not SemanticIndexVersion.discovery_objects.filter(pk=generation_id, status="building").exists():
                    raise DiscoveryIndexError("superseded", "原索引代际已不在构建中，请查看当前索引状态。")
            if job.status == "pending" and job.task_id:
                # Preserve a queued delivery's identity; an occupied queue is not a dead worker.
                job.save(update_fields=["updated_at"])
                transaction.on_commit(lambda jid=str(job.pk), tid=job.task_id: _dispatch(jid, tid))
            else:
                interrupted = job.status == "running"
                job.stats = {**job.stats, "recovery": {"reason": "worker_interrupted" if interrupted else "broker_notification_lost", "previous_task_id": job.task_id, "requeued_at": timezone.now().isoformat()}}
                if interrupted:
                    job.attempt += 1
                job.save(update_fields=["stats", "attempt"])
                _enqueue_job(job)
            return job


def _reconcile():
    stale = timezone.now() - timedelta(seconds=RUNNING_STALLED_SECONDS)
    # Eight queued sources can each use a four-minute CPU slice. Waiting behind
    # those tasks is not a lost worker lease; only running work uses 15 minutes.
    queued_stale = timezone.now() - timedelta(seconds=QUEUED_STALLED_SECONDS)
    interrupted = Q(status="running", updated_at__lt=stale) | Q(status="pending", updated_at__lt=queued_stale)
    # A queued task can sit in Redis longer than the database lease window.
    # Preserve it when the broker still exposes the delivery, and defer all
    # queued recovery when the bounded broker read is unavailable.
    from common.broker_presence import broker_delivery_ids
    delivery_ids = broker_delivery_ids()
    for job in ProcessingJob.objects.filter(interrupted, job_type=JOB_TYPE)[:20]:
        if job.status == "pending" and (delivery_ids is None or job.task_id in delivery_ids):
            continue
        if discovery_recovery_window(job)[1] is None:
            # This coordinator intentionally sleeps between source tasks.
            continue
        ProcessingJob.objects.filter(interrupted, pk=job.pk, task_id=job.task_id).update(
            status="failed", error_code="worker_interrupted", error_kind="retryable",
            error_message="索引任务中断，已完成部分保留。", attempt=F("attempt") + 1,
            finished_at=timezone.now(), updated_at=timezone.now())
    generation = active_generation()
    pending = schedule_sources(generation) if generation else 0
    finish_builds()
    return {"pending_sources": pending}
