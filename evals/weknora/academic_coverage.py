"""Read-only reachability of current STL graph and published Wiki in a frozen replay."""
from collections import Counter
import json
import time

from library_audit import check_pressure, append
from sealed_replay import sealed


def coverage(base, saved, dest):
    from django.db import connection
    from catalog import models as m
    from catalog.services.discovery_projection import active_generation, current_scopes
    from catalog.services.discovery_sources import source_queryset
    from catalog.services.semantic_search import viewer_access_statuses
    from catalog.services.retrieval.knowledge_graph import recall
    from catalog.services.retrieval.locators import current_source_locators
    from catalog.services.retrieval.weknora import require

    with connection.cursor() as cursor:
        cursor.execute("SHOW transaction_read_only")
        require(cursor.fetchone()[0] == "on")
    access = viewer_access_statuses(authenticated=True)
    generation = active_generation()
    questions, stamp = sealed(base, "questions")
    replay = {r["key"]:r for r in map(json.loads,saved.read_text().splitlines())}
    require(set(replay) == {q["key"] for q in questions["questions"]})
    check_pressure()
    revisions = source_queryset("edition", access).values("active_catalog_revision__document_revision_id")
    statements = m.Assertion.objects.filter(status="published")
    linked = statements.filter(sources__document_revision_id__in=revisions,
        evidence__anchor__document_revision_id__in=revisions).distinct()
    claims = m.DerivedClaim.objects.filter(document_revision_id__in=revisions,status="active")
    inventory = dict(published=statements.count(), with_scope_source_and_anchor=linked.count(),
        active_claims=claims.count(), active_not_shadow=claims.filter(shadow=False).count(),
        published_pages=m.KnowledgePage.objects.filter(status="published").count())
    done = {}
    if dest.exists():
        for r in map(json.loads,dest.read_text().splitlines()):
            require(r["inventory"] == inventory and r["key"] not in done and r["config"] == replay[r["key"]]["config"])
            done[r["key"]] = r["counts"]
    for q in questions["questions"]:
        record = replay[q["key"]]
        cfg = record["config"]
        require(cfg["questions"] == stamp and cfg["generation"] == str(generation.pk)
                and cfg["channel"] == "stl-saved-rrf")
        if q["key"] in done:
            continue
        check_pressure()
        require(generation == active_generation())
        scopes = current_scopes("passages",access)
        items = record["hits"][:8]
        locations = current_source_locators([{"anchor_id":h["anchor"]} for h in items], access)
        seeds = []
        for hit in items:
            live = locations[hit["anchor"]]
            require(live["document_revision_id"] == hit["revision"] and live["edition_id"] == hit["edition"])
            for s in live["segments"]:
                seeds.append(dict(document_revision_id=live["document_revision_id"],
                    pdf_page=s["page_number"],start_offset=s["start"],end_offset=s["end"]))
        refs, info = recall(q["text"],seeds,access,generation=generation,scopes=scopes,filters={})
        result = dict(queries=1, input_seeds=min(8,len(seeds)), raw_seeds=info["raw_seeds"],
            entity_seeds=info["entity_seeds"], assertions=info["assertions"],
            scanned_pages=info["wiki"]["pages_scanned"], candidates=len(refs),
            queries_with_candidates=int(bool(refs)), truncated=int(info["truncated"] or info["wiki"]["truncated"]))
        done[q["key"]] = result
        append(dest, dict(key=q["key"],config=cfg,counts=result,inventory=inventory))
        time.sleep(.15)
    total = Counter()
    for result in done.values():
        total.update(result)
    return dict(inventory=inventory, recall=total)
