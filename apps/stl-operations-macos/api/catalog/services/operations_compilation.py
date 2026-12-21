"""Native access to compilation stages, editorial suggestions and published material."""

import json

from django.db.models import Count, Sum
from django.shortcuts import get_object_or_404
from catalog import models as m
from catalog.services import intelligence_queries
from catalog.services.knowledge_core import page_content, page_metadata, require_editor
from catalog.services.discovery_sources import SOURCE_TYPES
from catalog.services.intelligence import STAGES
from catalog.services.knowledge_sources import locator
from catalog.services.operations_knowledge import (
    KINDS,
    NAMES,
    SIZE,
    action,
    board,
    group,
    metric,
    moment,
    require_revision_access,
    row,
    section,
    source_header,
    source_queryset,
    status,
    target,
)
from django.http import Http404


from common.capabilities import Capability, has_capability


def stage(n):
    return STAGES[n - 1] if 1 <= n <= len(STAGES) else f"阶段 {n}"


def scope_label(scope):
    if scope.get("mode") == "pages":
        start, end = scope.get("start", "？"), scope.get("end", "？")
        return f"PDF 第 {start} 页" if start == end else f"PDF 第 {start}–{end} 页"
    return "整部文献"


def progress(run):
    c = run.coverage or {}
    done = c.get("completed_windows")
    windows = c.get("window_units")
    if done is not None and isinstance(windows, list):
        return f"已分析 {done:,} / {len(windows):,} 个原文片段"
    return (
        f"已读 {c['read_nodes']:,} / {c['total_nodes']:,} 个正文节点"
        if "read_nodes" in c and "total_nodes" in c
        else "尚无阅读进度"
    )


def run_row(run):
    return row(
        run.work.title,
        f"{stage(run.stage)} · {progress(run)} · {moment(run.updated_at)}",
        badge=status(run.status),
        link=target("run", run.pk),
    )


def desk(data, user):
    require_editor(user)
    route = data["route"]
    if route == "compile":
        return board(
            "知识编纂",
            "正式书库 · 逐部文献查看读取范围、执行记录和审核结果。",
            metrics=[
                metric("编纂任务", m.CurationRun.objects.count()),
                metric("阶段产物", m.CurationArtifact.objects.count()),
                metric("启用的订阅", m.KnowledgeCompilation.objects.filter(enabled=True).count()),
                metric("待审建议", m.ChangeItem.objects.filter(decision="pending").count()),
            ],
            groups=[
                group(
                    "编纂记录",
                    [
                        *([row("独立编纂试验库","按书查看进度、成果和失败任务",link=target("candidate"))] if has_capability(user, Capability.MANAGE_SEMANTIC_INDEX) else []),
                        row("逐书编纂与审阅", "查看当前版本、章节和人工审核", link=target("collectionReview")),
                        row("跨书核对原页", "指定两本书和 PDF 页码", link=target("parallelPages")),
                        row("全部编纂任务", link=target("runs")),
                        row("全部阶段产物", link=target("artifacts")),
                        row(
                            "编纂订阅",
                            "查看配置，或从逐书索引为指定版本建立订阅",
                            link=target("subscriptions"),
                        ),
                        row("试验库与历史检测", link=target("reports")),
                    ],
                ),
                group(
                    "最近任务",
                    [
                        run_row(r)
                        for r in m.CurationRun.objects.select_related("work").order_by("-updated_at")[:5]
                    ],
                ),
            ],
        )
    if route in ("runs", "bookRuns"):
        qs = m.CurationRun.objects.select_related("work").order_by("-updated_at", "pk")
        if route == "bookRuns":
            qs = qs.filter(edition_id=data["key"])
        if data["query"]:
            qs = qs.filter(work__title__icontains=data["query"])
        if data["filter"]:
            qs = qs.filter(status=data["filter"])
        total, page, items = section(qs, data["page"])
        return board(
            "编纂任务",
            search="搜索书名",
            filters=[
                metric("全部", ""),
                metric("运行中", "running"),
                metric("已取消", "canceled"),
                metric("失败", "failed"),
            ],
            groups=[group("任务", [run_row(r) for r in items])],
            page=page,
            total=total,
        )
    if route == "run":
        r = get_object_or_404(
            m.CurationRun.objects.select_related("work", "document_revision__asset"), pk=data["key"]
        )
        intelligence_queries.run_data(r, user)
        counts = {
            (a["stage"], a["status"]): a["n"]
            for a in r.artifacts.values("stage", "status").annotate(n=Count("pk")).order_by()
        }
        stages = []
        for n, name in enumerate(STAGES, 1):
            records = [f"{status(s)} {v}" for (i, s), v in counts.items() if i == n]
            stages.append(
                row(
                    name,
                    " · ".join(records)
                    or ("见审核建议" if n == 8 and hasattr(r, "changeset") else "尚无阶段产物"),
                    badge="任务停在此处"
                    if n == r.stage and r.status == "canceled"
                    else "当前阶段"
                    if n == r.stage
                    else "",
                    link=target("runArtifacts", f"{r.pk}/{n}") if records else None,
                )
            )
        links = [
            row("查看本书索引", link=target("edition", r.edition_id)),
            row("查看全部阶段产物", link=target("runArtifacts", r.pk)),
        ]
        if hasattr(r, "changeset"):
            links.append(row("查看审核建议", link=target("changeset", r.changeset.pk)))
        facts = [
            row("范围", scope_label(r.scope)),
            row("阅读进度", progress(r)),
            row("正文修订", r.document_revision_id),
            row("执行方式", "交互代理" if r.execution_mode == "agent" else "模型服务"),
            row("最近更新", moment(r.updated_at)),
        ]
        timings = r.artifacts.filter(elapsed_ms__gt=0).aggregate(ms=Sum("elapsed_ms"), n=Count("pk"))
        if r.started_at and r.finished_at and r.finished_at >= r.started_at:
            facts.append(row("任务起止间隔", f"{(r.finished_at-r.started_at).total_seconds():,.1f} 秒"))
        facts.append(row("阶段累计计时", (f"{timings['ms']/1000:,.1f} 秒 · {timings['n']} 份有计时的阶段记录"
            if timings["n"] else "无有效计时") + "。并行、重试和等待未拆分，不能推算纯推理时间。"))
        if r.error:
            facts.append(row("任务记录", r.error.get("message") or r.error.get("code")))
        actions = []
        if r.status not in {"canceled", "succeeded", "partial", "empty"}:
            actions.append(
                action(
                    "cancelRun", "取消编纂任务", "保留已写入的阶段产物，停止后续处理。", r.pk, r.version
                )
            )
        if r.status in {"failed", "canceled", "partial", "empty"}:
            actions.append(
                action(
                    "retryAsAgent",
                    "调整范围后重试",
                    "原任务与产物会保留。使用同一正文修订新建交互代理任务。",
                    r.pk,
                    r.version,
                )
            )
        if r.execution_mode == "agent" and r.status not in {
            "running",
            "waiting",
            "succeeded",
            "partial",
            "empty",
        }:
            actions.append(
                action("resumeRun", "继续编纂", "使用原任务的范围和交互代理继续执行。", r.pk, r.version)
            )
        return board(
            r.work.title,
            status(r.status),
            groups=[group("任务详情", facts), group("编纂阶段", stages), group("本书索引和编纂记录", links)],
            actions=actions,
        )
    if route in ("artifacts", "runArtifacts"):
        qs = m.CurationArtifact.objects.select_related("run__work").defer(
            "execution_request", "output", "input_manifest"
        )
        if data.get("trial_edition"):
            qs = qs.filter(run__edition_id=data["trial_edition"])
        if route == "runArtifacts":
            parts = data["key"].split("/")
            qs = qs.filter(run_id=parts[0])
            if len(parts) > 1:
                qs = qs.filter(stage=int(parts[1]))
        if data["filter"]:
            qs = qs.filter(status=data["filter"])
        total, page, items = section(qs.order_by("-updated_at", "pk"), data["page"])
        return board(
            "阶段产物",
            filters=[
                metric("全部", ""),
                metric("有产出", "succeeded"),
                metric("无产出", "empty"),
                metric("失败", "failed"),
            ],
            groups=[
                group(
                    "产物",
                    [
                        row(
                            stage(a.stage) + " · " + a.run.work.title,
                            f"{a.unit} · {moment(a.updated_at)}",
                            badge=status(a.status),
                            link=target("artifact", a.pk),
                        )
                        for a in items
                    ],
                )
            ],
            total=total,
            page=page,
        )
    if route == "artifact":
        a = get_object_or_404(
            m.CurationArtifact.objects.select_related("run__work", "run__document_revision"),
            pk=data["key"],
        )
        require_revision_access(a.run.document_revision, user, editorial=True)
        out = a.output or {}
        brief = [
            row("任务", a.run.work.title, link=target("run", a.run_id)),
            row("处理单元", a.unit),
            row("耗时", f"{a.elapsed_ms:,} 毫秒" if a.elapsed_ms else "未记录"),
            row("最近更新", moment(a.updated_at)),
        ]
        if a.output_hash:
            brief.append(row("产物指纹", a.output_hash))
        if a.error:
            brief.append(row("失败原因", a.error.get("message") or a.error.get("code")))
        body = [row("章节摘要", out["summary"])] if isinstance(out.get("summary"), str) else []
        for k, n in (
            ("assertions", "学术陈述"),
            ("entities", "实体"),
            ("questions", "研究问题"),
            ("included_nodes", "纳入的正文节点"),
        ):
            if isinstance(out.get(k), list):
                body.append(row(n, badge=str(len(out[k]))))
        if out:
            body.append(row("查看完整产物", "按原样查看已保存的内容", link=target("artifactBody", a.pk)))
        actions = []
        if (
            a.run.execution_mode == "agent"
            and a.status == "waiting_agent"
            and a.run.status != "canceled"
            and a.execution_request.get("run_version") == a.run.version
        ):
            body.append(
                row("查看代理任务包", "本次处理的原文、指令和结果格式", link=target("agentPacket", a.pk))
            )
            actions.append(
                action(
                    "stageResult",
                    "提交代理结果",
                    "请粘贴代理按本阶段格式生成的 JSON 对象。",
                    a.pk,
                    f"{a.run.version}/{a.cache_key}",
                )
            )
        return board(
            stage(a.stage),
            status(a.status),
            groups=[group("阶段记录", brief), group("产物内容", body, "这个处理单元没有保存输出。")],
            actions=actions,
        )
    if route == "agentPacket":
        from catalog.services.knowledge_compilation import agent_packet

        a = get_object_or_404(m.CurationArtifact, pk=data["key"])
        return raw_board("代理任务包", agent_packet(a, user), data["page"])
    if route == "artifactBody":
        a = get_object_or_404(m.CurationArtifact, pk=data["key"])
        require_revision_access(a.run.document_revision, user, editorial=True)
        return raw_board("完整阶段产物", a.output, data["page"])
    if route == "subscriptions":
        qs = m.KnowledgeCompilation.objects.select_related("edition__work").order_by("-updated_at", "pk")
        total, page, items = section(qs, data["page"])
        return board(
            "编纂订阅",
            groups=[
                group(
                    "订阅",
                    [
                        row(
                            s.edition.work.title,
                            moment(s.updated_at),
                            badge="已启用" if s.enabled else "已关闭",
                            link=target("subscription", s.edition_id),
                        )
                        for s in items
                    ],
                ),
                group("添加订阅", [row("选择书目版本", link=target("index"))]),
            ],
            total=total,
            page=page,
        )
    if route == "subscription":
        ed = get_object_or_404(
            m.Edition.objects.select_related("work", "active_catalog_revision__document_revision"),
            pk=data["key"],
        )
        rev = ed.active_catalog_revision.document_revision if ed.active_catalog_revision else None
        sub = m.KnowledgeCompilation.objects.filter(edition=ed).first()
        facts = [
            row("订阅状态", "已启用" if sub and sub.enabled else "已关闭" if sub else "尚未设置"),
            row("编纂范围", scope_label(sub.scope) if sub else "整部文献"),
        ]
        if sub:
            facts.extend(
                [
                    row("执行方式", "交互代理" if sub.execution_mode == "agent" else "模型服务"),
                    row("更新于", moment(sub.updated_at)),
                    row("下次刷新", moment(sub.next_refresh_at)),
                ]
            )
            if sub.last_error:
                facts.append(
                    row("刷新失败", sub.last_error.get("message") or sub.last_error.get("code"))
                )
            if sub.latest_run_id:
                facts.append(row("最近的编纂任务", link=target("run", sub.latest_run_id)))
        actions = []
        if rev:
            require_revision_access(rev, user, editorial=True)
            version = f"{rev.pk}/{sub.updated_at.isoformat() if sub else '-'}"
            if sub and sub.enabled:
                actions.append(
                    action(
                        "disable",
                        "关闭订阅",
                        "停止自动编纂，并取消这个订阅尚未结束的任务。",
                        ed.pk,
                        version,
                    )
                )
            else:
                actions.append(
                    action(
                        "enable",
                        "启用代理编纂",
                        "按所示范围建立持续订阅，等待交互代理提交阶段产物。",
                        ed.pk,
                        version,
                    )
                )
            actions.append(
                action(
                    "oneRun", "新建一次编纂", "按所示范围新建独立任务，由交互代理处理。", ed.pk, version
                )
            )
        return board(ed.work.title, "编纂订阅", groups=[group("配置", facts)], actions=actions)
    raise Http404


def raw_board(title, obj, page):
    raw = json.dumps(obj, ensure_ascii=False, indent=2, default=str)
    size = 5000
    chunks = [raw[i : i + size] for i in range(0, len(raw), size)] or [""]
    page = min(max(page, 1), len(chunks))
    return board(
        title,
        f"第 {page} / {len(chunks)} 段",
        groups=[group("保存的内容", [row("", chunks[page - 1])])],
        total=len(chunks) * SIZE,
        page=page,
    )


def outputs(data, user):
    require_editor(user)
    route = data["route"]
    if route == "outputs":
        return board(
            "知识成果",
            "馆方已发布内容、编纂草稿和审核意见各自按来源统计。",
            metrics=[
                metric("Wiki 已发布", m.KnowledgePage.objects.filter(status="published").count()),
                metric("学术陈述", m.Assertion.objects.count()),
                metric("待审建议", m.ChangeItem.objects.filter(decision="pending").count()),
            ],
            groups=[
                group(
                    "馆方编辑工作",
                    [
                        row("策展草稿", "查看待处理的学者、主题与其他条目", link=target("drafts")),
                        row("馆方知识关系", "已发布的条目关系和出处", link=target("relations")),
                        row("策展项目", "查看有权访问的项目及其文章", link=target("projects")),
                    ],
                ),
                group(
                    "知识编纂",
                    [
                        row("Wiki 知识页", "查看正文、草稿与引用", link=target("pages")),
                        row("学术陈述与证据", "回查出处、页码及逐字引文", link=target("assertions")),
                        row("审核建议", "逐条采纳、暂缓或退回", link=target("changesets")),
                    ],
                ),
                group(
                    "馆方已发布内容",
                    [
                        row(
                            NAMES.get(k, k),
                            badge=str(source_queryset(k).count()),
                            link=target("catalog", k),
                        )
                        for k in SOURCE_TYPES
                        if k != "edition"
                    ],
                ),
            ],
        )
    if route == "relations":
        qs = (
            m.KnowledgeRelation.objects.filter(
                status="published", source_node__status="published", target_node__status="published"
            )
            .select_related("source_node", "target_node")
            .order_by("pk")
        )
        total, page, items = section(qs, data["page"])
        return board(
            "馆方知识关系",
            groups=[
                group(
                    "已发布关系",
                    [
                        row(
                            x.source_node.canonical_name_zh + " → " + x.target_node.canonical_name_zh,
                            x.description or x.evidence_source,
                            badge=x.get_relation_type_display(),
                            link=target("relation", x.pk),
                        )
                        for x in items
                    ],
                )
            ],
            page=page,
            total=total,
        )
    if route == "relation":
        x = get_object_or_404(
            m.KnowledgeRelation,
            status="published",
            source_node__status="published",
            target_node__status="published",
            pk=data["key"],
        )
        rows = [
            row("关系说明", x.description or "尚无说明。"),
            row("出处", x.evidence_source or "尚无书目说明。"),
        ]
        if x.evidence_span_id:
            e = x.evidence_span
            if e.document_revision_id:
                require_revision_access(e.document_revision, user, editorial=True)
                if e.page_id:
                    rows.append(row(f"PDF 第 {e.page_number} 页", e.page.text))
        return board(
            x.get_relation_type_display(),
            groups=[
                group(
                    "关联条目",
                    [
                        row(
                            x.source_node.canonical_name_zh,
                            link=target("catalogItem", f"node/{x.source_node_id}"),
                        ),
                        row(
                            x.target_node.canonical_name_zh,
                            link=target("catalogItem", f"node/{x.target_node_id}"),
                        ),
                    ],
                ),
                group("依据", rows),
            ],
        )
    if route == "catalog":
        k = data["key"]
        if k not in SOURCE_TYPES or k == "edition":
            raise Http404
        # Only materialized public sources. Their projections share the reader's field selection.
        qs = source_queryset(k).order_by("pk")
        total, page, items = section(qs, data["page"])
        rows = []
        for obj in items:
            h = source_header(k, obj)
            rows.append(
                row(h["title"], h.get("text", "")[:100], link=target("catalogItem", f"{k}/{obj.pk}"))
            )
        return board(NAMES[k], "馆方已发布内容", groups=[group("条目", rows)], total=total, page=page)
    if route == "catalogItem":
        k, key = data["key"].split("/")
        if k not in SOURCE_TYPES or k == "edition":
            raise Http404
        obj = get_object_or_404(source_queryset(k), pk=key)
        h = source_header(k, obj)
        return board(
            h["title"],
            NAMES[k],
            groups=[
                group("已发布内容", [row("", h.get("text", ""))]),
                group("出处", [row("条目编号", key), row("内容指纹", h["source_revision"])]),
            ],
        )
    if route == "pages":
        qs = m.KnowledgePage.objects.filter(title__icontains=data["query"]).order_by("title", "pk")
        total, page, items = section(qs, data["page"])
        return board(
            "Wiki 知识页",
            search="搜索知识页标题",
            groups=[
                group(
                    "知识页",
                    [
                        row(p.title, p.scope, badge=status(p.status), link=target("wiki", p.pk))
                        for p in items
                    ],
                    "正式库还没有 Wiki 知识页。试验库的 Wiki 检测见“检测记录”。",
                )
            ],
            total=total,
            page=page,
        )
    if route in ("wiki", "wikiDraft"):
        p = get_object_or_404(m.KnowledgePage, pk=data["key"])
        draft = route == "wikiDraft"
        blocks, rev = page_content(p) if draft else (p.body_blocks, None)
        meta = page_metadata(p, draft=draft)
        rows = [
            row(
                b.get("heading") or f"第 {i} 段",
                b.get("text") or "",
                link=target("block", f"{p.pk}/{int(draft)}/{i - 1}"),
            )
            for i, b in enumerate(blocks, 1)
        ]
        groups = [group("草稿内容" if draft else "已发布正文", rows)]
        if not draft:
            groups.append(group("修订", [row("查看编辑稿", link=target("wikiDraft", p.pk))]))
        return board(meta["title"], meta.get("scope", ""), groups=groups)
    if route == "block":
        key, draft, i = data["key"].split("/")
        p = get_object_or_404(m.KnowledgePage, pk=key)
        blocks = page_content(p)[0] if draft == "1" else p.body_blocks
        if not 0 <= int(i) < len(blocks):
            raise Http404
        return raw_board("段落和引用", blocks[int(i)], data["page"])
    if route == "assertions":
        qs = m.Assertion.objects.filter(text__icontains=data["query"]).order_by("-updated_at", "pk")
        total, page, items = section(qs, data["page"])
        return board(
            "学术陈述",
            search="搜索陈述原句",
            groups=[
                group(
                    "陈述",
                    [row(a.text, badge=status(a.status), link=target("assertion", a.pk)) for a in items],
                )
            ],
            total=total,
            page=page,
        )
    if route == "assertion":
        a = get_object_or_404(m.Assertion, pk=data["key"])
        return board(
            "学术陈述",
            a.text,
            groups=[
                group(
                    "引文与出处",
                    [
                        row(
                            e.anchor.document_revision.asset.edition.work.title,
                            e.note,
                            link=target("anchor", e.anchor_id),
                        )
                        for e in a.evidence.select_related(
                            "anchor__document_revision__asset__edition__work"
                        )
                    ],
                )
            ],
        )
    if route == "anchor":
        anchor = get_object_or_404(m.EvidenceAnchor, pk=data["key"])
        loc = locator(anchor, user, editorial=True)
        return board(
            "原文出处",
            anchor.document_revision.asset.edition.work.title,
            groups=[
                group(
                    "原文", [row(f"PDF 第 {s['page_number']} 页", s["exact"]) for s in loc["segments"]]
                ),
                group(
                    "修订", [row("正文修订", loc["document_revision_id"]), row("引文编号", anchor.pk)]
                ),
            ],
        )
    if route == "changesets":
        qs = m.ChangeSet.objects.select_related(
            "run__work",
            "subject_work",
            "subject_page",
            "subject_entity",
            "document_revision__asset__edition__work",
        ).order_by("-updated_at", "pk")
        total, page, items = section(qs, data["page"])
        rows = []
        from catalog.services.intelligence_changes import require_changeset_access

        for s in items:
            require_changeset_access(s, user)
            title = (
                s.subject_work.title
                if s.subject_work_id
                else s.run.work.title
                if s.run_id
                else s.subject_page.title
                if s.subject_page_id
                else s.subject_entity.label
                if s.subject_entity_id
                else s.document_revision.asset.edition.work.title
            )
            rows.append(
                row(title, moment(s.updated_at), badge=status(s.status), link=target("changeset", s.pk))
            )
        return board("审核建议", groups=[group("建议批次", rows)], total=total, page=page)
    if route in ("changeset", "suggestion", "suggestionData"):
        s = (
            get_object_or_404(m.ChangeSet, pk=data["key"])
            if route == "changeset"
            else get_object_or_404(m.ChangeItem, pk=data["key"]).changeset
        )
        from catalog.services.intelligence_changes import require_changeset_access

        require_changeset_access(s, user)
        if route == "changeset":
            q = s.items.order_by("created_at", "id")
            if data.get("trial_kind"):
                q = q.filter(kind=data["trial_kind"])
            if data["filter"]:
                q = q.filter(decision=data["filter"])
            total, page, subset = section(q, data["page"])
            details = intelligence_queries.changeset_data(
                s, user, item_ids=list(subset.values_list("pk", flat=True))
            )
            items = details["items"]
            return board(
                details["title"],
                filters=[
                    metric("全部", ""),
                    metric("待审核", "pending"),
                    metric("已采纳", "accepted"),
                    metric("暂缓", "deferred"),
                ],
                groups=[
                    group(
                        "建议",
                        [
                            row(
                                KINDS.get(i["kind"], i["kind"]),
                                suggestion_text(i),
                                badge=status(i["decision"]),
                                link=target("suggestion", i["id"]),
                            )
                            for i in items
                        ],
                    )
                ],
                total=total,
                page=page,
            )
        details = intelligence_queries.changeset_data(s, user, item_ids=[data["key"]])
        i = details["items"][0]
        if route == "suggestionData":
            return raw_board("建议的完整记录", i, data["page"])
        actions = []
        if not i["application"]:
            for code, label in (
                ("accepted", "采纳建议"),
                ("deferred", "暂缓决定"),
                ("rejected", "退回建议"),
            ):
                if code != i["decision"]:
                    actions.append(
                        action(code, label, "将审核意见保存到这个建议批次。", i["id"], s.version)
                    )
            if i["decision"] == "accepted":
                actions.append(
                    action(
                        "applyDraft",
                        "写入编辑稿",
                        "按书库规则应用已采纳的建议及其依赖。",
                        i["id"],
                        s.version,
                    )
                )
        facts = [
            row("审核状态", status(i["decision"])),
            row("所属批次", details["title"], link=target("changeset", s.pk)),
        ]
        if i.get("decision_note"):
            facts.append(row("审核意见", i["decision_note"]))
        facts.append(row("查看完整建议与依赖", link=target("suggestionData", i["id"])))
        ev = [
            row(
                f"PDF 第 {l['segments'][0]['page_number']} 页",
                l["exact"],
                link=target("anchor", l["anchor_id"]),
            )
            for l in i.get("evidence_context", [])
            if l.get("segments")
        ]
        return board(
            KINDS.get(i["kind"], i["kind"]),
            suggestion_text(i),
            groups=[group("建议详情", facts), group("建议附带的引文", ev, "此建议没有单独附引文。")],
            actions=actions,
        )
    raise Http404


def suggestion_text(i):
    p = i.get("payload") or {}
    return str(
        p.get("text") or p.get("label") or p.get("title") or (p.get("block") or {}).get("text") or ""
    )[:360]
