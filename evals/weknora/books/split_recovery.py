"""Reconstruct every second-pass cut in the chosen section, never count an unfinished answer."""
from collections import Counter
from pathlib import Path

from books.compile_book import fetcher
from books.knowledge import reopen
from contexts.session import protected, safe
from d2_discourse_plan import valid, key, sha
from d2_ordered_units import split_plan
from d2_ordered_wiki import sources

BEFORE = "9ea91571b92a3a49d8dcbe0f17ff0ad8840d0d3fd362356368d0b51475b4c072"
AFTER = "22cc2a0315e0e08c21994c6dfe0dfa2ee58deb1ee8c727ab620d6ea064c5cf71"


def run(check, store):
    from catalog.services.research import book_compilation as bc
    import ordered_desk as ui
    items, access, _, _, preview, events, off, current = sources(check)
    source, receipt = ui.compilation(ui.latest())
    prior = ui.artifact(BEFORE)
    item = items[3]
    ed = item["edition"]
    valid(len(items)==58 and source["checkpoint"] == AFTER and prior["origin"] == receipt["origin"]
          and receipt["origin"]["edits"] == key(events) and receipt["origin"]["preview"] == preview
          and {e for e, k in receipt["books"].items() if prior["books"][e] != k} == {ed}, "changed")
    data = ui.artifact(receipt["books"][ed])
    old = ui.artifact(prior["books"][ed])
    book, records, queue, _ = reopen(item, access, data, check)
    group = bc.select(data["summary"], 8)
    previous = {b[-1] for b in old["entry"]["bindings"]}
    valid(previous <= {r["id"] for r in records} and data["entry"]["ledger"] == old["entry"]["ledger"],
          "changed_records")
    fresh = {r["source"]["input"]:r for r in records if r["id"] not in previous}
    fetch = fetcher(store)
    ledger = fetch(data["entry"]["ledger"])
    atlas = fetch(queue["atlas"])
    from catalog.services.research import compilation_receipts as journal
    branch = journal.Branch(store)
    bound = journal.bound(fetch, ledger, data["entry"])
    packets = bc.oc.packets(book, book.plan(check,780), atlas, queue, ledger, queue["model"],
                            lambda handle:bound(handle,ledger["replies"][handle]), check)
    stats, issues, labels, reasons = Counter(), [], Counter(), Counter()
    ids = {r["source"]["input"]:r for r in records}
    pending = set()
    seen = set()

    def walk(packet, rows, a, b, retry=False):
        check()
        fn = bc.oc.retry_request if retry else bc.oc.request
        handle = fn(book, rows, a, b, queue["model"])[0]
        plan = split_plan(branch, handle, a, b)
        failure = branch.get(key(["ordered-truncation",handle]))
        if handle in ids:
            rec = ids[handle]
            valid(not failure and not plan and handle not in seen
                  and rec["source"]["initial"] == packet.handle and rec["start"] == a and rec["stop"] == b,
                  "not_complete")
            seen.add(handle)
            stats["complete"] += b-a
            if handle in fresh:
                stats.update(new=b-a, entries=len(rec["entries"]), holds=len(rec["holds"]))
                labels.update(c["state"] for c in rec["coverage"])
                reasons.update(k for _, k in rec["holds"])
                for line in rec["coverage"]:
                    stats["selected"] += len(line["uses"])
                    stats["unselected"] += int(not line["uses"])
            return b-a
        valid(branch.get(handle) is None, "recover_first")
        if failure:
            valid(failure == dict(request=handle, issue="incomplete") and not plan, "bad_failure")
            stats["failed"] += 1
        if plan:
            stats["planned"] += 1
        if not (failure or plan) or retry:
            stats["pending"] += b-a
            if retry and failure:
                stats["unresolved_single"] += 1
            pending.update((packet.run,i) for i in range(a,b))
            return 0
        if b-a == 1:
            restored = walk(packet, rows, a, b, True)
        else:
            half = (a+b)//2
            restored = walk(packet, rows, a, half)+walk(packet, rows, half, b)
        if failure:
            issues.append([handle, packet.run, a, b, restored])
        return restored

    for packet, rows in packets:
        if packet.run in group["runs"]:
            for a,b in bc.oc.partition(book, rows, packet):
                walk(packet, rows, a, b)
    expected = {(n, j) for n in group["runs"] for phase, _,a,b in data["summary"]["runs"][n]["gaps"]
                if phase == "second" for j in range(a,b)}
    current()
    valid(seen >= fresh.keys() and pending==expected and stats["complete"]==group["counts"]["second"]
          and stats["pending"]==len(pending)==group["counts"]["need_second"] and
          ui.compilation(ui.latest())[0]==source, "partial")
    obj = dict(start=BEFORE, end=AFTER, root=8, edition=ed, program=sha(Path(__file__)),
               totals=dict(stats), labels=dict(labels), reasons=dict(reasons), intervals=issues,
               academic_review=None)
    uid=key(obj)
    store.put(uid,obj)
    valid(store.get(uid)==obj,"lost")
    print(uid, dict(stats), dict(labels), dict(reasons), [(b-a, covered) for _,_,a,b,covered in issues])


if __name__ == "__main__":
    safe(lambda:protected("split-recovery", False, run))
