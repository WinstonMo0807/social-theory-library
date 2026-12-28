"""Reopen all attested readings. Restore missing context in one local batch at most."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path

from d2_discourse_plan import guarded, key, safe, sha, valid
from d2_ordered_units import BASE, MODEL, SHELF, Reader, desk
from d2_ordered_wiki import sources
from d2_scholar_trial import limited


def resolve(reader, budget, fresh, book, rows, record, request, added, off):
    from catalog.services.research import context_reread as rr
    handle, prompt, body, shape, limit = request
    item = dict(record=record["id"], input=handle, added={k:r["id"] for k,r in added.items()})
    fresh()
    failed = dict(version=rr.VERSION, input=handle, issue="incomplete")
    stored = reader.store.get(handle)
    failure = reader.store.get(key(failed))
    if failure is not None:
        valid(failure == failed and stored is None, "ambiguous_result")
        return dict(item, state="incomplete", failure=key(failed))
    if stored is None and reader.calls >= reader.maximum:
        return dict(item, state="pending")
    if stored is None:
        budget.before_request(reader.calls)
        reader.check()
    try:
        answer = reader.ask(rr.VERSION, handle, prompt, body, shape, fresh, limit)
    except ValueError as exc:
        if str(exc) != "incomplete generation" or stored is not None:
            raise
        fresh()
        valid(reader.store.get(handle) is None, "unexpected_receipt")
        reader.store.put(key(failed), failed)
        budget.after_receipt(reader.calls)
        return dict(item, state="incomplete", failure=key(failed))
    if stored is None:
        budget.after_receipt(reader.calls)
    valid(answer is not None and answer == reader.store.get(handle), "missing_receipt")
    result = rr.bind(book, rows, record, answer, withdrawn=off)
    return dict(item, state="compared", response=key(answer), comparison=result["id"])


def reconcile(old, new):
    """A retry must not lose or silently replace a previously observed outcome."""
    if not old or old["preview"] != new["preview"]:
        return
    valid(old["model"] == new["model"] and old["code"] == new["code"]
          and old["plan"] == new["plan"] and old["books"].keys() == new["books"].keys(), "changed_plan")
    for ed, entries in old["books"].items():
        current = new["books"][ed]
        valid(entries.keys() == current.keys(), "lost_scope")
        for uid, prior in entries.items():
            row = current[uid]
            valid(all(row[k] == prior[k] for k in ("input", "added", "record"))
                  and (prior["state"] == "pending" or prior == row), "lost_outcome")


def run(check, store, batches, plan):
    from catalog.services.research import context_reread as rr
    import chapter_thread_desk as app
    watch, budget = limited(store, check)
    items, access, manifest, stages, preview, edits, off, fresh = sources(watch)
    state = stages[-1]
    valid(state[2]["model"] == MODEL and state[2]["shelf"] == SHELF, "other_model")
    head = desk.last(BASE / rr.STATUS)
    prior = app.artifact(head["checkpoint"]) if head else None
    code = [sha(Path(m.__file__)) for m in (rr, rr.rc, rr.oc, rr.oc.cr, rr.oc.clauses)]
    if batches:
        valid(prior and prior["plan"] == plan and prior["preview"] == preview and prior["code"] == code
              and prior["version"] == rr.VERSION and prior["edits"] == key(edits), "preflight_required")
    def authorize():
        watch()
        fresh()
        valid(desk.last(BASE / rr.STATUS) == head, "changed_head")
    authorize()
    reader = Reader(watch, store, batches)
    reader.chapter_budget = budget
    totals, books, jobs = Counter(), {}, []
    def fetch(uid, stamp=None):
        obj = store.get(uid)
        valid(obj is not None and key(obj) == (stamp or uid), "missing_source")
        return obj
    try:
        for item in items:
            ed = item["edition"]
            if ed not in state[2]["books"]:
                continue
            authorize()
            book = app.authorized_volume(item, access, watch)
            records, view = app.ui.rebuild(book, manifest[ed], state, watch)
            atlas = app.artifact(manifest[ed]["atlas"])
            queue = app.artifact(state[3]["index"][ed]["queue"])
            books[ed] = {}
            for record, rows, _ in rr.rc.windows(book, atlas, queue, records, view, watch):
                request, additions = rr.prepare(book, rows, record, withdrawn=off)
                totals.update(records=1, drafts=len(record["entries"]), sentences=len(record["coverage"]))
                if not request:
                    totals["already_full"] += 1
                    continue
                uid = record["id"]
                valid(uid not in books[ed], "duplicate")
                if batches:
                    expected = prior["books"][ed][uid]
                    valid(expected["input"] == request[0] and expected["record"] == uid, "changed_request")
                    if expected["state"] != "pending":
                        rr.reopen(book, rows, record, expected, fetch, withdrawn=off)
                row = resolve(reader, budget, authorize, book, rows, record, request, additions, off)
                books[ed][uid] = row
                jobs.append([ed, uid, row["input"], row["added"]])
                totals[row["state"]] += 1
                totals.update(neighbours=len(additions), added_chars=sum(
                    sum(map(len, book.verify(ref))) for ref in additions.values()))
                totals["no_prior_draft"] += int(not record["entries"])
                totals["both_sides"] += int(len(additions) == 2)
                result = rr.reopen(book, rows, record, row, fetch, withdrawn=off)
                if result:
                    totals.update(new_drafts=len(result["entries"]), holds=len(result["holds"]))
                    totals.update(d["state"] for d in result["differences"])
                    totals.update("change_" + field for d in result["differences"] for field in d["fields"])
            budget.measure(reader.calls, "edition")
            print("checked", len(books), len(records), len(books[ed]), flush=True)
    finally:
        reader.finish()
    authorize()
    valid(books.keys() == state[2]["books"].keys() and totals["drafts"] == state[2]["counts"]["proposals"]
          and len({r[2] for r in jobs}) == len(jobs) == totals["records"]-totals["already_full"],
          "incomplete_scope")
    stamp = key([rr.VERSION, SHELF, MODEL, code, preview, edits, jobs])
    valid(not batches or stamp == plan, "changed_plan")
    report = dict(version=rr.VERSION, shelf=SHELF, model=MODEL, code=code, preview=preview, plan=stamp,
                  edits=key(edits), books=books, counts=dict(totals), state="private_comparison")
    reconcile(prior, report)
    checkpoint = key(report)
    authorize()
    store.put(checkpoint, report)
    valid(fetch(checkpoint) == report, "lost_report")
    authorize()
    if head.get("checkpoint") != checkpoint:
        desk.append(BASE, rr.STATUS, dict(checkpoint=checkpoint, plan=stamp, counts=dict(totals),
                                        state=report["state"]))
    store.event(rr.VERSION, checkpoint, "checkpoint", calls=reader.calls, counts=dict(totals))
    print("plan", stamp, "checkpoint", checkpoint, "calls", reader.calls, dict(totals), flush=True)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--batches", type=int, default=0, choices=(0,1))
    parser.add_argument("--plan")
    args = parser.parse_args()
    if bool(args.batches) != bool(args.plan):
        parser.error("only a sealed pending plan may request one batch")
    safe(lambda: guarded("context-reread", lambda check, store: run(check, store, args.batches, args.plan)))
