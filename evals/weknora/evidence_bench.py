"""Offline evidence rubric. No publication, retrieval, mutating hooks, or LLM judge.

Use only on current, ACL-resolved original references. An answer is a set of
structured checks, not free text graded by matching words. Unjudged stays unknown.
"""
from collections import Counter
from math import log2


def check(test):
    if not test:
        raise ValueError("invalid evidence benchmark record")


def evaluate(case, run, live):
    """Each alternative is a complete bundle. Different facts may share an anchor."""
    if case["status"] == "pending":
        return {"status":"pending"}
    check(case["status"] in ("fixture","human_adjudicated"))
    if case["status"] == "human_adjudicated":
        check(case.get("review_receipt") and case.get("adjudicator"))
    check(isinstance(run["abstain"],bool) and isinstance(case["insufficient"],bool))
    check(run["revision"] == case["revision"] and run["question"] == case["question"])
    check(run["mode"] in ("source","wiki","source_wiki"))
    facts = case["facts"]
    check(isinstance(facts,dict) and bool(facts) != case["insufficient"])
    allowed = set(live)
    # A withdrawn gold invalidates the benchmark itself. Do not silently shrink
    # the denominator or publish an old verdict under the new corpus revision.
    for fact in facts.values():
        check(fact["alternatives"] and all(bundle and len(set(bundle)) == len(bundle)
                                         for bundle in fact["alternatives"]))
        if any(not set(bundle) <= allowed for bundle in fact["alternatives"]):
            return {"status":"stale"}
    ranking = run["anchors"]
    check(len(ranking)==len(set(ranking)))
    if not set(ranking) <= allowed:
        return {"status":"blocked"}
    claims = run["claims"]
    check(len(claims)==len({c["fact"] for c in claims}))
    for c in claims:
        if not set(c["citations"]) <= set(ranking):
            return {"status":"blocked"}
    if case["insufficient"]:
        return {"status":case["status"],"abstention_correct":run["abstain"] is True and not claims}
    check(not (run["abstain"] and claims))
    supplied = {c["fact"]:c for c in claims}
    counts = Counter(covered=0, cited=0, grounded=0)
    for name,fact in facts.items():
        def complete(refs):
            return any(set(bundle) <= set(refs) for bundle in fact["alternatives"])
        counts["covered"] += complete(ranking)
        claim = supplied.get(name)
        if claim is None:
            continue
        counts["cited"] += complete(claim["citations"])
        # No speaker by default. One citation can contain multiple voices.
        same = all(claim[k] == fact[k] for k in ("speaker","stance","scope"))
        counts["grounded"] += complete(claim["citations"]) and same
    return dict(status=case["status"], required=len(facts), unexpected=len(supplied.keys()-facts.keys()),
                **counts)


def paired_modes(cases, runs, live):
    """No favorable subset: every source/Wiki comparison uses the exact same questions."""
    by_id = {case["question"]:case for case in cases}
    check(len(by_id) == len(cases) > 0)
    modes = {}
    for run in runs:
        group = modes.setdefault(run["mode"], {})
        key = run["question"]
        check(key in by_id and key not in group)
        group[key] = evaluate(by_id[key],run,live)
    check("source" in modes and all(g.keys() == by_id.keys() for g in modes.values()))
    return modes


def retrieval_metrics(ranking, grades, *, complete=False):
    """Graded qrels for adjudicated original anchors only. No automatic zero for missing labels."""
    check(len(ranking)==len(set(ranking)))
    check(all(type(v) is int and 0 <= v <= 3 for v in grades.values()))
    known = [k for k in ranking[:20] if k in grades]
    if not complete or len(known) != len(ranking[:20]):
        return dict(status="pending",judged_at_20=len(known),returned_at_20=len(ranking[:20]))
    relevant = sum(v>0 for v in grades.values())
    if not relevant:
        return {"status":"no_positive"}
    def dcg(values):
        return sum((2**v-1)/log2(i+2) for i,v in enumerate(values[:10]))
    values = [grades[k] for k in known]
    return dict(status="judged",recall20=sum(v>0 for v in values)/relevant,
                precision5=sum(v>0 for v in values[:5])/5,
                ndcg10=dcg(values)/dcg(sorted(grades.values(),reverse=True)),
                direct_top3=any(v==3 for v in values[:3]),
                first_direct=next((i for i,v in enumerate(values,1) if v==3),None))


def review_pack(base, destination, rows, sources, generation):
    """Private route-blind pool. The original location can itself be marked unsuitable.

    Prioritize target + matched distractor + pooled top three without marking the
    source of each. Keep lower ranks available for adjudication of pooled recall.
    """
    from hashlib import sha256
    import json
    from library_audit import append, check_pressure
    from review_queue import identity, queue
    from sealed_replay import sealed

    check(not destination.exists() and not (base.stat().st_mode & 0o077))
    questions, digest = sealed(base,"questions")
    gold, _ = sealed(base,"sealed-key")
    selected = {q["key"]:q["text"] for q in questions["questions"] if q["group"] in ("spoken","retained")}
    ids = {k:identity([digest,k]) for k in selected}
    masked = sorted((dict(key=ids[k],text=text) for k,text in selected.items()),key=lambda q:q["key"])
    destination.mkdir(mode=0o700)
    with (destination/"questions.json").open("x") as f:
        json.dump(dict(questions=masked),f,ensure_ascii=False)
    seal = sha256((destination/"questions.json").read_bytes()).hexdigest()
    with (destination/"seal.json").open("x") as f:
        json.dump({"questions":seal},f)
    routes = {r for k,r in rows if k in selected and r != "pool"}
    paths = []
    def location(key):
        src = sources[key][0]
        return dict(anchor=src.anchor,edition=src.edition,revision=src.revision,
                    segments=[[v["page_number"],v["start"],v["end"]] for v in src.segments])

    for route in sorted(routes) + ["control"]:
        check_pressure()
        path = destination/("run-"+route+".jsonl")
        for key in selected:
            if route == "control":
                other = min((k for k in selected if not set(gold[key]).intersection(gold[k])),
                            key=lambda k:identity([digest,key,k]))
                chosen = gold[key] + gold[other]
            else:
                chosen = rows[key,route]["ids"][:20]
            append(path,dict(key=ids[key],hits=[location(k) for k in chosen],
                config=dict(generation=str(generation.pk),questions=seal,limit=20)))
        paths.append(path)
    stats = queue(destination,paths,destination/"pool.json")
    items = json.loads((destination/"pool.json").read_text())["items"]
    priority = {q["key"]:set() for q in masked}
    for path in paths:
        for row in map(json.loads,path.read_text().splitlines()):
            take = 20 if path == paths[-1] else 3
            priority[row["key"]].update(hit["anchor"] for hit in row["hits"][:take])
    for item in items:
        item["candidates"] = [c for c in item["candidates"] if c["anchor"] in priority[item["query_id"]]]
        for c in item["candidates"]:
            c.update(pertinent_to_question=None,role=None,speaker=None,scope=None,second_reviewer=None)
        item.update(sufficient_evidence_sets=None,question_status="pending",counterevidence=None)
    with (destination/"first-pass.json").open("x") as f:
        json.dump(dict(questions_hash=seal,generation=str(generation.pk),items=items),f)
    return dict(stats,first_pass=sum(len(q["candidates"]) for q in items))


def evaluate_current(actor, case, run, references):
    """Use the reader's existing access on every check. Never cache returned prose."""
    from review_queue import resolve_for_review
    from django.core.exceptions import PermissionDenied
    from django.http import Http404
    from rest_framework.exceptions import NotFound, PermissionDenied as Denied
    from catalog.services.retrieval.weknora import Unavailable

    if case["status"] == "pending":
        return {"status":"pending"}
    check(case["status"] == "human_adjudicated")
    # The caller supplies a trusted local receipt registry, never client claims.
    required = {a for f in case["facts"].values() for bundle in f["alternatives"] for a in bundle}
    requested = required | set(run["anchors"])
    if not requested <= references.keys():
        return {"status":"blocked"}
    for anchor in sorted(requested):
        ref = references[anchor]
        check(ref["anchor"] == anchor)
        try:
            resolve_for_review(actor, ref)
        except (Unavailable, PermissionDenied, Http404, NotFound, Denied):
            return {"status":"blocked"}
    return evaluate(case,run,requested)


def audit_cascade(targets, stages):
    """Track the SAME designated locations over stages, by set of queries.

    This is offline only. A downstream stage can add evidence, so do not infer
    attrition by subtracting totals. Never expose targets to candidate selection.
    """
    check(bool(targets) and all(targets.values()) and len(stages) > 0)
    result = {}
    previous = None
    for name, results in stages:
        check(name not in result and results.keys() == targets.keys())
        hits = {k for k,ids in results.items() if set(ids).intersection(targets[k])}
        item = {"queries":len(targets),"present":len(hits)}
        if previous is not None:
            item.update(lost=len(previous-hits),gained=len(hits-previous),kept=len(hits & previous))
        result[name] = item
        previous = hits
    return result
