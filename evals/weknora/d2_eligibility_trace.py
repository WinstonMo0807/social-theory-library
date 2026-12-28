"""Explain the frozen D2 input on the exact shelf, without accessing queries or granting eligibility."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
from time import time_ns

from d2_ordered_units import (BASE, MODEL, SHELF, STATUS, desk, fetch, key, safe, guarded, shelf,
                              valid, volume, program, linked_reading, inventory, summary, independent, sha)
from d2_outline_questions import FOLDER, locked, freeze
from d2_outline_matrix import fingerprint


def trace(check, store, stamp, seal):
    from catalog.services.academic_reading import digest
    from catalog.services.retrieval import ordered_compilation as oc
    from catalog.services.discovery_projection import verify_generation_index
    from readonly import g
    from deep_jobs import current_readings

    desk.verify_directory(FOLDER)
    frozen = locked(FOLDER/"seal-v2.json", seal)
    baseline = locked(FOLDER/"coverage.json", frozen["coverage"])
    receipt = fetch(store, stamp)
    valid(receipt["state"] == "review_only" and receipt["shelf"] == SHELF and
          receipt["model"] == MODEL and receipt["code"] == program(oc), "bad_checkpoint")
    linked = linked_reading(oc, store, receipt, check)
    source, snapshot, _ = linked
    items, access, current = shelf(check)

    def stable():
        current()
        valid(desk.last(BASE/STATUS)["checkpoint"] == stamp and frozen["code"] == fingerprint(check)
              and str(g.pk) == frozen["generation"] and verify_generation_index(g) == frozen["index"],
              "changed_trial")

    def load(handle, signature):
        data = store.get(handle)
        valid(data is not None and key(data) == signature, "changed_answer")
        return data

    stable()
    valid(len(items) == len(baseline) == 58 and set(source["index"]) == {i["edition"] for i in items},
          "wrong_shelf")
    totals, flags, states = Counter(), Counter(), Counter()
    audit = {}
    for n, (item, before) in enumerate(zip(items, baseline, strict=True), 1):
        current()
        book, plan = volume(item, access, store, check, current)
        ed = item["edition"]
        old, raw = current_readings(book, plan, MODEL, store, current)
        queue, atlas, ledger = inventory(oc, store, source, snapshot, item)
        prior = fetch(store, source["index"][ed]["legacy"])
        # Chapter traversal and retrieval candidates have separate evidence protocols.
        visited = dict(prior["visited"])
        valid(queue["snapshot"] == prior["snapshot"] == book.snapshot and
              all(plan["parts"][i]["proof"] == v for i, v in visited.items()), "changed_legacy")
        c = Counter(windows=len(plan["parts"]), old_read=len(old), old_missing=len(plan["parts"])-len(old),
                    old_units=0, old_eligible=0, old_held=0, old_empty=0, old_proposed=0,
                    chapter_visits=len(visited), chapter_and_ranker=len(visited.keys() & old.keys()),
                    first=ledger["counts"]["covered"], second=0, proposals=0)
        reasons = {}
        covered, traversed = defaultdict(list), defaultdict(list)
        for i in visited:
            for page, a, b in plan["parts"][i]["ranges"]:
                traversed[page].append((a, b))
        for i, r in old.items():
            held = r["status"] in ("待补读", "原文异常")
            states.update([r["status"]])
            c["old_held" if held else "old_proposed" if r["units"] else "old_empty"] += 1
            for page, a, b in plan["parts"][i]["ranges"]:
                covered[page].append((a, b))
            for unit in r["units"]:
                uid = unit["id"]
                valid(uid in raw and uid not in reasons, "duplicate")
                blocks = (["held"] if held else []) + (["review"] if unit["review_flags"] else [])
                if unit["voice"] == "未明":
                    blocks.append("voice")
                reasons[uid] = dict(blocks=blocks, flags=unit["review_flags"])
                flags.update(unit["review_flags"])
                c["old_units"] += 1
                c["old_"+(blocks[0] if blocks else "eligible")+"_units"] += 1
                c["old_eligible"] += int(not blocks)
        valid(before == dict(edition=ed, revision=item["revision"], windows=c["windows"], read=len(old),
                             holds=c["old_held"], units=c["old_eligible"], input_hash=digest(old))
              and c["old_read"] == c["old_held"]+c["old_empty"]+c["old_proposed"]
              and reasons.keys() == raw.keys(), "different_input")
        drafts = {}
        if ed in receipt["books"]:
            entry = receipt["books"][ed]
            records, view = oc.replay(book, plan, atlas, queue, ledger, entry, load, check)
            valid(summary(records, view) == entry["counts"] and
                  all(entry[k] == v for k, v in independent(view, records).items()), "changed_binding")
            for r in records:
                c["second"] += len(r["coverage"])
                for e in r["entries"]:
                    u = e["unit"]
                    valid(u["id"] not in drafts and u["voice"] == "未明" and not any(u[k] for k in
                          ("speaker_verified", "retrieval_eligible", "publication_eligible")), "promotion")
                    spans = [s for p in e["selected"] for s in p["ref"]["segments"]]
                    overlap = any(a < s["end"] and s["start"] < b for s in spans
                                  for a, b in covered[s["page_number"]])
                    seen = any(a < s["end"] and s["start"] < b for s in spans
                               for a, b in traversed[s["page_number"]])
                    c.update(proposals=1, overlaps_old=int(overlap), revisit=int(bool(u["revisit"])),
                             overlaps_chapter=int(seen), missing_scope=int(not u["scope"].strip()))
                    drafts[u["id"]] = dict(flags=u["review_flags"], overlaps_old=overlap, overlaps_chapter=seen)
        totals.update(c)
        audit[ed] = dict(counts=dict(c), legacy=reasons, ordered=drafts)
        if n % 10 == 0:
            print("verified", n, flush=True)
    stable()
    valid(linked_reading(oc, store, receipt, check) == linked and
          totals["second"] == receipt["counts"]["covered"] and
          totals["proposals"] == receipt["counts"]["proposals"], "moved")
    report = dict(seal=seal, checkpoint=stamp, code=sha(Path(__file__)), counts=dict(totals),
                  legacy_flags=dict(flags), legacy_states=dict(states), by_edition=audit)
    p = BASE/("eligibility-trace-"+str(time_ns())+".json")
    print(p.name, freeze(p, report), dict(totals), dict(flags), dict(states), flush=True)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("stamp")
    parser.add_argument("seal")
    args = parser.parse_args()
    safe(lambda: guarded("eligibility", lambda check, store: trace(check, store, args.stamp, args.seal)))
