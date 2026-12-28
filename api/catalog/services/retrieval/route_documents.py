"""Revalidate both endpoints of a private reading route under the current catalogue generation."""
from ..academic_reading import ensure
from .budget import evidence_key
from .locators import attach_locators, current_source_locators


def available(user):
    from common.capabilities import Capability, has_capability
    from reading.research import access_for, citation_reader
    if not (user.is_authenticated and user.is_active and
            all(has_capability(user, flag) for flag in (Capability.MANAGE_SEARCH_RUNTIME,
                                                       Capability.VIEW_EVIDENCE))):
        raise PermissionError
    return access_for(citation_reader(user))


def expected_scope(user, guide, generation):
    from ..discovery_projection import active_generation
    from ..discovery_sources import edition_scope_records
    access = available(user)
    ensure(generation == active_generation(), "inactive_search")
    current = {str(ed):(revision, token) for ed, revision, token in edition_scope_records(access)}
    requested = guide.scope
    ensure(requested and all(current.get(ed, (None,))[0] == stamp for ed,stamp in requested.items()),
           "changed_catalogue")
    guide.check_scope(requested, str(generation.pk))
    return access, [current[k][1] for k in requested]


def reconstruct(guide, generation, access, scopes, ids, check):
    from catalog import models
    from ..discovery_projection import validate_discovery_results
    lookup = {}
    ids = list(dict.fromkeys(ids))
    for start in range(0,len(ids),64):
        check()
        group = ids[start:start+64]
        found = models.DiscoveryDocument.objects.filter(pk__in=group, generation=generation,
                channel="passages", source_type="edition", source_id__in=guide.scope.keys(),
                access_status__in=access, scope_token__in=scopes, vector_ready=True, keyword_ready=True)
        docs = [dict(id=str(doc),source_revision=stamp) for doc,stamp in found.values_list("pk","source_revision")]
        ensure(len(docs)==len(group), "unavailable_window")
        rows = attach_locators(validate_discovery_results("passages", docs, access))
        locs = current_source_locators(rows, access)
        for row in rows:
            ref = guide.documents[row["id"]]
            loc = locs.get(ref["anchor"])
            ensure(loc and row["anchor_id"] == ref["anchor"] and row["text"] == loc["exact"] and
                   row["source_revision"] == guide.scope.get(ref["edition"]) and
                   (loc["edition_id"],loc["asset_id"],loc["document_revision_id"],loc["content_hash"]) ==
                   (ref["edition"],ref["asset"],ref["revision"],ref["checksum"]) and
                   [{k:s[k] for k in ("page_number","start","end","content_hash")}
                    for s in loc["segments"]] == ref["segments"], "changed_document")
            lookup[row["id"]] = row
        ensure(set(group) <= lookup.keys(), "incomplete_response")
    return lookup


def resolve(user, guide, generation, query, check, *, selected=None, limit=8):
    """For an authorized operator, return originals and private provenance separately."""
    check()
    access, scopes = expected_scope(user, guide, generation)
    suggestions = guide.suggest(query, guide.scope, str(generation.pk), selected=selected, limit=limit)
    endpoints = {uid for s in suggestions for uid in (s.via, s.excerpt)}
    ids = sorted({doc for uid in endpoints for doc in guide.positions[uid]["windows"]})
    rows = reconstruct(guide, generation, access, scopes, ids, check)
    check()
    ensure(expected_scope(user, guide, generation) == (access,scopes), "moved")
    return suggestions, [rows[s.document] for s in suggestions]


def admit(query, primary, offers, budget, charge, *, limit, rerank_limit):
    """Charge only admitted originals. No extra model calls and no fixed tail replacement."""
    from .route_search import compete
    ensure(0<=rerank_limit<=limit<=120 and not budget.state["round"] and
           not budget.state["evidence"] and not budget.state["auxiliary"], "not_first_pass")
    order, changes = compete(query,primary,offers,limit=rerank_limit)
    admitted = {r["entered"] for r in changes}
    extras = [row for row in offers if row["id"] in admitted]
    kept, extra = charge(budget, primary, extras, limit, rerank_limit)
    charged = {evidence_key(row) for row in [*kept, *extra]}
    selected = [row for row in order if evidence_key(row) in charged]
    ensure(len(charged) == len(selected) <= limit and
           {r["id"] for r in selected[:rerank_limit]} >= admitted, "budget_conflict")
    return selected, changes
