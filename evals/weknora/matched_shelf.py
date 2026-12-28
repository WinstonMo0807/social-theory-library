"""Read-only, single-process test of two retrieval families against one live edition snapshot.

Never import this harness from a request handler. No publication, model changes or stored bodies.
The Standard repository receives explicit edition IDs, never a post-filtered global query.
"""
from time import monotonic
from unittest.mock import patch
from urllib.parse import urlsplit

from django.conf import settings
from django.test import override_settings

from catalog import models
from catalog.services import discovery_projection as dp, discovery_sessions as sessions
from catalog.services.retrieval.search import retrieve_channel
from catalog.services.retrieval.weknora import require
from research_tasks import check_scope, locations, address


def covers(ref, target):
    return ref["edition"] == target["edition"] and any(
        p["page_number"] == target["page"] and p["start"] <= target["start"]
        and p["end"] >= target["end"] > target["start"] for p in ref["segments"])


def rank(ids, target, refs):
    for i, key in enumerate(ids, 1):
        if ("doc" in target and key == target["doc"]) or (
                "doc" not in target and covers(refs[key], target)):
            return i
    return None


def verified(generation, ids, statuses, allowed, guard):
    refs = {}
    wanted = list(dict.fromkeys(ids))
    for i in range(0, len(wanted), 64):
        guard()
        batch = wanted[i:i+64]
        matches = models.DiscoveryDocument.objects.filter(
            pk__in=batch, generation=generation, channel="passages", source_type="edition",
            access_status__in=statuses, scope_token__in=[v["scope"] for v in allowed.values()],
            vector_ready=True, keyword_ready=True).values_list("pk", "source_revision")
        rows = dp.validate_discovery_results("passages", [
            dict(id=str(pk), source_revision=rev) for pk, rev in matches], statuses)
        for row, loc in locations(rows, statuses, allowed):
            refs[row["id"]] = address(loc)
        require(set(batch) <= refs.keys())
    return refs


def compare(query, generation, items, statuses, request, guard, *, single=None, vector=None, reverse=False):
    require(query and not getattr(settings, "STL_WEKNORA_RECALL", None))
    check_scope(generation, statuses, items)
    allowed = {v["edition"]:v for v in items if single is None or v["edition"] == single}
    require(allowed and len(allowed) == (1 if single else len(items)))
    scopes = {v["scope"] for v in allowed.values()}
    filters = {"_asset_id":allowed[single]["asset"]} if single else {}
    ctx = dict(generation=generation, verify_generation_index=True)
    if vector is None:
        filters.update(_baseline=True, _keyword_only=True)
    else:
        require(len(vector) == generation.dimensions == 384 and
                urlsplit(settings.DISCOVERY_INFERENCE_URL).hostname in ("127.0.0.1","localhost","::1"))
        ctx["vectors"] = {(generation.config_snapshot["embedding_artifact"], 384, query):vector}
    require(set(dp.current_scopes("passages", statuses, filters)) == scopes)
    ids, times, warnings = {}, {}, {}
    first = {}

    def standard():
        guard()
        start = monotonic()
        raw = request(Op="search", Query=query, Allowed=sorted(allowed), Vector=vector)
        times["go_ms"] = round((monotonic()-start)*1000, 2)
        times["repository_us"] = raw["us"]
        ids.update(raw["ids"])
        for branch in raw["ids"].values():
            require(len(branch) == len(set(branch)))
        guard()

    def stl():
        guard()
        start = monotonic()
        first.update(dp.discovery_candidates(query,"passages",filters,statuses,limit=100,request_context=ctx))
        times["discovery_ms"] = round((monotonic()-start)*1000, 2)
        require(set(ctx["passage_scopes"]) == scopes and first["version"] == str(generation.pk)
                and first["index_uid"] == generation.uid)
        for branch in ("sparse","dense","contextual"):
            ids["s_"+branch] = [r["id"] for r in first.get(branch, [])]
        warnings["s"] = [w["code"] for w in first.get("warnings", [])]
        guard()

    for fn in ([standard, stl] if reverse else [stl, standard]):
        fn()
    if single is not None and vector is None:
        from catalog.services.retrieval.exact_reading import literal
        guard()
        start = monotonic()
        result = literal(query, {single:allowed[single]["revision"]}, statuses, limit=20)
        times["literal_ms"] = round((monotonic()-start)*1000, 2)
        require(not result["rejected"])
        warnings["literal"] = ["truncated"] if result["truncated"] else []
        ids["exact"] = [r["id"] for r in result["rows"]]
    refs = verified(generation, [k for branch in ids.values() for k in branch], statuses, allowed, guard)
    if vector is not None:
        require(ids["dense"] and ids["s_dense"])
        for mode in (["W","S"] if reverse else ["S","W"]):
            guard()
            out = ranked(query, generation, filters, statuses, scopes, allowed, refs,
                         first if mode == "S" else None, ids, guard)
            times[mode] = out["ms"]
            ids[mode+"_pool"] = out["pool"]
            ids[mode] = out["top"]
            warnings[mode] = out["warnings"]
            refs.update(out["refs"])
    check_scope(generation, statuses, items)
    return dict(ids=ids, times=times, warnings=warnings, refs=refs)


def ranked(query, generation, filters, statuses, scopes, allowed, refs, first, ids, guard):
    """Replay unfused lexical and dense lists, never the already fused upstream order."""
    ranker = sessions._rerank
    pool, loaded = [], []

    def recall(text, channel, where, access, *, limit, expanded, request_context):
        require(not loaded and text == query and channel == "passages" and access == statuses
                and not expanded and where == filters and limit == 100)
        require(set(dp.current_scopes(channel, access, where)) == scopes and dp.active_generation() == generation)
        request_context["passage_scopes"] = sorted(scopes)
        loaded.append(True)
        if first is not None:
            return first

        def branch(name):
            return [dict(id=k, source_revision=allowed[refs[k]["edition"]]["revision"]) for k in ids[name]]
        return dict(sparse=branch("patched"), dense=branch("dense"), contextual=[],
                    version=str(generation.pk), index_uid="weknora:isolated-engine",
                    reranker_artifact=generation.config_snapshot["reranker_artifact"])

    def observe(text, rows, limit, *args, **kwargs):
        guard()
        require(text == query and not pool and 0 < limit <= 32)
        pool.extend(r["id"] for r in rows[:limit])
        require(len(pool) == len(set(pool)))
        return ranker(text, rows, limit, *args, **kwargs)

    start = monotonic()
    with override_settings(MAC_KNOWLEDGE_AUXILIARY_ENABLED=False,
            CACHES={"default":{"BACKEND":"django.core.cache.backends.locmem.LocMemCache"}}), \
         patch.object(dp, "discovery_candidates", recall), patch.object(sessions, "_rerank", observe):
        result = retrieve_channel(query, "passages", filters, statuses, limit=100,
                                  request_context={"generation":generation,"phase_rerank_limit":32})
    ms = round(1000*(monotonic()-start), 2)
    guard()
    call = result["retrieval"]["inference"]
    require(loaded and pool and not result["canceled"] and call["calls"] == 1 and not call["unavailable"])
    top = [r["id"] for r in result["rows"][:20]]
    extra = verified(generation, [k for k in pool + top if k not in refs], statuses, allowed, guard)
    return dict(ms=ms, top=top, pool=pool, refs=extra, warnings=[w["code"] for w in result["warnings"]])

