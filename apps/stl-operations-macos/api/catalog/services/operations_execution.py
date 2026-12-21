"""Executor handoff, service checks and incident recovery over the library's registry."""

from uuid import NAMESPACE_URL, UUID, uuid5
from django.db.models import Count
from django.http import Http404
from django.shortcuts import get_object_or_404
from catalog import models as m
from catalog.services import operations_knowledge as kb
from catalog.services.operations import probe_label
from catalog.services.system_health import HEALTH_CHECKS
from catalog.services.editorial_issues import EditConflict
from common.capabilities import Capability, has_capability
from rest_framework.exceptions import PermissionDenied

RECOVERY = {
    "rerun_probe": "重新检测",
    "recover_ingestion_queue": "恢复入库队列",
    "recover_semantic_queue": "恢复语义索引队列",
    "recover_query_lexicon": "恢复检索词典",
    "recover_stale_research": "处理停滞的研究任务",
}
EXTRA = {
    "recover_semantic_queue": Capability.MANAGE_SEMANTIC_INDEX,
    "recover_query_lexicon": Capability.MANAGE_QUERY_LEXICON,
}
CAPS = {
    "llm_large": "长文本模型",
    "embedding": "向量编码",
    "ocr": "文字识别",
    "reranker": "结果重排",
}


def ident(k):
    return uuid5(NAMESPACE_URL, "stl/health/" + k)


def execution(d, user):
    name = d["route"]
    if name == "serviceTest":
        key = d["key"]
        try:
            probe = HEALTH_CHECKS.get(key)
        except ValueError:
            raise Http404
        q = m.HealthCheckRun.objects.filter(probe_key=key).order_by(
            "-completed_at", "-created_at"
        )
        latest = q.first()
        incidents = m.HealthIncident.objects.filter(
            probe_key=key, resolved_at__isnull=True
        )
        facts = [
            kb.row("上次检测结果", latest.get_status_display() if latest else "尚未检测"),
            kb.row("检查间隔", f"{probe.interval_seconds} 秒"),
        ]
        if latest:
            facts.extend(
                [
                    kb.row("上次检测", kb.moment(latest.completed_at)),
                    kb.row("结果", latest.summary),
                ]
            )
        total, page, items = kb.section(q, d["page"])
        return kb.board(
            probe_label(key),
            groups=[
                kb.group("服务检测", facts),
                kb.group(
                    "未解决告警",
                    [
                        kb.row(
                            i.error_message or i.error_code,
                            kb.moment(i.last_seen_at),
                            link=kb.target("incidentRecovery", i.pk),
                        )
                        for i in incidents.order_by("-last_seen_at")
                    ],
                ),
                kb.group(
                    "检测历史",
                    [
                        kb.row(
                            x.get_status_display(),
                            x.summary,
                            badge=kb.moment(x.completed_at),
                        )
                        for x in items
                    ],
                ),
            ],
            total=total,
            page=page,
            actions=[
                kb.action(
                    "runProbe",
                    "立即检测",
                    "执行这个服务已登记的检查，保存结果和实际耗时。",
                    ident(key),
                    key,
                )
            ]
            if has_capability(user, Capability.RETRY_JOBS)
            else [],
        )
    if name == "incidentRecovery":
        i = get_object_or_404(m.HealthIncident, pk=d["key"])
        actions = [
            kb.action(
                "health_" + k,
                label,
                "书库会检查告警是否仍有效，并记录这次恢复操作。",
                i.pk,
                i.updated_at.isoformat(),
            )
            for k, label in RECOVERY.items()
            if not i.resolved_at
            and k in (i.safe_recovery_actions or [])
            and has_capability(user, Capability.RETRY_JOBS)
            and (k not in EXTRA or has_capability(user, EXTRA[k]))
        ]
        return kb.board(
            probe_label(i.probe_key),
            i.error_message,
            groups=[
                kb.group(
                    "告警",
                    [
                        kb.row("首次发生", kb.moment(i.first_seen_at)),
                        kb.row("最近发生", kb.moment(i.last_seen_at)),
                        kb.row("发生次数", i.occurrence_count),
                        kb.row(
                            "处理建议", i.manual_guidance or "请先查看最近的检测结果。"
                        ),
                    ],
                ),
                kb.group(
                    "恢复记录",
                    [
                        kb.row(
                            RECOVERY.get(r.action, r.action),
                            kb.moment(r.updated_at),
                            badge=r.get_status_display(),
                        )
                        for r in m.RecoveryAction.objects.filter(incident=i).order_by(
                            "-updated_at"
                        )[:15]
                    ],
                ),
            ],
            actions=actions,
        )
    q = m.CapabilityDemand.objects.select_related("claimed_by")
    if name == "capacity":
        sums = q.order_by().values("capability", "state").annotate(n=Count("pk"))
        by = {}
        for r in sums:
            by.setdefault(r["capability"], []).append(
                f"{m.CapabilityDemand.State(r['state']).label} {r['n']:,}"
            )
        return kb.board(
            "执行队列",
            "按任务所需的执行能力查看排队、领取和失败记录。",
            groups=[
                kb.group(
                    "执行能力",
                    [
                        kb.row(
                            CAPS.get(k, k),
                            " · ".join(lines),
                            link=kb.target("demands", k),
                        )
                        for k, lines in sorted(by.items())
                    ],
                )
            ],
        )
    if name == "demands":
        q = q.filter(capability=d["key"])
        if d["filter"]:
            q = q.filter(state=d["filter"])
        total, page, items = kb.section(q.order_by("-updated_at", "pk"), d["page"])
        return kb.board(
            CAPS.get(d["key"], d["key"]),
            filters=[kb.metric("全部", "")]
            + [kb.metric(label, k) for k, label in m.CapabilityDemand.State.choices],
            groups=[
                kb.group(
                    "任务分派",
                    [
                        kb.row(
                            x.preferred_queue or x.capability,
                            kb.moment(x.updated_at),
                            badge=x.get_state_display(),
                            link=kb.target("demand", x.pk),
                        )
                        for x in items
                    ],
                )
            ],
            total=total,
            page=page,
        )
    x = get_object_or_404(q, pk=d["key"])
    info = [
        kb.row("所需能力", CAPS.get(x.capability, x.capability)),
        kb.row("执行队列", x.preferred_queue or "默认"),
        kb.row(
            "执行器",
            x.claimed_by.display_name or x.claimed_by.executor_id
            if x.claimed_by
            else "尚未领取",
        ),
        kb.row("领取次数", x.attempts),
        kb.row("最早可执行时间", kb.moment(x.not_before)),
        kb.row("领取到期时间", kb.moment(x.lease_expires_at)),
        kb.row("失败原因", x.last_error_message or x.last_error_code or "尚无失败记录"),
    ]
    route = {
        "curation_run": "run",
        "processing_job": "job",
        "semantic_index_job": "semanticJob",
    }.get(x.owner_type)
    try:
        key = str(UUID(x.owner_key))
    except (ValueError, TypeError):
        key = None
    info.append(
        kb.row(
            "来源任务",
            x.owner_key,
            link=kb.target(route, key) if route and key else None,
        )
    )
    return kb.board(
        "任务分派", x.get_state_display(), groups=[kb.group("执行记录", info)]
    )


def handle(name, key, version, req, user, invoke):
    from catalog.backoffice_views import AdminFunctionalHealthView

    if not has_capability(user, Capability.RETRY_JOBS):
        raise PermissionDenied
    if name == "runProbe":
        probe = HEALTH_CHECKS.get(version)
        if ident(probe.key) != key:
            raise Http404
        result = invoke(
            AdminFunctionalHealthView,
            "post",
            {"action": "run_probe", "probe_key": probe.key},
        )
        return {
            "message": "检测完成（" + m.HealthCheckRun.Status(result["status"]).label + "）。",
            "link": kb.target("serviceTest", probe.key),
        }
    i = get_object_or_404(m.HealthIncident.objects.select_for_update(), pk=key)
    recovery = name.removeprefix("health_")
    if (
        not (recovery in RECOVERY and recovery in (i.safe_recovery_actions or []))
        or i.resolved_at
        or version != i.updated_at.isoformat()
    ):
        raise EditConflict()
    if recovery in EXTRA and not has_capability(user, EXTRA[recovery]):
        raise PermissionDenied
    invoke(
        AdminFunctionalHealthView,
        "post",
        {
            "action": "recover",
            "incident_id": str(key),
            "recovery_action": recovery,
            "idempotency_key": str(req),
        },
    )
    return {
        "message": "已登记恢复操作。请查看恢复记录与后续检测结果。",
        "link": kb.target("incidentRecovery", key),
    }
