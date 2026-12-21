"""Local, permission-scoped task synthesis. No automatic inference or catalogue writes."""

from django.http import Http404

from catalog.models import IntelligentStep, RecommendationIssueItem
from catalog.relation_source_anchor import public_anchor_rows, valid_locator
from . import intelligent_materials as materials, intelligent_audit as audit
from .knowledge_sources import digest
from .curation_projects import visible_issues, visible_projects
from .shared_curation import source_payload


def evidence_window(records, state):
    if not records:
        return []
    from .editorial_issues import edit_version

    issues = {item["issue"] for item in records if item.get("issue")}
    versions = {pk: edit_version("recommendation_issue", pk) for pk in issues}
    ids = [r["id"] for r in records]
    available = {str(r.pk): r for r in public_anchor_rows(authenticated=True).filter(pk__in=ids)}
    out = []
    for item in records:
        span = available.get(item["id"])
        valid = (
            span
            and str(span.document_revision_id) == item["document_revision_id"]
            and valid_locator(span, span.document_revision_id)
        )
        if (
            not valid
            or item.get("recheck")
            or (item.get("issue") and versions[item["issue"]] != item.get("issue_version"))
            or (item.get("stamp") and item["stamp"] != audit.evidence_stamp(span))
            or item["start"] < span.start_offset
            or item["end"] > span.end_offset
            or item["page_start"] != span.page_number
        ):
            out.append({**item, "recheck": True})
            continue
        source = source_payload("span", span, public=True, authenticated=True)
        url = source.get("reader_url")
        if not url or not source["public_eligible"] or str(source["edition_id"]) != item["edition_id"]:
            out.append({**item, "recheck": True})
            continue
        stamp = digest([item, audit.evidence_stamp(span)])
        out.append(
            {
                **item,
                "key": stamp,
                "judgment": state.get("judgments", {}).get(stamp),
                "excerpt": span.page.text[item["start"]:item["end"]][:210],
                "before": span.page.text[max(0, item["start"] - 70):item["start"]],
                "after": span.page.text[item["end"]:item["end"] + 70],
                "partial": item["end"] - item["start"] > 210,
                "url": url + f"&passage={span.pk}&revision={span.document_revision_id}",
                "title": source["work_title"],
            }
        )
    return out


def identity(row):
    return row["kind"], row["id"], row.get("edition_id"), row["version"]


def recall(actor, step, records, ensure_access):
    # Look up only recent private judgements with matching identity, version and question.
    wanted = {identity(r): step.state["records"][r["index"]].get("file")
              for r in records if not r["changed"] and not r.get("comment")}
    if not wanted:
        return []
    result = []
    recent = IntelligentStep.objects.filter(
        owner=actor,
        operation="review_record",
        state__goal=step.state["goal"],
        state__criteria=step.state["criteria"],
    ).exclude(pk=step.pk)
    for previous in recent.order_by("-created_at")[:12]:
        try:
            ensure_access(actor, previous.state)
        except Http404:
            continue
        for row in previous.state["records"]:
            key = identity(row)
            if key in wanted and row.get("file") == wanted[key] and row.get("verdict"):
                del wanted[key]
                if row["verdict"] == "confirmed":
                    result.append(
                        {
                            "index": next(r["index"] for r in records if identity(r) == key),
                            "comment": row["comment"],
                            "step": str(previous.pk),
                        }
                    )
        if not wanted:
            break
    return result


def digest_page(actor, step, page, ensure_access):
    records = [row for row in page["records"] if not row.get("unavailable")]
    selected = [r for r in records if not r["changed"]]
    groups = {}
    for kind in ("node", "scholar", "topic", "discipline", "subdiscipline", "reading_path"):
        ids = [r["id"] for r in selected if r["kind"] == kind]
        if ids:
            groups[kind] = materials.queryset(kind, actor).filter(pk__in=ids).in_bulk()
    links = audit.pinned_relations(groups, step.state)
    # A work actually selected in a visible issue is a project connection. No fuzzy matching.
    work_ids = [r["id"] for r in selected if r["kind"] == "work"]
    projects = []
    if work_ids:
        matches = RecommendationIssueItem.objects.filter(
            issue__in=visible_issues(actor),
            issue__project__in=visible_projects(actor),
            linked_work_id__in=work_ids,
        )
        projects = list(
            matches.values("issue__project_id", "issue__project__title", "linked_work_id")
            .distinct()
            .order_by("issue__project_id", "linked_work_id")[:10]
        )
    coverage = audit.coverage(step.state)
    # Retain the editor's sequence. A verdict is a private note, never a public relation.
    route = [
        {"index": r["index"], "label": r["label"], "why": r["comment"], "id": r["id"], "edition_id": r.get("edition_id")}
        for r in selected
        if r.get("verdict") == "confirmed" and r["kind"] == "work"
    ]
    order = step.state.get("route_order", {}).get(str(page["offset"]), [])
    rank = {idx: n for n, idx in enumerate(order)}
    route.sort(key=lambda r: rank.get(r["index"], len(rank)))
    return {
        **audit.suggestions(groups, selected, step.state),
        "prior": recall(actor, step, records, ensure_access),
        "projects": projects,
        "relations": links,
        "coverage": coverage,
        "route": route[:8],
    }
