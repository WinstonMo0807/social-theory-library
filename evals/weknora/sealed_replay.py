"""Hold target locations back until all queries are complete. No text or gold sent to a model."""
from collections import Counter
from hashlib import sha256
import json
import math
import sqlite3
import time
from urllib.parse import urlsplit

from library_audit import append, check_pressure


def sealed(base, name):
    payload = (base / (name + ".json")).read_bytes()
    seal = json.loads((base / "seal.json").read_bytes())
    if sha256(payload).hexdigest() != seal[name]:
        raise ValueError("question seal changed")
    return json.loads(payload), seal[name]


def replay(base, dest, generation, *, limit=20, cached=None):
    from django.conf import settings
    from django.db import connection
    from catalog.services.discovery_projection import active_generation, discovery_candidates
    from catalog.services.retrieval.locators import attach_locators, current_source_locators
    from catalog.services.semantic_search import viewer_access_statuses

    if urlsplit(settings.MEILISEARCH_URL).hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("not a local index")
    with connection.cursor() as cursor:
        cursor.execute("SHOW transaction_read_only")
        if cursor.fetchone()[0] != "on":
            raise RuntimeError("read-only database required")
    access = viewer_access_statuses(authenticated=True)
    questions, stamp = sealed(base, "questions")
    fixed = {"generation": str(generation.pk), "questions": stamp, "limit": limit,
             "channel": "stl-original-keyword"}
    if cached is not None:
        fixed.update(channel="stl-archival-vectors", vectors=sha256(cached.read_bytes()).hexdigest())
        vectors = json.loads(cached.read_bytes())
        if set(vectors) != {q["key"] for q in questions["questions"]}:
            raise ValueError("different question set")
        plan = sealed(base, "plan5")[0]["inputs"]
        for file in ("stlrun.py", "trial_common.py", "vectors_new.py"):
            if sha256((base/file).read_bytes()).hexdigest() != plan[file]:
                raise ValueError("archival runner changed")
        snapshot = json.loads((base.parent/"lab/snapshot.json").read_bytes())
        if (str(generation.pk), generation.uid, generation.dimensions) != (
                snapshot["generation"], snapshot["uid"], 384):
            raise ValueError("incompatible archived index")
    done = {}
    if dest.exists():
        for r in map(json.loads, dest.read_text().splitlines()):
            if r["config"] != fixed or r["key"] in done:
                raise ValueError("incompatible checkpoint")
            done[r["key"]] = r
    for q in questions["questions"]:
        if q["key"] in done:
            continue
        check_pressure()
        if generation != active_generation():
            raise RuntimeError("active generation changed")
        start = time.monotonic()
        if cached is None:
            result = discovery_candidates(q["text"], "passages", {"_baseline": True, "_keyword_only": True},
                access, limit=limit, request_context={"verify_generation_index":True})
        else:
            from catalog.services.discovery_projection import (
                current_scopes, meili, validate_discovery_results, verify_generation_index)
            verify_generation_index(generation)
            vector = vectors[q["key"]]["vector"]
            if len(vector) != 384 or not .995 < sum(v*v for v in vector) < 1.005:
                raise ValueError("invalid vector")
            scopes = current_scopes("passages", access)
            if not scopes:
                raise ValueError("no allowed scope")
            response = meili("POST",f"/indexes/{generation.uid}/search",{
                "q":"", "limit":limit, "vector":vector, "hybrid":{"embedder":"discovery","semanticRatio":1.0},
                "attributesToRetrieve":["id","source_revision"], "filter":['channel = "passages"',
                    "access_status IN "+json.dumps(access),"scope_token IN "+json.dumps(scopes)]})
            rows = validate_discovery_results("passages",response["hits"],access)
            if len(rows) != len(response["hits"]):
                raise ValueError("rejected source")
            result = dict(version=str(generation.pk), index_uid=generation.uid, sparse=rows,warnings=[])
        if result["version"] != str(generation.pk) or result["index_uid"] != generation.uid:
            raise ValueError("wrong index")
        rows = attach_locators(result["sparse"])
        locations = current_source_locators(rows, access)
        hits = []
        for row in rows:
            loc = locations.get(row.get("anchor_id"))
            if loc is None or loc["exact"] != row["text"]:
                raise ValueError("uncitable row")
            hits.append(dict(edition=loc["edition_id"], asset=loc["asset_id"],
               revision=loc["document_revision_id"], anchor=loc["anchor_id"],
               segments=[[s["page_number"], s["start"], s["end"]] for s in loc["segments"]]))
        append(dest, dict(config=fixed, key=q["key"], hits=hits,
                         warnings=[v["code"] for v in result["warnings"]],
                         ms=round((time.monotonic()-start)*1000, 1)))
        time.sleep(.2)


def covers(hit, target, strict):
    edition, number, start, end = target
    if edition != hit["edition"] or end <= start:
        return False
    for page, a, b in hit["segments"]:
        if number != page:
            continue
        if strict and a <= start and b >= end:
            return True
        if not strict and 2 * (min(b, end) - max(a, start)) >= end-start:
            return True
    return False


def summarize(ranks):
    n = len(ranks)
    return {"targets": n, "first": ranks.count(1), "top3": sum(0 < v <= 3 for v in ranks),
            "top10": sum(0 < v <= 10 for v in ranks), "top20": sum(0 < v <= 20 for v in ranks),
            "target_ndcg10": round(sum(1/math.log2(v+1) for v in ranks if 0 < v <= 10)/n, 4) if n else None}


def score(base, dest, db_path):
    from catalog.models import RevisionPage
    from catalog.services.discovery_sources import source_queryset
    from catalog.services.semantic_search import viewer_access_statuses
    from catalog.services.knowledge_sources import digest
    from catalog.services.discovery_projection import active_generation
    import statistics

    questions, stamp = sealed(base, "questions")
    records = list(map(json.loads, dest.read_text().splitlines()))
    actual = {r["key"]: r for r in records}
    if (len(records) != len(actual) or len(records) != len(questions["questions"])
            or set(actual) != {r["key"] for r in questions["questions"]}):
        raise RuntimeError("incomplete replay")
    current_generation = str(active_generation().pk)
    if any(r["config"]["questions"] != stamp or r["config"]["generation"] != current_generation
           for r in records):
        raise ValueError("changed index or questions")
    gold, _ = sealed(base, "sealed-key")
    if set(gold) != set(actual):
        raise ValueError("sealed keys changed")
    access = viewer_access_statuses(authenticated=True)
    live = {str(row.pk): row.active_catalog_revision for row in source_queryset("edition", access)
            .select_related("active_catalog_revision__reader_asset","active_catalog_revision__document_revision")}
    old = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    stats = {}
    try:
        for kind in ("low","spoken","low+spoken","linked","cross","literal","absent"):
            ranks, exact, bad, traces, both, warnings = [], [], Counter(), [], 0, Counter()
            for k, meta in gold.items():
                if meta["typ"] not in kind.split("+"):
                    continue
                check_pressure()
                record = actual[k]
                traces.append(record["ms"])
                warnings.update(record["warnings"])
                per_query = []
                for t in meta["targets"]:
                    edition, page, start, end = t
                    snapshot = old.execute("SELECT asset,rev,filehash,txthash FROM book WHERE ed=?",(edition,)).fetchone()
                    prior = old.execute("SELECT txt FROM pg WHERE ed=? AND p=?",(edition,page)).fetchone()
                    active = live.get(edition)
                    if not active or snapshot is None or not prior:
                        bad["unavailable"] += 1
                        continue
                    asset, rev = active.reader_asset, active.document_revision
                    if snapshot != (str(asset.pk),str(rev.pk),asset.sha256,rev.text_checksum):
                        bad["revision"] += 1
                        continue
                    pg = RevisionPage.objects.filter(document_revision=rev, page_number=page).values(
                        "text","content_hash").first()
                    if not pg or pg["text"] != prior[0] or pg["content_hash"] != digest(pg["text"]) or not (
                            0 <= start < end <= len(pg["text"])):
                        bad["page"] += 1
                        continue
                    def rank(strict):
                        return next((i for i, h in enumerate(record["hits"],1)
                            if h["asset"] == str(asset.pk) and h["revision"] == str(rev.pk)
                            and covers(h,t,strict)),0)
                    per_query.append(rank(meta["typ"]=="literal"))
                    exact.append(rank(True))
                ranks.extend(per_query)
                both += int(len(per_query)==len(meta["targets"])==2 and all(0<v<=10 for v in per_query))
            stats[kind] = dict(n=len(traces), unverified=dict(bad), ranks=summarize(ranks),
                complete=summarize(exact), both10=both, warnings=dict(warnings),
                p50=round(statistics.median(traces),1) if None not in traces else None,
                p95=sorted(traces)[math.ceil(len(traces)*.95)-1] if None not in traces else None)
    finally:
        old.close()
    return stats


def fuse_replays(sparse, dense, dest):
    """Rerun the existing two-family fusion on saved top-20 lists with live evidence keys.

    Timings are deliberately omitted. Each input already incurred separate checks.
    """
    from catalog.services.retrieval.locators import current_source_locators
    from catalog.services.retrieval.ranking import fuse
    from catalog.services.semantic_search import viewer_access_statuses

    access = viewer_access_statuses(authenticated=True)
    def load(path, channel):
        rows = list(map(json.loads, path.read_text().splitlines()))
        if not rows or any(r["config"] != rows[0]["config"] for r in rows):
            raise ValueError("mixed runs")
        if rows[0]["config"]["channel"] != channel or len({r["key"] for r in rows}) != len(rows):
            raise ValueError("bad channel")
        return {r["key"]:r for r in rows}
    left = load(sparse, "stl-original-keyword")
    right = load(dense, "stl-archival-vectors")
    if left.keys() != right.keys():
        raise ValueError("different queries")
    tag = sha256(sparse.read_bytes()+dense.read_bytes()).hexdigest()
    done = {}
    if dest.exists():
        for r in map(json.loads, dest.read_text().splitlines()):
            if r["config"]["inputs"] != tag or r["key"] in done:
                raise ValueError("incompatible resume")
            done[r["key"]] = r
    for key, a in left.items():
        check_pressure()
        if key in done:
            continue
        b = right[key]
        config = dict(a["config"], channel="stl-saved-rrf", inputs=tag)
        if any(a["config"][k] != b["config"][k] for k in ("questions","generation","limit")):
            raise ValueError("different configuration")
        anchors = {r["anchor"] for r in a["hits"] + b["hits"]}
        live = current_source_locators([{"anchor_id":k} for k in anchors], access) if anchors else {}
        def hydrate(hit):
            match = live[hit["anchor"]]
            if (match["asset_id"] != hit["asset"] or match["edition_id"] != hit["edition"]
                    or match["document_revision_id"] != hit["revision"] or hit["segments"] != [
                        [s["page_number"],s["start"],s["end"]] for s in match["segments"]]):
                raise ValueError("evidence changed")
            return {"locator":match, "saved":hit}
        ranked = fuse(list(map(hydrate,a["hits"])), list(map(hydrate,b["hits"])))
        append(dest, dict(config=config, key=key, hits=[r["saved"] for r in ranked[:config["limit"]]],
                          warnings=a["warnings"] + b["warnings"], ms=None))
