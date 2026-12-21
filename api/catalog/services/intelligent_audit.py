"""Private, reversible research leads. Only current library sources can be used again."""

from django.db.models import Q
from rest_framework.exceptions import ValidationError

from catalog.models import Page, Work
from catalog.relation_source_anchor import public_anchor_rows, valid_locator
from . import intelligent_materials as materials
from .intelligent_review import Changed
from .knowledge_sources import digest
from .publication_eligibility import current_retrieval_source_q
from .shared_curation import source_payload


def searches(actor, state, method, query):
    """Save identity and location only. A miss is specific to the top results of this query."""
    compare = method == "audit_collection"
    if (compare or method == "search_passages") and (len(query) < 2 or '"' in query):
        raise ValidationError("请用至少两个字查原文，检索词里不用加双引号。")
    leads = []
    for tool in (["search_collection", "search_passages"] if compare else [method]):
        notes = []
        if tool == "search_collection":
            hits = [r for r in materials.find([query], actor) if r["kind"] != "issue"]
            refs = [{"kind": h["kind"], "id": h["id"]} for h in hits]
        else:
            hits = materials.indexed_passages([query], actor, notes)
            refs = [{k: h[k] for k in ("work", "edition_id", "revision", "page")} for h in hits]
        state["searches"].append({
            "method": tool, "query": query, "count": len(hits), "ids": [str(h["id"]) for h in hits],
            "refs": refs, "incomplete": True, "notes": notes,
        })
        if not compare:
            leads = hits
    return leads


def coverage(state):
    groups = {}
    for row in reversed(state["searches"]):
        q = row["query"]
        if q in groups or len(groups) < 8:
            groups.setdefault(q, {}).setdefault(row["method"], row)
    rows, locations = [], []
    for query, recent in groups.items():
        cat, text = recent.get("search_collection", {}), recent.get("search_passages", {})
        indexed = {h["id"] for h in cat.get("refs", []) if h["kind"] == "work"}
        row = {"query": query, "catalog": cat.get("count"), "text": text.get("count"),
               "books": len(indexed) if "refs" in cat else None, "limited": bool(text.get("notes")),
               "leads": [], "outdated": 0}
        rows.append(row)
        if "refs" in cat and "refs" in text:
            locations.extend((row, hit) for hit in text["refs"] if hit["work"] not in indexed)
    if not locations:
        return rows
    match = Q()
    for _, hit in locations:
        match |= Q(asset__edition_id=hit["edition_id"], index=hit["page"],
                   asset__edition__active_catalog_revision__document_revision_id=hit["revision"])
    pages = Page.objects.filter(match, current_retrieval_source_q(
        asset_prefix="asset", access_statuses=["registered", "public"], require_fulltext=False
    ), asset__is_current=True).select_related("asset__edition__active_catalog_revision")
    found = {(str(p.asset.edition_id), p.index): p for p in pages}
    existing = {r.get("edition_id") for r in state["records"]}
    for row, hit in locations:
        page = found.get((hit["edition_id"], hit["page"]))
        rev = page.asset.edition.active_catalog_revision if page else None
        if (not rev or str(rev.document_revision_id) != hit["revision"]
                or str(page.asset.edition.work_id) != hit["work"]
                or row["query"].casefold() not in (page.text or "").casefold()):
            row["outdated"] += 1
            continue
        row["leads"].append({
            "id": hit["work"], "edition_id": hit["edition_id"], "page": page.index,
            "label": (rev.snapshot or {}).get("work", {}).get("title") or "查看本版", "added": hit["edition_id"] in existing,
            "key": digest([hit, page.pk, page.updated_at, rev.pk, row["query"]]),
            "url": f"/reader/{page.asset_id}?page={page.index}&revision={rev.document_revision_id}",
        })
    return rows


def suggestions(groups, selected, state):
    """Existing editorial assignments are leads. Never create relations from co-occurrence."""
    known = {r["id"] for r in state["records"] if r["kind"] == "work"}
    seen = {r["query"].casefold() for r in state["searches"]}
    aliases, reasons = [], {}
    for kind, rows in groups.items():
        for obj in rows.values():
            names = []
            if kind == "node":
                names = [obj.canonical_name_en, *obj.aliases.filter(is_verified=True)
                         .order_by("alias").values_list("alias", flat=True)[:3]]
            elif kind == "scholar":
                names = [obj.person.original_name, *obj.person.name_variants.filter(
                    is_verified=True, displayable=True).order_by("name").values_list("name", flat=True)[:3]]
            for name in names:
                if name and 2 <= len(name) <= 80 and name.casefold() not in seen and '"' not in name:
                    aliases.append(name)
                    seen.add(name.casefold())
            if len(reasons) >= 6:
                continue
            for wid in materials.related(kind, obj):
                if str(wid) not in known:
                    reasons.setdefault(wid, materials.card(kind, obj)["label"])
    ids = [r["id"] for r in selected if r["kind"] == "work"]
    for work in Work.objects.filter(pk__in=ids).only("original_title", "uniform_title").order_by("pk"):
        for title in (work.original_title, work.uniform_title):
            if title and 2 <= len(title) <= 80 and title.casefold() not in seen and '"' not in title:
                aliases.append(title)
                seen.add(title.casefold())
    works = Work.objects.in_bulk(list(reasons)[:6])
    related = [{"id": str(k), "label": works[k].title, "via": reasons[k], "version": works[k].updated_at.isoformat()}
               for k in works]
    return {"aliases": aliases[:6], "related": related}


def evidence_stamp(span):
    return digest([span.pk, span.document_revision_id, span.page.asset_id, span.page.asset.sha256,
                   span.page_number, span.start_offset, span.end_offset, span.original_text,
                   span.page.text, span.page.asset.access_status, span.page.asset.edition.active_catalog_revision_id])


def pinned_relations(groups, state):
    links = materials.connections(groups, identities=True)
    pins = {r["pin"] for r in links if r["pin"]}
    spans = {str(s.pk): s for s in public_anchor_rows(authenticated=True).filter(pk__in=pins)} if pins else {}
    for link in links:
        span = spans.get(link["pin"])
        if not valid_locator(span, link["revision"]):
            link["missing"] = bool(link.pop("pin"))
            link.pop("revision")
            continue
        value = source_payload("span", span, public=True, authenticated=True)
        if not value["public_eligible"] or not value["reader_url"]:
            link.pop("pin")
            link.pop("revision")
            link["missing"] = True
            continue
        key = digest([link, evidence_stamp(span)])
        link["proof"] = {
            "key": key, "title": value["work_title"], "page": value["page_start"],
            "excerpt": span.original_text[:210], "partial": len(span.original_text) > 210,
            "before": value["context_before"][-70:], "after": value["context_after"][:70],
            "url": value["reader_url"] + f"&passage={span.pk}&revision={span.document_revision_id}",
            "judgment": state.get("judgments", {}).get(key),
        }
    return links


def review_source(state, page, links, key, stance, comment):
    """Bind a private decision to an exact citation or an existing directed relation."""
    evidence = next((e for e in page["evidence"] if e.get("key") == key and not e.get("recheck")), None)
    link = next((r for r in links if r.get("proof", {}).get("key") == key), None)
    if link:
        span = public_anchor_rows(authenticated=True).filter(pk=link["pin"]).first()
        if not valid_locator(span, link["revision"]) or digest([
            {k: v for k, v in link.items() if k != "proof"}, evidence_stamp(span)
        ]) != key:
            raise Changed()
        evidence = {"id": str(span.pk), "document_revision_id": str(span.document_revision_id),
                    "work_id": str(span.page.asset.edition.work_id), "edition_id": str(span.page.asset.edition_id),
                    "page_start": span.page.index, "start": span.start_offset, "end": span.end_offset,
                    "stamp": evidence_stamp(span), "relation": link["identity"]}
    if not evidence:
        raise Changed("出处、方向或原文已变化，请重新核对。")
    state.setdefault("judgments", {})[key] = {
        "stance": stance, "comment": comment, "id": evidence["id"],
        "revision": evidence["document_revision_id"], "page": evidence["page_start"],
        "start": evidence["start"], "end": evidence["end"],
        "relation": link["identity"] if link else None,
    }
