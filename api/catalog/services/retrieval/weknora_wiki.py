"""Local receipt for a specific machine draft, independent of the disposable retrieval index.

Never adopt a page based on its metadata alone. Only the creator can pin the exact
write and readback. The receipt stays in STL's private operations directory.
"""
import re
from uuid import UUID

import httpx
from django.core.exceptions import PermissionDenied
from django.http import Http404
from rest_framework.exceptions import ValidationError

from common.capabilities import Capability, has_capability
from catalog.services.knowledge_sources import digest
from .locators import current_source_locators
from .weknora import ORIGIN, Unavailable, require
from .weknora_study import QUESTIONS, scoped_assertions, study_packet


def _dependencies(metadata):
    require(metadata["origin"] == "stl_machine_review" and metadata["topic"] in QUESTIONS)
    rows = metadata["evidence"]
    require(isinstance(rows, list) and 0 < len(rows) <= 12)
    deps = {}
    for item in rows:
        anchor = str(UUID(item["anchor"]))
        revision = str(UUID(item["revision"]))
        require(anchor not in deps and re.fullmatch("[0-9a-f]{64}", item["content_hash"]))
        deps[anchor] = (revision, item["content_hash"])
    return deps


def _proof(item):
    # Exclude presentation and geometry. Keep judgment, direction, conditions,
    # roles, participants and source identity, including counterevidence.
    record = dict(item)
    record["evidence"] = [{k: row[k] for k in ("anchor_id", "stance")} for row in item["evidence"]]
    for k in ("evidence", "participants", "sources"):
        record[k] = sorted(record[k], key=digest)
    return digest(record)


def _proofs(locations, selected):
    require(0 < len(selected) <= 12)
    keys = {str(UUID(str(key))) for key in selected}
    require(len(keys) == len(selected))
    rows = scoped_assertions(locations, None, selected=keys)
    require(keys == {r["id"] for r in rows})
    return {r["id"]:_proof(r) for r in rows}


def select_assertions(actor, draft, selected):
    """Optional explicit editorial selection before submission. Store no claim prose."""
    if not has_capability(actor, Capability.MANAGE_SEARCH_RUNTIME):
        raise PermissionDenied
    meta = draft["page_metadata"]
    require(draft["status"] == "draft" and "assertions" not in meta)
    proofs = _proofs(_current(meta), selected)
    return {**draft, "page_metadata":dict(meta, assertions=proofs)}


def _current(metadata):
    deps = _dependencies(metadata)
    locations = current_source_locators([{"anchor_id": k} for k in deps], ["public"])
    require(set(locations) == set(deps))
    for anchor, (revision, content_hash) in deps.items():
        loc = locations[anchor]
        require((loc["document_revision_id"], loc["content_hash"]) == (revision, content_hash))
    if "assertions" in metadata:
        proofs = metadata["assertions"]
        require(isinstance(proofs, dict) and _proofs(locations, proofs) == proofs)
    return locations


def _identity(page):
    return {"kb": str(UUID(page["knowledge_base_id"])), "page": str(UUID(page["id"])),
            "slug": page["slug"], "version": page["version"],
            "digest": digest({k: page[k] for k in ("title", "content", "page_metadata")})}


def pin_draft(kb, slug, sent, readback):
    """Bind a local write to a version, never copy prose or credentials to the receipt."""
    require(re.fullmatch(r"stl-[a-z0-9-]{1,100}", slug))
    require(sent["status"] == readback["status"] == "draft" and readback["slug"] == slug)
    require(readback["knowledge_base_id"] == str(UUID(kb)))
    require(type(readback["version"]) is int and readback["version"] > 0)
    for key in ("content", "title", "page_metadata"):
        require(sent[key] == readback[key])
    _current(sent["page_metadata"])
    return _identity(readback)


def inspect_draft(receipt, page):
    """A stale or unrecognized version cannot supply material to a downstream consumer."""
    if page.get("status") == "archived":
        return "archived"
    try:
        if page.get("status") != "draft" or receipt != _identity(page):
            return "manual_review"
        _current(page["page_metadata"])
    except (Unavailable, Http404, ValidationError, ValueError, KeyError, TypeError, AttributeError):
        return "blocked"
    return "reviewable"


def review_packet(actor, receipt, page):
    """A current machine draft selects sources only. Never feed Wiki prose into evidence."""
    if not has_capability(actor, Capability.MANAGE_SEARCH_RUNTIME):
        raise PermissionDenied
    require(inspect_draft(receipt, page) == "reviewable")
    before = _current(page["page_metadata"])
    packet = study_packet(actor, list(before), list({v["edition_id"] for v in before.values()}))
    proofs = page["page_metadata"].get("assertions", {})
    packet["assertions"] = [r for r in packet["assertions"] if r["id"] in proofs]
    require({r["id"]:_proof(r) for r in packet["assertions"]} == proofs)
    require(packet["sources"] == list(before.values()))
    require(inspect_draft(receipt, page) == "reviewable")
    return packet


def reconcile(receipt, headers, *, archive=False, transport=None):
    """Explicit opt-in only. Never delete, unarchive, change permissions or overwrite an edit."""
    kb = str(UUID(receipt["kb"]))
    slug = receipt["slug"]
    require(re.fullmatch(r"stl-[a-z0-9-]{1,100}", slug))
    url = f"{ORIGIN}knowledgebase/{kb}/wiki/pages/{slug}"
    with httpx.Client(headers=headers, trust_env=False, follow_redirects=False,
                      timeout=httpx.Timeout(8, connect=1), transport=transport) as client:
        def read():
            response = client.get(url)
            require(response.status_code == 200)
            page = response.json()
            require(page.get("id") == receipt["page"] and page.get("slug") == slug
                    and page.get("knowledge_base_id") == kb)
            return page

        page = read()
        state = inspect_draft(receipt, page)
        if state != "blocked" or not archive:
            return state
        # Unrecognized / invalid pages and validation errors require a person.
        # Automatic archive is eligible only when a pinned public anchor left the current set.
        require(_identity(page) == receipt and page["status"] == "draft")
        deps = _dependencies(page["page_metadata"])
        from catalog.models import EvidenceAnchor
        from catalog.services.publication_eligibility import active_document_revision_q, current_retrieval_source_q
        live = EvidenceAnchor.objects.filter(pk__in=deps).filter(
            active_document_revision_q(revision_prefix="document_revision"),
            current_retrieval_source_q(asset_prefix="document_revision__asset", access_statuses=["public"]))
        if live.count() == len(deps):
            return "manual_review"
        update = client.put(url, json={"version": receipt["version"], "status": "archived"})
        if update.status_code == 409:
            return "manual_review"
        require(update.status_code == 200)
        after = read()
        require(after["status"] == "archived" and after["version"] == receipt["version"] + 1
                and _identity(after)["digest"] == receipt["digest"])
        return "archived"
