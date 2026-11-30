"""Reader-visible editorial selections with citations to both sides of a comparison."""
from itertools import islice
from urllib.parse import quote

from django.conf import settings
from django.http import Http404

from catalog import models as m
from catalog.services import editorial_issues, shared_curation
from catalog.services.knowledge_sources import digest


def related_entries(work_id):
    from .external_library import assets

    snapshots = assets(require_fulltext=False).filter(edition__work_id=work_id).values_list(
        "edition__active_catalog_revision__snapshot", flat=True)
    ids = {key: set() for key in ("topic", "tradition", "scholar", "issue")}
    if not snapshots:
        return ids
    people = set()
    for snapshot in snapshots:
        knowledge = snapshot.get("knowledge") or {}
        for kind, field in (("topic", "topics"), ("tradition", "nodes")):
            ids[kind].update(str(link["id"]) for link in knowledge.get(field, []) if link.get("id"))
        for link in snapshot.get("contributions", []):
            person = link.get("person_id") or (link.get("person") or {}).get("id")
            if person:
                people.add(person)
    ids["scholar"].update(str(key) for key in m.ScholarProfile.objects.filter(
        person_id__in=people).values_list("pk", flat=True))
    for issue in editorial_issues.published_issues():
        published = editorial_issues.issue_payload(issue, public=True)
        if any(item.get("status") != "unavailable" and item.get("work_id") == str(work_id)
               for item in published.get("items", [])):
            ids["issue"].add(str(issue.pk))
    return ids


def located_quote(source, ref, page, excerpt):
    original = ref.span if ref.span_id else ref.passage
    text = source["text"]
    if not page or not text.strip() or digest(page.text) != page.content_hash:
        return None
    start = original.start_offset
    if start is None or start < 0 or page.text[start:start + len(text)] != text:
        start = page.text.find(text)
        if start < 0 or page.text.find(text, start + 1) >= 0:
            return None
    return excerpt(page, start, min(start + len(text), start + 1200))


def published_selections(work_id, offset, limit):
    from .external_library import excerpt, pages

    candidates = m.EvidenceCuration.objects.filter(active_revision__status="published",
        references__document_revision__asset__edition__work_id=work_id).distinct().order_by("pk")
    paths = {"node": "/theories/nodes/", "scholar": "/scholars/", "topic": "/topics/"}

    def groups():
        for row in candidates.select_related("active_revision"):
            try:
                parent = shared_curation.target(row.object_type, row.object_id, public=True)
                public = shared_curation.curation_payload(row.object_type, row.object_id, public=True, authenticated=True)
            except Http404:
                continue
            # Pin the payload to the same active revision as the response metadata.
            snapshot = row.active_revision.materialized_preview or {}
            selection_ids = [item["id"] for item in snapshot.get("items", [])]
            refs = {str(ref.pk): ref for ref in row.references.filter(pk__in=selection_ids)
                    .select_related("span", "passage")}
            items = public.get("items", [])
            by_page = {(str(page.document_revision_id), page.page_number): page for page in pages(require_fulltext=False)
                       .filter(document_revision_id__in={item["source"]["document_revision_id"] for item in items},
                               page_number__in={item["source"]["page_start"] for item in items})}
            evidence = []
            for item in items:
                source = item["source"]
                ref = refs.get(item["id"])
                if not ref or str(ref.document_revision_id) != source["document_revision_id"]:
                    continue
                page = by_page.get((source["document_revision_id"], source["page_start"]))
                cited = located_quote(source, ref, page, excerpt)
                if cited and cited["work_id"] == source["work_id"]:
                    evidence.append({"heading": item.get("group_title", ""), "editorial_note": item.get("reason", ""),
                                     "original": cited})
            work_ids = sorted({item["original"]["work_id"] for item in evidence})
            if str(work_id) not in work_ids or not m.EvidenceCuration.objects.filter(
                    pk=row.pk, active_revision_id=row.active_revision_id, active_revision__status="published").exists():
                continue
            yield {"source_kind": "library_editorial", "source_label": "馆方选读", "entry_id": str(row.object_id),
                   "kind": row.object_type, "title": public["title"], "revision": str(row.active_revision_id),
                   "editorial_link": settings.PUBLIC_WEB_URL.rstrip("/") + paths[row.object_type] + quote(parent.slug, safe=""),
                   "work_ids": work_ids, "selections": evidence}

    selected = list(islice(groups(), offset, offset + limit + 1))
    return selected[:limit], len(selected) > limit
