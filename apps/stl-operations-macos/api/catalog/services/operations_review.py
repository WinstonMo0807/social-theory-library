"""Read-only compilation desk. Only compare evidence from the active publication."""
from collections import Counter

from django.db.models import Count, Max, Min, Q
from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import PermissionDenied

from catalog import models as m
from catalog.services.discovery_sources import source_queryset
from catalog.services.knowledge_core import require_editor
from catalog.services.knowledge_sources import current_structure, require_revision_access
from catalog.services.operations_knowledge import SIZE, board, group, metric, moment, row, section, target
from catalog.services.operations_trial import unattended
from catalog.services.retrieval.coverage import discovery_receipts
from catalog.services.semantic_search import viewer_access_statuses
from common.capabilities import Capability, has_capability

HEADINGS = ("part", "chapter", "section", "preface", "appendix")
LABELS = {"review": "需要我判断", "failed": "执行失败", "stale": "旧修订需复核",
          "waiting": "等待计算", "running": "执行中", "paused": "已停止",
          "new": "尚未编纂", "done": "已有运行结果"}


def phase(run, revision, pending):
    if not run:
        return "review" if pending else "new"
    if run.document_revision_id != revision:
        return "stale"
    if run.status in {"failed", "partial"}:
        return "failed"
    if pending or unattended(run) or run.status in {"review", "awaiting_agent"}:
        return "review"
    if run.status in {"canceled", "paused", "cancelled"}:
        return "paused"
    if run.status in {"running", "waiting"}:
        return run.status
    return "done" if run.status in {"succeeded", "empty"} else "review"


def sources():
    return source_queryset("edition", viewer_access_statuses(authenticated=True, staff=True)).select_related(
        "work", "active_catalog_revision__document_revision__asset", "active_catalog_revision__reader_asset")


def display(d, user):
    require_editor(user)
    if not has_capability(user, Capability.VIEW_EVIDENCE):
        raise PermissionDenied
    if d["route"] == "parallelPages":
        return compare(d["query"], user)
    if d["route"] == "chapterReview":
        return chapters(d, user)
    from catalog.services.operations_compilation import progress, stage
    qs = sources().order_by("work__title", "pk")
    if d["query"]:
        qs = qs.filter(work__title__icontains=d["query"])
    editions = list(qs)
    runs = {}
    for run in m.CurationRun.objects.filter(edition_id__in=[e.pk for e in editions]).only(
        "pk", "edition_id", "document_revision_id", "status", "stage", "coverage",
        "demand_id", "updated_at").order_by("-created_at", "-pk"):
        runs.setdefault(run.edition_id, run)
    docs = {e.active_catalog_revision.document_revision_id: e.pk for e in editions}
    reviews = {item["changeset__document_revision_id"]: item for item in m.ChangeItem.objects.filter(
        changeset__document_revision_id__in=docs).order_by().values("changeset__document_revision_id").annotate(
            total=Count("pk"), pending=Count("pk", filter=Q(decision="pending")),
            reviewed=Count("pk", filter=Q(reviewed_at__isnull=False)))}
    receipts = discovery_receipts(editions)
    outlines = dict(m.DocumentOutlineRevision.objects.filter(document_revision_id__in=docs,
        is_active=True).values_list("document_revision_id", "pk"))
    structures = {}
    for doc, outline, pk in m.DocumentStructure.objects.filter(document_revision_id__in=docs).order_by(
            "-created_at").values_list("document_revision_id", "outline_revision_id", "pk"):
        if outlines.get(doc) == outline:
            structures.setdefault(doc, pk)
    headings = dict(m.DocumentNode.objects.filter(structure_id__in=structures.values(),
        kind__in=HEADINGS).order_by().values_list("structure_id").annotate(n=Count("pk")))
    states, visible = Counter(), []
    for ed in editions:
        rev = ed.active_catalog_revision.document_revision_id
        counts = reviews.get(rev, {})
        run = runs.get(ed.pk)
        state = phase(run, rev, counts.get("pending", 0))
        states[state] += 1
        n = headings.get(structures.get(rev), 0)
        if not n:
            states["no_headings"] += 1
        if d["filter"] == "no_headings":
            if n:
                continue
        elif d["filter"] and d["filter"] != state:
            continue
        summary = stage(run.stage) + " · " + progress(run) + " · " + moment(run.updated_at) if run else "尚无任务"
        if state == "stale":
            summary = "旧版记录 · " + summary
        info = receipts.get(ed.pk, {}).get("detail", "未找到活动索引回执。")
        chapters_label = f"已定位 {n} 个章节条目" if n else "章节待定位，可按 PDF 页查阅"
        visible.append(row(ed.work.title, f"{chapters_label} · {summary}\n{info}\n当前正文建议 {counts.get('total', 0)} 条，"
                           f"已审 {counts.get('reviewed', 0)} 条，待审 {counts.get('pending', 0)} 条",
                           badge=LABELS[state], link=target("chapterReview", ed.pk)))
    page = min(d["page"], max(1, (len(visible) + SIZE - 1) // SIZE))
    return board("逐书编纂与审阅", "正式库 · 有公开正文的版本。任务按最近一次分类，建议按当前正文统计，未启动的书不会自动排队。",
                 metrics=[metric("符合书名", len(editions)), metric("等待计算", states["waiting"]),
                          metric("需判断", states["review"]), metric("章节待定位", states["no_headings"])],
                 filters=[metric("全部", ""), metric("章节待定位", "no_headings")] + [metric(label, key) for key, label in LABELS.items()],
                 groups=[group("版本", visible[(page-1)*SIZE:page*SIZE])], search="搜索书名",
                 total=len(visible), page=page)


def chapters(d, user):
    ed = get_object_or_404(sources(), pk=d["key"])
    revision = ed.active_catalog_revision.document_revision
    require_revision_access(revision, user, editorial=True)
    structure = current_structure(revision)
    pages = revision.asset.pages.all()
    stats = pages.aggregate(total=Count("pk"), manual=Count("pk", filter=Q(is_text_manual=True)))
    blank = sum(not text.strip() for text in pages.values_list("text", flat=True).iterator(chunk_size=100))
    receipt = discovery_receipts([ed]).get(ed.pk, {})
    links = [
        row("查看索引及抽查入口", receipt.get("detail", "没有当前回执"), link=target("edition", ed.pk)),
        row("查看逐次任务与范围", "旧版任务单独保留", link=target("bookRuns", ed.pk)),
        row("原文片段与原页", "可按原句查找", link=target("snippets", ed.pk)),
    ]
    outlines, total, page = [], 0, 1
    if structure:
        nodes = structure.nodes.filter(kind__in=HEADINGS)
        if d["query"]:
            nodes = nodes.filter(title__icontains=d["query"])
        total, page, subset = section(nodes.annotate(first=Min("segments__page__page_number"),
            last=Max("segments__page__page_number")).order_by("order"), d["page"])
        outlines = [row(n.title or n.get_kind_display(),
                        f"PDF 第 {n.first}–{n.last} 页" if n.first else "范围待核对",
                        badge="已定位" if n.first else "待核对",
                        link=target("chapterPage", f"{revision.pk}/{n.pk}") if n.first else None) for n in subset]
    changes = m.ChangeSet.objects.filter(document_revision=revision).annotate(
        pending=Count("items", filter=Q(items__decision="pending"))).order_by("-pending", "-updated_at")[:10]
    return board(ed.work.title, f"当前正文修订 {revision.pk} · 章节定位依据现有结构，定位不代表人工校准或编纂完成。",
        metrics=[metric("有文字页", f"{stats['total']-blank} / {revision.asset.page_count or stats['total']}"),
                 metric("人工改字页", stats["manual"]), metric("匹配章节", total)],
        groups=[group("核对依据", links), group("章节和页码", outlines, "未找到对应章节，可按原页查阅。"),
                group("本版审核单 · 待审优先，最多十项", [row(moment(item.created_at), f"待审 {item.pending} 条",
                    link=target("changeset", item.pk)) for item in changes])],
        search="查章节标题", total=total, page=page)


def page_row(ed, number, user):
    revision = ed.active_catalog_revision.document_revision
    require_revision_access(revision, user, editorial=True)
    page = get_object_or_404(m.Page, asset=revision.asset, index=number)
    label = f" · 印刷页 {page.printed_label}" if page.printed_label else ""
    return group(ed.work.title, [row(f"PDF 第 {number} 页{label}", page.text or "本页暂无文字，请核对原件。",
                              badge="人工校对" if page.is_text_manual else page.get_text_source_display()),
                        row("正文修订", revision.pk, link=target("chapterReview", ed.pk))])


def chapter_page(key, user):
    require_editor(user)
    if not has_capability(user, Capability.VIEW_EVIDENCE):
        raise PermissionDenied
    try:
        rev, node = key.split("/")
    except ValueError:
        raise Http404
    ed = get_object_or_404(sources(), active_catalog_revision__document_revision_id=rev)
    structure = current_structure(ed.active_catalog_revision.document_revision)
    if not structure:
        raise Http404
    heading = get_object_or_404(structure.nodes, pk=node, document_revision_id=rev)
    first = heading.segments.order_by("order").values_list("page__page_number", flat=True).first()
    if not first:
        raise Http404
    return board(heading.title, "章节起始页 · 核对标题、正文及页码。", groups=[page_row(ed, first, user)])


def compare(query, user):
    hint = "输入两组书名和 PDF 页码，用竖线分隔，例如 国家的视角 18 | 逃避统治的艺术 242"
    def prompt(note):
        return board("跨书核对原页", note, search=hint)
    if not query:
        return prompt(hint)
    parts = query.replace("｜", "|").split("|")
    if len(parts) != 2:
        return prompt(hint)
    groups, seen = [], set()
    for part in parts:
        title, _, page = part.strip().rpartition(" ")
        if not title or not page.isdecimal() or len(page) > 6 or int(page) < 1:
            return prompt(hint)
        matches = list(sources().filter(work__title=title.strip("《》 "))[:2])
        if len(matches) != 1:
            return prompt("书名没有唯一可用版本，请先到逐书编纂核对版本。")
        ed = matches[0]
        if ed.pk in seen:
            return prompt("请选择两部不同的文献。")
        seen.add(ed.pk)
        if not ed.active_catalog_revision.reader_asset.pages.filter(index=int(page)).exists():
            return prompt("页码不在当前版本的正文范围内。")
        groups.append(page_row(ed, int(page), user))
    return board("跨书核对原页", "逐端核对说话者、转述关系、年代、场域与反例。并读不表示两位作者有直接回应。",
                 groups=groups, search=hint)
