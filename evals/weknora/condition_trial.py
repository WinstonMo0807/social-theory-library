"""Local paired comparisons, fixed public edition. No access to labels during collection."""
from collections import Counter
import time
from django.db import connection
from catalog.services.retrieval.condition_recall import vectors_for_hits
from catalog.services.retrieval.weknora import require
import edition_probe as ep
import keyword_trial as tr
from experience_trial import run_arm, paired, timing
from sealed_replay import sealed, summarize

ARMS = ("stl", "tail", "clauses", "reference_stl")


def compare(generation, scopes, book, sources, queries, base, stamp, guard):
    """Offline exhaustive inner product on STL's active normalized vectors. No second ANN."""
    require(ep.prepare(generation, scopes, book)[0] == sources)
    path = base/"reference.jsonl"
    require(not path.exists())
    scores = {k:{} for k in queries}
    keys = sorted(sources)
    for start in range(0, len(keys), 80):
        guard()
        refs = [dict(id=k,source_revision=sources[k][0].source_revision) for k in keys[start:start+80]]
        batch = vectors_for_hits(generation, refs, sources)
        for q, v in queries.items():
            scores[q].update({k:sum(a*b for a,b in zip(v,vec,strict=True)) for k,vec in batch.items()})
    for q, values in scores.items():
        guard()
        require(values.keys() == sources.keys())
        ids = sorted(keys,key=values.get, reverse=True)[:100]
        tr.append(path, dict(key=q, route="reference", stamp=stamp, ids=ids, status="ok"))
    require(ep.prepare(generation, scopes, book)[0] == sources)


def checks(base, stamp, sources, *, complete=True):
    queries, _ = tr.questions(base, [])
    natural = {k for k in queries if not k.endswith("c")}
    require(all({p+s for s in "abc"} <= queries.keys() for p in {k[:-1] for k in queries}))
    rows = {}
    for file, routes in (("online", ("meili","pool","native","native_mix","vector")),
                         ("replay", ("patched","patched_mix")), ("reference", ("reference",)),
                         ("arms", ARMS)):
        keys = natural if file == "arms" else set(queries)
        block = tr.current(base/(file+".jsonl"), stamp)
        expected = {(k,r) for k in keys for r in routes}
        require(block.keys() == expected or (not complete and file == "arms" and block.keys() <= expected))
        for (k,r),row in block.items():
            ids = row["ids"]
            require(len(ids) == len(set(ids)) <= {"pool":500, "vector":100, "reference":100}.get(r,20))
            require(set(ids) <= sources.keys())
            if r in ARMS:
                require(row["status"] in ("ok","degraded") and row["contexts"] == 0)
                for f, cap in (("support",8), ("pre",32)):
                    require(len(set(row[f])) == len(row[f]) <= cap and set(row[f]) <= sources.keys())
                allowed = set(rows[k,"patched"]["ids"]) | set(rows[k,"reference" if r=="reference_stl" else "vector"]["ids"][:20])
                require(set(row["support"]) <= set(rows[k,"vector"]["ids"][20:100]))
                require(set(row["pre"]+ids) <= allowed.union(row["support"]))
            else:
                require(row["status"] == ("empty" if not ids else
                        "capped" if r=="pool" and len(ids)==500 else "ok"))
        rows.update(block)
    return rows


def collect(base, stamp, generation, scopes, book, guard, checkpoint):
    with connection.cursor() as cursor:
        cursor.execute("SHOW transaction_read_only")
        require(cursor.fetchone()[0] == "on")
    guard()
    sources, bindings = ep.prepare(generation, scopes, book)
    rows = checks(base, stamp, sources, complete=False)
    questions, _ = tr.questions(base, [])
    for i,k in enumerate(k for k in questions if not k.endswith("c")):
        if i % 3 == 0:
            guard()
            require(ep.prepare(generation, scopes, book)[0] == sources)
        # Counterbalance the first arm. Keep the same original query and model.
        start = i % len(ARMS)
        for route in ARMS[start:]+ARMS[:start]:
            if (k,route) in rows:
                continue
            guard()
            inputs, mode = rows, route
            if route == "reference_stl":
                mode = "stl"
                inputs = dict(rows)
                inputs[k,"vector"] = rows[k,"reference"]
            result = run_arm(k,mode,questions[k],inputs,generation,book,sources,bindings,guard)
            result["route"] = route
            guard()
            tr.append(base/"arms.jsonl",dict(result,stamp=stamp))
            checkpoint(i,route,result)
            time.sleep(.35)
    require(ep.prepare(generation, scopes, book)[0] == sources)
    checks(base, stamp, sources)


def score(base, stamp, sources):
    """Open the locator key only after all arm logs are complete. Include every miss."""
    rows = checks(base,stamp,sources)
    questions, _ = sealed(base,"questions")
    gold, _ = sealed(base,"sealed-key")
    labels = {q["key"]:q["group"] for q in questions["questions"]}
    require(gold.keys() == labels.keys() and all(v and set(v) <= sources.keys() for v in gold.values()))
    require(all(labels[k] == {"a":"spoken","b":"retained","c":"literal"}[k[-1]]
                and gold[k] == gold[k[:-1]+"a"] for k in gold))
    result, groups = {}, {}
    pair_ids = sorted({k[:-1] for k in gold})
    for suffix,label in (("a","spoken"),("b","retained"),("c","literal")):
        keys = [p+suffix for p in pair_ids]
        arms = ARMS if suffix != "c" else ()
        routes = tuple(r for r in tr.ROUTES if r != "pool") + ("reference",) + arms
        ranks = {r:[tr.rank(rows[k,r]["ids"][:20],gold[k]) for k in keys] for r in routes}
        for arm in arms:
            for stage in ("pre","support"):
                ranks[arm+"_"+stage] = [tr.rank(rows[k,arm][stage],gold[k]) for k in keys]
        for r in ("vector","reference","pool"):
            ranks[r+"_all"] = [tr.rank(rows[k,r]["ids"],gold[k]) for k in keys]
        groups[label] = ranks
        pairs = [("reference","vector"),("reference_all","vector_all"), ("native","patched")]
        if arms:
            pairs.extend([("stl","tail"),("tail","clauses"),("stl","clauses"),("reference_stl","stl"),
                          ("stl_pre","tail_pre"),("tail_pre","clauses_pre"),("stl_pre","clauses_pre")])
        counts = Counter()
        for i,k in enumerate(keys):
            hit = lambda r: bool(ranks[r][i])
            targets = set(gold[k])
            dense = rows[k,"vector"]["ids"]
            ref = rows[k,"reference"]["ids"]
            counts["common_top20"] += len(set(dense[:20]) & set(ref[:20]))
            counts["common_top100"] += len(set(dense) & set(ref))
            counts["pool_capped"] += rows[k,"pool"]["status"] == "capped"
            counts["available_raw20"] += hit("patched") or hit("vector")
            counts["available_wide"] += hit("patched") or hit("vector_all")
            counts["in_dense_tail_only"] += hit("vector_all") and not (hit("patched") or hit("vector"))
            if not arms:
                continue
            for r in arms:
                before = hit(r+"_pre")
                counts[r+"_rejected_before_rerank"] += not before and (hit("patched") or hit(
                    "reference_all" if r == "reference_stl" else "vector_all"))
                counts[r+"_lost_after_admission"] += before and not hit(r)
                counts[r+"_not_scored"] += rows[k,r]["scored"] < len(rows[k,r]["pre"])
            for r in ("tail","clauses"):
                new = set(rows[k,r]["pre"]) - set(rows[k,"stl"]["pre"])
                counts[r+"_new_seats"] += len(new)
                counts[r+"_new_seats_target"] += bool(targets & new)
                counts[r+"_tail_only_final"] += hit(r) and not hit("patched") and not hit("vector")
        result[label] = dict(n=len(keys), paths={r:summarize(ranks[r]) for r in routes},
            presence={r:sum(bool(i) for i in v) for r,v in ranks.items() if r not in routes},
            paired={a+"_vs_"+b:paired(ranks[a],ranks[b]) for a,b in pairs}, diagnostics=dict(counts))

    run = {}
    for r in (*tr.ROUTES,*ARMS):
        sample = [v for (_,route),v in rows.items() if route == r]
        info = dict(n=len(sample), status=dict(Counter(v["status"] for v in sample)))
        if all("ms" in v for v in sample):
            info["ms"] = timing([v["ms"] for v in sample])
        if r in ARMS:
            info.update(calls=sum(v["inference"]["calls"] for v in sample),
                        warnings=dict(Counter(w for v in sample for w in v["warnings"])),
                        dense_limits=dict(Counter(v["dense_limit"] for v in sample)),
                        counts={f:sum(v.get(f,0) for v in sample)
                                for f in ("parts","part_tokens","scored","windows","truncated","contexts")})
        run[r] = info
    return dict(groups=result, runs=run, spoken_vs_retained={
        k:paired(v,groups["retained"][k]) for k,v in groups["spoken"].items()})
