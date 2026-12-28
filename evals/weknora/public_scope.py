"""Single-process test of explicit request scope on the local baseline, with no login."""
from collections import Counter
import json
from unittest.mock import patch
from urllib.parse import urlsplit

from library_audit import check_pressure


def run():
    from django.conf import settings
    from django.db import connection
    from django.db.models import Count
    from catalog.services import discovery_projection as dp
    from catalog.discovery_index_models import DiscoveryDocument
    from catalog.services.discovery_sources import edition_scope_records
    from catalog.services.retrieval.locators import attach_locators, current_source_locators
    from catalog.services.retrieval.weknora import require
    from catalog.services.retrieval.coverage import SCOPE_PREFILTER_LIMIT

    require(urlsplit(settings.MEILISEARCH_URL).hostname in ("127.0.0.1", "::1", "localhost"))
    with connection.cursor() as cur:
        cur.execute("SHOW transaction_read_only")
        require(cur.fetchone()[0] == "on")
    generation = dp.active_generation()
    live = {str(k):s for k, _, s in edition_scope_records(["public"])}
    require(2 <= len(live) <= SCOPE_PREFILTER_LIMIT)
    docs = DiscoveryDocument.objects.filter(channel="passages", generation=generation, access_status="public",
        scope_token__in=live.values(), keyword_ready=True)
    groups = list(docs.values("edition_id", "edition__work_id", "document_revision__asset_id")
                  .annotate(n=Count("pk")).order_by("n", "edition_id"))
    pair = groups[:2]
    works = [str(r["edition__work_id"]) for r in pair]
    ids = [str(r["edition_id"]) for r in pair]
    require(len(set(works)) == 2 and sum(str(g["edition__work_id"]) in works for g in groups) == 2)
    raw = dp.meili
    output = {}
    for i, row in enumerate(pair):
        check_pressure()
        examples = docs.filter(edition_id=row["edition_id"]).order_by("pk").values_list("text", flat=True)[:20]
        queries = [t[5:23] for t in examples if len(t) >= 40 and len(t[5:23].strip()) >= 12][:2]
        require(len(queries) == 2)
        for name, permitted, options in (
            ("asset", {ids[i]}, {"_asset_id":str(row["document_revision__asset_id"])}),
            ("pair", set(ids), {"work_ids":works}),
            ("excluded", {ids[1-i]}, {"work_ids":works, "_excluded_edition_ids":[ids[i]]}),
            ("all_public", set(live), {})):
            counts = output.setdefault(name, Counter())
            def observe(method, path, payload=None, **kwargs):
                if path.endswith("/search"):
                    parts = [v for v in payload["filter"] if v.startswith("scope_token IN ")]
                    require(len(parts) == 1 and set(json.loads(parts[0].split(" IN ")[1])) == {
                        live[key] for key in permitted})
                    require('access_status IN ["public"]' in payload["filter"])
                    counts["prefilter"] += 1
                return raw(method, path, payload, **kwargs)
            for query in queries:
                check_pressure()
                with patch.object(dp, "meili", observe):
                    resp = dp.discovery_candidates(query, "passages", dict(options,_keyword_only=True,_baseline=True),
                        ["public"], limit=20, request_context={"verify_generation_index":True})
                require(resp["version"] == str(generation.pk) and resp["index_uid"] == generation.uid
                        and not resp["warnings"] and not resp["dense"] and not resp["contextual"])
                counts["queries"] += 1
                hits = attach_locators(resp["sparse"])
                locs = current_source_locators(hits, ["public"])
                for hit in hits:
                    loc = locs[hit["anchor_id"]]
                    require(loc["edition_id"] in permitted and hit["text"] == loc["exact"])
                    counts["verified_hits"] += 1
                counts["query_with_origin"] += int(any(l["edition_id"]==ids[i] for l in locs.values()))
                counts["query_with_literal"] += int(any(query in l["exact"] for l in locs.values()))
            require(counts["queries"] == counts["prefilter"])
    return output
