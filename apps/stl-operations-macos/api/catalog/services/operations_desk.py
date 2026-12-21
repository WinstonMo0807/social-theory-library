"""Route the native desk to the same domain services as the library editor."""

from uuid import UUID, NAMESPACE_URL, uuid5

from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import PermissionDenied, ValidationError
from catalog import models as m
from catalog.services.knowledge_core import require_editor
from catalog.services import (
    operations_recovery as recovery,
    operations_execution as execution,
)
from catalog.services import (
    operations_checks as checks,
    operations_compilation as comp,
    operations_knowledge as kb,
)
from catalog.services.editorial_issues import EditConflict
from common.capabilities import Capability, has_capability
from ingestion.models import AuditEvent


def display(data, user, fetch_index, paths):
    route = data.get("route")
    if route == "home":
        if user and not has_capability(user, Capability.VIEW_SYSTEM_STATUS):
            raise PermissionDenied
        result = kb.overview(user)
        if user:
            from catalog.curation_queue_views import draft_inventory
            from catalog.services.operations_sampling import storage, read, METHOD
            from pathlib import Path

            generation = kb.active_generation()
            current = str(generation.pk) if generation else None
            folder = (
                storage(user)
                if has_capability(user, Capability.VIEW_EVIDENCE)
                else None
            )
            pointer = read(folder / "latest.json") if folder else None
            local = (
                read(folder / (str(UUID(pointer["id"])) + ".json")) if pointer else None
            )
            if local and local.get("generation") == current and local.get("method") == METHOD:
                rows = local["results"]
                tested = len(rows)
                passed = sum(r["state"] == "passed" for r in rows)
                when = local["started"]
                verified = kb.target("collectionCheck")
            else:
                try:
                    import json

                    if not folder or not current:
                        raise ValueError("generation")
                    rec = json.loads(
                        (
                            Path(paths["audit"])
                            / "STL_NATIVE_DESK_EXACT_RETEST_20261201.json"
                        ).read_text()
                    )
                    if rec.get("generation") != current:
                        raise ValueError("generation")
                    tested, passed, when = rec["tested"], rec["passed"], rec["started"]
                    verified = kb.target("report", "retest")
                except (OSError, ValueError, KeyError):
                    tested, passed, when = 0, 0, ""
                    verified = kb.target("collectionCheck")
            result["focus"] = {
                "tested": tested,
                "passed": passed,
                "date": when,
                "link": verified,
                "drafts": draft_inventory(user).count(),
                "artifacts": m.CurationArtifact.objects.count(),
                "stopped": m.CurationRun.objects.filter(status="canceled").count(),
            }
        return result
    if not user or not has_capability(user, Capability.VIEW_SYSTEM_STATUS):
        raise PermissionDenied
    d = dict(
        route=route,
        key=str(data.get("key", ""))[:160],
        query=str(data.get("query", "")).strip()[:180],
        filter=str(data.get("filter", ""))[:40],
        page=max(1, min(int(data.get("page", 1)), 100000)),
    )
    if route in ("collectionReview", "chapterReview", "chapterPage", "parallelPages"):
        from catalog.services import operations_review
        if route == "chapterPage":
            return operations_review.chapter_page(d["key"], user)
        return operations_review.display(d, user)
    if route in ("index", "edition"):
        return kb.discovery(d, user, fetch_index)
    if route in ("indexJobs", "bookJobs"):
        return kb.jobs(d)
    if route == "snippets":
        return kb.snippets(d, user)
    if route == "passage":
        return kb.passage(d, user)
    if route == "probe":
        return checks.probe(d, user)
    if route == "engines":
        return checks.engines()
    if route == "deliveries":
        return kb.deliveries(d)
    if route in ("publication", "publications", "consumer"):
        return publications(d, user)
    if route in (
        "compile",
        "runs",
        "bookRuns",
        "run",
        "artifacts",
        "runArtifacts",
        "artifact",
        "artifactBody",
        "agentPacket",
        "subscriptions",
        "subscription",
    ):
        return comp.desk(d, user)
    if route in ("reports", "report", "reportItem"):
        if not has_capability(user, Capability.VIEW_EVIDENCE):
            raise PermissionDenied
        return checks.report(d, paths)
    if route == "collectionCheck":
        from catalog.services.operations_sampling import sample_op

        return sample_op(d, user)
    if route in {
        "failures",
        "failedJobs",
        "failedDeliveries",
        "processingOptions",
        "ocrConfig",
        "generations",
        "generation",
    }:
        return recovery.recovery(d, user)
    if route == "deadEvents":
        return publications(
            {**d, "route": "publications", "filter": "dead_letter"}, user
        )
    if route == "failedArtifacts":
        return comp.desk({**d, "route": "artifacts", "filter": "failed"}, user)
    if route in {"serviceTest", "incidentRecovery", "capacity", "demands", "demand"}:
        return execution.execution(d, user)
    if route == "candidate" or route.startswith(("trial.", "article.")):
        from catalog.services.operations_trial import exchange
        return exchange(d, user, paths["audit"])
    if route in {
        "drafts",
        "editorialDraft",
        "projects",
        "project",
        "projectArticle",
        "audit",
    }:
        from catalog.services.operations_editorial import editorial

        return editorial(d, user)
    return comp.outputs(d, user)


def publications(d, user):
    if d["route"] == "consumer":
        if d["key"] not in m.KnowledgeProjectionDelivery.Consumer.values:
            raise Http404
        q = (
            kb.current_receipts()
            .filter(consumer=d["key"])
            .select_related("event__catalog_revision__edition__work")
        )
        if d["filter"]:
            q = q.filter(status=d["filter"])
        total, page, items = kb.section(q.order_by("-updated_at", "pk"), d["page"])
        return kb.board(
            m.KnowledgeProjectionDelivery.Consumer(d["key"]).label,
            filters=[
                kb.metric("全部", ""),
                kb.metric("已完成", "completed"),
                kb.metric("待处理", "pending"),
                kb.metric("失败", "failed"),
            ],
            groups=[
                kb.group(
                    "当前书目修订",
                    [
                        kb.row(
                            x.event.catalog_revision.edition.work.title,
                            x.last_error_message or kb.moment(x.updated_at),
                            badge=x.get_status_display(),
                            link=kb.target("publication", x.event_id),
                        )
                        for x in items
                    ],
                )
            ],
            total=total,
            page=page,
        )
    if d["route"] == "publications":
        qs = m.KnowledgePublicationEvent.objects.select_related(
            "catalog_revision__edition__work"
        ).order_by("-updated_at", "pk")
        if d["filter"]:
            qs = qs.filter(status=d["filter"])
        total, page, items = kb.section(qs, d["page"])
        return kb.board(
            "发布历史",
            "包括书目修订和馆方条目。",
            filters=[
                kb.metric("全部", ""),
                kb.metric("重试耗尽", "dead_letter"),
                kb.metric("待处理", "pending"),
                kb.metric("完成", "completed"),
            ],
            groups=[
                kb.group(
                    "发布事件",
                    [
                        kb.row(
                            e.catalog_revision.edition.work.title
                            if e.catalog_revision_id
                            else e.get_event_type_display(),
                            kb.moment(e.updated_at),
                            badge=e.get_status_display(),
                            link=kb.target("publication", e.pk),
                        )
                        for e in items
                    ],
                )
            ],
            page=page,
            total=total,
        )
    e = get_object_or_404(
        m.KnowledgePublicationEvent.objects.select_related(
            "catalog_revision__edition__work"
        ),
        pk=d["key"],
    )
    links = [
        kb.row("事件", e.get_event_type_display()),
        kb.row("最近更新", kb.moment(e.updated_at)),
        kb.row("事件编号", e.pk),
    ]
    if e.catalog_revision_id:
        links.append(
            kb.row(
                "对应书目",
                e.catalog_revision.edition.work.title,
                link=kb.target("edition", e.catalog_revision.edition_id),
            )
        )
    actions = []
    if e.status == "dead_letter" and has_capability(
        user,
        Capability.PUBLISH_WORK
        if e.catalog_revision_id
        else Capability.PUBLISH_AUTHORITY,
    ):
        actions.append(
            kb.action(
                "retryDelivery",
                "重试交付",
                "重新处理这次发布的失败交付。书库会检查是否已有更新的修订。",
                e.pk,
                e.updated_at.isoformat(),
            )
        )
    return kb.board(
        "发布事件",
        e.get_status_display(),
        groups=[
            kb.group("来源", links),
            kb.group(
                "交付结果",
                [
                    kb.row(
                        x.get_consumer_display(),
                        x.last_error_message
                        or f"尝试 {x.attempts} 次 · {kb.moment(x.updated_at)}",
                        badge=x.get_status_display(),
                    )
                    for x in e.deliveries.order_by("consumer")
                ],
            ),
        ],
        actions=actions,
    )


@transaction.atomic
def command(data, actor, invoke=None, *, trial_retry=False):
    if not has_capability(actor, Capability.VIEW_SYSTEM_STATUS):
        raise PermissionDenied
    name = data["name"]
    key = UUID(str(data["key"]))
    req = UUID(str(data["request"]))
    version = str(data["version"])
    if len(version) > 160:
        raise ValidationError
    allowed = {
        "stageResult",
        "enable",
        "disable",
        "oneRun",
        "resumeRun",
        "cancelRun",
        "accepted",
        "deferred",
        "rejected",
        "applyDraft",
        "reindex",
        "retryDelivery",
    }
    allowed.update(
        recovery.NATIVE_TASK,
        recovery.OCR_ACTIONS,
        {"retryAsAgent", "buildIndex", "activateIndex"},
    )
    allowed.add("runProbe")
    allowed.update("health_" + k for k in execution.RECOVERY)
    if name not in allowed:
        raise ValidationError("无法识别这项操作。")
    from catalog.services.knowledge_sources import digest

    options = data.get("options") or {}
    if not isinstance(options, dict) or set(options) - {
        "scope",
        "output",
        "note",
        "executor",
        "pages",
    }:
        raise ValidationError("操作参数无效。")
    signature = {"version": version, "options_hash": digest(options)}
    receipt, created = AuditEvent.objects.get_or_create(
        pk=uuid5(NAMESPACE_URL, "stl-native-desk/" + str(req)),
        defaults={
            "actor": actor,
            "action": "native_knowledge." + name,
            "object_type": "knowledge_operations",
            "object_id": str(key),
            "request_id": str(req),
            "before": signature,
        },
    )
    if not created:
        if (receipt.actor_id, receipt.action, receipt.object_id, receipt.before) != (
            actor.pk,
            "native_knowledge." + name,
            str(key),
            signature,
        ):
            raise EditConflict("操作编号已用于另一项请求。")
        return receipt.after
    if name == "runProbe" or name.startswith("health_"):
        result = execution.handle(name, key, version, req, actor, invoke)
    elif (
        name in recovery.NATIVE_TASK
        or name in recovery.OCR_ACTIONS
        or name in {"buildIndex", "activateIndex"}
    ):
        result = recovery.handle(name, key, version, req, options, actor, invoke)
    elif name == "retryAsAgent":
        from catalog.services.intelligence import create_run

        r = get_object_or_404(m.CurationRun.objects.select_for_update(), pk=key)
        require_editor(actor)
        kb.require_revision_access(r.document_revision, actor, editorial=True)
        from catalog.services.operations_trial import unattended
        retryable = r.status in {"failed","canceled","partial","empty"} or (trial_retry and unattended(r))
        if r.version != int(version) or not retryable:
            raise EditConflict()
        new = create_run(
            r.document_revision,
            actor,
            request_id=req,
            scope=options.get("scope", r.scope),
            execution_mode="agent",
        )
        result = {
            "message": "已按所选范围建立新的代理编纂任务。",
            "link": kb.target("run", new.pk),
        }
    elif name in ("enable", "disable", "oneRun", "reindex"):
        ed = get_object_or_404(m.Edition.objects.select_for_update(), pk=key)
        rev = (
            ed.active_catalog_revision.document_revision
            if ed.active_catalog_revision
            else None
        )
        if not rev:
            raise EditConflict("书目没有可处理的正文修订。")
        kb.require_revision_access(rev, actor, editorial=True)
        if name == "reindex":
            if not has_capability(actor, Capability.MANAGE_SEMANTIC_INDEX):
                raise PermissionDenied
            from catalog.services.discovery_indexing import request_source_reindex

            gen = kb.active_generation()
            src = (
                kb.source_queryset(
                    "edition", kb.viewer_access_statuses(authenticated=True, staff=True)
                )
                .filter(pk=key)
                .first()
            )
            if (
                not gen
                or not src
                or version
                != str(gen.pk)
                + "/"
                + kb.source_header("edition", src)["source_revision"]
            ):
                raise EditConflict("生效索引或正文修订已变化。")
            job = request_source_reindex(rev, generation=gen)
            result = {
                "message": "已核对并提交本书的索引任务。",
                "link": kb.target("job", job.pk),
            }
        else:
            require_editor(actor)
            from catalog.services.knowledge_compilation import configure
            from catalog.services.intelligence import create_run

            sub = (
                m.KnowledgeCompilation.objects.select_for_update()
                .filter(edition=ed)
                .first()
            )
            if version != f"{rev.pk}/{sub.updated_at.isoformat() if sub else '-'}":
                raise EditConflict()
            if name == "oneRun":
                r = create_run(
                    rev,
                    actor,
                    request_id=req,
                    scope=options.get("scope", sub.scope if sub else None),
                    execution_mode="agent",
                )
                result = {
                    "message": "已建立一次代理编纂任务。",
                    "link": kb.target("run", r.pk),
                }
            else:
                if (bool(sub and sub.enabled)) == (name == "enable"):
                    raise EditConflict()
                configure(
                    rev,
                    actor,
                    enabled=name == "enable",
                    scope=options.get("scope", sub.scope if sub else None)
                    if name == "enable"
                    else sub.scope,
                    profile_key=sub.profile_key if sub else "",
                    execution_mode=sub.execution_mode if name == "disable" else "agent",
                    target_page_ids=list(sub.target_pages.values_list("pk", flat=True))
                    if sub
                    else [],
                )
                result = {
                    "message": "已更新编纂订阅。",
                    "link": kb.target("subscription", key),
                }
    elif name == "stageResult":
        from catalog.services.knowledge_compilation import submit_agent_result

        run_version, cache_key = version.split("/", 1)
        output = options.get("output")
        label = options.get("executor", "").strip()
        if not isinstance(output, dict) or not (1 <= len(label) <= 160):
            raise ValidationError("请输入执行者名称和 JSON 对象。")
        a = submit_agent_result(
            key,
            actor,
            input_hash=cache_key,
            run_version=int(run_version),
            output=output,
            executor_label=label,
        )
        result = {"message": "已保存阶段产物。", "link": kb.target("artifact", a.pk)}
    elif name in ("cancelRun", "resumeRun"):
        from catalog.services.intelligence import control_run

        r = get_object_or_404(m.CurationRun, pk=key)
        if name == "resumeRun" and r.execution_mode != "agent":
            raise ValidationError("这里只能继续交互代理任务。")
        control_run(
            key,
            actor,
            "cancel" if name == "cancelRun" else "resume",
            expected_version=int(version),
        )
        result = {"message": "已更新编纂任务。", "link": kb.target("run", key)}
    elif name == "retryDelivery":
        from catalog.services.knowledge_publication import retry_knowledge_publication

        e = get_object_or_404(
            m.KnowledgePublicationEvent.objects.select_for_update(), pk=key
        )
        if e.updated_at.isoformat() != version or e.status != "dead_letter":
            raise EditConflict()
        try:
            retry_knowledge_publication(key, actor=actor)
        except PermissionError as exc:
            raise PermissionDenied from exc
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        result = {"message": "已提交交付重试。", "link": kb.target("publication", key)}
    else:
        from catalog.services.intelligence_changes import review, apply

        i = get_object_or_404(m.ChangeItem, pk=key)
        if name == "applyDraft":
            apply(
                i.changeset_id,
                [str(key)],
                actor,
                request_id=req,
                expected_version=int(version),
            )
        else:
            review(
                i.changeset_id,
                [
                    {
                        "id": str(key),
                        "decision": name,
                        "note": str(options.get("note", ""))[:2000],
                    }
                ],
                actor,
                expected_version=int(version),
            )
        result = {"message": "审核操作已保存。", "link": kb.target("suggestion", key)}
    receipt.after = result
    receipt.save(update_fields=["after"])
    return result
