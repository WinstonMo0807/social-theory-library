"""Read-only citation checks. Neither manuscript prose nor results enter the GLM path."""
from hashlib import sha256
import json

from django.http import Http404
from rest_framework.exceptions import ValidationError

from catalog.relation_source_anchor import public_anchor_rows, valid_locator
from .curation_projects import require_issue_access
from .editorial_issues import edit_version
from .intelligent_review import Changed
from .publication_eligibility import public_editions
from .shared_curation import source_payload


def published_copies(title):
    # Two are sufficient to stop ambiguous matching. Use activated titles only.
    return list(public_editions().filter(
        active_catalog_revision__snapshot__work__title=title
    ).order_by("pk")[:2])


def locate(title, quote, editions):
    if not editions:
        return {"state": "missing"}
    if len(editions) != 1:
        return {"state": "editions"}
    edition = editions[0]
    if not quote:
        return {"state": "title_only"}
    if len(quote) < 8 or "…" in quote or "..." in quote:
        return {"state": "fragment"}
    if not edition.active_catalog_revision.document_revision_id:
        return {"state": "unlocated"}
    matches = list(public_anchor_rows(authenticated=True).filter(
        document_revision_id=edition.active_catalog_revision.document_revision_id,
        page__asset__edition_id=edition.pk, original_text__contains=quote,
    ).order_by("page_number", "start_offset", "pk")[:2])
    if len(matches) > 1:
        return {"state": "repeated"}
    if not matches:
        return {"state": "unlocated"}
    span = matches[0]
    if quote not in span.original_text or not valid_locator(span, span.document_revision_id):
        return {"state": "unlocated"}
    if span.original_text.count(quote) > 1:
        return {"state": "repeated"}
    source = source_payload("span", span, public=True, authenticated=True)
    if not source["public_eligible"] or not source["reader_url"] or source["work_title"] != title:
        raise Changed()
    start = span.start_offset + span.original_text.index(quote)
    end = start + len(quote)
    page = span.page.text or ""
    if page[start:end] != quote:
        return {"state": "unlocated"}
    reference = {"type": "span", "id": str(span.pk), "document_revision_id": str(span.document_revision_id)}
    # The editor saves this existing reference format only. A reader resolves it again.
    return {"state": "found", "target": reference,
            "source": {**reference, "title": title, "edition_label": source["edition_label"],
                       "edition_id": source["edition_id"], "work_id": source["work_id"],
                       "page_start": source["page_start"], "printed_label": source["printed_label"],
                       "reader_url": source["reader_url"] + f"&passage={span.pk}&revision={span.document_revision_id}",
                       "text": quote, "before": page[max(0, start-90):start], "after": page[end:end+90],
                       "start": start, "end": end}}


def trace(data, actor):
    issue_id = data["object"]["id"]
    require_issue_access(issue_id, actor)
    if edit_version("recommendation_issue", issue_id) != data["version"]:
        raise Changed()
    cache, results = {}, []
    for request in data["citations"]:
        title = request["title"]
        if title not in cache:
            cache[title] = published_copies(title)
        try:
            results.append(locate(title, request["quote"], cache[title]))
        except (Http404, ValidationError):
            raise Changed()
    payload = [str(actor.pk), str(issue_id), data["version"], data["citations"], results]
    fingerprint = sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    if data.get("fingerprint") and data["fingerprint"] != fingerprint:
        raise Changed()
    return {"results": results, "fingerprint": fingerprint}
