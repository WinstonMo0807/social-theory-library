"""Native recovery surfaces. Each mutation delegates to the original command owner."""

from uuid import NAMESPACE_URL, uuid5
from django.shortcuts import get_object_or_404
from django.http import Http404
from rest_framework.exceptions import PermissionDenied, ValidationError
from catalog import models as m
from catalog.services import operations_knowledge as kb, operations_runs as runs
from catalog.services.editorial_issues import EditConflict
from common.capabilities import Capability, capability_snapshot, has_capability
from ingestion.services.processing_commands import task_actions, task_version
from ingestion.services.processing_followup import followup_state
from ingestion.services.processing_retry import failed_ocr_pages
from ingestion.services.ocr_transfer import transfer_state, ocr_runtime_config

INDEX_ID = uuid5(NAMESPACE_URL, "stl/discovery-generations")
OCR_ID = uuid5(NAMESPACE_URL, "stl/ocr-runtime")
MODES = {"nas_only": "仅主 OCR 服务", "nas_preferred": "优先使用主服务", "remote_only": "仅远程服务"}
NATIVE_TASK = {
    "retryPages": "retry",
    "retryAlignment": "retry_followup",
    "alignOn": "configure_followup",
    "alignOff": "configure_followup",
    "moveNas": "transfer",
    "moveRemote": "transfer",
}
OCR_ACTIONS = {"testNas", "testRemote", "nas_only", "nas_preferred", "remote_only"}


def failure_desk(d, user):
    q = runs.stores(user, current=True)
    groups = []
    for source, label in ((runs.P, "文件处理与索引"), (runs.S, "语义索引任务"), (runs.C, "编纂任务")):
        states = ["failed", "partial"] if source != runs.P else ["failed"]
        failed = q[source].filter(status__in=states)
        groups.append(kb.row(label, badge=str(failed.count()), link=kb.target("failedJobs", source)))
    groups.extend(
        [
            kb.row(
                "编纂阶段失败",
                "保留已取消任务中的历史失败",
                badge=str(m.CurationArtifact.objects.filter(status="failed").count()),
                link=kb.target("failedArtifacts"),
            ),
            kb.row(
                "当前修订的交付失败",
                badge=str(kb.current_receipts().filter(status="failed").count()),
                link=kb.target("failedDeliveries"),
            ),
            kb.row(
                "发布历史中重试耗尽的事件",
                "可能已有更新的修订",
                badge=str(m.KnowledgePublicationEvent.objects.filter(status="dead_letter").count()),
                link=kb.target("deadEvents"),
            ),
        ]
    )
    return kb.board(
        "失败与重试",
        "从失败记录查看原因、执行时间和可用操作。",
        groups=[
            kb.group("待核对的记录", groups),
            kb.group(
                "调整和测试",
                [
                    kb.row("OCR 服务与识别方式", link=kb.target("ocrConfig")),
                    kb.row("检索服务状态", link=kb.target("engines")),
                    kb.row("逐书检索抽查", link=kb.target("collectionCheck")),
                    kb.row("编纂订阅与页码范围", link=kb.target("subscriptions")),
                ],
            ),
        ],
    )


def recovery(d, user):
    if d["route"] == "failures":
        return failure_desk(d, user)
    if d["route"] == "failedJobs":
        source = d["key"]
        if source not in runs.MAPS:
            raise Http404
        q = runs.stores(user, current=True)[source].filter(status__in=["failed", "partial"])
        total, page, items = kb.section(q.order_by("-updated_at", "pk"), d["page"])
        rows = []
        for j in items:
            if source == runs.C:
                from catalog.services.operations_compilation import run_row

                rows.append(run_row(j))
            else:
                info = runs.run_detail(user, source, j.pk)["run"]
                rows.append(
                    kb.row(
                        info["title"] or info["label"],
                        info["stage"],
                        badge=kb.status(info["status"]),
                        link=kb.target("job" if source == runs.P else "semanticJob", j.pk),
                    )
                )
        return kb.board(
            "失败任务",
            groups=[kb.group("当前需处理", rows, "没有符合条件的失败任务。")],
            total=total,
            page=page,
        )
    if d["route"] == "failedDeliveries":
        total, page, items = kb.section(
            kb.current_receipts().filter(status="failed").order_by("-updated_at", "pk"), d["page"]
        )
        return kb.board(
            "当前修订的交付失败",
            groups=[
                kb.group(
                    "失败交付",
                    [
                        kb.row(
                            x.get_consumer_display(),
                            x.last_error_message,
                            link=kb.target("publication", x.event_id),
                        )
                        for x in items
                    ],
                )
            ],
            total=total,
            page=page,
        )
    if d["route"] in ("generations", "generation"):
        gen = kb.active_generation()
        expected = str(gen.pk) if gen else "-"
        allowed = has_capability(user, Capability.MANAGE_SEMANTIC_INDEX)
        names = {
            "active": "使用中",
            "ready": "已就绪",
            "building": "构建中",
            "retired": "已替换",
            "failed": "失败",
        }
        if d["route"] == "generations":
            total, page, items = kb.section(
                m.SemanticIndexVersion.discovery_objects.order_by("-created_at", "pk"), d["page"]
            )
            return kb.board(
                "检索索引版本",
                groups=[
                    kb.group(
                        "索引历史",
                        [
                            kb.row(
                                g.uid,
                                kb.moment(g.created_at),
                                badge=names.get(g.status, g.status),
                                link=kb.target("generation", g.pk),
                            )
                            for g in items
                        ],
                    )
                ],
                total=total,
                page=page,
                actions=[
                    kb.action(
                        "buildIndex",
                        "建立新索引版本",
                        "将全库构建交给索引队列。新任务等你核对后再切换。已有任务沿用原设置。",
                        INDEX_ID,
                        expected,
                    )
                ]
                if allowed
                else [],
            )
        g = get_object_or_404(m.SemanticIndexVersion.discovery_objects, pk=d["key"])
        return kb.board(
            g.uid,
            names.get(g.status, g.status),
            groups=[
                kb.group(
                    "版本记录",
                    [
                        kb.row("模型", g.model_repo_id),
                        kb.row("模型修订", g.model_revision),
                        kb.row("向量维数", g.dimensions or "未记录"),
                        kb.row("构建于", kb.moment(g.created_at)),
                        kb.row("启用于", kb.moment(g.activated_at)),
                        kb.row("失败记录", g.error_message or "无"),
                    ],
                )
            ],
            actions=[
                kb.action(
                    "activateIndex",
                    "切换到这个索引",
                    "书库会先核对当前来源。切换成功后，读者检索将使用这个版本。",
                    g.pk,
                    expected + "/" + g.updated_at.isoformat(),
                )
            ]
            if allowed and g.status in {"ready", "retired"}
            else [],
        )
    if d["route"] == "ocrConfig":
        if capability_snapshot(user).access_level not in {"admin", "superadmin"}:
            raise PermissionDenied
        from catalog.ocr_runtime_settings import current_ocr_runtime

        config = current_ocr_runtime()
        version = config["configuration_version"]
        actions = []
        if config["nas_configured"]:
            actions.append(
                kb.action(
                    "testNas",
                    "测试主 OCR 服务",
                    "运行书库自带的识别检测，最长约两分钟。",
                    OCR_ID,
                    version,
                )
            )
        if config["remote_configured"]:
            actions.append(
                kb.action(
                    "testRemote", "测试远程 OCR 连接", "检查当前远程 OCR 网关能否响应。", OCR_ID, version
                )
            )
        for mode, label in MODES.items():
            if (
                mode != config["mode"]
                and (mode == "nas_only" or not config["remote_url_redacted"])
                and (mode != "remote_only" or config["remote_configured"])
            ):
                actions.append(
                    kb.action(
                        mode,
                        "改为" + label,
                        "保存 OCR 服务选择。"
                        + (
                            "后续识别可能将文档发送给已配置的远程服务。"
                            if mode != "nas_only"
                            else "后续识别将使用主 OCR 服务。"
                        ),
                        OCR_ID,
                        version,
                    )
                )
        return kb.board(
            "OCR 服务与识别方式",
            groups=[
                kb.group(
                    "当前设置",
                    [
                        kb.row("识别方式", MODES.get(config["mode"], config["mode"])),
                        kb.row("主服务", "已配置" if config["nas_configured"] else "未配置"),
                        kb.row("远程服务", "配置完整" if config["remote_configured"] else "配置不完整"),
                        kb.row(
                            "最近一次成功",
                            kb.moment(config["last_success_at"])
                            if config["last_success_at"]
                            else "尚无记录",
                        ),
                    ],
                )
            ],
            actions=actions,
        )
    j = get_object_or_404(runs.stores(user)[runs.P], pk=d["key"])
    detail = runs.run_detail(user, runs.P, j.pk)["run"]
    acts = task_actions(j, user)
    facts = [
        kb.row("任务状态", kb.status(j.status)),
        kb.row("任务阶段", detail["stage"]),
        kb.row("最近更新", kb.moment(j.updated_at)),
    ]
    if j.error_message:
        facts.append(kb.row("失败原因", j.error_message))
    actions = []
    version = task_version(j)
    if j.job_type == "ocr":
        failed = failed_ocr_pages(j)
        if failed:
            facts.append(kb.row("可重试的 PDF 页", page_ranges(failed)))
            if "retry" in acts:
                actions.append(
                    kb.action(
                        "retryPages", "重试指定失败页", "输入上列页码，已完成的页会保留。", j.pk, version
                    )
                )
        flow = followup_state(j)
        facts.append(kb.row("识别文字后的概念匹配", flow.get("label") or kb.status(flow["state"])))
        if "configure_followup" in acts:
            actions.append(
                kb.action(
                    "alignOff" if flow["enabled"] else "alignOn",
                    "关闭概念匹配" if flow["enabled"] else "开启概念匹配",
                    "仅修改本次 OCR 任务的后续处理。",
                    j.pk,
                    version,
                )
            )
        if "retry_followup" in acts:
            actions.append(
                kb.action(
                    "retryAlignment",
                    "重新匹配概念",
                    "保留已识别的文字，重新查找文中概念与书库条目的对应关系。",
                    j.pk,
                    version,
                )
            )
        binding = transfer_state(j, user, ocr_runtime_config())
        facts.append(kb.row("执行服务", binding["current_label"]))
        if "transfer" in acts:
            for t in binding["targets"]:
                if t["configured"] and (
                    t["id"] != binding["current"] or binding["configuration_changed"]
                ):
                    actions.append(
                        kb.action(
                            "moveRemote" if t["external"] else "moveNas",
                            "转到" + t["label"],
                            "未完成的页面将交给已配置的远程 OCR 服务。"
                            if t["external"]
                            else "未完成的页面将交给主 OCR 服务。",
                            j.pk,
                            version + "/" + t["version"],
                        )
                    )
    return kb.board(
        detail["title"] or detail["label"],
        groups=[
            kb.group("处理记录", facts),
            kb.group(
                "任务与服务",
                [
                    kb.row("打开任务及可用操作", link=kb.target("job", j.pk)),
                    kb.row("查看 OCR 服务配置", link=kb.target("ocrConfig")),
                ]
                if j.job_type == "ocr"
                else [kb.row("打开任务及可用操作", link=kb.target("job", j.pk))],
            ),
        ],
        actions=actions,
    )


def page_ranges(pages):
    chunks = []
    start = prev = pages[0]
    for n in pages[1:]:
        if n != prev + 1:
            chunks.append(str(start) if start == prev else f"{start}–{prev}")
            start = n
        prev = n
    chunks.append(str(start) if start == prev else f"{start}–{prev}")
    return "、".join(chunks)


def handle(name, key, version, req, options, user, invoke):
    from catalog.ocr_runtime_settings import OcrRuntimeSettingsView, current_ocr_runtime
    from ingestion.processing_workspace_views import ProcessingWorkspaceView

    if name in {"buildIndex", "activateIndex"}:
        if not has_capability(user, Capability.MANAGE_SEMANTIC_INDEX):
            raise PermissionDenied
        from catalog.services.discovery_indexing import activate_generation, request_rebuild

        lock, _ = m.SiteSetting.objects.get_or_create(key="discovery_build_lock", defaults={"value": {}})
        m.SiteSetting.objects.select_for_update().get(pk=lock.pk)
        gen = kb.active_generation()
        current = str(gen.pk) if gen else "-"
        if name == "buildIndex":
            if key != INDEX_ID or current != version:
                raise EditConflict()
            job = request_rebuild(actor=user, activate=False)
            return {"message": "已取得本次全库构建任务。", "link": kb.target("job", job.pk)}
        g = get_object_or_404(m.SemanticIndexVersion.discovery_objects, pk=key)
        if version != current + "/" + g.updated_at.isoformat() or g.status not in {"ready", "retired"}:
            raise EditConflict()
        activate_generation(g)
        return {"message": "已切换生效索引。", "link": kb.target("generation", key)}
    if name in OCR_ACTIONS:
        if key != OCR_ID or capability_snapshot(user).access_level not in {"admin", "superadmin"}:
            raise PermissionDenied
        config = current_ocr_runtime()
        if version != config["configuration_version"]:
            raise EditConflict()
        if name in {"testNas", "testRemote"}:
            result = invoke(
                OcrRuntimeSettingsView,
                "post",
                dict(
                    action="test_nas" if name == "testNas" else "test_remote", expected_version=version
                ),
            )
            ok = result.get("functional", result.get("reachable", False))
            return {
                "message": ("检测通过。" if ok else "检测未通过。")
                + str(result.get("detail", ""))[:400],
                "link": kb.target("ocrConfig"),
            }
        if name not in MODES or name == config["mode"]:
            raise EditConflict()
        if config["remote_url_redacted"] and name != "nas_only":
            raise ValidationError("请先在 OCR 管理设置中核对远程地址。")
        invoke(
            OcrRuntimeSettingsView,
            "put",
            dict(
                mode=name,
                expected_version=version,
                remote_url=config["remote_url"],
                remote_model=config["remote_model"],
                acknowledge_remote=name != "nas_only",
            ),
        )
        return {"message": "已保存 OCR 识别方式。", "link": kb.target("ocrConfig")}
    j = get_object_or_404(runs.stores(user)[runs.P], pk=key)
    action = NATIVE_TASK[name]
    if action not in task_actions(j, user):
        raise EditConflict("任务状态或权限已变化。")
    job_version, _, target_version = version.partition("/")
    body = dict(
        job_id=str(key), source=runs.P, action=action, request_id=str(req), expected_version=job_version
    )
    if name == "retryPages":
        body["page_indexes"] = options.get("pages")
    if name in {"alignOn", "alignOff"}:
        body["align_concepts"] = name == "alignOn"
    if name in {"moveNas", "moveRemote"}:
        body.update(
            target="remote" if name == "moveRemote" else "nas",
            target_version=target_version,
            acknowledge_remote=name == "moveRemote",
        )
    response = invoke(ProcessingWorkspaceView, "post", body)
    link = kb.target("job", response.get("job_id") or key)
    return {"message": "已保存任务操作。", "link": link}
