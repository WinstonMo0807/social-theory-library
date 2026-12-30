"""Edition-scoped commands and read-only progress over the existing OCR jobs."""
from hashlib import sha256
from uuid import UUID

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import ValidationError, NotFound

from common.capabilities import Capability, has_capability
from catalog.models import Asset, Edition, KnowledgePublicationEvent
from ingestion.models import AuditEvent, ProcessingJob, UploadItem
from .processing_outcomes import STAGES
from .ocr_provider import normalize_task_options, ocr_runtime_config
from .processing import (
    queue_ocr_job, processing_workload_paused, request_processing_job_pause,
    resume_processing_job,
)


ACTIVE = [ProcessingJob.Status.PENDING, ProcessingJob.Status.RUNNING, ProcessingJob.Status.PAUSED]


class OCRSourceChanged(ValueError):
    """The retained task belongs to an obsolete or unverified file source."""


def identifier(value, label):
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        raise ValidationError({label: ["请选择有效的对象。"]})


def edition_for(value, *, lock=False):
    query = Edition.objects.select_related("work", "active_catalog_revision")
    if lock:
        query = query.select_for_update(of=("self",))
    edition = query.filter(pk=identifier(value, "edition_id")).first()
    if edition is None:
        raise NotFound("未找到所选出版版本。")
    return edition


def source_problem(asset):
    if asset.kind != Asset.Kind.NORMALIZED or not asset.is_current:
        return "请选择当前出版版本的阅读文件，历史文件不能直接重跑。"
    if asset.status != Asset.Status.READY or asset.validation_status != Asset.ValidationStatus.VALID:
        return "文件尚未通过 PDF 校验，请先处理文件问题。"
    if not asset.file or asset.page_count < 1:
        return "文件缺少 PDF 或有效页数。"
    return ""


def _ensure_staged_reader(job, source):
    """Authorize writing only this private, unadopted intake's own reader."""
    from catalog.services.document_intelligence import document_asset_is_published
    from catalog.services.edition_file_intake import workspace_file

    if (not source or source.pk != job.asset_id or source.is_current
            or source.kind != Asset.Kind.NORMALIZED or not source.file
            or source.status != Asset.Status.READY or source.validation_status != Asset.ValidationStatus.VALID
            or not (source.validation_details or {}).get("staged_file")
            or source.sha256 != job.stats.get("source_sha256")
            or source.page_count != job.stats.get("source_page_count") or source.page_count < 1
            or document_asset_is_published(source)):
        raise OCRSourceChanged("候选阅读副本已采用或来源发生变化，已停止写入。")
    item = UploadItem.objects.filter(
        pk=job.upload_item_id, edition_id=source.edition_id, sha256=source.sha256,
        asset_id=source.source_asset_id, asset__kind=Asset.Kind.ORIGINAL,
        asset__edition_id=source.edition_id, status=UploadItem.Status.READY,
    ).exclude(workflow_state__in=["cancelled", "archived"]).first()
    workspace = workspace_file(item) if item else {}
    if (not workspace.get("staged") or not workspace.get("generate_reader")
            or workspace.get("original_asset_id") != str(source.source_asset_id)
            or workspace.get("original_sha256") != item.asset.sha256
            or (item.asset.validation_details or {}).get("reader_asset_id") != str(source.pk)
            or ProcessingJob.objects.filter(asset_id=source.pk, job_type="ocr", created_at__gt=job.created_at)
                .exclude(status="canceled").exists()):
        raise OCRSourceChanged("候选阅读副本的入库记录已变化，已停止写入。")
    return source


def ensure_source_current(job):
    """Resolve the authoritative source, never treating staging as current.

    Called under the Edition lock before writes, resumption and publication.
    Legacy jobs without a saved fingerprint can only use their own immutable
    Asset (or the verified staging parent); new jobs pin the source at creation.
    """
    stats = job.stats or {}
    source_id = stats.get("requested_asset_id") or stats.get("text_source_asset_id") or job.asset_id
    source = Asset.objects.filter(pk=source_id, edition_id=job.edition_id).first()
    if stats.get("staged_file"):
        return _ensure_staged_reader(job, source)
    from .source_identity import pending_replacement_source

    replacement = pending_replacement_source(source, upload_item_id=job.upload_item_id) if source and job.upload_item_id else None
    problem = source_problem(source) if source else "missing"
    if replacement and source.kind == Asset.Kind.NORMALIZED and source.status == Asset.Status.READY and source.validation_status == Asset.ValidationStatus.VALID and source.file and source.page_count > 0:
        problem = ""
    if problem:
        raise OCRSourceChanged("识别来源已更换或不再有效；本次结果保留但不能覆盖新文件，请重新选择当前 PDF。")
    expected_sha = stats.get("source_sha256") or source.sha256
    expected_pages = stats.get("source_page_count") or stats.get("total_pages") or source.page_count
    if source.sha256 != expected_sha or source.page_count != expected_pages:
        raise OCRSourceChanged("识别来源已更换或不再有效；本次结果保留但不能覆盖新文件，请重新选择当前 PDF。")
    if str(job.asset_id) != str(source.pk):
        staged = job.asset
        details = (staged.validation_details or {}) if staged else {}
        if (not staged or staged.edition_id != source.edition_id
                or staged.source_asset_id != source.pk or staged.sha256 != expected_sha
                or stats.get("staging_asset_id") != str(staged.pk)
                or details.get("text_source_asset_id") != str(source.pk)
                or details.get("text_stage_key") != f"ocr-job:{job.pk}"):
            raise OCRSourceChanged("识别暂存结果与本次源文件不一致，请在处理中心核对来源。")
    allowed_current = [source.pk]
    if replacement:
        allowed_current.append(replacement.replacement_of_asset_id)
    if Asset.objects.filter(edition_id=job.edition_id, kind=Asset.Kind.NORMALIZED, is_current=True).exclude(pk__in=allowed_current).exists():
        raise OCRSourceChanged("此版本的当前阅读文件已变化，旧识别任务不能覆盖新文件。")
    if (ProcessingJob.objects.filter(edition_id=job.edition_id, job_type="ocr", created_at__gt=job.created_at)
            .exclude(status="canceled").exclude(stats__has_key="staged_file").exists()):
        raise OCRSourceChanged("此版本已有较新的 OCR 任务，旧任务不能覆盖新结果。")
    if job.edition.catalog_revisions.filter(status="preparing", created_at__gt=job.created_at, reader_asset__isnull=False).exclude(reader_asset_id__in=[source.pk, job.asset_id]).exists():
        raise OCRSourceChanged("此版本正在发布另一份阅读文件，请先完成文件更新。")
    return source


def progress_row(job, *, actor, event=None, edition=None, legacy_controls=False):
    stats = job.stats or {}
    total = stats.get("target_pages")
    done = stats.get("processed_pages")
    total = total if isinstance(total, int) and total > 0 else None
    done = min(total, max(0, done)) if total and isinstance(done, int) else None
    phase = str(stats.get("ocr_phase") or "")
    labels = {"preparing": "正在准备 PDF", "recognizing": "正在识别文字", "finalizing": "文字识别已完成，正在整理结果", "pdf": "文字识别已完成，正在准备阅读文件", "publishing": "正在提交公开内容更新", "complete": "识别任务已完成"}
    state_labels = {"pending": "等待处理", "paused": "已暂停，已完成页数保留", "failed": "识别中断", "canceled": "本次识别已取消", "succeeded": "识别任务已完成"}
    label = labels.get(phase, "正在处理") if job.status == "running" else state_labels.get(job.status, "状态待核实")
    activity = stats.get("service_activity", "unknown")
    if job.status == "running" and phase == "recognizing" and activity == "queued":
        label = "OCR 服务已接收，等待识别当前页"
    if job.status == "pending" and done:
        label = "已保存当前页，等待继续识别"
    selection = stats.get("retry_selection") or {}
    if selection.get("state") == "active" and job.status in {"pending", "running"}:
        label = "正在按所选中断页重试，原任务其他页面保持当前进度"
    elif selection.get("state") == "completed" and job.status == "paused":
        label = "所选范围已结束，其他待处理页暂停等待继续"
    public = "本次识别不会发布未公开的书目。"
    if edition:
        from catalog.services.publication_commands import catalog_publication_state

    if edition and catalog_publication_state(edition)["catalog_revision_active"]:
        public = "当前已公开版本保持可用，新文字尚未确认公开。"
    if event and event.catalog_revision_id:
        revision = event.catalog_revision
        if edition and edition.state == "published" and edition.active_catalog_revision_id == revision.pk and revision.status == "active" and revision.metadata_ready:
            public = "这次文字结果已经公开；搜索等后续更新以处理记录为准。"
        elif revision.status == "superseded":
            public = "这次文字结果已由较新的公开版本替代，历史仍保留。"
        elif event.status in {"failed", "dead_letter"} or revision.status == "failed":
            public = "文字识别已保存，但公开更新失败，稳定旧版仍保留；请到本版本发布区检查并恢复。"
        else:
            public = "文字识别已保存，公开更新仍在处理，不等于新文字已经公开。"
    allowed = has_capability(actor, Capability.RETRY_JOBS) and (legacy_controls or stats.get("requested_mode") in {"all_pages", "selected_pages"})
    resume_reason = ""
    can_resume = allowed and job.status in {"paused", "failed"}
    if can_resume:
        try:
            check_resume_source(job, manual_retry=job.status == "failed")
        except ValueError as exc:
            can_resume, resume_reason = False, str(exc)
    # Requeued jobs retain their previous recognition phase for audit, but the
    # visible queue wait starts with this pending transition, not an old attempt.
    phase_at = job.updated_at if job.status == "pending" else parse_datetime(str(stats.get("phase_started_at") or "")) or job.started_at or job.created_at
    if timezone.is_naive(phase_at):
        phase_at = timezone.make_aware(phase_at)
    return {
        "id": str(job.pk), "status": job.status, "phase": phase, "phase_label": label,
        "completed_pages": done, "total_pages": total, "percent": round(done * 100 / total, 1) if done is not None and total else None,
        "active_pages": stats.get("active_page_indexes", []) if job.status == "running" else [],
        "updated_at": job.updated_at, "started_at": stats.get("session_started_at") or job.started_at,
        "phase_elapsed_seconds": max(0, int(((job.finished_at or timezone.now()) - phase_at).total_seconds())),
        "heartbeat_at": job.heartbeat_at,
        "worker_alive": job.status == "running" and job.heartbeat_at is not None and (timezone.now() - job.heartbeat_at).total_seconds() < 90,
        "service_activity": activity,
        "stale": job.status == "running" and (timezone.now() - (job.heartbeat_at or job.updated_at)).total_seconds() > 90,
        "error": job.error_message if job.status == "failed" else "",
        "warnings": [message for key, _, message, _ in STAGES if stats.get(key)],
        "source_asset_id": str(stats.get("requested_asset_id") or stats.get("text_source_asset_id") or job.asset_id or ""),
        "result_asset_id": str(job.asset_id or ""), "public_result": public,
        "task_options": stats.get("task_options"), "protected_page_indexes": stats.get("protected_page_indexes", []),
        "reviewed_page_indexes": stats.get("reviewed_page_indexes", []),
        "workbench_url": f"/admin/library/works/{edition.work_id}?edition={edition.pk}#publication" if edition else "",
        "can_pause": allowed and job.status in {"pending", "running"},
        "can_resume": can_resume, "resume_reason": resume_reason,
        "can_cancel": allowed and stats.get("requested_mode") in {"all_pages", "selected_pages"} and job.status in {"paused", "pending", "failed"},
    }


def check_resume_source(job, *, manual_retry=False):
    if (job.attempt >= job.max_attempts and not manual_retry) or job.error_kind in {"manual_intervention", "permanent"}:
        raise ValueError("已达到重试上限或需要人工处理，请查看任务详情。")
    if job.stats.get("staged_file") or job.stats.get("requested_mode") in {"all_pages", "selected_pages"}:
        ensure_source_current(job)
        return
    from copy import copy
    from .ocr_inventory import classify_paused_ocr_job

    # Reuse the same source/revision protections without changing persisted state.
    candidate = copy(job)
    candidate.status = ProcessingJob.Status.PAUSED
    if manual_retry:
        candidate.attempt = 0
    classification = classify_paused_ocr_job(candidate)
    if classification.category != "recoverable":
        raise ValueError("这个旧任务的文件或识别结果已有变化，请在暂停任务区或馆藏版本页核对。")


@transaction.atomic
def retry_ocr_job(job, *, actor, page_indexes=None):
    """Resume one failed OCR job, preserving its identity, pages and failure audit."""
    edition_id = job.edition_id or (job.asset.edition_id if job.asset_id else None)
    if edition_id:
        edition_for(edition_id, lock=True)
    job = ProcessingJob.objects.select_for_update(of=("self",)).select_related("asset__edition", "edition").get(pk=job.pk)
    if job.job_type != "ocr":
        raise ValueError("请选择文字识别任务。")
    if job.status in {"pending", "running"}:
        if page_indexes is not None:
            raise ValueError("任务已在执行，不能更换本次重试范围。")
        return job
    if job.status != "failed":
        raise ValueError("只有失败任务可以重试，请刷新任务状态。")
    check_resume_source(job, manual_retry=True)
    selection = None
    if page_indexes is not None:
        from .processing_retry import failed_ocr_pages
        if (not isinstance(page_indexes, list) or not page_indexes or len(page_indexes) > 20000
                or any(type(index) is not int or index < 1 for index in page_indexes)
                or not set(page_indexes).issubset(failed_ocr_pages(job))):
            raise ValueError("只能选择这个任务当前记录且尚未完成的中断页，请重新读取失败详情。")
        selection = {"state": "active", "page_indexes": sorted(set(page_indexes))}
    before = {"status": job.status, "error_code": job.error_code, "error_message": job.error_message, "attempt": job.attempt, "processed_pages": job.stats.get("processed_pages"), "retry_selection": job.stats.get("retry_selection")}
    job.status = "paused"
    # A deliberate administrator retry starts a new bounded attempt cycle.
    # Automatic retries still stop at max_attempts; the old cycle stays audited.
    job.attempt = 0
    job.stats = {**job.stats, "batch_session_started": False, "retry_page_batch_size": 1,
                 "manual_retry_count": int(job.stats.get("manual_retry_count") or 0) + 1}
    if selection is not None:
        job.stats["retry_selection"] = selection
    elif job.stats.get("retry_selection"):
        job.stats["retry_selection"] = {**job.stats["retry_selection"], "state": "continued"}
    job.save(update_fields=["status", "attempt", "stats", "updated_at"])
    job = resume_processing_job(job, actor=actor)
    AuditEvent.objects.create(actor=actor, action="ocr.retry_from_checkpoint", object_type="processing_job", object_id=str(job.pk), before=before, after={"status": job.status, "task_id": job.task_id, "retry_selection": selection})
    return job


def ocr_context(edition, actor, *, page=1):
    from .processing_identity import edition_titles
    jobs_query = ProcessingJob.objects.filter(edition=edition, job_type="ocr").order_by("-created_at", "-id")
    count = jobs_query.count()
    try:
        page = max(1, int(page))
    except (ValueError, TypeError):
        raise ValidationError({"ocr_page": ["页码必须是整数。"]})
    page = min(page, max(1, (count + 9) // 10))
    jobs = list(jobs_query[(page - 1) * 10:page * 10])
    event_ids = [row.stats.get("knowledge_publication_event_id") for row in jobs if row.stats.get("knowledge_publication_event_id")]
    events = {str(row.pk): row for row in KnowledgePublicationEvent.objects.filter(pk__in=event_ids).select_related("catalog_revision")}
    mode = ocr_runtime_config()["mode"]
    can_run = has_capability(actor, Capability.RETRY_JOBS)
    return {
        "edition_id": str(edition.pk), "work_id": str(edition.work_id), **edition_titles([edition])[str(edition.work_id)],
        "edition_label": edition.version_label or "当前出版版本", "can_run": can_run,
        "denied_reason": "" if can_run else "当前账户可查看识别结果；发起、暂停和恢复 OCR 需要管理员或系统所有者权限。",
        "paused": processing_workload_paused("ocr"),
        "provider_label": {"nas_only": "NAS OCR 服务", "nas_preferred": "NAS OCR 服务（不可用时按现有配置尝试远程服务）", "remote_only": "配置的远程 OCR 服务"}[mode],
        "files": [{"id": str(asset.pk), "filename": asset.original_filename or "阅读 PDF", "version": asset.version, "page_count": asset.page_count,
                   "source_version": asset.updated_at.isoformat(), "can_run": not bool(source_problem(asset)), "reason": source_problem(asset)}
                  for asset in edition.assets.filter(kind=Asset.Kind.NORMALIZED, is_current=True).order_by("-version", "-id")],
        "jobs": [progress_row(row, actor=actor, event=events.get(row.stats.get("knowledge_publication_event_id")), edition=edition) for row in jobs],
        "job_count": count, "page": page, "total_pages": max(1, (count + 9) // 10),
        "active_job_id": str(jobs_query.filter(status__in=ACTIVE).values_list("pk", flat=True).first() or ""),
        "checked_at": timezone.now(),
    }


@transaction.atomic
def start_catalog_ocr(data, actor):
    edition = edition_for(data.get("edition_id"), lock=True)
    asset_id = identifier(data.get("asset_id"), "asset_id")
    request_id = str(identifier(data.get("request_id"), "request_id"))
    if data.get("confirmed") is not True:
        raise ValidationError({"confirmed": ["请确认重新识别这份 PDF 及服务使用范围。"]})
    targets = data.get("page_indexes")
    if targets is not None and (not isinstance(targets, list) or not targets or len(targets) > 20000 or any(type(value) is not int or value < 1 for value in targets)):
        raise ValidationError({"page_indexes": ["请选择有效的 PDF 页序，最多 20000 页。"]})
    targets = sorted(set(targets)) if targets is not None else None
    options = normalize_task_options(data.get("task_options"))
    identity = f"{edition.pk}:{asset_id}:{data.get('source_version', '')}"
    if "task_options" in data:
        import json
        identity += ":" + json.dumps(options, sort_keys=True)
    if "align_concepts" in data:
        if type(data["align_concepts"]) is not bool:
            raise ValidationError({"align_concepts": ["请选择识别完成后是否匹配已有概念。"]})
        identity += f":align_concepts={data['align_concepts']}"
    fingerprint = sha256((identity if targets is None else f"{identity}:{targets}").encode()).hexdigest()
    receipt = AuditEvent.objects.filter(actor=actor, action="catalog.ocr.start", request_id=request_id).first()
    if receipt:
        if receipt.after.get("fingerprint") != fingerprint:
            raise ValueError("同一次请求不能更换出版版本或 PDF，请重新确认。")
        job = ProcessingJob.objects.get(pk=receipt.after["job_id"], edition=edition)
        return job, True
    asset = edition.assets.filter(pk=asset_id).first()
    if asset is None:
        raise ValidationError({"asset_id": ["这份 PDF 不属于当前出版版本。"]})
    problem = source_problem(asset)
    if problem:
        raise ValueError(problem)
    if data.get("source_version") != asset.updated_at.isoformat():
        raise ValueError("文件已经更新，请重新读取并选择当前 PDF，再确认识别。")
    if targets and targets[-1] > asset.page_count:
        raise ValidationError({"page_indexes": ["所选页超出当前 PDF 的真实页数。"]})
    protected = set(asset.pages.filter(is_text_manual=True).values_list("index", flat=True))
    reviewed = set()
    if options["skip_reviewed"]:
        from .ocr_workspace import reviewed_page_query
        reviewed = set(reviewed_page_query(asset).values_list("index", flat=True))
    requested = targets if targets is not None else list(range(1, asset.page_count + 1))
    eligible = [index for index in requested if index not in protected and index not in reviewed]
    if not eligible:
        raise ValueError("所选页均有人工文字保护或按策略跳过已核验页，没有需要识别的页面。")
    active = ProcessingJob.objects.filter(edition=edition, job_type="ocr", status__in=ACTIVE).exclude(stats__has_key="staged_file").first()
    if active:
        raise ValueError("这个版本已有识别任务。请等它完成，或先取消再试。")
    else:
        job = queue_ocr_job(asset, actor=actor, force=True)
        job.idempotency_key = f"catalog-ocr:{actor.pk}:{request_id}"
        job.stats = {**job.stats, "requested_mode": "selected_pages" if targets is not None else "all_pages", "requested_asset_id": str(asset.pk), "source_sha256": asset.sha256,
                     "source_version": asset.updated_at.isoformat(), "total_pages": asset.page_count, "target_pages": len(eligible),
                     "requested_page_indexes": eligible, "protected_page_indexes": sorted(protected.intersection(requested)),
                     "reviewed_page_indexes": sorted(reviewed.intersection(requested)), "task_options": options,
                     "processed_pages": 0, "completed_page_indexes": [], "remaining_pages": len(eligible), "ocr_phase": "queued"}
        if "align_concepts" in data:
            job.stats["after_processing"] = {"align_concepts": data["align_concepts"]}
        job.save(update_fields=["stats", "idempotency_key", "updated_at"])
    AuditEvent.objects.create(actor=actor, action="catalog.ocr.start", object_type="edition", object_id=str(edition.pk), request_id=request_id,
                              after={"job_id": str(job.pk), "asset_id": str(asset.pk), "fingerprint": fingerprint, "mode": job.stats["requested_mode"]})
    return job, bool(active)


@transaction.atomic
def catalog_ocr_action(data, actor):
    edition = edition_for(data.get("edition_id"), lock=True)
    job = ProcessingJob.objects.select_for_update(of=("self",)).select_related("edition").filter(pk=identifier(data.get("job_id"), "job_id"), edition=edition, job_type="ocr").first()
    if not job or job.stats.get("requested_mode") not in {"all_pages", "selected_pages"}:
        raise ValueError("请选择这个版本的人工识别任务；旧暂停任务请在处理中心核对后恢复。")
    action = data.get("action")
    before = job.status
    if action == "pause_catalog_ocr":
        job = request_processing_job_pause(job)
    elif action == "resume_catalog_ocr":
        ensure_source_current(job)
        if job.status in {"pending", "running"}:
            return job
        if job.status == "failed":
            return retry_ocr_job(job, actor=actor)
        job = resume_processing_job(job, actor=actor)
    elif action == "cancel_catalog_ocr":
        if job.status == "canceled":
            return job
        if job.status not in {"pending", "paused", "failed"}:
            raise ValueError("请先安全暂停，当前页保存完成后再取消。")
        job.status, job.task_id, job.finished_at = "canceled", "", timezone.now()
        job.save(update_fields=["status", "task_id", "finished_at", "updated_at"])
    else:
        raise ValidationError({"action": ["不支持的识别操作。"]})
    AuditEvent.objects.create(actor=actor, action=f"catalog.ocr.{action}", object_type="processing_job", object_id=str(job.pk), before={"status": before}, after={"status": job.status})
    return job
