from __future__ import annotations

from datetime import timedelta
from hashlib import sha256
import uuid

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from kombu.exceptions import OperationalError as KombuOperationalError

from catalog.models import (
    Asset,
    Edition,
    KnowledgePublicationEvent,
    OcrStatus,
    Page,
    PageLabelStatus,
    PublicationState,
    SemanticIndexStatus,
    SiteSetting,
)
from catalog.services.document_intelligence import best_effort_ocr_completion, stage_document_asset
from catalog.services.front_matter_intelligence import run_front_matter_intelligence
from catalog.services.query_lexicon.candidates import (
    EXTRACTION_VERSION as QUERY_LEXICON_CANDIDATE_EXTRACTION_VERSION,
    candidate_source_checksum,
    scan_asset_for_query_lexicon_candidates,
)
from catalog.services.page_labels import infer_page_labels
from catalog.services.publication_places import detect_publication_places
from catalog.services.theory_suggestions import generate_theory_review_tasks
from ingestion.models import ProcessingJob, UploadItem

from .candidate_store import persist_metadata_candidates
from .extract import extract_ocr_page_batch, persist_page_batch
from .files import materialize_field_file
from .ocr_pdf import create_searchable_ocr_pdf
from .ocr_provider import OCR_RUNTIME_KEY, OCRServiceBusy, ocr_runtime_config
from .provider_gateway import refresh_remote_candidates
from .taxonomy import (
    controlled_vocabulary_candidates_for_asset,
    persist_controlled_vocabulary_candidates,
)


PROCESSING_PAUSE_KEYS = {
    ProcessingJob.JobType.OCR: "ocr_processing_paused",
    ProcessingJob.JobType.EXTERNAL_ENRICHMENT: "external_enrichment_paused",
}


class OCRClaimSuperseded(RuntimeError):
    """A delayed worker must stop without changing the replacement's state."""


@transaction.atomic
def _write_ocr_checkpoint(job, **updates):
    updates["updated_at"] = timezone.now()
    current = ProcessingJob.objects.select_for_update().filter(pk=job.pk, status="running", task_id=job.task_id).first()
    if current is None:
        raise OCRClaimSuperseded()
    if "stats" in updates:
        # Operator settings and separately committed follow-up state can change
        # while the OCR worker retains its previous in-memory checkpoint.
        updates["stats"] = {**updates["stats"], **{key: current.stats[key] for key in
            ("after_processing", "concept_alignment") if key in current.stats}}
    ProcessingJob.objects.filter(pk=current.pk).update(**updates)
    for field, value in updates.items():
        setattr(job, field, value)


def processing_workload_paused(job_type: str) -> bool:
    key = PROCESSING_PAUSE_KEYS.get(job_type)
    if key is None:
        raise ValueError("该处理类型不支持全局暂停。")
    stored = SiteSetting.objects.filter(key=key).only("value").first()
    return bool(stored and stored.value is True)


def set_processing_workload_paused(job_type: str, paused: bool, *, actor=None) -> dict[str, int]:
    key = PROCESSING_PAUSE_KEYS.get(job_type)
    if key is None:
        raise ValueError("该处理类型不支持全局暂停。")
    SiteSetting.objects.update_or_create(
        key=key,
        defaults={"value": bool(paused), "public": False, "updated_by": actor},
    )
    if not paused:
        return {"jobs_paused": 0, "jobs_pause_requested": 0}

    now = timezone.now()
    pending = ProcessingJob.objects.filter(
        job_type=job_type,
        status=ProcessingJob.Status.PENDING,
    ).update(
        status=ProcessingJob.Status.PAUSED,
        task_id="",
        pause_requested_at=now,
        updated_at=now,
    )
    running = ProcessingJob.objects.filter(
        job_type=job_type,
        status=ProcessingJob.Status.RUNNING,
        pause_requested_at__isnull=True,
    ).update(pause_requested_at=now, updated_at=now)
    return {"jobs_paused": pending, "jobs_pause_requested": running}


def _pause_requested(job: ProcessingJob) -> bool:
    # A delayed worker must retain its own claim token, never adopt a newer
    # task identity while checking a cooperative pause request.
    job.refresh_from_db(fields=["status", "pause_requested_at", "updated_at"])
    return bool(
        job.status == ProcessingJob.Status.PAUSED
        or job.pause_requested_at
        or processing_workload_paused(job.job_type)
    )


def _mark_job_paused(job: ProcessingJob) -> ProcessingJob:
    expected_task_id = job.task_id
    job.status = ProcessingJob.Status.PAUSED
    job.task_id = ""
    job.pause_requested_at = job.pause_requested_at or timezone.now()
    job.finished_at = None
    changed = ProcessingJob.objects.filter(pk=job.pk, task_id=expected_task_id,
        status__in=[ProcessingJob.Status.PENDING, ProcessingJob.Status.RUNNING, ProcessingJob.Status.FAILED]).update(
            status=job.status, task_id=job.task_id, pause_requested_at=job.pause_requested_at,
            finished_at=None, updated_at=timezone.now())
    if not changed:
        return ProcessingJob.objects.get(pk=job.pk)
    return job


@transaction.atomic
def request_processing_job_pause(job: ProcessingJob) -> ProcessingJob:
    if job.edition_id:
        Edition.objects.select_for_update().get(pk=job.edition_id)
    # A page may finish between the UI read and this command. Preserve the
    # current delivery token rather than saving a stale caller's snapshot.
    job = ProcessingJob.objects.select_for_update().get(pk=job.pk)
    if job.job_type not in PROCESSING_PAUSE_KEYS:
        raise ValueError("该任务类型不支持协作式暂停。")
    if job.status == ProcessingJob.Status.PAUSED:
        return job
    if job.status not in {ProcessingJob.Status.PENDING, ProcessingJob.Status.RUNNING}:
        raise ValueError("该任务当前不能暂停。")
    job.pause_requested_at = timezone.now()
    if job.status == ProcessingJob.Status.PENDING:
        job.status = ProcessingJob.Status.PAUSED
        job.task_id = ""
    job.save(update_fields=["pause_requested_at", "status", "task_id", "updated_at"])
    return job


@transaction.atomic
def resume_processing_job(job: ProcessingJob, *, actor=None) -> ProcessingJob:
    if job.edition_id:
        Edition.objects.select_for_update().get(pk=job.edition_id)
    job = ProcessingJob.objects.select_for_update(of=("self",)).select_related("asset__edition", "edition").get(pk=job.pk)
    if job.job_type not in PROCESSING_PAUSE_KEYS:
        raise ValueError("该任务类型不支持恢复。")
    if processing_workload_paused(job.job_type):
        raise ValueError("该类任务仍处于全局暂停状态。")
    if job.job_type == ProcessingJob.JobType.OCR:
        from .catalog_ocr import check_resume_source

        check_resume_source(job)
    if job.status == ProcessingJob.Status.RUNNING and job.pause_requested_at:
        job.pause_requested_at = None
        job.save(update_fields=["pause_requested_at", "updated_at"])
        return job
    if job.status != ProcessingJob.Status.PAUSED:
        raise ValueError("只有已暂停任务可以恢复。")

    task_id = str(uuid.uuid4())
    job.status = ProcessingJob.Status.PENDING
    job.task_id = task_id
    job.pause_requested_at = None
    job.error_code = ""
    job.error_message = ""
    job.finished_at = None
    selection = (job.stats or {}).get("retry_selection") or {}
    if job.job_type == ProcessingJob.JobType.OCR and selection.get("state") == "completed":
        job.stats = {**job.stats, "retry_selection": {**selection, "state": "continued"}}
    if actor is not None and job.created_by_id is None:
        job.created_by = actor
    job.save(
        update_fields=[
            "status",
            "task_id",
            "pause_requested_at",
            "error_code",
            "error_message",
            "finished_at",
            "created_by",
            "stats",
            "updated_at",
        ]
    )
    if job.job_type == ProcessingJob.JobType.OCR:
        transaction.on_commit(lambda: dispatch_ocr_job(str(job.id), task_id))
    else:
        transaction.on_commit(lambda: dispatch_external_enrichment_job(str(job.id), task_id))
    return job


def resume_paused_workload(job_type: str, *, actor=None, limit: int = 500) -> int:
    if processing_workload_paused(job_type):
        return 0
    queued = 0
    for job in ProcessingJob.objects.filter(
        job_type=job_type,
        status=ProcessingJob.Status.PAUSED,
    ).filter(Q(stats__retry_selection__state__isnull=True) | ~Q(stats__retry_selection__state="completed")).order_by("created_at")[:limit]:
        resume_processing_job(job, actor=actor)
        queued += 1
    return queued


def _settings_version() -> str:
    setting = SiteSetting.objects.filter(key=OCR_RUNTIME_KEY).only("updated_at").first()
    return setting.updated_at.isoformat() if setting else "environment-default"


@transaction.atomic
def _claim_processing_job(
    job_id: str,
    *,
    task_id: str = "",
    ocr_batch: bool = False,
    progress_floor: int = 5,
) -> tuple[ProcessingJob, bool]:
    """Claim one persisted job before any external or file side effect.

    Celery delivery can be duplicated. The ProcessingJob row is the durable
    ownership record, while task_id is the claim token changed by recovery.
    """

    job = ProcessingJob.objects.select_for_update(of=("self",)).get(pk=job_id)
    if task_id and task_id != job.task_id:
        return job, False
    if job.status not in {ProcessingJob.Status.PENDING, ProcessingJob.Status.FAILED}:
        return job, False
    if job.status == ProcessingJob.Status.FAILED and job.attempt >= job.max_attempts:
        return job, False

    previous_status = job.status
    stats = dict(job.stats or {})
    if ocr_batch:
        if not stats.get("batch_session_started") or previous_status == ProcessingJob.Status.FAILED:
            job.attempt += 1
        stats["batch_session_started"] = True
        stats.setdefault("session_started_at", timezone.now().isoformat())
        job.stats = stats
    else:
        job.attempt += 1
    job.status = ProcessingJob.Status.RUNNING
    job.progress = max(progress_floor, job.progress)
    # Recovery uses this batch lease, not the whole-document start time.
    job.started_at = timezone.now()
    job.heartbeat_at = job.started_at
    job.finished_at = None
    job.error_code = ""
    job.error_message = ""
    job.save(
        update_fields=[
            "status",
            "attempt",
            "progress",
            "started_at",
            "heartbeat_at",
            "finished_at",
            "error_code",
            "error_message",
            "stats",
            "updated_at",
        ]
    )
    return job, True


def _processing_claim_is_current(job: ProcessingJob, task_id: str) -> bool:
    return ProcessingJob.objects.filter(
        pk=job.pk,
        status=ProcessingJob.Status.RUNNING,
        task_id=task_id,
    ).exists()


@transaction.atomic
def _update_ocr_edition_if_current(job, *, expected_status=None, **fields):
    """Old tasks keep their own errors, never change a replacement's status."""
    from .catalog_ocr import OCRSourceChanged, ensure_source_current

    Edition.objects.select_for_update().get(pk=job.edition_id)
    claim = ProcessingJob.objects.select_for_update().filter(
        pk=job.pk, task_id=job.task_id, status=expected_status or job.status,
    ).first()
    if claim is None or (claim.stats or {}).get("staged_file"):
        return False
    try:
        ensure_source_current(claim)
    except OCRSourceChanged:
        return False
    Edition.objects.filter(pk=job.edition_id).update(**fields, updated_at=timezone.now())
    return True


def _dispatch_processing_job(job_id: str, job_type: str, task_id: str) -> bool:
    if job_type == ProcessingJob.JobType.LOGICAL_STRUCTURE:
        from catalog.services.knowledge_source_updates import dispatch_source_update
        return dispatch_source_update(job_id, task_id)
    if job_type == ProcessingJob.JobType.TEXT_EXTRACTION and ProcessingJob.objects.filter(pk=job_id, stats__operation__in=["outline_export", "page_mapping_export"]).exists():
        from catalog.services.outline_exports import dispatch_export
        return dispatch_export(job_id, task_id)
    if job_type == "text_extraction" and ProcessingJob.objects.filter(pk=job_id, stats__operation="concept_alignment").exists():
        from .concept_retry import dispatch_concept_job
        return dispatch_concept_job(job_id, task_id)
    if job_type == ProcessingJob.JobType.EDITORIAL_ASSISTANCE:
        from catalog.services.editorial_assistance import dispatch_assistance
        return dispatch_assistance(job_id, task_id)
    if job_type == ProcessingJob.JobType.TEXT_EXTRACTION and ProcessingJob.objects.filter(pk=job_id, stats__operation="outline_rebuild").exists():
        from catalog.services.document_outline import dispatch_outline_job

        return dispatch_outline_job(job_id, task_id)
    if job_type == ProcessingJob.JobType.OCR:
        return dispatch_ocr_job(job_id, task_id)
    if job_type == ProcessingJob.JobType.EXTERNAL_ENRICHMENT:
        return dispatch_external_enrichment_job(job_id, task_id)
    if job_type == ProcessingJob.JobType.PAGE_LABELS:
        return dispatch_page_label_job(job_id, task_id)
    if job_type == ProcessingJob.JobType.QUERY_LEXICON_CANDIDATES:
        return dispatch_query_lexicon_candidate_job(job_id, task_id)
    if job_type == ProcessingJob.JobType.PROJECTION_REFRESH:
        from catalog.services.projection_refresh import dispatch_projection_refresh_job

        return dispatch_projection_refresh_job(job_id, task_id)
    if job_type == ProcessingJob.JobType.R2_STAGING:
        from ingestion.services.r2_staging import dispatch_r2_staging_job

        return dispatch_r2_staging_job(job_id, task_id)
    return False


def recover_stalled_processing_jobs(*, limit: int = 100, job_id=None, projection_only=False) -> dict[str, int]:
    """Redis messages are wakeups; stalled jobs are recovered from PostgreSQL."""

    now = timezone.now()
    queue_cutoff = now - timedelta(seconds=settings.INGESTION_QUEUE_STALLED_SECONDS)
    stage_cutoff = now - timedelta(seconds=settings.INGESTION_STAGE_STALLED_SECONDS)
    supported_types = {
        ProcessingJob.JobType.LOGICAL_STRUCTURE,
        ProcessingJob.JobType.EDITORIAL_ASSISTANCE,
        ProcessingJob.JobType.TEXT_EXTRACTION,
        ProcessingJob.JobType.OCR,
        ProcessingJob.JobType.EXTERNAL_ENRICHMENT,
        ProcessingJob.JobType.PAGE_LABELS,
        ProcessingJob.JobType.QUERY_LEXICON_CANDIDATES,
        ProcessingJob.JobType.PROJECTION_REFRESH,
        ProcessingJob.JobType.R2_STAGING,
    }
    scope = ProcessingJob.objects.filter(pk=job_id) if job_id is not None else ProcessingJob.objects.all()
    if projection_only:
        # The projection scheduler checks delegated specialist receipts separately.
        scope = scope.filter(job_type=ProcessingJob.JobType.PROJECTION_REFRESH).filter(
            Q(stats__projection_results__semantic__status__isnull=True)
            | ~Q(stats__projection_results__semantic__status="delegated")
            | ~Q(status=ProcessingJob.Status.RUNNING)
        )
    # A long queue is not a lost delivery. Read once for this recovery batch,
    # including reserved/ETA tasks in Redis's unacked hash, before taking DB locks.
    from common.broker_presence import broker_delivery_ids
    queued_ids = broker_delivery_ids() if scope.filter(
        status=ProcessingJob.Status.PENDING, updated_at__lte=queue_cutoff,
    ).exists() else frozenset()
    with transaction.atomic():
        jobs = list(
            scope.select_for_update(skip_locked=True, of=("self",))
            .filter(job_type__in=supported_types)
            .filter(
                (Q(status=ProcessingJob.Status.RUNNING) & (
                    (Q(heartbeat_at__isnull=True) & Q(started_at__lte=stage_cutoff))
                    | Q(heartbeat_at__lte=stage_cutoff)))
                | Q(status=ProcessingJob.Status.PENDING, updated_at__lte=queue_cutoff)
                | Q(status=ProcessingJob.Status.FAILED, error_code="queue_unavailable")
            )
            .order_by("updated_at", "created_at")[: max(1, min(limit, 500))]
        )
        requeued = 0
        exhausted = 0
        for job in jobs:
            plan = (job.stats or {}).get("projection_plan") or {}
            semantic = ((job.stats or {}).get("projection_results") or {}).get("semantic") or {}
            if (job.job_type == ProcessingJob.JobType.PROJECTION_REFRESH
                    and job.status == ProcessingJob.Status.RUNNING
                    and semantic.get("status") == "delegated"
                    and (plan.get("discovery_sources") is not None or plan.get("semantic_job_ids"))):
                # The coordinator has returned while its specialist owns the
                # work. Its old heartbeat is not evidence of an interrupted task.
                from catalog.services.projection_refresh import reconcile_delegated_projection_job
                transaction.on_commit(lambda jid=str(job.pk): reconcile_delegated_projection_job(jid))
                continue
            if job.job_type in PROCESSING_PAUSE_KEYS and (
                    job.pause_requested_at or processing_workload_paused(job.job_type)):
                # A killed worker cannot acknowledge the user's pause itself.
                # Keep its checkpoint without scheduling another OCR request.
                _mark_job_paused(job)
                continue
            if job.status == ProcessingJob.Status.PENDING and job.task_id:
                if queued_ids is None or job.task_id in queued_ids:
                    continue
                # Redeliver the same wakeup. A healthy queued task must not lose
                # its identity just because another document occupies the worker.
                job.updated_at = now
                job.save(update_fields=["updated_at"])
                transaction.on_commit(lambda jid=str(job.pk), kind=job.job_type, tid=job.task_id: _dispatch_processing_job(jid, kind, tid))
                requeued += 1
                continue
            if job.attempt >= job.max_attempts:
                job.status = ProcessingJob.Status.FAILED
                job.error_code = "max_attempts_exhausted"
                job.error_message = "后台任务已达到最大重试次数，需要管理员处理。"
                job.finished_at = now
                job.save(
                    update_fields=[
                        "status",
                        "error_code",
                        "error_message",
                        "finished_at",
                        "updated_at",
                    ]
                )
                exhausted += 1
                continue

            recovery_reason = (
                "worker_interrupted"
                if job.status == ProcessingJob.Status.RUNNING
                else "broker_notification_lost"
            )
            stats = dict(job.stats or {})
            stats["recovery"] = {
                "reason": recovery_reason,
                "requeued_at": now.isoformat(),
                "previous_task_id": job.task_id,
            }
            if job.job_type == ProcessingJob.JobType.OCR:
                stats["batch_session_started"] = False
            task_id = str(uuid.uuid4())
            job.status = ProcessingJob.Status.PENDING
            job.task_id = task_id
            job.started_at = None
            job.heartbeat_at = None
            job.finished_at = None
            job.error_code = ""
            job.error_message = ""
            job.stats = stats
            job.save(
                update_fields=[
                    "status",
                    "task_id",
                    "started_at",
                    "heartbeat_at",
                    "finished_at",
                    "error_code",
                    "error_message",
                    "stats",
                    "updated_at",
                ]
            )
            transaction.on_commit(
                lambda current_id=str(job.id), current_type=job.job_type, current_task_id=task_id: (
                    _dispatch_processing_job(current_id, current_type, current_task_id)
                )
            )
            requeued += 1
    # The exhausted recovery branch never reaches run_ocr_job's failure
    # handler. Repair its summary (including historical rows) after releasing
    # ProcessingJob locks so the regular Edition -> job lock order is retained.
    terminal_ocr = scope.filter(job_type=ProcessingJob.JobType.OCR,
        status=ProcessingJob.Status.FAILED, error_code="max_attempts_exhausted",
        edition__ocr_status__in=[OcrStatus.RUNNING, OcrStatus.PENDING]).order_by("-created_at")[:max(1, min(limit, 500))]
    for job in terminal_ocr:
        _update_ocr_edition_if_current(job, expected_status=ProcessingJob.Status.FAILED, ocr_status=OcrStatus.FAILED)
    paused_ocr = scope.filter(job_type=ProcessingJob.JobType.OCR,
        status=ProcessingJob.Status.PAUSED, edition__ocr_status=OcrStatus.RUNNING).order_by("-created_at")[:max(1, min(limit, 500))]
    for job in paused_ocr:
        _update_ocr_edition_if_current(job, expected_status=ProcessingJob.Status.PAUSED, ocr_status=OcrStatus.PENDING)
    return {"candidates": len(jobs), "requeued": requeued, "exhausted": exhausted}


@transaction.atomic
def create_ocr_job(asset: Asset, *, upload_item=None, actor=None, force: bool = False) -> ProcessingJob:
    Edition.objects.select_for_update().get(pk=asset.edition_id)
    pending = ProcessingJob.objects.filter(
        Q(asset=asset) | Q(stats__text_source_asset_id=str(asset.pk)),
        edition_id=asset.edition_id,
        job_type=ProcessingJob.JobType.OCR,
        status__in=[
            ProcessingJob.Status.PENDING,
            ProcessingJob.Status.RUNNING,
            ProcessingJob.Status.PAUSED,
        ],
    ).first()
    if pending:
        return pending
    config = ocr_runtime_config()
    paused = processing_workload_paused(ProcessingJob.JobType.OCR)
    stats = {"force_reprocess": bool(force), "requested_asset_id": str(asset.pk),
             "source_sha256": asset.sha256, "source_page_count": asset.page_count}
    if upload_item and not asset.is_current and (asset.validation_details or {}).get("staged_file"):
        stats["staged_file"] = True
    return ProcessingJob.objects.create(
        job_type=ProcessingJob.JobType.OCR,
        status=ProcessingJob.Status.PAUSED if paused else ProcessingJob.Status.PENDING,
        upload_item=upload_item,
        edition=asset.edition,
        asset=asset,
        engine=config["mode"],
        settings_version=_settings_version(),
        created_by=actor,
        pause_requested_at=timezone.now() if paused else None,
        stats=stats,
    )


def queue_ocr_job(asset: Asset, *, upload_item=None, actor=None, force: bool = False) -> ProcessingJob:
    job = create_ocr_job(asset, upload_item=upload_item, actor=actor, force=force)
    if job.task_id or job.status in {ProcessingJob.Status.RUNNING, ProcessingJob.Status.PAUSED}:
        return job
    task_id = str(uuid.uuid4())
    job.task_id = task_id
    job.status = ProcessingJob.Status.PENDING
    job.error_code = ""
    job.error_message = ""
    job.finished_at = None
    job.save(
        update_fields=[
            "task_id",
            "status",
            "error_code",
            "error_message",
            "finished_at",
            "updated_at",
        ]
    )
    transaction.on_commit(lambda: dispatch_ocr_job(str(job.id), task_id))
    return job


def dispatch_ocr_job(job_id: str, task_id: str, *, countdown: int = 0) -> bool:
    from ingestion.tasks import process_ocr_job

    try:
        process_ocr_job.apply_async(
            args=[job_id],
            task_id=task_id,
            ignore_result=True,
            countdown=countdown,
        )
    except (KombuOperationalError, OSError, ConnectionError, TimeoutError) as exc:
        changed = ProcessingJob.objects.filter(pk=job_id, task_id=task_id, status=ProcessingJob.Status.PENDING).update(
            status=ProcessingJob.Status.FAILED,
            error_code="queue_unavailable",
            error_message=f"OCR 任务未进入队列：{exc}"[:4000],
            finished_at=timezone.now(),
            updated_at=timezone.now(),
        )
        job = ProcessingJob.objects.filter(pk=job_id, task_id=task_id, status=ProcessingJob.Status.FAILED,
                                          error_code="queue_unavailable").first() if changed else None
        if job and job.edition_id:
            _update_ocr_edition_if_current(job, expected_status=ProcessingJob.Status.FAILED, ocr_status=OcrStatus.FAILED)
        return False
    return True


def create_external_enrichment_job(
    item: UploadItem,
    *,
    actor=None,
    force: bool = False,
) -> ProcessingJob:
    pending = item.processing_jobs.filter(
        job_type=ProcessingJob.JobType.EXTERNAL_ENRICHMENT,
        status__in=[
            ProcessingJob.Status.PENDING,
            ProcessingJob.Status.RUNNING,
            ProcessingJob.Status.PAUSED,
        ],
    ).first()
    if pending and not force:
        return pending
    paused = processing_workload_paused(ProcessingJob.JobType.EXTERNAL_ENRICHMENT)
    return ProcessingJob.objects.create(
        job_type=ProcessingJob.JobType.EXTERNAL_ENRICHMENT,
        status=ProcessingJob.Status.PAUSED if paused else ProcessingJob.Status.PENDING,
        upload_item=item,
        edition=item.edition,
        asset=item.asset,
        engine="metadata-provider-gateway",
        settings_version="provider-gateway-v1",
        created_by=actor,
        pause_requested_at=timezone.now() if paused else None,
    )


def queue_external_enrichment_job(
    item: UploadItem,
    *,
    actor=None,
    force: bool = False,
) -> ProcessingJob:
    job = create_external_enrichment_job(item, actor=actor, force=force)
    if job.task_id or job.status in {ProcessingJob.Status.RUNNING, ProcessingJob.Status.PAUSED}:
        return job
    task_id = str(uuid.uuid4())
    job.task_id = task_id
    job.status = ProcessingJob.Status.PENDING
    job.pause_requested_at = None
    job.error_code = ""
    job.error_message = ""
    job.finished_at = None
    job.save(
        update_fields=[
            "task_id",
            "status",
            "pause_requested_at",
            "error_code",
            "error_message",
            "finished_at",
            "updated_at",
        ]
    )
    transaction.on_commit(lambda: dispatch_external_enrichment_job(str(job.id), task_id))
    return job


def dispatch_external_enrichment_job(job_id: str, task_id: str) -> bool:
    from ingestion.tasks import process_external_enrichment_job

    try:
        process_external_enrichment_job.apply_async(
            args=[job_id],
            task_id=task_id,
            ignore_result=True,
        )
    except (KombuOperationalError, OSError, ConnectionError, TimeoutError) as exc:
        ProcessingJob.objects.filter(pk=job_id, task_id=task_id).update(
            status=ProcessingJob.Status.FAILED,
            error_code="queue_unavailable",
            error_message=f"联网补充任务未进入队列：{exc}"[:4000],
            finished_at=timezone.now(),
            updated_at=timezone.now(),
        )
        return False
    return True


def run_external_enrichment_job(
    job_id: str,
    *,
    task_id: str = "",
    candidate_loader=None,
) -> ProcessingJob:
    job = ProcessingJob.objects.select_related("upload_item__edition__work").get(pk=job_id)
    if task_id and task_id != job.task_id:
        return job
    if job.status == ProcessingJob.Status.CANCELED:
        return job
    if job.status not in {ProcessingJob.Status.PENDING, ProcessingJob.Status.FAILED}:
        return job
    if _pause_requested(job):
        return _mark_job_paused(job)

    # The former batch-wide resolver can include sources beyond the explicit
    # free bibliography allowlist. Preserve old records without resuming that
    # network path after the editor redesign. New lookups use the candidate
    # endpoint and the same SourceRecord/provider gateway directly.
    if candidate_loader is None:
        job.status = ProcessingJob.Status.FAILED
        job.error_code = "explicit_free_lookup_required"
        job.error_message = "自动外部书目补充已退役。请在馆藏工作页点击查找免费来源，原候选和手工值保留。"
        job.finished_at = timezone.now()
        job.save(update_fields=["status", "error_code", "error_message", "finished_at", "updated_at"])
        return job

    job, claimed = _claim_processing_job(job_id, task_id=task_id, progress_floor=5)
    if not claimed:
        return job
    claim_task_id = job.task_id
    job = ProcessingJob.objects.select_related("upload_item__edition__work").get(pk=job_id)
    if job.upload_item is None or job.upload_item.edition_id is None:
        job.status = ProcessingJob.Status.FAILED
        job.error_code = "missing_upload_item"
        job.error_message = "联网补充目标馆藏已经不存在。"
        job.finished_at = timezone.now()
        job.save()
        return job
    try:
        candidates, warnings = (candidate_loader or refresh_remote_candidates)(
            job.upload_item.edition,
            upload_item=job.upload_item,
            should_continue=lambda: not _pause_requested(job),
        )
        candidate_stats = persist_metadata_candidates(
            job.upload_item,
            candidates,
            selected={},
            supersede_sources={candidate.source for candidate in candidates},
        )
        job.stats = {
            "received": len(candidates),
            **candidate_stats,
            "warnings": warnings,
            "sources": sorted({candidate.source for candidate in candidates}),
            "manual_fields_preserved": True,
        }
        if _pause_requested(job):
            job.progress = min(95, max(job.progress, 10))
            job.save(update_fields=["progress", "stats", "updated_at"])
            return _mark_job_paused(job)
        if not _processing_claim_is_current(job, claim_task_id):
            return ProcessingJob.objects.get(pk=job.pk)
        job.status = ProcessingJob.Status.SUCCEEDED
        job.progress = 100
        job.pause_requested_at = None
        job.finished_at = timezone.now()
        job.save()
        return job
    except Exception as exc:
        ProcessingJob.objects.filter(
            pk=job.pk,
            status=ProcessingJob.Status.RUNNING,
            task_id=claim_task_id,
        ).update(
            status=ProcessingJob.Status.FAILED,
            error_code=exc.__class__.__name__,
            error_message=str(exc)[:4000],
            finished_at=timezone.now(),
            updated_at=timezone.now(),
        )
        raise


def queue_page_label_job(asset: Asset, *, upload_item=None, actor=None, force: bool = False) -> ProcessingJob:
    pending = asset.processing_jobs.filter(
        job_type=ProcessingJob.JobType.PAGE_LABELS,
        status__in=[ProcessingJob.Status.PENDING, ProcessingJob.Status.RUNNING],
    ).first()
    if pending and not force:
        return pending
    job = ProcessingJob.objects.create(
        job_type=ProcessingJob.JobType.PAGE_LABELS,
        upload_item=upload_item,
        edition=asset.edition,
        asset=asset,
        engine="pdf-labels-and-ocr-margins",
        settings_version="page-labels-v1",
        created_by=actor,
        task_id=str(uuid.uuid4()),
    )
    transaction.on_commit(lambda: dispatch_page_label_job(str(job.id), job.task_id))
    return job


def dispatch_page_label_job(job_id: str, task_id: str) -> bool:
    from ingestion.tasks import process_page_label_job

    try:
        process_page_label_job.apply_async(
            args=[job_id],
            task_id=task_id,
            ignore_result=True,
        )
    except (KombuOperationalError, OSError, ConnectionError, TimeoutError) as exc:
        ProcessingJob.objects.filter(pk=job_id, task_id=task_id).update(
            status=ProcessingJob.Status.FAILED,
            error_code="queue_unavailable",
            error_message=f"页码识别任务未进入队列：{exc}"[:4000],
            finished_at=timezone.now(),
            updated_at=timezone.now(),
        )
        return False
    return True


def run_page_label_job(job_id: str, *, task_id: str = "") -> ProcessingJob:
    job = ProcessingJob.objects.select_related("asset__edition").get(pk=job_id)
    if task_id and job.task_id and task_id != job.task_id:
        return job
    if job.status == ProcessingJob.Status.CANCELED:
        return job
    job, claimed = _claim_processing_job(
        job_id,
        task_id=task_id,
        progress_floor=10,
    )
    if not claimed:
        return job
    claim_task_id = job.task_id
    job = ProcessingJob.objects.select_related("asset__edition").get(pk=job_id)
    if job.asset is None:
        job.status = ProcessingJob.Status.FAILED
        job.error_code = "missing_asset"
        job.error_message = "页码识别目标文件已经不存在。"
        job.finished_at = timezone.now()
        job.save()
        return job
    try:
        with transaction.atomic():
            current = ProcessingJob.objects.select_for_update().get(pk=job.pk)
            if not _processing_claim_is_current(current, claim_task_id):
                return current
            # Inferred labels participate in the interpretation checksum. A
            # published source must therefore receive a separate draft, just
            # like manual page mapping, and never an in-place Page mutation.
            from catalog.models import DocumentRevision
            from catalog.services.document_intelligence import synchronize_document_revision
            source = current.asset
            prior = DocumentRevision.objects.filter(asset=source, is_active=True).first()
            target = stage_document_asset(source, stage_key=f"page-label-job:{current.pk}")
            result = infer_page_labels(target)
            if prior:
                result["document_intelligence"] = synchronize_document_revision(target,
                    parser_name=prior.parser_name, parser_version=prior.parser_version,
                    extraction_method=prior.extraction_method, extraction_version=prior.extraction_version,
                    ocr_provider=prior.ocr_provider, ocr_model=prior.ocr_model, ocr_version=prior.ocr_version,
                    actor=current.created_by, schedule_claims=False, schedule_outline=False)
            result.update(source_asset_id=str(source.pk), target_asset_id=str(target.pk),
                          publication_changed=False, staged=source.pk != target.pk)
            current.asset = target
            current.status = ProcessingJob.Status.SUCCEEDED
            current.progress = 100
            current.stats = result
            current.error_code = ""
            current.error_message = ""
            current.finished_at = timezone.now()
            current.save()
            return current
    except Exception as exc:
        ProcessingJob.objects.filter(
            pk=job.pk,
            status=ProcessingJob.Status.RUNNING,
            task_id=claim_task_id,
        ).update(
            status=ProcessingJob.Status.FAILED,
            error_code=exc.__class__.__name__,
            error_message=str(exc)[:4000],
            finished_at=timezone.now(),
            updated_at=timezone.now(),
        )
        raise


def _query_lexicon_candidate_job_key(asset: Asset, source_checksum: str) -> str:
    digest = sha256(
        (
            f"{asset.id}:{QUERY_LEXICON_CANDIDATE_EXTRACTION_VERSION}:"
            f"{source_checksum}"
        ).encode("utf-8")
    ).hexdigest()
    return f"query-lexicon-candidates:{digest}"[:128]


def create_query_lexicon_candidate_job(
    asset: Asset,
    *,
    upload_item=None,
    actor=None,
    force: bool = False,
) -> ProcessingJob:
    asset = Asset.objects.select_related("edition").get(pk=asset.pk)
    source_checksum = candidate_source_checksum(asset)
    idempotency_key = _query_lexicon_candidate_job_key(asset, source_checksum)
    existing = ProcessingJob.objects.filter(idempotency_key=idempotency_key).first()
    if existing is not None:
        if not force or existing.status in {
            ProcessingJob.Status.PENDING,
            ProcessingJob.Status.RUNNING,
            ProcessingJob.Status.SUCCEEDED,
        }:
            return existing
        stats = dict(existing.stats or {})
        stats["manual_retry"] = {
            "requested_at": timezone.now().isoformat(),
            "previous_status": existing.status,
            "previous_error_code": existing.error_code,
        }
        existing.status = ProcessingJob.Status.PENDING
        existing.task_id = ""
        existing.attempt = 0
        existing.error_code = ""
        existing.error_message = ""
        existing.error_kind = ""
        existing.started_at = None
        existing.finished_at = None
        existing.stats = stats
        if actor is not None and existing.created_by_id is None:
            existing.created_by = actor
        existing.save()
        return existing
    return ProcessingJob.objects.create(
        job_type=ProcessingJob.JobType.QUERY_LEXICON_CANDIDATES,
        upload_item=upload_item,
        edition=asset.edition,
        asset=asset,
        engine=QUERY_LEXICON_CANDIDATE_EXTRACTION_VERSION,
        settings_version=QUERY_LEXICON_CANDIDATE_EXTRACTION_VERSION,
        idempotency_key=idempotency_key,
        created_by=actor,
        stats={"source_checksum": source_checksum},
    )


def queue_query_lexicon_candidate_job(
    asset: Asset,
    *,
    upload_item=None,
    actor=None,
    force: bool = False,
) -> ProcessingJob:
    job = create_query_lexicon_candidate_job(
        asset,
        upload_item=upload_item,
        actor=actor,
        force=force,
    )
    if job.task_id or job.status in {
        ProcessingJob.Status.RUNNING,
        ProcessingJob.Status.SUCCEEDED,
    }:
        return job
    task_id = str(uuid.uuid4())
    job.status = ProcessingJob.Status.PENDING
    job.task_id = task_id
    job.error_code = ""
    job.error_message = ""
    job.finished_at = None
    job.save(
        update_fields=[
            "status",
            "task_id",
            "error_code",
            "error_message",
            "finished_at",
            "updated_at",
        ]
    )
    transaction.on_commit(
        lambda: dispatch_query_lexicon_candidate_job(str(job.id), task_id)
    )
    return job


def dispatch_query_lexicon_candidate_job(job_id: str, task_id: str) -> bool:
    from ingestion.tasks import process_query_lexicon_candidate_job

    try:
        process_query_lexicon_candidate_job.apply_async(
            args=[job_id],
            task_id=task_id,
            ignore_result=True,
        )
    except (KombuOperationalError, OSError, ConnectionError, TimeoutError) as exc:
        ProcessingJob.objects.filter(pk=job_id, task_id=task_id).update(
            status=ProcessingJob.Status.FAILED,
            error_code="queue_unavailable",
            error_message=f"术语候选任务未进入队列：{exc}"[:4000],
            finished_at=timezone.now(),
            updated_at=timezone.now(),
        )
        return False
    return True


def run_query_lexicon_candidate_job(
    job_id: str,
    *,
    task_id: str = "",
) -> ProcessingJob:
    job = ProcessingJob.objects.select_related("asset__edition__work").get(pk=job_id)
    if task_id and task_id != job.task_id:
        return job
    if job.status == ProcessingJob.Status.CANCELED:
        return job
    job, claimed = _claim_processing_job(
        job_id,
        task_id=task_id,
        progress_floor=10,
    )
    if not claimed:
        return job
    claim_task_id = job.task_id
    job = ProcessingJob.objects.select_related("asset__edition__work").get(pk=job_id)
    if job.asset is None:
        job.status = ProcessingJob.Status.FAILED
        job.error_code = "missing_asset"
        job.error_message = "术语候选提取目标文件已经不存在。"
        job.finished_at = timezone.now()
        job.save()
        return job
    try:
        result = scan_asset_for_query_lexicon_candidates(job.asset, commit=True)
        result.pop("_unique_pair_fingerprints", None)
        if not _processing_claim_is_current(job, claim_task_id):
            return ProcessingJob.objects.get(pk=job.pk)
        job.status = ProcessingJob.Status.SUCCEEDED
        job.progress = 100
        job.stats = {**(job.stats or {}), **result}
        job.error_code = ""
        job.error_message = ""
        job.finished_at = timezone.now()
        job.save()
        return job
    except Exception as exc:
        ProcessingJob.objects.filter(
            pk=job.pk,
            status=ProcessingJob.Status.RUNNING,
            task_id=claim_task_id,
        ).update(
            status=ProcessingJob.Status.FAILED,
            error_code=exc.__class__.__name__,
            error_message=str(exc)[:4000],
            finished_at=timezone.now(),
            updated_at=timezone.now(),
        )
        raise


def ocr_page_selection(asset: Asset, job: ProcessingJob | None = None) -> tuple[int, list[int], list[int]]:
    protected = set(asset.pages.filter(is_text_manual=True).values_list("index", flat=True))
    if not job or ((job.stats or {}).get("task_options") or {}).get("skip_reviewed", True):
        protected.update(asset.pages.filter(reviewed_text_revision__isnull=False).values_list("index", flat=True))
    if job and (job.stats or {}).get("requested_mode") in {"all_pages", "selected_pages"}:
        count = int(job.stats.get("total_pages") or asset.page_count)
        completed = set(job.stats.get("completed_page_indexes") or [])
        targets = [index for index in job.stats.get("requested_page_indexes", list(range(1, count + 1))) if index not in protected]
        return count, targets, [index for index in targets if index not in completed]
    rows = list(
        asset.pages.order_by("index").values_list("index", "text_source")
    )
    document_page_count = int(asset.page_count or (rows[-1][0] if rows else 0))
    configured_targets = (asset.validation_details or {}).get(
        "ocr_required_page_indexes"
    )
    if isinstance(configured_targets, list):
        targets = sorted(
            {
                int(index)
                for index in configured_targets
                if str(index).isdigit() and 1 <= int(index) <= document_page_count
            }
        )
    else:
        # Assets created before per-page detection deliberately keep the old
        # whole-document behavior so an in-flight OCR job never skips pages.
        targets = list(range(1, document_page_count + 1))
    completed = {
        int(index)
        for index, text_source in rows
        if text_source in {Page.TextSource.OCR, Page.TextSource.HYBRID}
    }
    targets = [index for index in targets if index not in protected]
    remaining = [index for index in targets if index not in completed]
    return document_page_count, targets, remaining


def _remaining_ocr_page_indexes(asset: Asset, job: ProcessingJob | None = None) -> tuple[int, int, list[int]]:
    page_count, targets, remaining = ocr_page_selection(asset, job)
    return page_count, len(targets), remaining


@transaction.atomic
def _stage_ocr_job_asset(job: ProcessingJob) -> ProcessingJob:
    Edition.objects.select_for_update().get(pk=job.edition_id)
    locked = ProcessingJob.objects.select_for_update(of=("self",)).select_related("asset__edition").get(pk=job.pk)
    if locked.status != "running" or locked.task_id != job.task_id:
        raise OCRClaimSuperseded()
    if locked.asset is None:
        return locked
    from .catalog_ocr import ensure_source_current

    ensure_source_current(locked)
    if locked.stats.get("staged_file"):
        return locked
    if (locked.stats or {}).get("staging_asset_id") == str(locked.asset_id):
        return locked
    staged = stage_document_asset(
        locked.asset, stage_key=f"ocr-job:{locked.pk}",
        reset_ocr=bool((locked.stats or {}).get("force_reprocess")) and (locked.stats or {}).get("requested_mode") not in {"all_pages", "selected_pages"},
    )
    if staged.pk != locked.asset_id:
        locked.stats = {
            **dict(locked.stats or {}), "text_source_asset_id": str(locked.asset_id),
            "staging_asset_id": str(staged.pk),
        }
        locked.asset = staged
        locked.save(update_fields=["asset", "stats", "updated_at"])
    return locked


def _ocr_phase(job, stats, phase, *, pages=()):
    stats.update(ocr_phase=phase, active_page_indexes=list(pages), phase_started_at=timezone.now().isoformat())
    _write_ocr_checkpoint(job, stats=stats, heartbeat_at=timezone.now())


@transaction.atomic
def _save_claimed_ocr_progress(job, asset, claim_task_id):
    Edition.objects.select_for_update().get(pk=job.edition_id)
    current = ProcessingJob.objects.select_for_update().filter(pk=job.pk, status="running", task_id=claim_task_id).first()
    if current is None:
        raise OCRClaimSuperseded()
    if current.stats.get("staged_file"):
        from .catalog_ocr import ensure_source_current
        ensure_source_current(current)
    asset.save(update_fields=["validation_details", "updated_at"])


@transaction.atomic
def _persist_claimed_ocr_pages(job, pages, claim_task_id):
    Edition.objects.select_for_update().get(pk=job.edition_id)
    current = ProcessingJob.objects.select_for_update(of=("self",)).select_related("edition").get(pk=job.pk)
    if current.status != "running" or current.task_id != claim_task_id:
        return False
    from .catalog_ocr import ensure_source_current

    ensure_source_current(current)
    page_models = dict(current.stats.get("page_models") or {})
    if "page_models" not in current.stats and current.stats.get("processed_pages"):
        # A resumed job may contain pages from a retired engine. Preserve that
        # provenance; never assign the newly selected model to old results.
        old_indexes = current.stats.get("completed_page_indexes") or list(
            job.asset.pages.filter(text_source__in=[Page.TextSource.OCR, Page.TextSource.HYBRID])
            .values_list("index", flat=True))
        for index in old_indexes:
            page_models[str(index)] = {"provider": current.stats.get("engine") or job.asset.extraction_method,
                "model": current.stats.get("last_ocr_model", ""), "legacy": True}
    # Rechecking a reviewed (unchanged) page requires an explicit opt-in.
    # A manual correction is always protected by persist_pages, even then.
    if (current.stats.get("task_options") or {}).get("skip_reviewed", True):
        if job.asset.pages.filter(index__in=[p.index for p in pages], reviewed_text_revision__isnull=False).exists():
            raise ValueError("本批包含人工核验页，已保留原文。请刷新并重新选择识别范围。")
    persist_page_batch(job.asset, pages)
    protected = set(job.asset.pages.filter(is_text_manual=True).values_list("index", flat=True))
    page_models.update({str(page.index): page.ocr_metadata for page in pages
                        if page.ocr_metadata and page.index not in protected})
    job.stats = {**current.stats, "page_models": page_models}
    if current.stats.get("requested_mode") in {"all_pages", "selected_pages"}:
        completed = sorted(set(current.stats.get("completed_page_indexes") or []).union(page.index for page in pages))
        job.stats.update(completed_page_indexes=completed, processed_pages=len(completed), remaining_pages=max(0, current.stats["target_pages"] - len(completed)), active_page_indexes=[])
    current.stats = job.stats
    current.save(update_fields=["stats", "updated_at"])
    return True


@transaction.atomic
def _finish_staged_ocr(job, stats, provider):
    """Keep candidate text private. Only explicit reader adoption may activate it."""
    from catalog.services.document_intelligence import synchronize_native_extraction, synchronize_ocr_completion
    from .catalog_ocr import ensure_source_current

    Edition.objects.select_for_update().get(pk=job.edition_id)
    current = ProcessingJob.objects.select_for_update().filter(
        pk=job.pk, status=ProcessingJob.Status.RUNNING, task_id=job.task_id,
    ).first()
    if not current or not current.stats.get("staged_file"):
        raise OCRClaimSuperseded()
    asset = ensure_source_current(current)
    count, targets, remaining = ocr_page_selection(asset, current)
    if remaining:
        raise ValueError("候选阅读副本仍有待识别页面，请从原任务继续。")
    if not targets:
        # Every target was protected after enqueue. Never claim machine output
        # or leave a fully reviewed candidate permanently pending adoption.
        provider = ""
        asset.validation_details["ocr_required_page_indexes"] = []
        stats.update(ocr_skipped="protected_pages", processed_pages=0)
    asset.extraction_method = provider or "embedded"
    asset.validation_details = {
        **asset.validation_details, "ocr_pages": len(targets), "ocr_engine": provider,
        "ocr_finished_at": timezone.now().isoformat(),
    }
    asset.save(update_fields=["extraction_method", "validation_details", "updated_at"])
    if targets:
        stats["document_intelligence"] = synchronize_ocr_completion(
            asset, page_indexes=targets, provider=provider, model=stats.get("last_ocr_model", ""),
            provider_version=stats.get("last_ocr_configuration") or job.settings_version,
            schedule_claims=False, schedule_outline=False, actor=job.created_by,
        )
    else:
        stats["document_intelligence"] = synchronize_native_extraction(
            asset, schedule_claims=False, schedule_outline=False, actor=job.created_by,
        )
    stats.update(pages=count, target_pages=len(targets), engine=provider,
                 ocr_phase="complete", active_page_indexes=[], publication_changed=False)
    _write_ocr_checkpoint(job, status=ProcessingJob.Status.SUCCEEDED, progress=100,
                          stats=stats, finished_at=timezone.now())
    return job


@transaction.atomic
def _publish_ocr_result(job, stats, claim_task_id):
    edition = Edition.objects.select_for_update().get(pk=job.edition_id)
    current = ProcessingJob.objects.select_for_update(of=("self",)).select_related("edition").get(pk=job.pk)
    if current.status != "running" or current.task_id != claim_task_id:
        return False
    from .catalog_ocr import ensure_source_current

    ensure_source_current(current)
    from catalog.services.publication_commands import catalog_publication_state

    edition.ocr_status = OcrStatus.SUCCEEDED
    edition.page_label_status = (
        PageLabelStatus.READY if not job.asset.pages.exclude(
            label_source__in=[Page.LabelSource.MANUAL, Page.LabelSource.PDF_PAGE_LABELS]
        ).exists() else PageLabelStatus.NEEDS_REVIEW
    )
    edition.semantic_index_status = SemanticIndexStatus.PENDING
    edition.save(update_fields=["ocr_status", "page_label_status", "semantic_index_status", "updated_at"])

    may_update_public = edition.state == PublicationState.PUBLISHED
    if current.stats.get("requested_mode") in {"all_pages", "selected_pages"}:
        may_update_public = catalog_publication_state(edition)["catalog_revision_active"]
    if may_update_public:
        intelligence = stats.get("document_intelligence") or {}
        document_revision_id = intelligence.get("revision_id")
        if intelligence.get("status") != "ready" or not document_revision_id:
            raise ValueError("正文质量与引用信息未能完成，新正文尚未发布。")
        from catalog.services.knowledge_publication import create_catalog_publication_event

        event = create_catalog_publication_event(
            edition, event_type=KnowledgePublicationEvent.EventType.CATALOG_UPDATED,
            changed_fields=["ocr", "fulltext"], actor=job.created_by,
            idempotency_key=f"ocr-doc:{document_revision_id}", content_asset_id=job.asset_id,
            provenance={"source": "ocr_completion", "processing_job_id": str(job.pk)},
        )
        stats["knowledge_publication_event_id"] = str(event.pk)
    elif job.stats.get("staging_asset_id") and not may_update_public:
        # A withdrawn historical PDF still uses a new text interpretation.
        # Make it available for the next explicit publication without publishing it.
        Asset.objects.filter(edition=edition, kind=Asset.Kind.NORMALIZED, is_current=True).exclude(pk=job.asset_id).update(is_current=False, updated_at=timezone.now())
        Asset.objects.filter(pk=job.asset_id).update(is_current=True, updated_at=timezone.now())
    stats.update({key: current.stats[key] for key in ("after_processing", "concept_alignment") if key in current.stats})
    current.stats = stats
    current.save(update_fields=["stats", "updated_at"])
    return True


def run_ocr_job(job_id: str, *, task_id: str = "") -> ProcessingJob:
    job = ProcessingJob.objects.select_related("asset__edition").get(pk=job_id)
    if task_id and task_id != job.task_id:
        return job
    if job.status == ProcessingJob.Status.CANCELED:
        return job
    if job.status not in {ProcessingJob.Status.PENDING, ProcessingJob.Status.FAILED}:
        return job
    if job.status == ProcessingJob.Status.FAILED and job.attempt >= job.max_attempts:
        return job

    if _pause_requested(job):
        if job.asset_id:
            _update_ocr_edition_if_current(job, ocr_status=OcrStatus.PENDING)
        return _mark_job_paused(job)

    job, claimed = _claim_processing_job(
        job_id,
        task_id=task_id,
        ocr_batch=True,
        progress_floor=5,
    )
    if not claimed:
        return job
    claim_task_id = job.task_id
    if job.asset is None:
        try:
            _write_ocr_checkpoint(job, status=ProcessingJob.Status.FAILED, error_code="missing_asset",
                                  error_message="OCR 目标文件已经不存在。", finished_at=timezone.now())
        except OCRClaimSuperseded:
            return ProcessingJob.objects.get(pk=job.pk)
        return job
    asset = job.asset
    edition = asset.edition
    stats = dict(job.stats or {})

    cleanup = None
    next_task_id = ""
    next_delay = 0
    try:
        _ocr_phase(job, stats, "preparing")
        job = _stage_ocr_job_asset(job)
        _update_ocr_edition_if_current(job, ocr_status=OcrStatus.RUNNING)
        asset = job.asset
        edition = asset.edition
        stats = dict(job.stats or {})
        document_page_count, target_page_count, remaining = _remaining_ocr_page_indexes(asset, job)
        if document_page_count <= 0:
            raise ValueError("OCR 目标文件没有可处理的页面。")

        provider = str(stats.get("engine") or asset.extraction_method or "rapidocr_nas")
        from .processing_retry import selected_ocr_remaining
        selected_remaining = selected_ocr_remaining(stats, remaining)
        if selected_remaining:
            batch_size = 1  # Persist each page before requesting the next one.
            batch_indexes = selected_remaining[:batch_size]
            local_path, cleanup = materialize_field_file(asset.file)
            stats.update(total_pages=document_page_count, target_pages=target_page_count,
                         processed_pages=target_page_count-len(remaining), remaining_pages=len(remaining))
            _ocr_phase(job, stats, "recognizing", pages=batch_indexes)
            from .ocr_heartbeat import ocr_request_lease
            identity = sha256(f"{job.pk}:{asset.pk}:{asset.sha256}:{batch_indexes}".encode()).hexdigest()
            from .ocr_transfer import active_ocr_config, bound_ocr_service, target_version
            with bound_ocr_service(stats.get("ocr_service_binding"), job_id=job.pk, upload_item_id=job.upload_item_id), ocr_request_lease(job, identity):
                pages, provider = extract_ocr_page_batch(local_path, batch_indexes, **({"task_options": stats["task_options"]} if stats.get("task_options") else {}))
                used_config = active_ocr_config.get()
            returned_indexes = {page.index for page in pages}
            if returned_indexes != set(batch_indexes) or len(pages) != len(batch_indexes):
                raise ValueError(
                    "OCR 批次返回页码与请求不一致："
                    f"请求 {batch_indexes[0]}-{batch_indexes[-1]}，"
                    f"返回 {sorted(returned_indexes)}。"
                )
            if not _persist_claimed_ocr_pages(job, pages, claim_task_id):
                return ProcessingJob.objects.get(pk=job.pk)
            stats = dict(job.stats or {})

            document_page_count, target_page_count, remaining = _remaining_ocr_page_indexes(asset, job)
            processed_pages = target_page_count - len(remaining)
            providers = list(stats.get("providers") or [])
            for metadata in stats.get("page_models", {}).values():
                if metadata.get("provider") and metadata["provider"] not in providers:
                    providers.append(metadata["provider"])
            if provider not in providers:
                providers.append(provider)
            stats.update(
                {
                    "engine": provider,
                    "last_ocr_model": pages[-1].ocr_metadata.get("model", ""),
                    "last_ocr_model_revision": pages[-1].ocr_metadata.get("model_revision", ""),
                    "last_ocr_configuration": target_version(used_config, "remote" if provider == "remote_ocr" else "nas"),
                    "providers": providers,
                    "total_pages": document_page_count,
                    "target_pages": target_page_count,
                    "processed_pages": processed_pages,
                    "remaining_pages": len(remaining),
                    "page_batch_size": batch_size,
                    "active_page_indexes": [],
                    "last_batch_page_indexes": batch_indexes,
                    "completed_batches": int(stats.get("completed_batches") or 0) + 1,
                }
            )
            asset.validation_details = {
                **(asset.validation_details or {}),
                "ocr_progress": {
                    "processed_pages": processed_pages,
                    "target_pages": target_page_count,
                    "document_pages": document_page_count,
                    "last_batch_page_indexes": batch_indexes,
                    "updated_at": timezone.now().isoformat(),
                },
            }
            _save_claimed_ocr_progress(job, asset, claim_task_id)
            progress = min(
                90,
                max(
                    5,
                    5
                    + round(
                        (processed_pages / max(target_page_count, 1)) * 85
                    ),
                ),
            )
            _write_ocr_checkpoint(job, progress=progress, engine=provider, stats=stats)

        # A selected retry never declares the other original pages complete.
        selection = stats.get("retry_selection") or {}
        if selection.get("state") == "active" and not selected_ocr_remaining(stats, remaining):
            stats["retry_selection"] = {**selection, "state": "completed", "finished_at": timezone.now().isoformat()}
            _write_ocr_checkpoint(job, stats=stats)
            if remaining:
                _update_ocr_edition_if_current(job, ocr_status=OcrStatus.PENDING)
                return _mark_job_paused(job)

        # OCR is cooperative. A running batch is allowed to finish and persist
        # its pages before a pause takes effect, so resume can continue from
        # the remaining page indexes without revoking a worker task.
        if _pause_requested(job):
            _update_ocr_edition_if_current(job, ocr_status=OcrStatus.PENDING)
            return _mark_job_paused(job)

        if remaining:
            if not _processing_claim_is_current(job, claim_task_id):
                return ProcessingJob.objects.get(pk=job.pk)
            queued_task_id = str(uuid.uuid4())
            _write_ocr_checkpoint(job, status=ProcessingJob.Status.PENDING, task_id=queued_task_id, finished_at=None)
            next_task_id = queued_task_id
        else:
            stats.update(
                {
                    "engine": provider,
                    "total_pages": document_page_count,
                    "target_pages": target_page_count,
                    "processed_pages": target_page_count,
                    "remaining_pages": 0,
                }
            )

        if not next_task_id:
            _write_ocr_checkpoint(job, progress=92, stats=stats)
            _ocr_phase(job, stats, "finalizing")

        if next_task_id:
            return job

        if stats.get("staged_file"):
            return _finish_staged_ocr(job, stats, provider)

        asset.page_count = document_page_count
        asset.extraction_method = provider
        asset.validation_status = Asset.ValidationStatus.VALID
        asset.validation_details = {
            **(asset.validation_details or {}),
            "ocr_pages": target_page_count,
            "ocr_engine": provider,
            "ocr_finished_at": timezone.now().isoformat(),
        }
        asset.save(
            update_fields=[
                "page_count",
                "extraction_method",
                "validation_status",
                "validation_details",
                "updated_at",
            ]
        )

        configured_ocr_pages = (asset.validation_details or {}).get(
            "ocr_required_page_indexes"
        )
        if stats.get("requested_mode") in {"all_pages", "selected_pages"}:
            completed_ocr_pages = list(stats.get("completed_page_indexes") or [])
        elif isinstance(configured_ocr_pages, list):
            completed_ocr_pages = sorted(
                {
                    int(index)
                    for index in configured_ocr_pages
                    if str(index).isdigit() and int(index) > 0
                }
            )
        else:
            completed_ocr_pages = list(
                asset.pages.filter(
                    text_source__in=[Page.TextSource.OCR, Page.TextSource.HYBRID]
                )
                .order_by("index")
                .values_list("index", flat=True)
            )
        runtime_config = ocr_runtime_config()
        if not _processing_claim_is_current(job, claim_task_id):
            return ProcessingJob.objects.get(pk=job.pk)
        stats["document_intelligence"] = best_effort_ocr_completion(
            asset,
            page_indexes=completed_ocr_pages,
            provider=provider,
            model=("mixed; see OCR job page_models" if len({
                (item.get("provider"), item.get("model"), item.get("model_revision"))
                for item in stats.get("page_models", {}).values()
            }) > 1 else stats.get("last_ocr_model", "")),
            provider_version=(
                stats.get("last_ocr_configuration") or job.settings_version
                or runtime_config["saved_configuration_version"]
            ),
            actor=job.created_by,
        )
        if job.upload_item_id:
            try:
                stats["front_matter_intelligence"] = run_front_matter_intelligence(
                    asset,
                    upload_item=job.upload_item,
                    actor=job.created_by,
                    schedule_ocr=False,
                )
                stats.pop("front_matter_warning", None)
                stats["external_corroboration"] = "explicit_free_lookup_required"
            except Exception as exc:
                # Front-matter candidates are derived and remain optional for
                # reading and publication.  The OCR result itself stays valid.
                stats["front_matter_warning"] = str(exc)[:2000]

        try:
            place_evidence = detect_publication_places(
                asset,
                force=True,
                allow_targeted_ocr=False,
            )
            stats["publication_place_candidates"] = len(place_evidence)
            stats.pop("publication_place_warning", None)
        except Exception as exc:
            # Metadata enrichment must not turn a usable OCR result into a
            # failed reading artifact.
            stats["publication_place_warning"] = str(exc)[:2000]
        if job.upload_item_id:
            try:
                taxonomy_candidates = controlled_vocabulary_candidates_for_asset(asset)
                stats["taxonomy_candidates"] = persist_controlled_vocabulary_candidates(
                    job.upload_item,
                    taxonomy_candidates,
                )
                stats.pop("taxonomy_candidate_warning", None)
            except Exception as exc:
                stats["taxonomy_candidate_warning"] = str(exc)[:2000]
        reason_counts = (asset.validation_details or {}).get("ocr_reason_counts") or {}
        should_build_ocr_pdf = (
            stats.get("requested_mode") in {"all_pages", "selected_pages"} or not reason_counts
            or any(reason_counts.get(key) for key in ("scanned_page", "invalid_text_layer"))
        )
        if should_build_ocr_pdf:
            _ocr_phase(job, stats, "pdf")
            try:
                derivative = create_searchable_ocr_pdf(
                    asset,
                    processor=provider,
                    processor_version=job.settings_version or "runtime-default",
                )
                stats["ocr_pdf"] = {
                    "asset_id": str(derivative.id),
                    "version": derivative.version,
                    "sha256": derivative.sha256,
                    "validation_status": derivative.validation_status,
                }
                stats.pop("ocr_pdf_warning", None)
                unlocated_blocks = (derivative.validation_details or {}).get("unlocated_blocks", 0)
                if unlocated_blocks:
                    stats["ocr_pdf_warning"] = f"{unlocated_blocks} 个文字块缺少可靠坐标，下载副本保留对应原图；独立 OCR 正文仍可用。"
            except Exception as exc:
                # The independent OCR text layer remains usable even when a
                # downloadable derivative cannot be produced.
                stats["ocr_pdf_warning"] = str(exc)[:2000]
        else:
            stats["ocr_pdf_skipped"] = "原文件已有视觉与原生文字，仅补充缺失文字层。"

        # OCR prepares one immutable text interpretation. Only its explicit
        # publication event may update the reader-facing derived systems.
        _ocr_phase(job, stats, "publishing")
        if not _publish_ocr_result(job, stats, claim_task_id):
            return ProcessingJob.objects.get(pk=job.pk)
        if stats.get("ocr_pdf"):
            try:
                from catalog.services.outline_exports import refresh_bookmarked_ocr
                from distribution.services import validated_ocr_rendition
                refresh_bookmarked_ocr(asset, validated_ocr_rendition(asset))
                stats.pop("bookmark_refresh_warning", None)
            except Exception as exc:
                stats["bookmark_refresh_warning"] = str(exc)[:2000]
        try:
            from .processing_followup import run_concept_followup
            stats["theory_suggestions"] = run_concept_followup(job)
            stats.pop("theory_suggestion_warning", None)
        except Exception as exc:
            stats["theory_suggestion_warning"] = str(exc)[:2000]
        try:
            queue_page_label_job(asset, upload_item=job.upload_item, actor=job.created_by, force=True)
            stats.pop("page_label_warning", None)
        except Exception as exc:
            # Text and its publication event are already durable; retain the
            # optional page-label failure instead of re-running paid OCR.
            stats["page_label_warning"] = str(exc)[:2000]
        if not _processing_claim_is_current(job, claim_task_id):
            return ProcessingJob.objects.get(pk=job.pk)
        stats.update(
            {
                "pages": document_page_count,
                "target_pages": target_page_count,
                "engine": provider,
                "ocr_phase": "complete",
                "active_page_indexes": [],
            }
        )
        _write_ocr_checkpoint(job, status=ProcessingJob.Status.SUCCEEDED, progress=100,
                              stats=stats, finished_at=timezone.now())
        return job
    except OCRClaimSuperseded:
        return ProcessingJob.objects.get(pk=job.pk)
    except OCRServiceBusy:
        # A full healthy OCR queue is not a failed recognition attempt. Keep
        # the session and checkpoint, but issue a new delivery claim.
        with transaction.atomic():
            Edition.objects.select_for_update().get(pk=job.edition_id)
            current = ProcessingJob.objects.select_for_update().filter(
                pk=job.pk, status=ProcessingJob.Status.RUNNING, task_id=claim_task_id,
            ).first()
            if current:
                next_task_id = str(uuid.uuid4())
                next_delay = 30
                current.status = ProcessingJob.Status.PENDING
                current.task_id = next_task_id
                current.stats = {**current.stats, "phase": "queued", "service_activity": "queued"}
                current.save(update_fields=["status", "task_id", "stats", "updated_at"])
                _update_ocr_edition_if_current(current, ocr_status=OcrStatus.PENDING)
        return job
    except Exception as exc:
        if _processing_claim_is_current(job, claim_task_id):
            _update_ocr_edition_if_current(job, ocr_status=OcrStatus.FAILED)
            ProcessingJob.objects.filter(
                pk=job.pk,
                status=ProcessingJob.Status.RUNNING,
                task_id=claim_task_id,
            ).update(
                status=ProcessingJob.Status.FAILED,
                error_code=exc.__class__.__name__,
                error_message=str(exc)[:4000],
                finished_at=timezone.now(),
                updated_at=timezone.now(),
            )
        raise
    finally:
        if cleanup:
            cleanup()
        if next_task_id:
            if next_delay:
                dispatch_ocr_job(str(job.id), next_task_id, countdown=next_delay)
            else:
                dispatch_ocr_job(str(job.id), next_task_id)
            job.refresh_from_db()
