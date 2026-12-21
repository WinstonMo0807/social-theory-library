"""Visibility and materialization are owned by the existing editorial workspaces."""

from uuid import UUID
from django.http import Http404
from django.shortcuts import get_object_or_404
from catalog import models as m
from catalog.services.knowledge_core import require_editor
from catalog.curation_queue_views import _draft_result, draft_inventory, draft_querysets
from catalog.services import curation_projects as projects
from catalog.services import operations_knowledge as kb
from common.capabilities import Capability, has_capability
from rest_framework.exceptions import PermissionDenied
from ingestion.models import AuditEvent


def editorial(data, user):
    route = data["route"]
    if route == "audit":
        if not has_capability(user, Capability.VIEW_AUDIT_LOG):
            raise PermissionDenied
        q = AuditEvent.objects.filter(action__startswith="native_knowledge.").order_by(
            "-created_at", "pk"
        )
        total, page, items = kb.section(q, data["page"])
        return kb.board(
            "知识工作台操作记录",
            groups=[
                kb.group(
                    "已执行的操作",
                    [
                        kb.row(
                            a.after.get("message") or "已保存操作",
                            kb.moment(a.created_at) + " · " + str(a.object_id),
                            link=a.after.get("link"),
                        )
                        for a in items
                    ],
                )
            ],
            page=page,
            total=total,
        )
    require_editor(user)
    if route == "projects":
        q = (
            projects.visible_projects(user)
            .filter(title__icontains=data["query"])
            .order_by("-updated_at", "pk")
        )
        total, page, items = kb.section(q, data["page"])
        return kb.board(
            "策展项目",
            search="搜索项目名称",
            groups=[
                kb.group(
                    "可查看的项目",
                    [
                        kb.row(
                            p.title,
                            p.question,
                            badge="已归档" if p.archived_at else "进行中",
                            link=kb.target("project", p.pk),
                        )
                        for p in items
                    ],
                )
            ],
            total=total,
            page=page,
        )
    if route == "project":
        p = get_object_or_404(projects.visible_projects(user), pk=data["key"])
        c = projects.project_card(p, user)
        articles = p.articles.order_by("title", "pk")
        total, page, items = kb.section(articles, data["page"])
        return kb.board(
            p.title,
            p.question,
            metrics=[
                kb.metric("项目文章", c["article_count"]),
                kb.metric("已发布", c["published_count"]),
            ],
            groups=[
                kb.group("项目说明", [kb.row("", p.introduction or "暂无说明。")]),
                kb.group(
                    "文章",
                    [kb.row(i.title, link=kb.target("projectArticle", f"{p.pk}/{i.pk}")) for i in items],
                ),
            ],
            page=page,
            total=total,
        )
    if route == "projectArticle":
        key, article = data["key"].split("/")
        p = get_object_or_404(projects.visible_projects(user), pk=key)
        i = get_object_or_404(p.articles, pk=article)
        rev = (
            m.EditorialRevision.objects.filter(target_type="recommendation_issue", target_id=i.pk)
            .order_by("-revision")
            .first()
        )
        return draft_body(i.title, rev, data["page"])
    if route == "drafts":
        q = draft_inventory(user, query=data["query"]).order_by("-q_updated", "q_id")
        total, page, items = kb.section(q, data["page"])
        rows = []
        for rec in items:
            obj = _draft_result(rec)
            rows.append(
                kb.row(
                    obj["title"],
                    obj["label"] + " · " + kb.moment(obj["updated_at"]),
                    badge="已发布，有修改" if obj["state"] == "changes_pending" else "草稿",
                    link=kb.target("editorialDraft", obj["object_type"] + "/" + obj["object_id"]),
                )
            )
        return kb.board(
            "馆方策展草稿",
            search="搜索草稿标题",
            metrics=[kb.metric("待处理草稿", total)],
            groups=[kb.group("草稿", rows)],
            total=total,
            page=page,
        )
    kind, key = data["key"].split("/")
    uid = UUID(key)
    obj = None
    for q in draft_querysets(user):
        current = q.filter(q_type=kind, q_object_id__in=[str(uid), uid.hex]).first()
        if current:
            obj = _draft_result(current)
            break
    if not obj:
        raise Http404
    rev = (
        m.EditorialRevision.objects.filter(target_type=kind, target_id=uid).order_by("-revision").first()
    )
    return draft_body(obj["title"], rev, data["page"], label=obj["label"])


def draft_body(title, rev, page, label="项目文章"):
    from catalog.services.operations_compilation import raw_board

    if rev:
        material = rev.materialized_preview or {}
        summary = next(
            (
                v
                for key in (
                    "introduction",
                    "summary",
                    "biography",
                    "description",
                    "text",
                    "body",
                    "question",
                )
                if isinstance(v := material.get(key), str) and v.strip()
            ),
            "",
        )
        result = raw_board(title, material, page)
        result["note"] = label + " · " + kb.status(rev.status) + " · " + kb.moment(rev.updated_at)
        if summary:
            result["groups"].insert(0, kb.group("内容摘要", [kb.row("", summary)]))
        return result
    return kb.board(
        title, label, groups=[kb.group("修订记录", [], "该条目已进入草稿清单，尚无独立保存的编辑修订。")]
    )
