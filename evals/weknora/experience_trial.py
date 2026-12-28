"""Single-process paired replay. Keep retrieval and scoring in separate processes."""
from collections import Counter
from math import ceil
import time
from unittest.mock import patch, sentinel

from django.db import connection
from django.test import override_settings
from catalog.services import discovery_sessions, discovery_inference
from catalog.services.retrieval import deep_pipeline
from catalog.services.retrieval import weknora as wk
from catalog.services.retrieval.search import retrieve_channel
from catalog.services.retrieval.weknora import require
import edition_probe as ep
import keyword_trial as tr
from sealed_replay import sealed, summarize

ARMS = ("stl", "experience")
DIAGNOSTIC = "support_only"


def run_arm(key, route, query, rows, generation, receipt, sources, bindings, guard):
    """Replace transport only. Never send the synthetic call marker to inference."""
    require(route in (*ARMS, DIAGNOSTIC, "tail", "clauses"))
    condition = route if route in ("tail", "clauses") else None
    calls = []
    stats = {}
    original = discovery_sessions._rerank
    infer = discovery_inference.rerank
    embed = discovery_inference.embed_texts

    def observe_embeddings(parts, **kwargs):
        from catalog.services.retrieval.condition_recall import split_conditions
        require(route == "clauses" and "parts" not in stats and tuple(parts) == split_conditions(query, {}))
        guard()
        reply = embed(parts, **kwargs)
        guard()
        stats.update(parts=len(parts), part_tokens=sum(reply["token_counts"]))
        return reply
    variants = deep_pipeline._query_variants

    def observe_terms(*args, **kwargs):
        from catalog.services.retrieval.experience import verified_terms

        branches, info = variants(*args, **kwargs)
        stats.update(lexicon=info["status"], equivalents=len(verified_terms(branches)))
        return branches, info

    class Recorded:
        kb = receipt["kb"]

        def search(self, text, allowed, limit, *, mode, vector=None):
            require(text == query and allowed == bindings and limit in (20, 100))
            if mode == "vector":
                stats["dense_limit"] = limit
            require(limit == 20 or (condition and mode == "vector"))
            require((mode == "vector" and vector is sentinel.recorded) or
                    (mode == "keyword" and vector is None))
            calls.append(mode)
            row = rows[key, "patched" if mode == "keyword" else "vector"]
            require(row["status"] in ("ok", "empty"))
            return [dict(id=k, source_revision=sources[k][0].source_revision)
                    for k in row["ids"][:limit]]

    def replay(text, gen, scopes, access, filters, context, limit, config):
        require(gen == generation and access == ["public"] and text == query)
        result = wk.scoped_candidates(Recorded(), receipt, text, gen, scopes, access,
                                      filters, context, limit, experience=config["experience"],
                                      condition_recall=condition)
        stats["support"] = [r["id"] for r in result.get("contextual", [])]
        return result

    def trace_inference(*args, **kwargs):
        require("windows" not in stats and kwargs["window_budget"] <= 32)
        guard()
        reply = infer(*args, **kwargs)
        stats.update(windows=reply["windows_executed"], policy=reply.get("context_policy"),
                     truncated=sum(bool(i.get("truncated")) for i in reply["results"]))
        guard()
        return reply

    def observe(text, candidates, limit, artifact, **kwargs):
        require("pre" not in stats and text == query and 0 < limit <= 32)
        stats["pre"] = [r["id"] for r in candidates[:limit]]
        ctx = kwargs.get("contexts") or []
        stats["contexts"] = len(ctx)
        stats["after_nonempty"] = sum(bool(c["after"]) for c in ctx)
        ranked, warnings = original(text, candidates, limit, artifact, **kwargs)
        stats["scored"] = sum(bool(r.get("_rerank_scored")) for r in ranked)
        return ranked, warnings

    assets = {src.asset for src, _ in sources.values()}
    require(len(assets) == 1)
    start = time.monotonic()
    with (override_settings(STL_WEKNORA_RECALL={"experience": route in ("experience", DIAGNOSTIC),
                                            "experience_context": route == "experience"},
                            CACHES={"default":{"BACKEND":"django.core.cache.backends.locmem.LocMemCache"}}),
          patch.object(wk, "query_vector", return_value=sentinel.recorded),
          patch.object(wk, "candidates", replay),
          patch.object(deep_pipeline, "_query_variants", observe_terms),
          patch.object(discovery_sessions, "_rerank", observe),
          patch.object(discovery_inference, "embed_texts", observe_embeddings),
          patch.object(discovery_inference, "rerank", trace_inference)):
        result = retrieve_channel(query, "passages", {"_asset_id": assets.pop()}, ["public"],
                                  limit=20, request_context={"generation": generation, "phase_rerank_limit": 32})
    elapsed = round(1000 * (time.monotonic() - start), 2)
    require(calls == ["keyword", "vector"] and result["index_uid"] == "weknora:" + receipt["kb"]
            and result["version"] == str(generation.pk) and not result["canceled"])
    ep.validate_refs(result["rows"], sources)
    info = result["retrieval"]["inference"]
    warnings = [w["code"] for w in result["warnings"]]
    ok = (info["calls"] == 1 + int("parts" in stats) and not info["unavailable"] and stats["scored"] > 0
          and set(warnings) <= {"rerank_windowed"} and 0 < stats.get("windows", 0) <= 32)
    return dict(key=key, route=route, ids=[r["id"] for r in result["rows"][:20]], ms=elapsed,
                warnings=warnings, inference=info, status="ok" if ok else "degraded", **stats)


def collect(base, stamp, generation, scopes, receipt, guard, checkpoint, *, batch=3, ablate=False):
    with connection.cursor() as cursor:
        cursor.execute("SHOW transaction_read_only")
        require(cursor.fetchone()[0] == "on")
    queries, _ = tr.questions(base, [])
    rows = tr.current(base/"online.jsonl", stamp)
    rows.update(tr.current(base/"replay.jsonl", stamp))
    require(set(rows) == {(k, r) for k in queries for r in tr.ROUTES})
    arms = (DIAGNOSTIC,) if ablate else ARMS
    if ablate:
        require(not generation.config_snapshot["reranker_artifact"].startswith("stl-native-"))
        prior = tr.current(base/"arms.jsonl", stamp)
        require(set(prior) == {(k, r) for k in queries for r in ARMS})
    path = base/("diagnostic.jsonl" if ablate else "arms.jsonl")
    done = tr.current(path, stamp)
    require(set(done) <= {(k, r) for k in queries for r in arms})
    for i, (key, text) in enumerate(queries.items()):
        if i % batch == 0:
            guard()
            sources, bindings = ep.prepare(generation, scopes, receipt)
        for route in (arms if i % 2 == 0 else arms[::-1]):
            if (key, route) in done:
                continue
            guard()
            result = run_arm(key, route, text, rows, generation, receipt, sources, bindings, guard)
            if ablate:
                require(not result["contexts"] and all(result[k] == prior[key,"experience"][k]
                                                      for k in ("pre", "support")))
            guard()
            tr.append(path, dict(result, stamp=stamp))
            checkpoint(i, route, result)
            time.sleep(.35)
    require(ep.prepare(generation, scopes, receipt)[0] == sources)


def checked_runs(base, stamp, sources):
    """No access to the target file until all branches finish and pass scope checks."""
    rows = {}
    queries, _ = tr.questions(base, [])
    for file, routes in (("online", {"meili", "native", "pool", "vector", "native_mix"}),
                         ("replay", {"patched", "patched_mix"}), ("arms", set(ARMS)),
                         ("diagnostic", {DIAGNOSTIC})):
        block = tr.current(base / (file + ".jsonl"), stamp)
        require(set(block) == {(k, r) for k in queries for r in routes})
        for (_, r), row in block.items():
            ids = row["ids"]
            require(len(ids) == len(set(ids)) <= {"pool": 500, "vector": 100}.get(r, 20))
            require(set(ids) <= sources.keys())
            if r in (*ARMS, DIAGNOSTIC):
                require(row["status"] in {"ok", "degraded"})
                for part in ("pre", "support"):
                    require(set(row[part]) <= sources.keys() and len(row[part]) <= 32)
            else:
                require(row["status"] == ("empty" if not ids else
                        "capped" if r == "pool" and len(ids) == 500 else "ok"))
        rows.update(block)
    return rows


def paired(left, right):
    require(len(left) == len(right) > 0)
    return dict(Counter("both" if a and b else "left" if a else "right" if b else "neither"
                        for a, b in zip(left, right, strict=True)))


def timing(values):
    ordered = sorted(values)
    return dict(n=len(ordered), p50=ordered[ceil(len(ordered)*.5)-1], p95=ordered[ceil(len(ordered)*.95)-1])


def score(base, stamp, sources):
    rows = checked_runs(base, stamp, sources)
    queries, _ = sealed(base, "questions")
    gold, _ = sealed(base, "sealed-key")
    groups = {"spoken": {}, "retained": {}}
    require(set(gold) == {q["key"] for q in queries["questions"]})
    for q in queries["questions"]:
        k, label = q["key"], q["group"]
        require(k.endswith({"spoken": "a", "retained": "b"}[label]) and gold[k] and set(gold[k]) <= sources.keys())
        groups[label][k[:-1]] = k
    require(groups["spoken"].keys() == groups["retained"].keys())
    for pair in groups["spoken"]:
        require(gold[pair+"a"] == gold[pair+"b"])
    ranks = {}
    routes = (*tr.ROUTES, *ARMS, DIAGNOSTIC)
    for label, group in groups.items():
        keys = [group[pair] for pair in sorted(group)]
        ranks[label] = {r: [tr.rank(rows[k,r]["ids"][:20], gold[k]) for k in keys] for r in routes}
        for route in ("pool", "vector"):
            ranks[label][route+"_full"] = [tr.rank(rows[k,route]["ids"], gold[k]) for k in keys]
        for route, part in (("stl", "pre"), ("experience", "pre"), ("experience", "support")):
            ranks[label][route+"_"+part] = [tr.rank(rows[k,route][part], gold[k]) for k in keys]

    result = {"groups": {}, "ms": {}, "resources": {}}
    for label, group in groups.items():
        v = ranks[label]
        result["groups"][label] = dict(
            n=len(group), paths={r:summarize(v[r]) for r in routes if r != "pool"},
            present={r:sum(map(bool, values)) for r, values in v.items() if r not in routes},
            paired={"_vs_".join((a,b)):paired(v[a], v[b]) for a,b in (
                ("native","patched"), ("stl_pre","experience_pre"), ("stl","experience"),
                ("stl", DIAGNOSTIC), (DIAGNOSTIC, "experience"),
                ("stl_pre","stl"), ("experience_pre","experience"), ("patched_mix","experience"),
                ("meili","experience"), ("vector","experience"))},
            capped=sum(rows[k,"pool"]["status"]=="capped" for k in group.values()))
    result["spoken_vs_retained"] = {r:paired(ranks["spoken"][r], ranks["retained"][r])
                                   for r in ranks["spoken"]}
    for r in routes:
        sample = [row for (_, route), row in rows.items() if route == r]
        if r not in ("patched", "patched_mix"):
            result["ms"][r] = timing([row["ms"] for row in sample])
        if r in (*ARMS, DIAGNOSTIC):
            result["resources"][r] = dict(
                counts={name:sum(row.get(name,0) for row in sample)
                        for name in ("windows","truncated","contexts","after_nonempty","scored")},
                calls=sum(row["inference"]["calls"] for row in sample),
                inference_ms=timing([row["inference"]["elapsed_ms"] for row in sample]),
                lexicon=dict(Counter(row.get("lexicon","unused") for row in sample)),
                equivalents=sum(row.get("equivalents",0) for row in sample),
                policy=dict(Counter(str(row.get("policy")) for row in sample)),
                status=dict(Counter(row["status"] for row in sample)),
                warnings=dict(Counter(w for row in sample for w in row["warnings"])))
    return result


def prepare_review(base, stamp, sources, generation):
    from review_queue import queue

    rows = checked_runs(base, stamp, sources)
    queries, digest = sealed(base, "questions")
    runs = []
    for route in (*tr.ROUTES, *ARMS, DIAGNOSTIC):
        if route == "pool":
            continue  # Diagnostic candidate set, never a reader result
        path = base / ("review-" + route + ".jsonl")
        require(not path.exists())
        for q in queries["questions"]:
            hits = []
            for key in rows[q["key"], route]["ids"][:20]:
                src = sources[key][0]
                hits.append(dict(anchor=src.anchor, edition=src.edition, revision=src.revision,
                    segments=[[v["page_number"],v["start"],v["end"]] for v in src.segments]))
            tr.append(path, dict(key=q["key"], hits=hits,
                       config=dict(generation=str(generation.pk), questions=digest, limit=20)))
        runs.append(path)
    return queue(base, runs, base/"anonymous-review.json")
