"""Local read-only research checks. No authentication, writes or model providers."""
from hashlib import sha256
import json
from uuid import UUID
from urllib.parse import urlsplit

from django.conf import settings
from django.db import connection
from django.db.models.functions import Length

from catalog import models as m
from catalog.services import discovery_projection as dp
from catalog.services.discovery_sources import edition_scope_records
from catalog.services.retrieval.locators import attach_locators, current_source_locators
from catalog.services.retrieval.weknora import require


def check_scope(generation, statuses, items):
    with connection.cursor() as cursor:
        cursor.execute("SHOW transaction_read_only")
        require(cursor.fetchone()[0] == "on")
    require(urlsplit(settings.MEILISEARCH_URL).hostname in ("127.0.0.1", "::1", "localhost"))
    require(not getattr(settings, "STL_WEKNORA_RECALL", None))
    require(generation == dp.active_generation())
    current = {str(ed): (rev, token) for ed, rev, token in edition_scope_records(statuses)}
    require(current and len(current) == len(items) and current == {
        s["edition"]: (s["revision"], s["scope"]) for s in items})


def documents(generation, item):
    return m.DiscoveryDocument.objects.filter(
        generation=generation, channel="passages", source_type="edition",
        source_id=item["edition"], source_revision=item["revision"], scope_token=item["scope"],
        access_status=item["access"], document_revision_id=item["rev"], keyword_ready=True)


def locations(rows, access, allowed):
    """Recheck publication, revision and all quote bytes, including multi-page anchors."""
    bound = attach_locators(rows)
    locs = current_source_locators(bound, access)
    for row in bound:
        loc = locs[row["anchor_id"]]
        item = allowed[loc["edition_id"]]
        require(loc["asset_id"] == item["asset"] and loc["document_revision_id"] == item["rev"]
                and row["source_revision"] == item["revision"] and loc["exact"] == row["text"])
        yield row, loc


def address(loc):
    return dict(anchor=loc["anchor_id"], revision=loc["document_revision_id"],
                asset=loc["asset_id"], edition=loc["edition_id"], checksum=loc["content_hash"],
                segments=[{k:p[k] for k in ("page_number","start","end","content_hash")}
                          for p in loc["segments"]])


def link(ref):
    return (f'https://books.winstonmo.com/reader/{UUID(ref["asset"])}'
            f'?page={int(ref["segments"][0]["page_number"])}'
            f'&anchor={UUID(ref["anchor"])}&revision={UUID(ref["revision"])}')


def probe(generation, item, statuses, key, seal, check):
    docs = documents(generation, item).annotate(size=Length("text")).filter(size__gte=60).order_by("pk")
    size = docs.count()
    if not size:
        return {"status":"no_eligible_sample"}
    seed = sha256((key + item["edition"] + seal).encode()).hexdigest()
    document = docs[int(seed, 16) % size]
    start = (len(document.text) - 15) // 2
    query = document.text[start:start + 15]
    filters = {"_asset_id":item["asset"], "_baseline":True, "_keyword_only":True}
    scope = {item["edition"]:item}
    target = dp.validate_discovery_results("passages", [
        {"id":str(document.pk),"source_revision":item["revision"]}], statuses, filters=filters)
    [(row, loc)] = locations(target, statuses, scope)
    check()
    ctx = {"generation":generation, "verify_generation_index":True}
    result = dp.discovery_candidates(query, "passages", filters, statuses, limit=20, request_context=ctx)
    require(set(ctx.get("passage_scopes") or ()) == {item["scope"]} and not result.get("dense")
            and result["version"] == str(generation.pk) and result["index_uid"] == generation.uid)
    hits = list(locations(result["sparse"], statuses, scope))
    rank = next((i for i, (_, x) in enumerate(hits,1) if x["anchor_id"] == loc["anchor_id"]), None)
    # Multiple occurrences are recorded separately, never silently substituted for the target.
    matches = list(documents(generation, item).filter(text__contains=query).order_by("pk")
                   .values_list("pk", flat=True))
    check()
    return {"status":"warning" if result["warnings"] else "checked", "target":address(loc),
            "reader":link(address(loc)), "relative_start":start, "rank":rank, "checked":len(hits),
            "occurrences":[str(x) for x in matches],
            "literal_rank":next((i for i, (_, x) in enumerate(hits,1) if query in x["exact"]),None),
            "warnings":[w["code"] for w in result["warnings"]]}


def resume(path, seal):
    if not path.exists():
        return {}
    out = {}
    for line in path.read_text().splitlines():
        row = json.loads(line)
        require(row["seal"] == seal and row["index"] not in out)
        out[row["index"]] = row
    return out
