"""Verify private study 8 receipts and independently tally both targets. No answering or model calls."""
from collections import Counter
from pathlib import Path
from time import sleep

from d2_comparison_ablate import SCORES
from d2_comparison_matrix import ARMS, PLAN, protocol
from d2_comparison_sample import guarded, safe, shelf, FOLDER, BASE, locked, valid, SHA, ST, sha
from d2_comparison_score import combine, address
from d2_page_witness import SOURCE

POST = "ef685335e97f09bc9a6eead71e7b3eb435a91e83305419edafb65964e9ded11c"
WINDOWS = "4d7e0a463043ecffe4b991c23346f82f5f75a8f39a33e388b94e049f872d08a8"
DISPLAY = "c99647d4ae6b3951d47a6ab132ca87f667e0a3b15628ee67c3f01d713fab08b8"


def position(rows, proof):
    part, = proof["segments"]
    for i, r in enumerate(rows, 1):
        if (r["edition"], r["asset"], r["revision"]) == (proof["edition"], proof["asset"], proof["rev"]):
            if any(p["page_number"] == part["page_number"] and p["start"] <= part["start"]
                   and p["end"] >= part["end"] for p in r["segments"]):
                return i
    return None


def replay(check, store):
    from context_desk import artifact
    from catalog.services.retrieval import window_backlinks as links
    from blind_review import COMPARISON
    items, statuses, current = shelf(check)
    result = locked(FOLDER/"scores.json", SCORES)
    post = locked(FOLDER/"posthoc.json", POST)
    display = locked(FOLDER/"display-1798168038908345000.json", DISPLAY)
    pack = locked(FOLDER/"prepared.json", result["input"])
    masked = locked(BASE/"paired-review-comparison-1.json", COMPARISON)
    live = locked(FOLDER/"live.json", pack["live"])
    old = locked(FOLDER/"control.json", pack["control"])
    data, orders, prompts = protocol(check, live["seal"], live["results"])
    pairs = locked(FOLDER/"pairs.json", data["pairs"])
    targets = locked(FOLDER/"answers.json", locked(FOLDER/"plan.json",PLAN)["answers"])
    valid(result["judgments"] is None and display["scores"] == post["source"] == SCORES
          and pack["masked"] == COMPARISON and masked["scope"] == {v["edition"]:v["revision"] for v in items}
          and masked["prompts"] == {k:v.original for k,v in prompts.items()} and len(pairs) == 24
          and pairs.keys() == targets.keys() and set(pairs.values()) == result["trace"].keys() == prompts.keys(),
          "manifest")
    totals = {k: Counter() for k in (*ARMS, "single", "dual")}
    for i, (uid, qid) in enumerate(pairs.items(), 1):
        check()
        row, online = combine(store, qid, live, orders)
        views = {arm:[row["refs"][k] for k in row["arms"][arm]] for arm in ARMS}
        for name, extra in (("single", old[qid]), ("dual", online["extra"]["contexts"])):
            views[name] = views["STLrank"][:3]+[address(v) for v in extra]
        for arm, rows in views.items():
            trace = result["trace"][qid]["arms"][arm]
            aggregate = totals[arm]
            plus = arm in ("single", "dual")
            valid(len(rows) <= (6 if plus else 20), "budget")
            for k in (["plus"] if plus else ["1", "3", "6", "20"]):
                values = []
                for label, part in (("p", "primary"), ("r", "related")):
                    rank = position(rows, targets[uid][part]["passage"])
                    hit = int(rank is not None and (plus or rank <= int(k)))
                    valid(trace[label+k] == hit, "different_location")
                    if k == "20":
                        aggregate[label+"mrr"] += 1/rank if rank else 0
                    values.append(hit)
                if k != "1":
                    aggregate["both"+k] += int(all(values))
            if plus:
                aggregate["bothlineplus"] += int(all(position(rows, targets[uid][part]["line"])
                                                     for part in ("primary", "related")))
        valid(post["trace"][qid]["results"]["ranked"]["both"] ==
              result["trace"][qid]["arms"]["dual"]["bothplus"], "posthoc")
        if not i % 4:
            sleep(.3)
    for name, counters in totals.items():
        valid(all(abs(result["groups"]["all"][name][k] - v) < 1e-9 for k,v in counters.items()), "scores")
    report = artifact(WINDOWS)
    valid(report["source"] == SOURCE and report["scope"] == SHA and len(set(report["books"])) == 58
          and report["code"][-2:] == [sha(Path(links.__file__)), sha(ST/"evals/weknora/d2_window_backlinks.py")],
          "backlinks")
    counts = Counter()
    for k in report["books"]:
        check()
        summary = artifact(k)
        valid(summary["code"] == report["code"], "worker_changed")
        counts.update(summary["counts"])
    valid(counts == report["counts"], "volumes")
    current()
    print("verified", len(pairs), pack["summary"], dict(counts))
    for arm in ARMS:
        print(arm, *[round(totals[arm][label+"mrr"]/len(pairs), 3) for label in ("p","r")])


if __name__ == "__main__":
    safe(lambda: guarded("comparison-replay", replay))
