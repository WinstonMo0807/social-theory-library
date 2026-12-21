from datetime import datetime, timezone as tz
from uuid import NAMESPACE_URL, uuid5
from django.http import Http404
from django.db import transaction
from ingestion.models import AuditEvent
from catalog.services.editorial_issues import EditConflict
from django.db.models.functions import Coalesce
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from catalog.models import CapabilityExecutor, HealthCheckRun, HealthIncident
from catalog.services.operations_host import (
    host_events,
    read_state,
)
from catalog.services.system_health import HEALTH_CHECKS

LABELS = {
    "cache": "Redis 缓存",
    "worker": "任务队列与后台进程",
    "ocr": "文字识别",
    "semantic": "全文检索与语义索引",
    "processing": "后台任务",
    "query_lexicon": "检索词表",
    "storage_reader": "PDF 存储与阅读",
    "migrations": "数据库结构",
    "public_catalog": "公开目录",
    "active_publication": "公开版本",
    "research_contracts": "研究任务配置",
    "research_planner": "研究计划",
    "research_productive": "研究任务产出",
    "safe_web_fetcher": "网页读取",
    "searxng": "联网检索",
}


def stamp(seconds):
    return datetime.fromtimestamp(seconds, tz.utc) if seconds is not None else None


def probe_label(key):
    if key in LABELS:
        return LABELS[key]
    provider_names = {
        "openalex": "OpenAlex",
        "wikidata": "Wikidata",
        "viaf": "VIAF",
        "loc": "美国国会图书馆",
        "crossref": "Crossref",
        "openlibrary": "Open Library",
        "google_books": "Google 图书",
        "nlb_singapore": "新加坡国家图书馆",
    }
    family, _, provider = key.partition(".")
    if provider in provider_names and family in {"authority", "metadata"}:
        action = "人物核对" if family == "authority" else "书目查询"
        return f"{action} · {provider_names[provider]}"
    try:
        return HEALTH_CHECKS.get(key).label
    except ValueError:
        return key


def health_rows(now):
    rows = []
    # One indexed LIMIT 1 per registered probe, independent of retained history.
    for probe in HEALTH_CHECKS.all():
        run = (
            HealthCheckRun.objects.filter(probe_key=probe.key)
            .order_by("-started_at", "-pk")
            .values("started_at", "status", "latency_ms", "error_code", "summary")
            .first()
        )
        fresh = (
            run
            and 0
            <= (now - run["started_at"]).total_seconds()
            <= 2 * probe.interval_seconds
        )
        rows.append(
            {
                "key": probe.key,
                "label": probe_label(probe.key),
                "status": run["status"] if fresh else "unknown",
                "at": run["started_at"] if run else None,
                "stale": bool(run and not fresh),
                "summary": run["summary"] if run else "",
                "latency": run["latency_ms"] if fresh else None,
                "code": run["error_code"] if run else "",
            }
        )
    return rows


def episode_key(source, key, ended, start):
    return str(uuid5(NAMESPACE_URL, f"stl-event/{source}/{key}/{ended}/{start}"))


def ack_key(actor, episode):
    return uuid5(NAMESPACE_URL, f"stl-event-read/{actor.pk}/{episode}")


@transaction.atomic
def acknowledge(actor, source, key, expected):
    if source == "host":
        event = next(
            (
                e
                for e in host_events(read_state(), int(timezone.now().timestamp()))
                if e["id"] == str(key)
            ),
            None,
        )
        if event is None:
            raise Http404
        episode = episode_key(source, key, event["end"], event["start"])
    elif source == "health":
        row = HealthIncident.objects.select_for_update().filter(pk=key).first()
        if row is None:
            raise Http404
        episode = episode_key(
            source, key, row.resolved_at, row.last_success_at or row.first_seen_at
        )
    else:
        raise Http404
    if str(expected) != episode:
        raise EditConflict("告警状态已变化，请刷新后再标为已读。")
    receipt, _ = AuditEvent.objects.get_or_create(
        pk=ack_key(actor, episode),
        defaults={
            "actor": actor,
            "action": "operations.event.read",
            "object_type": "operations_" + source,
            "object_id": str(key),
            "after": {"episode": episode},
        },
    )
    return {"at": receipt.created_at}


def incident_rows(state, status="", page=1, size=15, actor=None):
    if status not in {"", "open", "resolved"}:
        raise ValidationError("告警筛选条件无效。")
    database = HealthIncident.objects.all()
    host = host_events(state, int(timezone.now().timestamp()))
    opened = database.exclude(status="resolved").count() + sum(
        e["end"] is None for e in host
    )
    if status:
        database = (
            database.filter(status="resolved")
            if status == "resolved"
            else database.exclude(status="resolved")
        )
        host = [e for e in host if (e["end"] is not None) == (status == "resolved")]
    rows = [
        {
            "id": e["id"],
            "episode": episode_key("host", e["id"], e["end"], e["start"]),
            "target": e["key"],
            "source": "host",
            "label": e["label"],
            "message": {
                "memory": "内存压力持续过高。",
                "collector": "超过两分钟没有收到 Mac 的资源样本。",
            }.get(e["key"], "连续两次采样时进程都没有运行。"),
            "severity": "critical",
            "status": "resolved" if e["end"] else "open",
            "first": stamp(e["start"]),
            "last": stamp(e["last"]),
            "end": stamp(e["end"]),
            "at": stamp(e["end"] or e["last"]),
            "code": "",
        }
        for e in host
    ]
    total = database.count() + len(host)
    pages = max(1, (total + size - 1) // size)
    page = min(page, pages)
    database = database.annotate(at=Coalesce("resolved_at", "last_seen_at")).order_by(
        "-at", "pk"
    )
    # All local events are bounded to one day. Only the required DB prefix can enter the merged page.
    for row in database.values(
        "pk",
        "probe_key",
        "error_message",
        "error_code",
        "severity",
        "status",
        "first_seen_at",
        "last_seen_at",
        "resolved_at",
        "last_success_at",
        "at",
    )[: page * size]:
        rows.append(
            {
                "id": str(row["pk"]),
                "episode": episode_key(
                    "health",
                    row["pk"],
                    row["resolved_at"],
                    row["last_success_at"] or row["first_seen_at"],
                ),
                "target": row["probe_key"],
                "source": "health",
                "label": probe_label(row["probe_key"]),
                "message": row["error_message"][:500],
                "severity": row["severity"],
                "status": row["status"],
                "first": row["first_seen_at"],
                "last": row["last_seen_at"],
                "end": row["resolved_at"],
                "at": row["at"],
                "code": row["error_code"],
            }
        )
    rows.sort(key=lambda e: (-e["at"].timestamp(), e["source"], e["id"]))
    rows = rows[(page - 1) * size : page * size]
    receipts = (
        dict(
            AuditEvent.objects.filter(
                actor=actor, pk__in=[ack_key(actor, r["episode"]) for r in rows]
            ).values_list("id", "created_at")
        )
        if actor
        else {}
    )
    for row in rows:
        row["read_at"] = receipts.get(ack_key(actor, row["episode"])) if actor else None
    return {
        "rows": rows,
        "page": page,
        "pages": pages,
        "total": total,
        "open": opened,
    }


def service_snapshot(actor):
    now = timezone.now()
    state = read_state()
    executors = []
    for row in CapabilityExecutor.objects.order_by("executor_id").values(
        "executor_id",
        "display_name",
        "status",
        "heartbeat_expires_at",
        "last_heartbeat_at",
        "current_load",
        "concurrency",
    ):
        fresh = bool(row["heartbeat_expires_at"] and row["heartbeat_expires_at"] > now)
        executors.append(
            {
                "key": row["executor_id"],
                "label": row["display_name"] or row["executor_id"],
                "status": row["status"] if fresh else "unknown",
                "at": row["last_heartbeat_at"],
                "load": row["current_load"] if fresh else None,
                "capacity": row["concurrency"] if fresh else None,
            }
        )
    return {
        "checked": now,
        "checks": health_rows(now),
        "executors": executors,
        "events": incident_rows(state, size=6, actor=actor),
    }
