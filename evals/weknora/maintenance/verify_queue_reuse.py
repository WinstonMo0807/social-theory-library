"""Paired timings for one freshly authorized edition. No inference or checkpoint writes."""
from collections import Counter
import json
import resource
from time import monotonic_ns

from books import compile_book
from contexts.session import vm_activity
from maintenance import stl_schedule


def run(check, store, start, stop):
    from django.db import connection
    from catalog.services.academic_reading import authorized_volume, digest, ensure
    from catalog.services.research import compilation_intake as intake
    from d2_work import shelf

    with connection.cursor() as cursor:
        cursor.execute("show transaction_read_only")
        ensure(cursor.fetchone()[0] == "on", "readonly_required")
    items, access, current = shelf(check)
    ensure(1 <= start <= stop <= len(items), "wrong_range")
    fetch = compile_book.fetcher(store)
    old = fetch(fetch(fetch(stl_schedule.ANCHOR)["state"]["plan"])["source"])
    ensure(old["origin"]["code"] == intake.compiler.signature()
           and old["books"].keys() == {item["edition"] for item in items}, "changed_checkpoint")
    before = vm_activity()
    totals = Counter()
    peak = 0
    slot = intake.QueueSlot()
    for ordinal in range(start, stop + 1):
        item = items[ordinal-1]
        ed = item["edition"]
        part = fetch(old["books"][ed])
        ensure(part["edition"] == ed and part["ordinal"] == ordinal, "wrong_edition")
        entry = part["entry"]
        row = Counter(editions=1)
        # Alternate the reference arm to reduce simple ordering bias.
        order = ("plain", "cold", "resume") if ordinal % 2 else ("cold", "resume", "plain")
        for step in order:
            current()
            t0 = monotonic_ns()
            actual = intake.current_item(ed, item["rev"], access)
            ensure(all(item[k] == v for k, v in actual.items()), "different_scope")
            book = authorized_volume(actual, access, check)
            t1 = monotonic_ns()
            previous = slot.entry
            work = intake.prepare(book, compile_book.MODEL, check,
                                  slot=None if step == "plain" else slot, owner=ed)
            t2 = monotonic_ns()
            row[step + "_open_us"] = (t1 - t0) // 1000
            row[step + "_us"] = (t2 - t1) // 1000
            ensure(digest(work.queue) == part["queue"] and
                   digest(work.atlas) == work.queue["atlas"], "queue_mismatch")
            if step == "resume":
                row["hit"] = int(previous is not None and previous is slot.entry)
                peak = max(peak, sum(map(len, slot.entry or ())))
                _, _, summary = work.recover(fetch(part["legacy"]), fetch(entry["ledger"]),
                                             entry, fetch, check)
                ensure(summary == part["summary"], "recovery_mismatch")
                row.update({k:summary["counts"][k] for k in ("first","second","drafts")})
                row.update(pages=len(book.pages), **work.queue["counts"])
            del work, book
        current()
        totals.update(row)
        print("checked", ordinal, row["hit"], row["plain_us"], row["cold_us"],
              row["resume_us"], flush=True)
    after = vm_activity()
    print("summary", json.dumps(dict(totals=totals, first=start, last=stop, max_slot=peak,
                                     max_rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                                     swapout_bytes=after[1]-before[1], room=[before[0],after[0]])))
