"""Read-only comparison with the 29th checkpoint. No ranking questions or model calls."""
from collections import Counter
from time import monotonic

from books import compile_book
from maintenance import stl_schedule


def _compare(item, ordinal, access, old, fetch, check):
    from catalog.services.academic_reading import authorized_volume, digest, ensure
    from catalog.services.research import compilation_intake as intake

    ed = item["edition"]
    actual = intake.current_item(ed, item["rev"], access)
    ensure(all(item[k] == value for k, value in actual.items()), "different_scope")
    book = authorized_volume(actual, access, check)
    work = intake.prepare(book, compile_book.MODEL, check)
    part = fetch(old["books"][ed])
    ensure(part["ordinal"] == ordinal and part["edition"] == ed and
           digest(work.queue) == part["queue"], "queue_mismatch")
    entry = part["entry"]
    _, _, summary = work.recover(fetch(part["legacy"]), fetch(entry["ledger"]), entry, fetch, check)
    ensure(summary == part["summary"], "recovery_mismatch")
    return dict(editions=1, pages=len(book.pages), characters=work.plan["characters"],
                blank_pages=len(work.plan["blank"]), **work.queue["counts"],
                **{k:summary["counts"][k] for k in ("first", "second", "drafts")})


def verify(check, store, start, stop, report):
    from django.db import connection
    from catalog.services.academic_reading import ensure
    from catalog.services.research import book_compilation
    from d2_work import shelf

    with connection.cursor() as cursor:
        cursor.execute("show transaction_read_only")
        ensure(cursor.fetchone()[0] == "on", "readonly_required")
    items, access, current = shelf(check)
    ensure(1 <= start <= stop <= len(items), "wrong_range")
    fetch = compile_book.fetcher(store)
    plan = fetch(fetch(stl_schedule.ANCHOR)["state"]["plan"])
    old = fetch(plan["source"])
    ensure(old["origin"]["code"] == book_compilation.signature()
           and old["books"].keys() == {item["edition"] for item in items}, "changed_checkpoint")
    totals = Counter()
    for ordinal in range(start, stop + 1):
        current()
        begin = monotonic()
        row = _compare(items[ordinal-1], ordinal, access, old, fetch, check)
        current()
        report(ordinal, row, round(monotonic()-begin, 3))
        totals.update(row)
    return dict(totals)
