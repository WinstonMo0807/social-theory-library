"""Standard v0.9.1. Private ID-only checkpoints. No credentials or target IDs in queries."""
import json
import os
import subprocess
import time

import edition_probe as ep
from catalog.services.discovery_projection import active_generation, meili
from catalog.services.retrieval.weknora import manual_projection, require
from library_audit import append
from sealed_replay import sealed


def questions(base, probes):
    payload, stamp = sealed(base, "questions")
    queries = {q["key"]: q["text"] for q in payload["questions"]}
    require(len(queries) == len(payload["questions"]) and all(queries.values()))
    for i, (_, text) in enumerate(probes):
        key = f"known-{i}"
        require(key not in queries)
        queries[key] = text
    return queries, stamp


def current(path, stamp):
    rows = {}
    if path.exists():
        for line in path.read_text().splitlines():
            row = json.loads(line)
            key = row["key"], row["route"]
            require(row["stamp"] == stamp and key not in rows)
            rows[key] = row
    return rows


def collect(client, generation, scopes, receipt, queries, vectors, path, stamp, guard, *, routes):
    """Gather without the locator key. Document IDs are fixed before every search."""
    sources, bindings = ep.prepare(generation, scopes, receipt)
    require(len(bindings) <= 1000 and (client is None or client.kb == receipt["kb"]))
    done = current(path, stamp)
    endpoint = f"knowledge-bases/{receipt['kb']}/hybrid-search"
    ids = sorted(bindings)
    for i, (key, query) in enumerate(queries.items()):
        for route in routes:
            if (key, route) in done:
                continue
            guard()
            require(active_generation() == generation)
            if i % 4 == 0:
                require(ep.prepare(generation, scopes, receipt)[0] == sources)
            start = time.monotonic()
            if route == "meili":
                response = meili("POST", f"/indexes/{generation.uid}/search", dict(q=query, limit=20,
                    attributesToSearchOn=["normalized_text"], attributesToRetrieve=["id", "source_revision"],
                    filter=['channel = "passages"', 'access_status = "public"',
                            "scope_token IN " + json.dumps(scopes)]))
                refs = response["hits"]
            else:
                require(route in {"native", "native_mix", "pool", "vector"})
                params = dict(query_text=query, knowledge_ids=ids, match_count={
                    "pool": 500, "vector": 100}.get(route, 20))
                if route in {"native", "pool"}:
                    params["disable_vector_match"] = True
                else:
                    params["query_embedding"] = vectors[key]
                    if route == "vector":
                        params["disable_keywords_match"] = True
                response = client.request("POST", endpoint, json=params)
                refs = ep.wk_results(response, bindings)
                require(refs is None or len(refs) <= params["match_count"])
            ms = round(1000 * (time.monotonic()-start), 2)
            status = "null" if refs is None else ("empty" if not refs else "ok")
            refs = refs or []
            # The raw route has a hard cap of 500. A full window is inconclusive.
            if route == "pool" and len(refs) == 500:
                status = "capped"
            require(len(refs) == len({r["id"] for r in refs}))
            for j in range(0, len(refs), 60):
                guard()
                ep.validate_refs(refs[j:j+60], sources)
            append(path, dict(stamp=stamp, key=key, route=route, status=status,
                              ids=[str(r["id"]) for r in refs], ms=ms))
            time.sleep(.18)
    require(ep.prepare(generation, scopes, receipt)[0] == sources)


def replay(base, exe, dictionary, generation, scopes, receipt, queries, stamp, guard, *, include_title=True):
    """Replay only validated hits, using an offline Go test process with no account context."""
    sources, bindings = ep.prepare(generation, scopes, receipt)
    rows = current(base/"online.jsonl", stamp)
    path = base/"replay.jsonl"
    done = current(path, stamp)
    require(all(r.get("include_title", False) == include_title for r in done.values()))

    def indexed_content(k):
        # v0.9.1 knowledge_index_content.go, flat manual documents. The title
        # comes from the pinned importer and was checked in both inventories.
        body = manual_projection(sources[k][1])[0]
        return "STL-" + k + "\n" + body if include_title else body

    to_doc = {b["chunk"]: b["source"]["document"] for b in bindings.values()}
    to_chunk = {v:k for k,v in to_doc.items()}
    require(len(to_doc) == len(sources))
    guard()
    with subprocess.Popen([str(exe), "-test.run", "^TestSTLReplay$"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True, env={
                              "STL_REPLAY":"1", "JIEBA_DICT_DIR":str(dictionary), "GOMAXPROCS":"1",
                              "GOMEMLIMIT":"128MiB", "WEKNORA_LOG_FORMAT":"%msg"}) as proc:
        try:
            for key, query in queries.items():
                guard()
                pool = rows[key,"pool"]
                vec = rows[key,"vector"]
                require(pool["status"] in ("ok","empty","capped") and vec["status"] == "ok")
                require(set(rows[key,"native"]["ids"]) <= set(pool["ids"]))
                require(len(pool["ids"]) <= 500 and len(vec["ids"]) <= 100)
                require((pool["status"] == "capped") == (len(pool["ids"]) == 500))
                if all((key,r) in done for r in ("patched","patched_mix")):
                    continue
                # Never feed API-provided prose or target labels to the test executable.
                request = dict(query=query,allowed=sorted(bindings),
                    pool=[dict(chunk=to_chunk[k],content=indexed_content(k))
                          for k in pool["ids"]], vector=[to_chunk[k] for k in vec["ids"]])
                start = time.monotonic()
                print(json.dumps(request,ensure_ascii=False), file=proc.stdin, flush=True)
                out = json.loads(proc.stdout.readline())
                ms = round((time.monotonic()-start)*1000,2)
                require(set(out) == {"patched","patched_mix"})
                for route, chunks in out.items():
                    if (key,route) in done:
                        require(done[key,route]["ids"] == [to_doc[c] for c in chunks])
                        continue
                    eligible = set(pool["ids"])
                    if route == "patched_mix":
                        eligible.update(vec["ids"])
                    ids = [to_doc[c] for c in chunks]
                    require(set(ids) <= eligible and len(set(ids)) == len(ids) <= 20)
                    if route == "patched":
                        require(len(ids) == min(20,len(pool["ids"])))
                    ep.validate_refs([dict(id=k,source_revision=sources[k][0].source_revision)
                                      for k in ids],sources)
                    append(path,dict(stamp=stamp,key=key,route=route,ids=ids,
                                     status="ok" if ids else "empty", combined_replay_ms=ms, include_title=include_title))
        finally:
            proc.stdin.close()
        require(proc.wait(timeout=12) == 0)
    require(ep.prepare(generation, scopes, receipt)[0] == sources)


def rank(ids, targets):
    require(targets and len(ids) == len(set(ids)))
    return next((i for i,k in enumerate(ids,1) if k in targets), 0)


def diagnose(native, pool, chunk, targets):
    """Only infer a stage when the observed ID order and the two windows justify it."""
    require(set(native) <= set(pool) and len(native) <= 20 and len(pool) <= 500)
    if rank(native,targets):
        return "returned"
    if not rank(pool,targets):
        return "absent_at_cap" if len(pool) == 500 else "absent_in_wide_response"
    if any(sorted(rows,key=chunk.get) != rows for rows in (native,pool)):
        return "unresolved_order"
    if len(pool) <= 100 and native == pool[:20]:
        return "id_tie_within_window"
    if len(native) == 20 and any(chunk[k] < chunk[native[-1]] for k in targets if k in pool):
        return "missing_before_final_sort"
    return "pool_or_tie"


ROUTES = ("meili","native","pool","patched","vector","native_mix","patched_mix")


def score(base, stamp, sources, receipt, probes):
    """Open target locations only after every route has a result, including true empty lists."""
    from collections import Counter
    from sealed_replay import summarize
    from statistics import median

    rows = current(base/"online.jsonl",stamp)
    replayed = current(base/"replay.jsonl",stamp)
    require(rows.keys().isdisjoint(replayed))
    rows.update(replayed)
    queries, _ = questions(base,probes)
    require(set(rows) == {(k,r) for k in queries for r in ROUTES})
    for (k,r),row in rows.items():
        require(set(row["ids"]) <= sources.keys() and len(row["ids"]) == len(set(row["ids"])))
        require(row["status"] == ("empty" if not row["ids"] else
                "capped" if r == "pool" and len(row["ids"]) == 500 else "ok"))
    gold,_ = sealed(base,"sealed-key")
    payload,_ = sealed(base,"questions")
    groups = {q["key"]:q["group"] for q in payload["questions"]}
    require(gold.keys() == groups.keys())
    for i,(target,_) in enumerate(probes):
        gold[f"known-{i}"] = [target]
        groups[f"known-{i}"] = "literal"
    require(all(t and set(t) <= sources.keys() for t in gold.values()))
    chunk = {k:v["chunk"] for k,v in receipt["bindings"].items()}
    result = {}
    for label in ("literal","spoken","topic","new","archive"):
        keys = [k for k,v in groups.items() if v==label or
                (label=="new" and v in ("spoken","topic")) or (label=="archive" and v.startswith("compass-"))]
        require(keys)
        ranks = {r:[rank(rows[k,r]["ids"][:20],gold[k]) for k in keys] for r in ROUTES}
        pairs = {}
        for a,b in (("native","patched"),("pool","patched"),("native_mix","patched_mix"),("meili","patched")):
            pairs[a+"_vs_"+b] = dict(Counter("both" if x and y else "left" if x else "right" if y else "neither"
                                            for x,y in zip(ranks[a],ranks[b],strict=True)))
        sizes = [len(rows[k,"pool"]["ids"]) for k in keys]
        result[label] = dict(n=len(keys), paths={r:summarize(v) for r,v in ranks.items()},
            paired_at_20=pairs, pool_sizes=[min(sizes),median(sizes),max(sizes)], capped=sizes.count(500),
            targets_in_pool=sum(bool(rank(rows[k,"pool"]["ids"],gold[k])) for k in keys),
            sorted_by_chunk={r:sum(rows[k,r]["ids"]==sorted(rows[k,r]["ids"],key=chunk.get)
                                   for k in keys) for r in ("native","pool")},
            failures=dict(Counter(diagnose(rows[k,"native"]["ids"],rows[k,"pool"]["ids"],
                                           chunk,gold[k]) for k in keys)))
    return result


def prepare_review(base, stamp, sources, generation):
    """Blind to retrieval route and target. Use the existing ACL-aware review resolver."""
    from review_queue import queue

    payload, digest = sealed(base, "questions")
    rows = current(base/"online.jsonl", stamp)
    rows.update(current(base/"replay.jsonl",stamp))
    runs = []
    for route in ROUTES:
        run = base / ("review-"+route+".jsonl")
        require(not run.exists())
        for q in payload["questions"]:
            hits = []
            for key in rows[q["key"],route]["ids"][:20]:
                src = sources[key][0]
                hits.append(dict(anchor=src.anchor, edition=src.edition, revision=src.revision,
                    segments=[[v["page_number"],v["start"],v["end"]] for v in src.segments]))
            append(run,dict(key=q["key"],hits=hits,
                config=dict(generation=str(generation.pk),questions=digest,limit=20)))
        runs.append(run)
    return queue(base,runs,base/"anonymous-review.json")


def wording(base, stamp, sources):
    """Post-score diagnostics only. Character pairs do not imply semantic agreement."""
    from collections import Counter
    import re

    def grams(text):
        return {run[i:i+2] for run in re.findall(r"[\u4e00-\u9fff]+",text) for i in range(len(run)-1)}

    questions,_ = sealed(base,"questions")
    gold,_ = sealed(base,"sealed-key")
    rows = current(base/"online.jsonl",stamp)
    check = current(base/"replay.jsonl",stamp)
    require(check.keys().isdisjoint(rows))
    rows.update(check)
    out = {}
    for q in questions["questions"]:
        group,key = q["group"],q["key"]
        if group not in ("spoken","topic"):
            continue
        require(len(gold[key])==1)
        src = sources[gold[key][0]][1]
        n = len(grams(src) & grams(q["text"]))
        counts = out.setdefault(group,Counter())
        counts["questions"] += 1
        counts["no_shared_pair" if n==0 else "one_pair" if n==1 else "multiple_pairs"] += 1
        for route in ("native","vector","pool","patched","patched_mix"):
            ids = rows[key,route]["ids"]
            if rank(ids,gold[key]):
                counts[route+"_in_returned_window"] += 1
            if rank(ids[:20],gold[key]) and not n:
                counts[route+"_no_shared_pair_in_20"] += 1
        if not rank(rows[key,"pool"]["ids"],gold[key]) and not n:
            counts["absent_without_shared_pair"] += 1
        if rank(rows[key,"native"]["ids"],gold[key]) and not rank(rows[key,"patched"]["ids"],gold[key]):
            counts["lost_native_hits"] += 1
            counts["lost_hits_without_shared_pair"] += int(n==0)
    return out
