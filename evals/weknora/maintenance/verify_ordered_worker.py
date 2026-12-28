"""Replay the worker's per-group checkpoints from committed local responses, without an inference."""
from collections import Counter
from contextlib import redirect_stdout
from io import StringIO
from time import monotonic

from books import compile_book
from maintenance import stl_schedule, subscription_reading


def _resume_check(work, history, empty, group, state, cache, check):
    """Reconstruct a chapter in memory and time only the optional crash search."""
    from types import SimpleNamespace
    from catalog.services.academic_reading import digest, ensure
    from catalog.services.research import ordered_worker as worker

    rows = [SimpleNamespace(unit="answer:"+k, cache_key=k, output=v, output_hash=digest(v),
                            model_identity=work.queue["model"]) for k,v in cache.items()]
    run = SimpleNamespace(model_identity=work.queue["model"],
                          artifacts=SimpleNamespace(filter=lambda **kwargs:rows))
    journal = worker.Journal(run, None, None, group, digest(work.queue), check)
    # The corpus is under the enclosing read-only source guard. There is no real task lease here.
    journal.current = check
    used = set(state["replies"]) | {b[3] for b in state["entry"]["bindings"]}
    start = monotonic()
    journal.resume(journal.checkpoint_key(used))
    stamp_us = round((monotonic()-start)*1e6)
    ensure(not journal.recovery_required, "unexpected_sweep")
    journal.resume(digest(journal.manifest))
    ensure(journal.recovery_required, "legacy_not_rechecked")
    ledger, records, current = worker.replay(work, journal, history, empty, group, state)
    start = monotonic()
    with redirect_stdout(StringIO()):
        updated, restored, again = subscription_reading.replay(journal, work, history,
                                                                ledger, records, current)
    sweep_us = round((monotonic()-start)*1e6)
    ensure(ledger == updated and records == restored and
           worker.bc.select(again, group["root"]) == current, "missed_recovery")
    return dict(partial=1, stamp_us=stamp_us, sweep_us=sweep_us,
                receipts=len(cache), decisions=len(cache)-len(used))


def _compare(item, access, part, store, check, resume=False):
    from catalog.services.academic_reading import authorized_volume, ensure
    from catalog.services.research import compilation_receipts, compilation_intake, ordered_worker

    fetch = compile_book.fetcher(store)
    queue, entry = fetch(part["queue"]), part["entry"]
    ensure(queue["model"] == subscription_reading.Local.model and
           item["edition"] == part["edition"], "changed_model_or_book")
    book = authorized_volume(item, access, check)
    work = compilation_intake.Intake(book, book.plan(check), fetch(queue["atlas"]), queue)
    history, empty, initial = work.start()
    ledger = fetch(entry["ledger"])
    allowed = dict(ledger["replies"])
    allowed.update({row[3]: row[4] for row in entry["bindings"]})
    branch = compilation_receipts.Branch(store)

    receipt = compilation_receipts.bound(fetch, ledger, entry)

    class ReadOnly:
        writes = 0
        current = staticmethod(check)
        def get(self, key):
            value = self.lookup(key)
            if resume and value is not None:
                cache[key] = value
            return value

        def lookup(self, key):
            if key in allowed:
                return self.fetch(key, allowed[key])
            # The old reader may need a truncation or split decision. Never
            # extend scope to answers from another run in the same archive.
            other = branch.get(key)
            if isinstance(other, dict) and other.get("request") and (other.get("issue") == "incomplete"
                                                   or other.get("version") == "long-2"):
                return other

        fetch = staticmethod(receipt)

    reader = ReadOnly()
    reader.check = check
    counts = Counter(editions=1, lines=queue["counts"]["lines"])
    replies, bindings = {}, []
    for group, expected in zip(initial["groups"], part["summary"]["groups"], strict=True):
        check()
        ensure(group["id"] == expected["id"], "wrong_chapter")
        if not expected["counts"]["first"]:
            ensure(not expected["counts"]["second"], "orphan")
            continue
        cache = {}
        log = StringIO()
        with redirect_stdout(log):
            state, done = ordered_worker.advance(work, reader, history, empty, group, None,
                                                 subscription_reading.replay)
        ensure("calls 0 " in log.getvalue() and state["counts"] == expected["counts"]
               and done == (expected["stage"] == "review"), "changed_group")
        if resume and not done:
            counts.update(_resume_check(work, history, empty, group, state, cache, check))
        counts.update(groups=1, complete=int(done))
        counts.update({k:state["counts"][k] for k in ("first", "second", "drafts")})
        ensure(not replies.keys() & state["replies"].keys(), "duplicate_role")
        replies.update(state["replies"])
        bindings.extend(state["entry"]["bindings"])
    ensure(replies == ledger["replies"] and bindings == entry["bindings"], "missing_response")
    counts.update(initial_replies=len(replies), second_replies=len(bindings))
    return dict(counts)


def verify(check, store, start, stop, report, *, resume=False):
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
    for ordinal in range(start, stop + 1):
        current()
        begin = monotonic()
        item = items[ordinal-1]
        row = _compare(item, access, fetch(old["books"][item["edition"]]), store, check, resume)
        current()
        report(ordinal, row, round(monotonic()-begin, 3))
