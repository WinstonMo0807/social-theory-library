"""Native library desk. Rows link to the owning object and current source revision."""

from datetime import timedelta
from math import ceil

from django.db.models import Count
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone

from catalog import models as m
from catalog.discovery_index_models import DiscoveryDocument, DiscoverySourceState
from catalog.discovery_models import DiscoverySearchSession
from catalog.services.discovery_projection import active_generation, discovery_coverage
from catalog.services.discovery_sources import source_header, source_queryset
from catalog.services.knowledge_sources import require_revision_access
from catalog.services.semantic_search import viewer_access_statuses
from common.capabilities import Capability, has_capability
from ingestion.models import ProcessingJob

SIZE = 12
NAMES = dict(
    scholar="学者",
    node="理论与概念",
    topic="主题",
    discipline="学科",
    subdiscipline="分支学科",
    concept="概念",
    reading_path="阅读路径",
    recommendation_issue="特别策划",
    evidence_curation="引文策展",
    timeline="学术年表",
    edition="书目版本",
)
STATE = dict(
    completed="已完成",
    ready="已就绪",
    succeeded="已完成",
    failed="失败",
    missing="缺失",
    partial="部分完成",
    private="受限阅读",
    pending="待处理",
    processing="处理中",
    running="运行中",
    skipped="已跳过",
    waiting="等待执行",
    queued="排队中",
    waiting_executor="等待执行器",
    waiting_configuration="等待配置",
    waiting_agent="等待代理提交",
    canceled="已取消",
    empty="无产出",
    published="已发布",
    draft="草稿",
    review="待审核",
    deferred="暂缓",
    accepted="已采纳",
    rejected="已退回",
    dead_letter="重试已耗尽",
    blocked="等待条件",
    stale="需更新",
    applied="已应用",
    approved="已通过",
    unavailable="尚未就绪",
    not_started="尚未开始",
    waiting_resource="等待可用资源",
    superseded="已被后续记录替代",
    waiting_capacity="等待可用资源",
    paused="已暂停",
    retrying="等待重试",
)
KINDS = dict(entity="实体", alias="别名", assertion="学术陈述", wiki_patch="知识页修改")


def status(value):
    return STATE.get(value, value or "无记录")


def moment(value):
    return timezone.localtime(value).strftime("%Y-%m-%d %H:%M") if value else "尚无记录"


def target(route, key=""):
    return {"route": route, "key": str(key)}


def row(title, note="", *, badge="", link=None):
    return {"title": str(title), "note": str(note or ""), "badge": str(badge or ""), "link": link}


def metric(label, value):
    return {"label": label, "value": f"{value:,}" if type(value) is int else str(value)}


def group(title, rows, empty="尚无记录。"):
    return {"title": title, "rows": list(rows), "empty": empty}


def board(title, note="", *, metrics=(), groups=(), actions=(), total=0, search="", page=1, filters=()):
    return dict(
        title=title,
        note=note,
        metrics=list(metrics),
        groups=list(groups),
        actions=list(actions),
        page=page,
        pages=max(1, ceil(total / SIZE)),
        search=search,
        filters=list(filters),
        checked=timezone.now().isoformat(),
    )


def action(name, label, detail, key, version):
    return dict(name=name, label=label, detail=detail, key=str(key), version=str(version))


def section(qs, page):
    total = qs.count()
    page = max(1, min(page, max(1, ceil(total / SIZE))))
    return total, page, qs[(page - 1) * SIZE : page * SIZE]


def current_receipts():
    return m.KnowledgeProjectionDelivery.objects.filter(
        event__catalog_revision__in=m.Edition.objects.order_by().values("active_catalog_revision_id")
    )


def overview(user):
    levels = viewer_access_statuses(authenticated=bool(user), staff=bool(user))
    cov = discovery_coverage(levels)
    available = source_queryset("edition", levels)
    rag = (
        current_receipts()
        .filter(
            consumer="rag",
            status="completed",
            event__catalog_revision__edition__in=available.order_by().values("pk"),
        )
        .values("event__catalog_revision__edition")
        .distinct()
        .count()
    )
    metrics = [
        metric("馆藏版本", cov["eligible_editions"]),
        metric("关键词索引就绪", cov["indexed_editions"]),
        metric("向量索引就绪", cov["vector_editions"]),
        metric("RAG 材料已交付", rag),
    ]
    links = [
        row("逐书索引", f"{cov['passage_count']:,} 个片段已写入关键词索引", link=target("index")),
        row("知识编纂", "查看每本书读到哪里、哪些阶段有产物", link=target("compile")),
        row("知识成果", "馆方内容、Wiki 知识页和待审建议", link=target("outputs")),
        row("检测记录", "逐书检索核验、引文复查和试验库记录", link=target("reports")),
    ]
    if user and has_capability(user, Capability.MANAGE_SEMANTIC_INDEX):
        links.insert(0,row("独立编纂试验库","查看逐书进度、产物和失败记录",link=target("candidate")))
    if user:
        links.insert(0, row("失败与重试", "核对失败页、重试任务或调整处理方式", link=target("failures")))
    groups = [group("工作区", links)]
    if user:
        runs = m.CurationRun.objects.all()
        groups.append(
            group(
                "正式库编纂",
                [
                    row(
                        "编纂任务",
                        f"{runs.count()} 次，其中 {runs.filter(status='canceled').count()} 次已取消",
                        link=target("runs"),
                    ),
                    row(
                        "编纂产物",
                        f"{m.CurationArtifact.objects.count()} 份阶段记录",
                        link=target("artifacts"),
                    ),
                    row(
                        "知识页",
                        f"{m.KnowledgePage.objects.filter(status='published').count()} 页已发布",
                        link=target("pages"),
                    ),
                ],
            )
        )
    if user and has_capability(user, Capability.VIEW_AUDIT_LOG):
        groups.append(
            group("管理记录", [row("查看操作记录", "核对处理对象和保存时间", link=target("audit"))])
        )
    return board(
        "知识总览",
        "正式书库 · 当前生效修订"
        if user
        else "当前显示公开范围的馆藏。登录后可查看全部馆藏、任务和审核记录。",
        metrics=metrics,
        groups=groups,
    )


def discovery(data, user, fetch):
    params = {
        "page": data["page"],
        "page_size": SIZE,
        "q": data["query"],
        "scope": data["filter"] or "all",
    }
    single = data["route"] == "edition"
    if single:
        params = {"edition_id": data["key"], "page_size": 1}
    result = fetch(params)
    rows = result["results"]
    if not single:
        s = result["summary"]
        return board(
            "逐书索引",
            "按书目查看阅读文件、文字和索引进度。",
            search="搜索书名或出版社",
            filters=[
                metric("全部", "all"),
                metric("索引失败", "failed"),
                metric("缺少文字", "text_missing"),
                metric("缺少文件", "file_missing"),
            ],
            metrics=[
                metric("书目版本", s["total_editions"]),
                metric("文字就绪", s["text_ready"]),
                metric("关键词就绪", s["keyword_ready"]),
                metric("向量就绪", s["vector_ready"]),
            ],
            groups=[
                group(
                    "检索运行",
                    [
                        row("管理索引版本", "查看构建、切换和失败记录", link=target("generations")),
                        row("RAG 材料与下游交付", "查看各接收服务及失败记录", link=target("deliveries")),
                        row(
                            "索引任务与查询",
                            "索引批次、执行进度和最近 24 小时检索记录数",
                            link=target("indexJobs"),
                        ),
                    ],
                ),
                group(
                    "书目",
                    [
                        row(
                            x["title"],
                            x["edition_label"],
                            badge=status(x["keyword"]["status"]),
                            link=target("edition", x["edition_id"]),
                        )
                        for x in rows
                    ],
                    "没有符合条件的书目。",
                ),
            ],
            total=result["count"],
            page=result["page"],
        )
    if not rows:
        raise Http404
    x = rows[0]
    edition = get_object_or_404(
        m.Edition.objects.select_related("active_catalog_revision"), pk=x["edition_id"]
    )
    rev = edition.active_catalog_revision
    generation = active_generation()
    receipt = DiscoverySourceState.objects.filter(
        generation=generation, source_type="edition", source_id=edition.pk
    ).first()
    sources = source_queryset("edition", viewer_access_statuses(authenticated=True, staff=True))
    current = sources.filter(pk=edition.pk).first()
    header = source_header("edition", current) if current else None
    verified = receipt and header and receipt.source_revision == header["source_revision"]
    details = [
        row("阅读文件", badge=status(x["readable"]["status"])),
        row(
            "正文文字",
            f"{x['text']['completed_pages']:,} / {x['text']['total_pages']:,} 页有文字",
            badge=status(x["text"]["status"]),
        ),
        row("关键词索引", f"{x['keyword']['count']:,} 个片段", badge=status(x["keyword"]["status"])),
        row("向量索引", f"{x['vector']['count']:,} 个片段", badge=status(x["vector"]["status"])),
    ]
    from catalog.services.retrieval.coverage import discovery_receipts
    evidence = discovery_receipts([edition]).get(edition.pk)
    if evidence:
        details.append(row("Discovery · 当前修订", evidence["detail"], badge=status(evidence["status"])))
        details.append(row("索引代次", evidence["generation"], badge=moment(evidence["verified_at"]) if verified else "待核验"))
    if verified:
        details.append(
            row(
                "最近写入",
                moment(receipt.indexed_at),
                badge=f"{receipt.completed_count:,} / {receipt.expected_count:,}",
            )
        )
    links = [
        row("查看索引片段和原页", link=target("snippets", edition.pk)),
        row("实测关键词或向量检索", "直接查询当前生效的索引", link=target("probe", edition.pk)),
        row("这本书的编纂任务", link=target("bookRuns", edition.pk)),
        row("编纂订阅", link=target("subscription", edition.pk)),
        row("这本书的索引任务", link=target("bookJobs", edition.pk)),
    ]
    ds = current_receipts().filter(event__catalog_revision=rev) if rev else current_receipts().none()
    actions = []
    if header and generation and has_capability(user, Capability.MANAGE_SEMANTIC_INDEX):
        actions.append(
            action(
                "reindex",
                "更新本书索引",
                "将当前正文修订交给索引队列，更新关键词和向量。",
                edition.pk,
                str(generation.pk) + "/" + header["source_revision"],
            )
        )
    return board(
        x["title"],
        x["edition_label"],
        groups=[
            group("索引进度", details),
            group("书目记录", links),
            group("当前修订的下游交付", delivery_rows(ds)),
            group(
                "修订",
                [
                    row("馆藏修订", str(rev.pk) if rev else "尚无修订"),
                    row("正文修订", x["source_revision"] or "尚无正文修订"),
                ],
            ),
        ],
        actions=actions,
    )


def delivery_rows(qs):
    return [
        row(
            d.get_consumer_display(),
            d.last_error_message or f"尝试 {d.attempts} 次 · 更新于 {moment(d.updated_at)}",
            badge=d.get_status_display(),
            link=target("publication", d.event_id),
        )
        for d in qs.order_by("consumer", "-updated_at")
    ]


def deliveries(data):
    qs = current_receipts()
    groups = []
    for val, name in m.KnowledgeProjectionDelivery.Consumer.choices:
        summary = {
            a["status"]: a["n"]
            for a in qs.filter(consumer=val).order_by().values("status").annotate(n=Count("pk"))
        }
        groups.append(
            row(
                name,
                " · ".join(f"{status(s)} {n}" for s, n in sorted(summary.items()))
                or "当前书目修订没有交付记录",
                link=target("consumer", val),
            )
        )
    return board(
        "下游交付",
        "只统计当前书目修订。其他馆藏事件和旧修订可在发布历史中查看。",
        groups=[
            group("接收服务", groups),
            group(
                "发布历史",
                [row("全部发布事件", "包括待处理和重试耗尽的旧事件", link=target("publications"))],
            ),
        ],
    )


def jobs(data):
    gen = active_generation()
    qs = ProcessingJob.objects.filter(job_type="discovery_index").select_related("edition__work")
    scoped = data["route"] == "bookJobs"
    if scoped:
        qs = qs.filter(edition_id=data["key"])
    if data["filter"]:
        qs = qs.filter(status=data["filter"])
    if data["query"]:
        qs = qs.filter(edition__work__title__icontains=data["query"])
    total, page, items = section(qs.order_by("-updated_at", "pk"), data["page"])
    groups = [
        group(
            "索引任务",
            [
                row(
                    j.edition.work.title if j.edition_id else "整批索引",
                    f"{j.progress}% · {moment(j.updated_at)}",
                    badge=status(j.status),
                    link=target("job", j.pk),
                )
                for j in items
            ],
        )
    ]
    if not scoped:
        recent = DiscoverySearchSession.objects.filter(
            created_at__gte=timezone.now() - timedelta(hours=24)
        )
        groups.insert(
            0,
            group(
                "当前索引",
                [
                    row("索引名称", gen.uid if gen else "尚无生效索引"),
                    row("向量模型", gen.model_repo_id if gen else "尚无记录"),
                    row("向量维数", gen.dimensions or "尚无记录")
                    if gen
                    else row("向量维数", "尚无记录"),
                ],
            ),
        )
        groups.append(
            group(
                "近 24 小时仍保留的检索记录",
                [
                    row(status(a["status"]), badge=str(a["n"]))
                    for a in recent.order_by().values("status").annotate(n=Count("pk"))
                ],
                "这个时段没有保留的查询记录。",
            )
        )
    return board(
        "索引任务",
        search="搜索书名",
        groups=groups,
        total=total,
        page=page,
        filters=[
            metric("全部", ""),
            metric("执行中", "running"),
            metric("排队中", "pending"),
            metric("失败", "failed"),
            metric("已完成", "succeeded"),
        ],
    )


def snippets(data, user):
    current = get_object_or_404(
        source_queryset("edition", viewer_access_statuses(authenticated=True, staff=True)),
        pk=data["key"],
    )
    revision = current.active_catalog_revision.document_revision
    require_revision_access(revision, user, editorial=True)
    header = source_header("edition", current)
    qs = DiscoveryDocument.objects.filter(
        generation=active_generation(),
        source_type="edition",
        source_id=current.pk,
        source_revision=header["source_revision"],
        document_revision=revision,
        keyword_ready=True,
        channel="passages",
    )
    if data["query"]:
        qs = qs.filter(text__icontains=data["query"])
    total, page, items = section(qs.order_by("payload__page_index", "start_offset", "pk"), data["page"])
    rows = []
    for d in items:
        p = d.payload.get("pdf_page") or d.payload.get("page_index")
        rows.append(
            row(
                f"PDF 第 {p} 页" if p else "片段页码待核对",
                d.text[:360],
                badge="关键词与向量" if d.vector_ready else "仅关键词",
                link=target("passage", d.pk),
            )
        )
    return board(
        current.work.title,
        "在当前修订已保存的索引片段中查找原句。",
        search="输入书中出现的字词",
        metrics=[metric("匹配片段", total)],
        groups=[group("索引片段", rows, "当前修订没有匹配的片段。")],
        page=page,
        total=total,
    )


def passage(data, user):
    d = get_object_or_404(
        DiscoveryDocument.objects.select_related("document_revision__asset", "edition__work"),
        pk=data["key"],
        generation=active_generation(),
        source_type="edition",
        channel="passages",
        keyword_ready=True,
    )
    ed = get_object_or_404(
        source_queryset("edition", viewer_access_statuses(authenticated=True, staff=True)),
        pk=d.edition_id,
    )
    rev = ed.active_catalog_revision.document_revision
    require_revision_access(rev, user, editorial=True)
    if (
        rev.pk != d.document_revision_id
        or source_header("edition", ed)["source_revision"] != d.source_revision
    ):
        raise Http404
    p = d.payload.get("pdf_page") or d.payload.get("page_index")
    source = m.Page.objects.filter(asset_id=rev.asset_id, index=p).first() if p else None
    return board(
        ed.work.title,
        f"PDF 第 {p} 页" if p else "页码待核对",
        groups=[
            group("索引片段", [row("命中文字", d.text)]),
            group(
                "原页文字",
                [row(f"PDF 第 {source.index} 页", source.text or "该页没有文字。")] if source else [],
                "找不到与片段对应的原页。",
            ),
            group("定位依据", [row("正文修订", rev.pk), row("片段编号", d.pk)]),
        ],
    )
