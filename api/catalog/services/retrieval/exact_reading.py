"""On-demand verbatim lookup in one or two reader-selected editions, without inference."""
from django.db.models import Q
from catalog.discovery_index_models import DiscoveryDocument
from catalog.services import discovery_projection as dp
from catalog.services.discovery_sources import edition_scope_records
from .locators import attach_locators, current_source_locators


def literal(query, selections, statuses, *, limit=20):
    if not isinstance(query, str) or not query.strip() or not 2 <= len(query) <= 1000:
        raise ValueError("invalid literal")
    if not 1 <= len(selections) <= 2:
        raise ValueError("select one or two current editions")
    active = {str(i):(v,s) for i,v,s in edition_scope_records(statuses)}
    if any(i not in active or active[i][0] != v for i,v in selections.items()):
        raise ValueError("expired selection")
    generation = dp.active_generation()
    if not generation:
        raise ValueError("no active generation")
    where = Q(pk__in=[])
    for edition, version in selections.items():
        where |= Q(source_id=edition,source_revision=version,scope_token=active[edition][1])
    candidates = DiscoveryDocument.objects.filter(where, generation=generation, channel="passages",
        source_type="edition", keyword_ready=True, access_status__in=statuses,
        text__contains=query).order_by("source_id","pk")
    limit = max(1, min(40, int(limit)))
    docs = list(candidates.values_list("pk","source_revision")[:limit+1])
    refs = [dict(id=str(i),source_revision=v) for i,v in docs[:limit]]
    rows = attach_locators(dp.validate_discovery_results("passages",refs,statuses,filters={}))
    locs = current_source_locators(rows,statuses)
    result = []
    for row in rows:
        loc = locs.get(row.get("anchor_id"))
        if not loc or loc["edition_id"] not in selections or row["source_revision"] != selections[loc["edition_id"]]:
            continue
        if loc["exact"] == row["text"] and query in loc["exact"]:
            result.append(row)
    if generation != dp.active_generation():
        raise ValueError("generation changed")
    return {"rows": result, "truncated":len(docs)>limit, "rejected":len(refs)-len(result)}
