"""Read the same published prose as the four public editorial desks."""
from itertools import islice
from urllib.parse import quote

from django.conf import settings
from django.db.models import OuterRef, Subquery
from rest_framework.exceptions import NotFound, ValidationError

from catalog.models import EditorialRevision
from catalog.services import editorial_issues, public_scholars, public_topics
from catalog.services.discovery_sources import source_queryset
from catalog.services.knowledge_sources import digest

KINDS = {"tradition": "理论流派", "topic": "主题", "issue": "特别策划", "scholar": "学者"}


def articles(kind):
    if kind == "tradition":
        return source_queryset("node").filter(node_type="theory_tradition")
    if kind == "issue":
        return editorial_issues.published_issues()
    target = "topic" if kind == "topic" else "scholar_profile"
    published = EditorialRevision.objects.filter(target_type=target, target_id=OuterRef("pk"),
                                                  status="published").order_by("-revision")
    rows = source_queryset(kind).annotate(public_snapshot=Subquery(published.values("materialized_preview")[:1]))
    return rows.select_related("person") if kind == "scholar" else rows


def text_parts(value):
    if isinstance(value, str) and value.strip():
        yield value
    elif isinstance(value, list):
        for part in value:
            yield from text_parts(part)
    elif isinstance(value, dict):
        for key in ("title", "label", "question", "text", "description"):
            yield from text_parts(value.get(key))


def article(kind, row):
    if kind == "topic":
        row = public_topics._formal(row, row.public_snapshot)
        title, path = row.name, "/topics/"
        fields = [("主题简介", row.description), ("研究问题", row.problem_statement),
                  ("形成背景", row.formation_context), ("主要问题", row.core_questions),
                  ("研究维度", row.research_dimensions), ("方法", row.methods)]
    elif kind == "scholar":
        row = public_scholars._formal_profile(row, row.public_snapshot or {})
        title, path = row.person.preferred_name, "/scholars/"
        fields = [("简介", row.short_description), ("生平", row.person.biography), ("研究关切", row.key_concerns)]
    elif kind == "tradition":
        title, path = row.canonical_name_zh, "/theories/nodes/"
        fields = [("概述", row.summary), ("定义", row.definition), ("主要问题", row.core_questions),
                  ("基本命题", row.basic_propositions), ("理论边界", row.theoretical_boundary)]
    else:
        published = editorial_issues.public_issue_revision(row)
        if not published or published.status != "published":
            raise NotFound()
        issue = editorial_issues.issue_payload(row, public=True)
        title, path = issue["title"], "/recommendations/"
        fields = [("导言", issue.get("introduction")), ("概述", issue.get("summary"))]
        for block in issue.get("body_blocks", []):
            if block.get("source_status") == "unavailable":
                continue
            if block.get("type") == "comparison":
                for comparison in block.get("rows", []):
                    for cell in comparison.get("cells", []):
                        fields.append((cell.get("dimension") or "策划比较", cell.get("text")))
            if block.get("type") in {"paragraph", "heading", "analysis", "subheading"}:
                fields.append(("策划正文", block.get("text")))
        for item in issue.get("items", []):
            if item.get("status") != "unavailable":
                fields.append(("推荐理由", item.get("note") or item.get("recommendation_reason")))
    sections = [{"section": label, "text": text} for label, value in fields for text in text_parts(value)]
    return {"source_kind": "library_editorial", "source_label": "馆方解释", "kind": kind, "section_label": KINDS[kind],
            "entry_id": str(row.pk), "title": title, "editorial_link": settings.PUBLIC_WEB_URL.rstrip("/") + path + quote(row.slug, safe=""),
            "revision": digest([kind, str(row.pk), row.slug, title, sections]), "sections": sections}


def read_editorial(args):
    from .curated_work_sources import related_entries

    kind = args.get("kind")
    entry_id = args.get("entry_id")
    allowed = related_entries(args["work_id"]) if args.get("work_id") else None
    offset, limit = args["offset"], args["limit"]
    if entry_id:
        if not kind:
            raise ValidationError({"kind": "请选择馆编栏目。"})
        obj = articles(kind).filter(pk=entry_id).first() if allowed is None or str(entry_id) in allowed[kind] else None
        if obj is None:
            raise NotFound("这个条目已撤回或尚未发布。")
        data = article(kind, obj)
        if args.get("revision") and args["revision"] != data["revision"]:
            raise NotFound("馆方已修订这个条目，请重新检索。")
        sections = data.pop("sections")
        return {"editorial": [{**data, "sections": sections[offset:offset + limit]}],
                "next_offset": offset + limit if len(sections) > offset + limit else None}
    needle = args.get("question", "").strip().casefold()

    def matches():
        for category in ([kind] if kind else KINDS):
            entries = articles(category)
            if allowed is not None:
                entries = entries.filter(pk__in=allowed[category])
            for obj in entries.order_by("pk").iterator(chunk_size=64):
                data = article(category, obj)
                sections = data.pop("sections")
                hit = next((s for s in sections if needle and needle in s["text"].casefold()), None)
                title = data["title"].strip().casefold()
                if not needle or needle in title or (len(title) >= 2 and title in needle) or hit:
                    yield {**data, "section_count": len(sections), "excerpt": (hit or next(iter(sections), {})).get("text", "")[:300]}
    rows = list(islice(matches(), offset, offset + limit + 1))
    return {"editorial": rows[:limit], "next_offset": offset + limit if len(rows) > limit else None}
