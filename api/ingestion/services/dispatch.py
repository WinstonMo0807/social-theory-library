"""Durable dispatch for PDF ingestion tasks.

The database is the source of truth for task state.  Celery's result backend is
deliberately not used because losing that optional Redis connection must not
lose an uploaded PDF or hide its progress from the administration UI.
"""

from __future__ import annotations

from datetime import timedelta
import uuid

from django.conf import settings
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from ingestion.models import ProcessingAttempt, UploadItem

from .prerequisites import initial_ingestion_ready, initial_ingestion_ready_query
from .execution_guard import upload_writer, broker_task_ids


TERMINAL_STATUSES = {
    UploadItem.Status.PUBLISHED,
    UploadItem.Status.WITHDRAWN,
    UploadItem.Status.DELETED,
}

ACTIVE_STATUSES = {
    UploadItem.Status.VALIDATING,
    UploadItem.Status.DEDUPLICATING,
    UploadItem.Status.EXTRACTING,
    UploadItem.Status.OCR,
    UploadItem.Status.METADATA,
    UploadItem.Status.LINKING,
    UploadItem.Status.INDEXING,
    UploadItem.Status.PREPARING_PUBLIC_ASSET,
    UploadItem.Status.SYNCING_CLOUD,
}


def _task_for_kind(kind: str):
    # Import lazily so task auto-discovery can import the pipeline without a
    # circular import through this module.
    from ingestion.tasks import process_reviewed_upload_item, process_upload_item

    if kind == UploadItem.DispatchKind.REVIEWED:
        return process_reviewed_upload_item
    return process_upload_item


def _record_dispatch_attempt(item: UploadItem, *, status: str, error: Exception | None = None) -> None:
    ProcessingAttempt.objects.create(
        upload_item=item,
        stage="task_dispatch",
        attempt_number=max(1, item.dispatch_attempts),
        status=status,
        finished_at=timezone.now(),
        output_summary={
            "task_id": item.dispatch_task_id,
            "kind": item.dispatch_kind,
        },
        error_code=error.__class__.__name__ if error else "",
        error_message=str(error)[:4000] if error else "",
        log_excerpt=(
            "任务已经写入后台队列。"
            if error is None
            else "PDF 已安全保存，但任务队列暂时不可用，系统会自动再次派发。"
        ),
    )


def dispatch_upload_item(item_id: str, task_id: str) -> bool:
    """Publish one already-persisted dispatch to Celery without raising to HTTP."""

    item = UploadItem.objects.filter(pk=item_id).first()
    if item is None or item.dispatch_task_id != task_id or item.status in TERMINAL_STATUSES:
        return False
    if not initial_ingestion_ready(item, kind=item.dispatch_kind):
        defer_initial_dispatch(item.id, task_id)
        return False
    task = _task_for_kind(item.dispatch_kind)
    try:
        task.apply_async(args=[str(item.id)], task_id=task_id, ignore_result=True)
    except Exception as exc:
        now = timezone.now()
        UploadItem.objects.filter(pk=item.id, dispatch_task_id=task_id).update(
            dispatch_status=UploadItem.DispatchStatus.FAILED,
            dispatch_error=str(exc)[:4000],
            error_code="queue_unavailable",
            error_message=(
                "PDF 已经保存，后台任务队列暂时不可用。"
                "系统将在 Redis 与 worker 恢复后自动重新派发。"
            ),
            updated_at=now,
        )
        item.refresh_from_db()
        _record_dispatch_attempt(item, status="failed", error=exc)
        return False

    now = timezone.now()
    # A fast worker may already have changed PENDING to RUNNING.  Never move
    # that state backwards to QUEUED.
    UploadItem.objects.filter(
        pk=item.id,
        dispatch_task_id=task_id,
        dispatch_status=UploadItem.DispatchStatus.PENDING,
    ).update(
        dispatch_status=UploadItem.DispatchStatus.QUEUED,
        dispatch_error="",
        last_dispatched_at=now,
        updated_at=now,
    )
    item.refresh_from_db()
    _record_dispatch_attempt(item, status="queued")
    return True


def schedule_upload_item(item_id: str, *, kind=UploadItem.DispatchKind.INITIAL, force=False):
    # A stalled timer or manual reschedule cannot replace a live executor.
    with upload_writer(item_id) as acquired:
        if not acquired:
            return UploadItem.objects.filter(pk=item_id).values_list("dispatch_task_id", flat=True).first() or None
        task_id = _schedule_upload_item_locked(item_id, kind=kind, force=force)
    # Publish after releasing session ownership (and after any outer commit),
    # otherwise a very fast worker could see the scheduler as an executor.
    if task_id and UploadItem.objects.filter(pk=item_id, dispatch_task_id=task_id,
            dispatch_status=UploadItem.DispatchStatus.PENDING).exists():
        transaction.on_commit(lambda: dispatch_upload_item(str(item_id), task_id))
    return task_id


def _schedule_upload_item_locked(
    item_id: str,
    *,
    kind: str = UploadItem.DispatchKind.INITIAL,
    force: bool = False,
) -> str | None:
    """Persist a dispatch and publish it after the surrounding transaction commits."""

    with transaction.atomic():
        item = UploadItem.objects.select_for_update().filter(pk=item_id).first()
        if item is None or item.status in TERMINAL_STATUSES:
            return None
        if not initial_ingestion_ready(item, kind=kind):
            return None
        recent_cutoff = timezone.now() - timedelta(
            seconds=settings.INGESTION_QUEUE_STALLED_SECONDS
        )
        if (
            not force
            and item.dispatch_status
            in {UploadItem.DispatchStatus.QUEUED, UploadItem.DispatchStatus.RUNNING}
            and item.last_dispatched_at
            and item.last_dispatched_at > recent_cutoff
        ):
            return item.dispatch_task_id or None

        task_id = str(uuid.uuid4())
        item.dispatch_status = UploadItem.DispatchStatus.PENDING
        item.dispatch_kind = kind
        item.dispatch_task_id = task_id
        item.dispatch_attempts += 1
        item.last_dispatched_at = timezone.now()
        item.dispatch_error = ""
        if item.error_code == "queue_unavailable":
            item.error_code = ""
            item.error_message = ""
        item.save(
            update_fields=[
                "dispatch_status",
                "dispatch_kind",
                "dispatch_task_id",
                "dispatch_attempts",
                "last_dispatched_at",
                "dispatch_error",
                "error_code",
                "error_message",
                "updated_at",
            ]
        )
        return task_id


def defer_initial_dispatch(item_id: str, task_id: str) -> bool:
    """Release an obsolete INITIAL task without recording a queue failure."""

    updated = UploadItem.objects.filter(
        pk=item_id,
        dispatch_kind=UploadItem.DispatchKind.INITIAL,
        dispatch_task_id=task_id,
    ).update(
        dispatch_status=UploadItem.DispatchStatus.PENDING,
        dispatch_task_id="",
        dispatch_error="",
        last_dispatched_at=None,
        updated_at=timezone.now(),
    )
    return bool(updated)


def mark_dispatch_running(item_id: str, task_id: str) -> bool:
    now = timezone.now()
    updated = UploadItem.objects.filter(
        pk=item_id,
        dispatch_task_id=task_id,
    ).exclude(status__in=TERMINAL_STATUSES).update(
        dispatch_status=UploadItem.DispatchStatus.RUNNING,
        dispatch_error="",
        error_code="",
        error_message="",
        last_dispatched_at=now,
        updated_at=now,
    )
    return bool(updated)


def mark_dispatch_finished(item_id: str, task_id: str, *, error: Exception | None = None) -> None:
    values = {
        "dispatch_status": (
            UploadItem.DispatchStatus.FAILED
            if error
            else UploadItem.DispatchStatus.COMPLETED
        ),
        "dispatch_error": str(error)[:4000] if error else "",
        "updated_at": timezone.now(),
    }
    UploadItem.objects.filter(pk=item_id, dispatch_task_id=task_id).update(**values)


def recover_ingestion_dispatches(*, limit: int = 100) -> dict[str, int]:
    """Reconcile the durable ledger with broker delivery and actual ownership.

    A complete Redis snapshot proves absence, not age alone. Replay uses the
    same task identity; a duplicate delivery is excluded by session ownership.
    """
    from ingestion.catalog_uploads import recover_assignments
    recover_assignments(limit)
    now = timezone.now()
    stage_cutoff = now - timedelta(seconds=settings.INGESTION_STAGE_STALLED_SECONDS)
    queue_cutoff = now - timedelta(seconds=settings.INGESTION_QUEUE_STALLED_SECONDS)
    ready = (Q(dispatch_kind=UploadItem.DispatchKind.REVIEWED)
             | (Q(dispatch_kind=UploadItem.DispatchKind.INITIAL) & initial_ingestion_ready_query()))
    candidates = list(UploadItem.objects.filter(ready & (
        Q(status=UploadItem.Status.RECEIVED, dispatch_status__in=[UploadItem.DispatchStatus.PENDING, UploadItem.DispatchStatus.FAILED])
        | Q(status=UploadItem.Status.READY, dispatch_kind=UploadItem.DispatchKind.REVIEWED,
            dispatch_status__in=[UploadItem.DispatchStatus.PENDING, UploadItem.DispatchStatus.FAILED])
        | Q(dispatch_status__in=[UploadItem.DispatchStatus.QUEUED, UploadItem.DispatchStatus.RUNNING], last_dispatched_at__lte=queue_cutoff)
        | Q(status__in=ACTIVE_STATUSES, updated_at__lte=stage_cutoff)
    )).exclude(status__in=TERMINAL_STATUSES).order_by("updated_at")[:max(1, min(limit, 500))])
    scheduled = reset = 0
    snapshots = {}
    for candidate in candidates:
        replay = None
        with upload_writer(candidate.pk) as acquired:
            if not acquired:
                continue
            with transaction.atomic():
                item = UploadItem.objects.select_for_update().get(pk=candidate.pk)
                if item.status in TERMINAL_STATUSES or not initial_ingestion_ready(item, kind=item.dispatch_kind):
                    continue
                # A publish timeout can occur after Redis accepted the message.
                # PENDING/FAILED with an identity is also uncertain delivery,
                # so recovery reconciles it and keeps that original identity.
                needs_reconcile = bool(item.dispatch_task_id) or item.status in ACTIVE_STATUSES
                if needs_reconcile and item.dispatch_task_id:
                    if item.dispatch_kind not in snapshots:
                        snapshots[item.dispatch_kind] = broker_task_ids(_task_for_kind(item.dispatch_kind), item.pk)
                    present = snapshots[item.dispatch_kind]
                    if present is None or item.dispatch_task_id in present:
                        continue
                    # A completed durable receipt wins over a missing response.
                    if ProcessingAttempt.objects.filter(idempotency_key=f"dispatch:{item.dispatch_task_id}", status="completed").exists():
                        mark_dispatch_finished(str(item.pk), item.dispatch_task_id)
                        continue
                    replay = item.dispatch_task_id
                    changes = {"dispatch_status": UploadItem.DispatchStatus.PENDING,
                        "dispatch_attempts": F("dispatch_attempts") + 1, "last_dispatched_at": now,
                        "dispatch_error": "", "updated_at": now}
                    if item.error_code == "queue_unavailable":
                        changes.update(error_code="", error_message="")
                    if item.status in ACTIVE_STATUSES:
                        changes.update(status=UploadItem.Status.RECEIVED, stage_progress=0,
                            error_code="worker_interrupted", error_message="执行者已退出，系统按原任务回执继续处理。")
                        reset += 1
                    UploadItem.objects.filter(pk=item.pk, dispatch_task_id=replay).update(**changes)
        if replay:
            transaction.on_commit(lambda key=str(candidate.pk), tid=replay: dispatch_upload_item(key, tid))
            scheduled += 1
        elif not needs_reconcile:
            if schedule_upload_item(str(candidate.pk), kind=candidate.dispatch_kind, force=True):
                scheduled += 1
    return {"candidates": len(candidates), "scheduled": scheduled, "reset": reset}
