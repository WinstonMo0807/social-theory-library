"""Foreground, single-writer sequence pass. Reopen a matching answer after every interruption."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import sleep

from d2_chapter_sequence import Reader
from d2_discourse_plan import PILOT
from d2_ordered_shelf import (BASE, FOLDER, INVENTORY, MODEL, PREVIOUS, desk, fetch, guarded,
                              key, locked, previous, safe, sha, shelf, valid, volume)

SHELF = "226c5635139486eb98b5710eb77bde98e2c94f309afab839e7c8ff11092bf5c7"
LOG = "ordered.status.jsonl"


def recover(check, store, seal):
    from catalog.services.retrieval import reading_progress as rp
    desk.verify_directory(FOLDER)
    manifest = locked(FOLDER / "shelf.json", seal)
    info, _, _, _, summary = previous()
    valid(seal == SHELF and manifest["inventory"] == INVENTORY and manifest["previous"] == PREVIOUS
          and manifest["model"] == MODEL and manifest["protocol"] == sha(Path(rp.rq.__file__)),
          "wrong_queue")
    latest = desk.last(BASE / LOG)
    checkpoint = latest.get("checkpoint")
    pinned = fetch(store, checkpoint) if checkpoint else None
    if pinned is not None:
        valid(pinned["shelf"] == seal and pinned["state"] == "review_only" and
              pinned["books"].keys() == manifest["index"].keys(), "wrong_checkpoint")
    items, access, current = shelf(check)
    valid({item["edition"] for item in items} == manifest["index"].keys(), "changed_shelf")
    all_jobs, known, original, reports = {}, {}, {}, {}
    seen = set()
    found = Counter()
    for n, item in enumerate(items, 1):
        check()
        ed = item["edition"]
        idx = manifest["index"][ed]
        queue = fetch(store, idx["queue"])
        atlas = fetch(store, queue["atlas"])
        history = fetch(store, idx["legacy"])
        valid(idx["ordinal"] == n == info["books"][ed]["ordinal"] and
              info["books"][ed]["atlas"] == queue["atlas"] and queue["model"] == MODEL and
              ed == atlas["edition"] and idx["snapshot"] == queue["snapshot"], "wrong_edition")
        prior = fetch(store, pinned["books"][ed]) if pinned else None
        expected = prior["replies"] if prior else {}
        ok = {}
        book = None
        for r, run in enumerate(queue["runs"]):
            lines = None
            for j, packet in enumerate(run["packets"]):
                k = packet["input"]
                valid(k not in seen, "duplicate_packet")
                seen.add(k)
                if len(seen) % 128 == 0:
                    check()
                old = summary["replies"].get(k)
                response = store.get(k)
                if response is None:
                    valid(k not in expected and old is None, "lost_receipt")
                    continue
                if book is None:
                    book, plan = volume(item, access, store, check, current)
                if lines is None:
                    lines = rp.rq.reopen(book, plan, atlas, queue, r, MODEL, check)
                stamp, labels = rp.inspect_answer(book, run, lines, MODEL, j, response, expected.get(k))
                valid(old is None or stamp == old, "changed_legacy_answer")
                ok[k] = stamp
                found.update(answers=1, inherited=int(old is not None), lines=len(labels),
                             resumed=int(k not in expected and old is None))
            if lines is not None:
                current()
        if prior:
            valid(expected.items() <= ok.items() and prior == rp.project(queue, atlas, history, expected),
                  "different_ledger")
        all_jobs[ed], known[ed], original[ed] = queue, ok, item
        reports[ed] = rp.project(queue, atlas, history, ok)
    valid(found["inherited"] == len(summary["replies"]) and len(seen) == manifest["counts"]["packets"]
          and sum(r["counts"]["inherited"] for r in reports.values()) == summary["total"]["visited"],
          "lost_history")
    current()
    print("rebound", dict(found), flush=True)
    return all_jobs, known, original, reports, access, current


def publish_progress(store, reports, current, state):
    counts = Counter()
    books = {}
    for ed, report in reports.items():
        stamp = key(report)
        store.put(stamp, report)
        books[ed] = stamp
        counts.update(report["counts"])
    valid(counts["visited"] + counts["partial"] + counts["unread"] + counts["blank"] ==
          counts["windows"] == 26417 and counts["visited"] == counts["blocked"] and not counts["eligible"]
          and counts["packets"] == counts["processed"] + counts["pending"], "window_loss")
    result = dict(shelf=SHELF, books=books, counts=dict(counts), state="review_only")
    stamp = key(result)
    current()
    store.put(stamp, result)
    latest = desk.last(BASE / LOG)
    current()
    if latest.get("checkpoint") != stamp or latest["state"] in {"paused", "failed"}:
        desk.append(BASE, LOG, dict(state=state, checkpoint=stamp, counts=dict(counts)))
    print("checkpoint", stamp, dict(counts), flush=True)
    return stamp


def advance(check, store, args):
    from catalog.services.retrieval import reading_progress as rp
    jobs, known, items, reports, access, current = recover(check, store, args.shelf)
    initial = publish_progress(store, reports, current, "snapshot")
    scope = [list(items)[n-1] for n in args.books]
    valid(len(scope) == len(set(scope)), "duplicate_edition")
    if not args.batches:
        return
    valid(args.resume or args.after == initial, "stale_plan")
    todo = rp.pending(jobs, known, scope, 4*args.batches)
    reader = Reader(check, store, args.batches if todo else 0)
    try:
        for ed in scope:
            selected = [(r,j) for e,r,j in todo if e == ed]
            if not selected:
                continue
            queue = jobs[ed]
            atlas = fetch(store, queue["atlas"])
            history = fetch(store, reports[ed]["origin"])
            book, plan = volume(items[ed], access, store, check, current)
            last_run = None
            for i, (r, j) in enumerate(selected, 1):
                current()
                if last_run != r:
                    lines = rp.rq.reopen(book, plan, atlas, queue, r, MODEL, check)
                    last_run = r
                job = queue["runs"][r]
                p = job["packets"][j]
                k, prompt, body, shape, limit = rp.rq.cr.request(book, lines, p["start"], p["stop"], MODEL)
                valid(k == p["input"] and k not in known[ed], "different_request")
                response = reader.ask("ordered-role", k, prompt, body, shape, current, limit)
                stamp, _ = rp.inspect_answer(book, job, lines, MODEL, j, response)
                known[ed][k] = stamp
                if reader.calls % 4 == 0 or i == len(selected):
                    current()
                    reports[ed] = rp.project(queue, atlas, history, known[ed])
                    publish_progress(store, reports, current, "finished_batch")
                    sleep(.35)
    finally:
        reader.finish()
    current()
    valid(reader.calls == len(todo), "call_count")
    print("new", reader.calls, flush=True)


def run(check, store, args):
    try:
        advance(check, store, args)
    except BaseException as err:
        old = desk.last(BASE / LOG)
        state = "paused" if isinstance(err, (InterruptedError, KeyboardInterrupt)) else "failed"
        desk.append(BASE, LOG, dict(state=state, counts=old.get("counts", {}),
                                    checkpoint=old.get("checkpoint")))
        raise


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("shelf", nargs="?", default=SHELF, choices=[SHELF])
    parser.add_argument("--batches", type=int, choices=range(25), default=0)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--after")
    mode.add_argument("--resume", action="store_true",
                      help="use newly verified archive state, including any recovered replies")
    parser.add_argument("--books", type=int, nargs="+", choices=range(1,59), default=PILOT)
    args = parser.parse_args()
    if bool(args.batches) != bool(args.after or args.resume):
        parser.error("specify a positive batch limit together with --resume or --after")
    safe(lambda: guarded("ordered-recovery", lambda check, store: run(check, store, args)))
