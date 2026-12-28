"""Private research support. Reads only, never stores source prose in a project or in a Wiki."""
from uuid import UUID

from rest_framework.exceptions import PermissionDenied, ValidationError

from catalog.models import RevisionPage
from catalog.services.retrieval.locators import current_source_locators
from . import research
from .models import ResearchProject
from .research_replay import turn_for


def _check(user):
    if not getattr(user, "is_authenticated", False) or not user.is_active:
        raise PermissionDenied()


def anchor_reference(user, anchor_id, edition_id):
    """Round trip a live locator through the existing reader's exact-selection resolver."""
    _check(user)
    user = research.citation_reader(user)
    key = str(UUID(str(anchor_id)))
    loc = current_source_locators([{"anchor_id":key}], research.access_for(user)).get(key)
    if not loc or loc["edition_id"] != str(edition_id):
        raise ValidationError("原文不可用或不在指定版本中。")
    page_hashes = dict(RevisionPage.objects.filter(
        document_revision_id=loc["document_revision_id"],
        page_number__in=[s["page_number"] for s in loc["segments"]]
    ).values_list("page_number", "content_hash"))
    parts = [{"content_hash": page_hashes.get(s["page_number"]), "asset_id":loc["asset_id"], "edition_id":loc["edition_id"],
              "work_id":loc["work_id"], "document_revision_id":loc["document_revision_id"],
              "pdf_page":s["page_number"], "selection_start":s["start"], "selection_end":s["end"]}
             for s in loc["segments"]]
    raw = parts[0] if len(parts) == 1 else {"anchors":parts}
    current = research.resolve_reference(raw, user, strict=True)
    if current["quote"] != loc["exact"]:
        raise ValidationError("阅读页与证据文字不一致。")
    return {"reference": research.compact_reference(current), "anchor_id": key,
            "reader_url": loc["reader_url"], "source_status": "available"}


def _state(user, ref):
    try:
        current = research.resolve_reference(ref,research.citation_reader(user))
        if current["source_status"]=="available":
            return {"status":"current","parts":[{"status":"current","reader_url":p["reader_url"]}
                    for p in current.get("anchors",[current])]}
    except (ValidationError, TypeError, ValueError, KeyError):
        pass
    return {"status":"unavailable"}


def _review_part(user, saved):
    _check(user)
    from .research_corrections import comparisons
    state = _state(user,saved)
    if state["status"]=="unavailable":
        state = comparisons(user,[saved]).get(0,state)
    return state["parts"][0] if "parts" in state else state


def review_turn_sources(user, project_id, turn_id):
    """Owner-only, one turn at a time. Never treat a prior selection as agreement."""
    _check(user)
    from .research_corrections import comparisons
    project = research.owned(ResearchProject, user, project_id)
    turn = turn_for(user, project, turn_id)
    saved = research.bounded_list(research.unpack(turn).get("selected_refs", []), "selected_refs")
    states = [_state(user,ref) for ref in saved]
    stale = [i for i,s in enumerate(states) if s["status"]=="unavailable"]
    updates = comparisons(user,[saved[i] for i in stale])
    if updates and turn_for(user, project, turn_id).revision != turn.revision:
        raise research.ResearchConflict("研究轮次已变化，请刷新后查看勘误。")
    for position,value in updates.items():
        states[stale[position]] = value
    return {"turn_id":str(turn.pk),"revision":turn.revision,
            "references":[{"index":i,**value} for i,value in enumerate(states)],
            "implies_agreement":False}


def attach_reviews(user, groups):
    """Attach only to transient owner detail responses, never to a durable selection."""
    from .research_corrections import comparisons
    pairs = [(ref,value) for raw,views in groups for ref,value in zip(raw,views,strict=True)
             if value.get("source_status")=="unavailable"]
    found = comparisons(user,[ref for ref,_ in pairs]) if pairs else {}
    for i, packet in found.items():
        pairs[i][1]["revision_review"] = packet
    return bool(found)


def detail_reviews(user, record, data):
    from .models import ResearchTurn
    _check(user)
    if not isinstance(record,(ResearchProject,ResearchTurn)):
        return
    payload = research.unpack(record)
    keys = ("selections",) if isinstance(record, ResearchProject) else ("selected_refs","result_refs")
    if not attach_reviews(user,[(payload.get(k,[]),data.get(k,[])) for k in keys]):
        return
    if research.owned(type(record),user,record.pk).revision != record.revision:
        raise research.ResearchConflict("研究已修改，请重新核对引文。")
    revised = {ref["reference_id"]: research.source_binding(raw)
               for raw, ref in zip(payload.get("selections", []), data.get("selections", []), strict=True)
               if "revision_review" in ref}
    research.preserve_comparison_sources(payload)
    saved = payload.get("comparison", {}).get("cells", [])
    for original, cell in zip(saved, data.get("comparison", {}).get("cells", []), strict=True):
        hits = [key for key in cell.get("reference_ids", [])
                if revised.get(key) and original["source_bindings"].get(key) == revised[key]]
        if hits:
            cell["review_reference_ids"]=hits
