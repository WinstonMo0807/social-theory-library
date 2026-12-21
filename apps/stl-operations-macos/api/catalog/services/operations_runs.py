"""Operations reads the existing queues; ownership, job identity and commands stay with STL."""

from collections import Counter
from django.db.models import Count, Q, Value
from django.http import Http404
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from catalog.models import CurationRun
from catalog.services.today_work import current_processing_jobs, current_semantic_jobs
from common.capabilities import Capability, has_capability
from ingestion.models import AuditEvent, ProcessingJob
from ingestion.services.processing_center import (
    SEMANTIC_STATUS,
    page_number,
    task_querysets,
)
from ingestion.services.processing_identity import processing_identity, task_titles

P = "processing_job"
S = "semantic_index_job"
C = "curation_run"
CURATION_STATES = {
    "waiting": "pending",
    "queued": "pending",
    "waiting_resource": "blocked",
    "waiting_configuration": "blocked",
    "waiting_agent": "blocked",
    "waiting_executor": "blocked",
    "running": "running",
    "partial": "partial",
    "empty": "succeeded",
    "succeeded": "succeeded",
    "completed": "succeeded",
    "failed": "failed",
    "paused": "paused",
    "cancelled": "canceled",
    "canceled": "canceled",
}
STATES = {
    "running",
    "pending",
    "blocked",
    "failed",
    "partial",
    "paused",
    "succeeded",
    "canceled",
    "unknown",
}
ACTIVE = {"running", "pending", "blocked", "paused", "failed", "partial"}
KINDS = dict(ProcessingJob.JobType.choices) | {"curation": "馆方编纂"}
KINDS.update(
    ocr="文字识别",
    query_lexicon_reconcile="重建检索词表",
    projection_refresh="更新公开目录",
    cache_refresh="刷新目录缓存",
    r2_staging="文件上传中转",
)
OPERATIONS = {
    "concept_alignment": "匹配书库概念",
    "page_mapping_export": "生成校准页码的副本",
    "outline_export": "生成带目录的副本",
    "outline_rebuild": "生成章节目录",
}
MAPS = {
    P: {state: state for state in ProcessingJob.Status.values},
    S: {**SEMANTIC_STATUS, "partial": "partial"},
    C: CURATION_STATES,
}


def stores(actor, query="", current=False):
    processing, semantic, _, _ = task_querysets({"q": query}, actor)
    curation = CurationRun.objects.all()
    if not all(
        has_capability(actor, cap)
        for cap in (
            Capability.EDIT_DRAFT_AUTHORITY,
            Capability.EDIT_METADATA,
            Capability.VIEW_EVIDENCE,
        )
    ):
        curation = curation.none()
    if query:
        curation = curation.filter(work__title__icontains=query)
    if current:
        processing = processing.filter(pk__in=current_processing_jobs().values("pk"))
        semantic = semantic.filter(pk__in=current_semantic_jobs().values("pk"))
        # Closed subscriptions keep their old runs as history.
        curation = curation.filter(
            Q(compilation_subscriptions__enabled=True)
            | (
                Q(compilation_subscriptions__isnull=True)
                & ~Q(scope__has_key="compilation_id")
            )
        )
        curation = curation.filter(
            status__in=[k for k, v in MAPS[C].items() if v in ACTIVE]
        )
    return {P: processing, S: semantic, C: curation}


def measure_counts(stats):
    for done, total, unit in (
        ("completed_pages", "total_pages", "页"),
        ("processed_pages", "target_pages", "页"),
        ("completed_chunks", "total_chunks", "段"),
        ("completed_count", "expected_count", "项"),
    ):
        a, b = stats.get(done), stats.get(total)
        if type(a) is int and type(b) is int and 0 <= a <= b and b > 0:
            return {"done": a, "total": b, "unit": unit}
    return None


def present(source, job, titles):
    activity, executor = "", ""
    if source == C:
        from catalog.services.intelligence import STAGES

        stage = STAGES[job.stage - 1] if 1 <= job.stage <= len(STAGES) else ""
        if (
            job.demand_id
            and job.demand.claimed_by_id
            and job.demand.state == "claimed"
            and job.demand.lease_expires_at
            and job.demand.lease_expires_at > timezone.now()
        ):
            executor = (
                job.demand.claimed_by.display_name or job.demand.claimed_by.executor_id
            )
        kind, label, title = "curation", "馆方编纂", job.work.title
        stats, code, heartbeat, attempt = (
            job.coverage,
            (job.error or {}).get("code"),
            None,
            None,
        )
    else:
        kind = job.job_type if source == P else "semantic_index"
        stats = job.stats or {}
        label = OPERATIONS.get(stats.get("operation")) or KINDS.get(kind, "后台任务")
        title = processing_identity(job, titles)["title"]
        stage, code = "", job.error_code
        heartbeat = getattr(job, "heartbeat_at", None)
        from ingestion.services.processing_recovery import recovery_state

        recovery = recovery_state(job)
        activity = {
            "delayed": "任务等待时间较长，请查看最近一次进展。",
            "recoverable": "最近没有新的进度记录。请核对时间线后再恢复任务。",
            "waiting_sources": "索引任务正在等待各份材料的处理结果。",
        }.get(recovery["state"], "")
        attempt = job.attempt if source == P else job.attempts
    return {
        "id": str(job.pk),
        "source": source,
        "kind": kind,
        "label": label,
        "title": title,
        "status": MAPS[source].get(job.status, "unknown"),
        "stage": stage,
        "progress": measure_counts(stats),
        "created": job.created_at,
        "updated": job.updated_at,
        "started": job.started_at,
        "ended": job.finished_at,
        "heartbeat": heartbeat,
        "activity": activity,
        "executor": executor,
        "attempt": attempt,
        "error_code": str(code or "")[:120],
    }


def objects(source, qs):
    if source == C:
        return qs.select_related("work", "demand__claimed_by")
    fields = ["asset__edition__work"]
    if source == P:
        fields.extend(
            [
                "edition__work",
                "upload_item__edition__work",
                "upload_item__asset__edition__work",
            ]
        )
    return qs.select_related(*fields)


def run_list(actor, params):
    scope = params.get("scope", "current")
    state = params.get("status", "")
    kind = params.get("kind", "")
    if (
        scope not in {"current", "history"}
        or state
        and state not in STATES
        or kind
        and kind not in KINDS
    ):
        raise ValidationError("任务筛选条件无效，请重新选择。")
    sources = stores(actor, str(params.get("q", "")).strip()[:200], scope == "current")
    counts, selections = Counter(), []
    for source, qs in sources.items():
        fixed_kind = {S: "semantic_index", C: "curation"}.get(source)
        if kind and fixed_kind and fixed_kind != kind:
            continue
        if kind and source == P:
            qs = qs.filter(job_type=kind)
        grouped = qs.order_by().values("status").annotate(n=Count("pk"))
        for group in grouped:
            counts[MAPS[source].get(group["status"], "unknown")] += group["n"]
        if state:
            matches = [raw for raw, norm in MAPS[source].items() if norm == state]
            qs = (
                qs.exclude(status__in=MAPS[source])
                if state == "unknown"
                else qs.filter(status__in=matches)
            )
        selections.append(
            qs.order_by()
            .annotate(source=Value(source))
            .values("id", "updated_at", "source")
        )
    total = counts[state] if state else sum(counts.values())
    size = min(20, page_number(params.get("limit"), 20, 20))
    pages = max(1, (total + size - 1) // size)
    page = min(page_number(params.get("page")), pages)
    combined = (
        selections[0].union(*selections[1:], all=True)
        if len(selections) > 1
        else selections[0]
    )
    refs = list(
        combined.order_by("-updated_at", "source", "-id")[
            (page - 1) * size : page * size
        ]
    )
    found = {}
    for source, base in sources.items():
        ids = [r["id"] for r in refs if r["source"] == source]
        if ids:
            rows = list(objects(source, base.filter(pk__in=ids)))
            titles = task_titles(rows) if source != C else {}
            found.update(
                {(source, obj.pk): present(source, obj, titles) for obj in rows}
            )
    return {
        "total": total,
        "page": page,
        "pages": pages,
        "counts": dict(counts),
        "kinds": KINDS,
        "rows": [
            found[(r["source"], r["id"])]
            for r in refs
            if (r["source"], r["id"]) in found
        ],
    }


def run_detail(actor, source, key):
    if source not in MAPS:
        raise Http404
    qs = stores(actor)[source]
    job = objects(source, qs).filter(pk=key).first()
    if job is None:
        raise Http404
    row = present(source, job, task_titles([job]) if source != C else {})
    timeline = [{"at": job.created_at, "label": "创建任务"}]
    if job.started_at:
        timeline.append({"at": job.started_at, "label": "开始处理"})
    if row["heartbeat"]:
        timeline.append({"at": row["heartbeat"], "label": "收到执行心跳"})
    if job.finished_at:
        timeline.append({"at": job.finished_at, "label": "本次执行结束"})
    if source == C:
        from catalog.services.intelligence import STAGES

        for artifact in job.artifacts.order_by("-updated_at").values(
            "updated_at", "stage", "status"
        )[:30]:
            index = artifact["stage"] - 1
            label = STAGES[index] if 0 <= index < len(STAGES) else "编纂步骤"
            timeline.append(
                {
                    "at": artifact["updated_at"],
                    "label": label,
                    "code": artifact["status"],
                }
            )
    else:
        types = ("ProcessingJob", P) if source == P else ("SemanticIndexJob", S)
        for event in AuditEvent.objects.filter(
            object_type__in=types, object_id=str(key)
        ).order_by("-created_at")[:30]:
            timeline.append(
                {"at": event.created_at, "label": "任务操作记录", "code": event.action}
            )
    return {
        "run": row,
        "timeline": sorted(timeline, key=lambda item: item["at"], reverse=True),
        "checked": timezone.now(),
    }
