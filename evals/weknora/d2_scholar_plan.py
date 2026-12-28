"""Preregister a catalogue-only inquiry, keeping hypotheses out of retrieval."""
from collections import Counter
import json
from pathlib import Path

from d2_compare import OLD, LIVE, V1, SHA, SHELF, ST, BASE, read_locked, sha
from d2_dense import locked
from d2_exam import MIX, canonical, fingerprint as key, freeze, prepare
from d2_unseen import desk, valid
from d2_third import PROBE, DIGEST

SOURCE = BASE / "scholar-source-1"
ROOT = BASE / "scholar-trial-1"
ROUTES = "f00477ee54f8fd8b83303433d92439148959d36313be20d002727b6f97bfd980"
GRAPH = ST / "api/catalog/services/retrieval/knowledge_graph.py"
OLD_GRAPH = "68fcd52ff336cf0ba02fbaa9a65936b9d46e4c7bcc1bb016288e9f4865170349"
CURRENT_GRAPH = "7f2181a80df927b8993c6d7c3c7f4e55a3618cd993bb9e858b90ccf79195060f"
VERSIONS = {1:"en", 3:"en", 11:"zh-Hant", 16:"en", 18:"zh-Hant", 22:"en", 23:"zh", 24:"zh"}
PROTOCOL = dict(version="scholar-1", groups=MIX, authorship="machine, catalogue only, ungraded",
                arms=dict(A="STL", B="upstream algorithm probe", C="adapted + STL",
                          D="shallow graph", D2="C + originals from 197 private drafts"),
                scope="all 58, no work hints", pool=32, fixed_head=8, extra_max=8,
                deep_claims_eligible=False, review="human adjudication, masked pooled top 20",
                primary="40 base questions, negative controls separate, never grade with catalogue",
                paired="8 matched variants, separate, 4 English 2 Traditional 2 paraphrase",
                outcomes=["pooled recall@20","nDCG@10","P@5","MRR","top3 direct"],
                stop="no opening until both shards complete, no ranking changes")


# Reviewed transition for a NEW registration only. Existing study digests stay immutable.
PROJECTION = str(GRAPH.parent.parent / "discovery_projection.py")
SEARCH = str(GRAPH.parent / "search.py")
PROVIDER = str(GRAPH.parent / "weknora.py")
OLD_RETRIEVAL = {
    PROJECTION: "2de2c4a65cad827e93e964df868ca2763627442eecf9b3b517e9420c7b701706",
    SEARCH: "2428ac4b7f67aa16cfec2b1d92574ac21ab9cb53f867af8f4ad9ebb290b188e5",
}
CURRENT_RETRIEVAL = {
    PROJECTION: "18e46c6afaf076af4020396daa8fb5906f068d376c6f32af36305765c377bef1",
    SEARCH: "e7eaca689a177a45f4a8dd1773465ee7b8522989ef1f5a2edf9c7918ebc37f85",
}
EDITION_BUNDLE = {
    str(GRAPH.parent / "edition_channel.py"): "dc56968f81ef7a0499b4e17cc1cfc9c1117a5ad27cf20d48005a214c62de683a",
    str(GRAPH.parent / "edition_search.py"): "cedfc2333f33347380678c4115a5b8049cea442ff934be4aa0077a6705aad8ac",
    str(GRAPH.parent / "coverage.py"): "f0b983080e8ccc1ff7a94c6a5ff88ead024af058d339bea41a47374e85f2cdfc",
}
OLD_PROVIDER = "a1610b42f3220a812b1265b2fc1942f8d41eba4b64c066fc06e0f2743d9b2772"
CURRENT_PROVIDER = "8eb677bff5b188052da36c94342c7720c784797d949efc5d3e4d431ab959ef1d"


def check_history(original, actual, provider=None):
    expected = {**original, str(GRAPH): CURRENT_GRAPH}
    valid(original.get(str(GRAPH)) == OLD_GRAPH, "unexpected baseline change")
    if OLD_RETRIEVAL.keys() & original.keys():
        valid(OLD_RETRIEVAL.items() <= original.items(), "unknown retrieval baseline")
        if provider == CURRENT_PROVIDER:
            expected.update(CURRENT_RETRIEVAL)
        else:
            valid(provider == OLD_PROVIDER, "unknown retrieval provider")
    valid(actual == expected, "unexpected baseline change")


def pin(check):
    original = read_locked(OLD/"four-seal.json", V1)
    actual = {}
    for name in original:
        check()
        actual[name] = sha(Path(name))
    valid(not PROBE.is_symlink() and sha(PROBE)==DIGEST and sha(SHELF)==SHA, "scope or binary")
    core = ST / "api/catalog/services"
    paths = [OLD/"source_graph.py", OLD/"dtrial.py", OLD/"relations.json", LIVE/"index.json",
             LIVE/"local.py", LIVE/"private-engine", ST/"deploy/weknora/keyword/matrix_overlay.py",
             ST/"apps/stl-operations-macos/route_desk.py", ST/"apps/stl-operations-macos/chapter_thread_desk.py",
             *core.glob("*.py"), *(core/"retrieval").glob("*.py"), *Path(__file__).resolve().parent.glob("*.py")]
    current = {}
    for n, path in enumerate(sorted(paths)):
        if n % 32 == 0:
            check()
        current[str(path)] = actual[str(path)] if str(path) in actual else sha(path)
    check()
    check_history(original, actual, current[PROVIDER])
    valid(current[PROVIDER]==CURRENT_PROVIDER and EDITION_BUNDLE.items()<=current.items(),
          "unregistered edition channel")
    return key([PROTOCOL, V1, CURRENT_GRAPH, DIGEST, SHA, ROUTES, current])


def previous(items):
    from d2_route_questions import history, KINDS, ROOT as old
    from d2_companion import RESULTS
    prior, _ = history(items)
    for kind in KINDS:
        folder = old/kind
        result = locked(folder/"results.json", RESULTS[kind])
        seal = locked(folder/"seal.json", result["seal"])
        prompts = locked(folder/"queries.json", seal["questions"])
        valid(prompts.keys()==result["entries"].keys() and len(prompts)==24, "old prompts")
        prior.extend(prompts.values())
    seeds = ST/"evals/semantic_search/seed_queries.jsonl"
    prior.extend(json.loads(line)["query"] for line in seeds.read_text().splitlines())
    review = ST.parents[1]/"evaluation/候选库20题证据评审-20261122/20题逐题复核.json"
    prior.extend(row["原题"] for row in json.loads(review.read_text()))
    valid(len(prior)==471 and all(isinstance(q,str) and canonical(q) for q in prior), "history")
    return sorted(canonical(q) for q in prior)


def questions(text, variants, prior, items):
    queries, labels = prepare(text, prior, items)
    seen = {canonical(q) for q in [*prior, *queries.values()]}
    batches = [{}, {}]
    review, parents = {}, {}
    for i, (stamp, q) in enumerate(queries.items(), 1):
        qid = key(["trial-2",q])
        batches[(i-1)%2][qid] = q
        label = labels[stamp]
        label["catalogue_hypotheses"] = list(dict.fromkeys(label["catalogue_hypotheses"]))
        review[qid] = dict(label, parent=None, form="base")
        parents[i] = qid
    used = set()
    for line in variants.splitlines():
        pos, q = line.split("\t")
        i = int(pos)
        valid(i in VERSIONS and i not in used and len(canonical(q))>=10 and canonical(q) not in seen,
              "duplicate or invalid parallel")
        used.add(i)
        seen.add(canonical(q))
        qid = key(["trial-2",q])
        batches[i%2][qid] = q
        review[qid] = dict(review[parents[i]], parent=parents[i], form=VERSIONS[i])
    valid(used==VERSIONS.keys() and len(review)==48 and all(len(b)==24 for b in batches), "unbalanced")
    return batches, review


def seal(check, store):
    from d2_work import shelf
    items, _, current = shelf(check)
    desk.verify_directory(SOURCE)
    files = [SOURCE/name for name in ("prompts.tsv","parallels.tsv")]
    valid(all(not f.is_symlink() and not f.stat().st_mode & 0o077 for f in files), "private input")
    prior = previous(items)
    batches, review = questions(*(f.read_text() for f in files), prior, items)
    code = pin(check)
    current()
    ROOT.mkdir(mode=0o700, exist_ok=True)
    desk.verify_directory(ROOT)
    hashes = []
    for i, batch in enumerate(batches, 1):
        folder = ROOT/str(i)
        folder.mkdir(mode=0o700, exist_ok=True)
        desk.verify_directory(folder)
        hashes.append(freeze(folder/"queries.json", batch))
    plan = dict(code=code, protocol=PROTOCOL, scope=SHA, catalogue=ROUTES, batches=hashes,
                exclusions=key(prior), baseline=V1, graph=CURRENT_GRAPH,
                labels=freeze(ROOT/"hypotheses.json", review))
    current()
    print("plan", freeze(ROOT/"plan.json", plan), "prior",len(prior),len(set(prior)),
          "forms",dict(Counter(v["form"] for v in review.values())), flush=True)


def open_plan(check, stamp):
    desk.verify_directory(ROOT)
    plan = locked(ROOT/"plan.json",stamp)
    valid(plan["protocol"]==PROTOCOL and plan["scope"]==SHA and plan["catalogue"]==ROUTES
          and plan["code"]==pin(check) and len(plan["batches"])==2, "different study")
    all_queries = []
    for n, digest in enumerate(plan["batches"],1):
        folder = ROOT/str(n)
        desk.verify_directory(folder)
        batch = locked(folder/"queries.json",digest)
        valid(len(batch)==24 and all(key(["trial-2",q])==k for k,q in batch.items()), "invalid queries")
        all_queries.append(batch)
    valid(not all_queries[0].keys() & all_queries[1].keys(), "duplicate")
    return plan, all_queries


if __name__ == "__main__":
    from d2_discourse_plan import guarded, safe
    safe(lambda:guarded("scholar-plan",seal))
