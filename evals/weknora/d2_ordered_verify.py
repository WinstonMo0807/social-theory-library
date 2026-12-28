"""Check recovered history, including replies saved before the final checkpoint, without inference."""
from collections import Counter
from argparse import ArgumentParser
import json
from time import time_ns
from unittest.mock import patch

from d2_ordered_read import BASE, SHELF, LOG, guarded, safe, desk, fetch, key, recover, valid
from d2_ordered_shelf import FOLDER, freeze


def verify(check, store, target):
    from catalog.services.retrieval import reading_progress as rp
    log = BASE / LOG
    head = desk.last(log)
    valid(head["checkpoint"] == target and head["state"] in {"snapshot", "finished_batch"}, "checkpoint")
    events = [json.loads(line) for line in log.read_text().splitlines()]
    previous, old = {}, events[0]
    seen, sizes = set(), []
    for record in events:
        check()
        stamp = record["checkpoint"]
        if not stamp:
            valid(record["state"] in {"failed", "paused"} and not previous, "empty")
            continue
        snapshot = fetch(store, stamp)
        valid(snapshot["shelf"] == SHELF and snapshot["counts"] == record["counts"] and
              snapshot["state"] == "review_only" and len(snapshot["books"]) == 58, "stale")
        if stamp in seen:
            valid(stamp == last, "reverted")
            continue
        last = stamp
        seen.add(last)
        current = {}
        recomputed = Counter()
        for ed, ref in snapshot["books"].items():
            row = fetch(store, ref)
            current.update(row["replies"])
            recomputed.update(row["counts"])
        valid(previous.items() <= current.items() and recomputed == Counter(snapshot["counts"]) and
              recomputed["processed"] == len(current), "regression")
        sizes.append(len(current) - len(previous))
        previous = current
    valid(last == target, "stale_log")
    # Model a process exit just after archive.put and before the progress receipt.
    original = desk.last
    def at_start(path):
        return old if path == log else original(path)
    with patch.object(desk, "last", side_effect=at_start):
        jobs, replies, items, reports, access, authorized = recover(check, store, SHELF)
    valid({k:key(v) for k, v in reports.items()} == snapshot["books"], "rebuild_mismatch")
    rows, totals, scope, missing = {}, Counter(), list(items), []
    for ordinal, ed in enumerate(scope, 1):
        check()
        report = reports[ed]
        job = jobs[ed]
        recorded = replies[ed]
        history = fetch(store, report["origin"])
        legacy = set(dict(history["visited"]))
        observed, pending = Counter(), Counter()
        window_cursor = 0
        for r, (plan, result) in enumerate(zip(job["runs"], report["runs"], strict=True)):
            for j, packet in enumerate(plan["packets"]):
                if packet["input"] in recorded:
                    observed.update(packet["windows"])
                else:
                    pending.update(packet["windows"])
                    missing.append((ed, r, j))
            for size, state in zip(plan["sizes"], result["states"], strict=True):
                i = window_cursor
                window_cursor += 1
                want = ("blank" if not size else "visited" if i in legacy or not pending[i]
                        else "partial" if observed[i] else "unread")
                valid(want == state and bool(size) == bool(observed[i] + pending[i]), "wrong_state")
                totals[want] += 1
        valid(window_cursor == job["counts"]["windows"], "missing_windows")
        c = report["counts"]
        if recorded:
            rows[str(ordinal)] = [c[k] for k in ("windows","visited","partial","processed","covered","complete_runs")]
    full = rp.pending(jobs, replies, scope, len(missing)+1)
    valid(len(full) == len(set(full)) == len(missing) == snapshot["counts"]["pending"] and
          set(full) == set(missing) and all(totals[k] == snapshot["counts"][k] for k in totals), "backlog")
    # Removing evidence from a copy must not change the real historical answer.
    simulated = 0
    original_handles = set()
    for ref in fetch(store,old["checkpoint"])["books"].values():
        original_handles.update(fetch(store,ref)["replies"])
    for ed, verified in replies.items():
        if not verified:
            continue
        q = jobs[ed]
        atlas = fetch(store, q["atlas"])
        history = fetch(store, reports[ed]["origin"])
        for k in verified.keys() - original_handles:
            check()
            missing_one = dict(verified)
            missing_one.pop(k)
            partial = rp.project(q, atlas, history, missing_one)
            valid(partial["counts"]["processed"] == reports[ed]["counts"]["processed"]-1 and
                  partial["counts"]["covered"] < reports[ed]["counts"]["covered"] and
                  partial["counts"]["visited"] <= reports[ed]["counts"]["visited"] and
                  not partial["counts"]["eligible"] and
                  rp.project(q,atlas,history,verified) == reports[ed], "withdrawal")
            simulated += 1
    valid(simulated == sum(sizes[1:]) and desk.last(log) == head, "archive_changed")
    authorized()
    result = dict(shelf=SHELF, target=target, prior=old["checkpoint"], distinct=len(seen), delta=sizes,
                  versions=rows, counts=dict(totals), remaining=len(missing), simulated=simulated,
                  recovered=simulated, state="review_only")
    name = "recovery-" + str(time_ns()) + ".json"
    print(name, freeze(FOLDER / name, result), result, flush=True)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("checkpoint")
    args = parser.parse_args()
    safe(lambda: guarded("ordered-audit", lambda check, store: verify(check, store, args.checkpoint)))
