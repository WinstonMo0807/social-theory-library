"""Compare two retrieval families in a disposable, read-only, single-process trial.

No query or target text is stored. Replay only validated IDs from the same public
edition and model generation. Never import the replay hook in the server.
"""
import time
from unittest.mock import patch

from django.conf import settings
from django.db import connection
from django.test import override_settings

from catalog.services import discovery_inference as inference, discovery_projection as projection
from catalog.services import discovery_sessions as sessions
from catalog.services.retrieval.search import retrieve_channel
from catalog.services.retrieval.weknora import require
import edition_probe as ep

COLUMNS = ("sparse", "contextual", "dense")
# First letter is lexical (including STL context fields), second is vector.
# WW already exists from the earlier sealed trial; never recompute that route.
ARMS = ("SS100", "SS", "SW", "WS")


def pinned(generation, scopes, book):
    with connection.cursor() as cursor:
        cursor.execute("SHOW transaction_read_only")
        require(cursor.fetchone()[0] == "on")
    sources, _ = ep.prepare(generation, scopes, book)
    assets = {ref.asset for ref, text in sources.values()}
    require(len(assets) == 1 and sources)
    filters = {"_asset_id":assets.pop()}
    require(set(projection.current_scopes("passages", ["public"], filters)) == set(scopes))
    return sources, filters


def local_recall(query, generation, scopes, sources, filters, limit, vector, normalized, check):
    """Normal discovery_candidates, with the normalized input and query vector in memory."""
    check()
    identity = generation.config_snapshot["embedding_artifact"]
    ctx = dict(generation=generation, verify_generation_index=True,
               normalized={(str(generation.pk),query):normalized},
               vectors={(identity, generation.dimensions,query):vector})
    require(limit in (20,100) and not getattr(settings,"STL_WEKNORA_RECALL",None))
    start = time.monotonic()
    with patch.object(projection, "embed_texts", side_effect=AssertionError("duplicate embedding")), \
         patch.object(projection, "normalize_texts", side_effect=AssertionError("duplicate normalization")):
        raw = projection.discovery_candidates(query, "passages", filters, ["public"],
                                              limit=limit, request_context=ctx)
    ms = round((time.monotonic()-start)*1000,2)
    check()
    require(raw["index_uid"] == generation.uid and raw["version"] == str(generation.pk)
            and set(ctx["passage_scopes"]) == set(scopes))
    warnings = [w["code"] for w in raw["warnings"]]
    result = dict(limit=limit, ms=ms, warnings=warnings)
    for field in COLUMNS:
        ids = []
        for ref in raw[field]:
            key = ref["id"]
            require(key in sources and ref["source_revision"] == sources[key][0].source_revision)
            ids.append(key)
        require(len(ids) == len(set(ids)) <= limit)
        result[field] = ids
    return result


def combine(arm, local, standard, sources):
    require(arm in ARMS and local["limit"] == (100 if arm == "SS100" else 20))
    require(not local["warnings"])
    branches = {key:local[key] for key in COLUMNS}
    if arm == "SW":
        branches["dense"] = standard["vector"][:20]
    elif arm == "WS":
        branches.update(sparse=standard["patched"][:20], contextual=[])
    for ids in branches.values():
        require(len(ids) == len(set(ids)) <= local["limit"] and set(ids) <= sources.keys())
    return branches


def run_arm(query, generation, scopes, sources, filters, branches, check, *, request_limit):
    """Replace only the family responses. Exercise validation, fusion, reranking and display order."""
    measure = {}
    rerank = sessions._rerank
    infer = inference.rerank

    def replay(text, channel, where, access, *, limit, expanded, request_context):
        require(text == query and channel == "passages" and access == ["public"] and where == filters
                and not expanded and request_context["generation"] == generation and "loaded" not in measure)
        require(set(projection.current_scopes(channel,access,where)) == set(scopes)
                and generation == projection.active_generation())
        request_context["passage_scopes"] = list(scopes)
        measure["loaded"] = True
        refs = {field:[dict(id=k,source_revision=sources[k][0].source_revision) for k in ids]
                for field,ids in branches.items()}
        return dict(**refs, version=str(generation.pk), index_uid="local-evaluation",
                    reranker_artifact=generation.config_snapshot["reranker_artifact"])

    def count_windows(*args, **kwargs):
        check()
        require("windows" not in measure and kwargs["window_budget"] <= 32)
        reply = infer(*args, **kwargs)
        check()
        measure.update(windows=reply["windows_executed"], clipped=bool(reply.get("query_truncated"))
                       or any(r.get("truncated") for r in reply["results"]))
        return reply

    def observe(text, candidates, limit, artifact, **kwargs):
        require(text == query and 0 < limit <= 32 and "pre" not in measure)
        ids = [r["id"] for r in candidates[:limit]]
        require(len(ids) == len(set(ids)) and set(ids) <= sources.keys())
        for r in candidates[:limit]:
            src, body = sources[r["id"]]
            require(r["text"] == body and r["source_revision"] == src.source_revision)
        measure["pre"] = ids
        start = time.monotonic()
        ranked, warnings = rerank(text, candidates, limit, artifact, **kwargs)
        measure["model_ms"] = round((time.monotonic()-start)*1000,2)
        measure["scored"] = sum(bool(r.get("_rerank_scored")) for r in ranked)
        measure["ranked"] = [r["id"] for r in ranked[:limit]]
        return ranked, warnings

    check()
    start = time.monotonic()
    with override_settings(CACHES={"default":{"BACKEND":"django.core.cache.backends.locmem.LocMemCache"}}), \
         patch.object(projection, "discovery_candidates", replay), \
         patch.object(sessions, "_rerank", observe), patch.object(inference, "rerank", count_windows):
        result = retrieve_channel(query,"passages",filters,["public"],limit=request_limit,
            request_context={"generation":generation, "phase_rerank_limit":32})
    measure["ms"] = round((time.monotonic()-start)*1000,2)
    check()
    require(not result["canceled"] and result["index_uid"] == "local-evaluation")
    ep.validate_refs(result["rows"], sources)
    data = result["retrieval"]
    info = data["inference"]
    codes = [w["code"] for w in result["warnings"]]
    ok = (info["calls"] == 1 and not info["unavailable"] and measure.get("scored",0)>0
          and set(codes) <= {"rerank_windowed"} and 0 < measure.get("windows",0) <= 32)
    return dict(**measure, ids=[r["id"] for r in result["rows"][:20]],
                warnings=codes, status="ok" if ok else "degraded", calls=info["calls"],
                auxiliary=data["auxiliary_evidence"],
                sections=data["representation"]["observed_section_passages"])
