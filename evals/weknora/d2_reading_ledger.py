"""Replay three existing local protocols. Never schedule a model or modify the library."""
from collections import Counter
from pathlib import Path
import json
import time

from d2_dense import locked
from d2_discourse import Reader, names
from d2_discourse_plan import MODEL, PILOT, ROOT, guarded, signature
from d2_prefix import safe
from d2_recover import recover
from d2_unseen import BASE, SHA, key, sha, shelf, valid, desk
from d2_verify import SNAPSHOTS
from d2_work import volume

PLAN = "f8b620c231364b355c05f36f7513e6833c0f67c6ee4c350fd854288b0129248c"
PILOT_SHA = "b440881cddff2ec436d18c8d63c774f233c491165cc3b707794531a534e8afad"
NOTES = "47317948e433d218b9c3b16c0451904ff8a725cd4216fc915e17d69940e61a59"
RECOVERY = "2fe439b67e01af9e35851c0bb793bd47ea79dbba4ce9edc111b3f2fb0cd447fb"


def prior_split(book, plan, store, scope):
    before = store.get(RECOVERY)
    valid(key(before) == RECOVERY and before["plan"] == key(plan), "recovery_pin")
    with store.log.open() as stream:
        deferred = {r["key"] for r in map(json.loads, stream)
                    if r["job"] == "sentence-recovery" and r["status"] == "defer_literals"}
    report, calls = recover(book, plan, before["index"], MODEL, store, scope, deferred=deferred)
    valid(calls == 0 and report == {k:v for k,v in before.items() if k != "preview"}, "recovery_changed")
    return {report["index"]: report}


def rebound(reader, n, book, plan, people, pilot, sealed, scope):
    from catalog.services.retrieval import discourse_notes as dn, discourse_reading as dr
    rows = {}
    for edition, i, handle, stamp in pilot["receipts"]:
        if edition != n:
            continue
        part = plan["parts"][i]
        data, _ = dr.prepare(book, plan, i)
        replies = []
        for block in dr.portions(data):
            token = dr.identity(block, book, part, MODEL)
            a = reader.ask("discourse-read", token, dr.PROMPT, block, dr.schema(block), scope)
            valid(a, "missing_response")
            replies.append(dr.quarantine(block, a))
        text = "".join(r[2] for r in data["focus"])
        row = dr.read(book, plan, i, MODEL, replies, [p for p in people if p in text])
        valid(i not in rows and row == reader.store.get(handle) and key(row) == stamp, "sentence_pin")
        rows[i] = row
    block, = [v for v in sealed["blocks"] if v["source"]["edition"] == book.source["edition"]]
    pair = list(rows)
    readings = list(rows.values())
    valid(pair == block["pair"] and readings == block["readings"], "reading_pair")
    body, schema, handle, _ = dn.prepare(book, plan, pair, readings, MODEL)
    answer = reader.ask("discourse-note", handle, dn.SYSTEM, body, schema, scope, limit=430)
    valid(answer == block["answer"], "note_answer")
    note = dn.inspect_note(book, plan, pair, readings, MODEL, answer)
    valid(key(note) == block["note"], "changed_note")
    return rows, [(pair, note)]


def audit(check, store):
    from deep_jobs import current_readings
    from catalog.services.academic_links import vocabulary
    from catalog.services.retrieval import reading_ledger as ledger, discourse_reading as dr
    start = time.monotonic()
    items, access, scope = shelf(check)
    report = locked(ROOT/"plan.json", PLAN)
    pilot = locked(ROOT/"pilot.json", PILOT_SHA)
    sealed = locked(BASE/"discourse-review-1.json", NOTES)
    leaves = store.get(SNAPSHOTS["leaves"])
    works = {i["work"] for i in items}
    vocab = vocabulary(works)
    valid(report["profile"] == signature(dr) and pilot["model"] == sealed["model"] == MODEL
          and pilot["lexicon"] == sealed["lexicon"] == key(vocab) and pilot["plan"] == PLAN
          and sealed["pilot"] == PILOT_SHA and len(sealed["blocks"]) == len(PILOT)
          and {r[0] for r in pilot["receipts"]} == set(PILOT)
          and key(leaves) == SNAPSHOTS["leaves"] and leaves["scope"] == SHA, "source_changed")
    people = names(vocab["entries"])
    reader = Reader(check, store, 0)
    totals, paragraphs, flags = Counter(), Counter(), Counter()
    sentence_flags, note_flags = Counter(), Counter()
    entries = []
    for n, item in enumerate(items, 1):
        book, plan = volume(item, access, store, check, scope)
        token, stamp = report["rows"][n-1]
        scheduled = store.get(token)
        valid(key(scheduled) == stamp and scheduled["snapshot"] == book.snapshot, "stale_plan")
        coverage = store.get(leaves["keys"][n-1])
        whole, _ = current_readings(book, plan, MODEL, store, scope)
        split = prior_split(book, plan, store, scope) if n == 35 else {}
        rows, notes = rebound(reader, n, book, plan, people, pilot, sealed, scope) if n in PILOT else ({}, [])
        result = ledger.reconcile(plan, coverage, scheduled["assignments"], MODEL, whole, split, rows, notes, check)
        scope()
        entries.append([item["edition"], key(result)])
        store.put(key(result), result)
        totals.update(result["counts"])
        paragraphs.update(result["leaf_states"])
        flags.update(result["flags"])
        sentence_flags.update(result["sentence_flags"])
        note_flags.update(result["note_flags"])
        if n in PILOT or n % 10 == 0:
            print("checked", n, "visited", totals["visited"], flush=True)
        if n % 4 == 0:
            time.sleep(.3)
    valid(dict(sentence_flags) == pilot["flags"] and totals["flagged"] == pilot["stats"]["flagged"]
          and reader.calls == 0 and key(vocabulary(works)) == key(vocab)
          and totals["sentences"] == report["totals"]["sentences"]
          and totals["windows"] == report["totals"]["windows"], "lost_input")
    scope()
    final = dict(scope=SHA, model=MODEL, inputs=[PLAN, PILOT_SHA, NOTES, RECOVERY, SNAPSHOTS["leaves"]],
                 code=[sha(Path(ledger.__file__)), sha(Path(__file__))], data=entries,
                 totals=dict(totals), paragraphs=dict(paragraphs), flags=dict(flags),
                 sentences=dict(sentence_flags), notes=dict(note_flags), calls=0)
    handle = key(final)
    store.put(handle, final)
    scope()
    print("receipt", handle, "seconds", round(time.monotonic()-start, 2), dict(totals),
          dict(paragraphs), dict(flags), dict(sentence_flags), dict(note_flags), flush=True)
    return dict(totals)


def main():
    def run(check, store):
        result = audit(check, store)
        check()
        desk.record(BASE, "coverage", "snapshot", result)
    try:
        guarded("reading-ledger", run)
    except Exception as exc:
        desk.record(BASE, "coverage", "paused" if isinstance(exc, InterruptedError) else "failed", {})
        raise


if __name__ == "__main__":
    safe(main)
