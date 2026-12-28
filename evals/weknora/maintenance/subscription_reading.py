"""In-process adapter for the isolated Mac worker. No daemon, account or deployment change."""
from contextlib import contextmanager
import fcntl
import json
from time import monotonic_ns

from maintenance import stl_schedule
from contexts import preflight, session
from books import compile_book, shelf_session
from d2_voice_cycle import resident
from pressure_guard import mac_level
from resource_cycle import inactive
from theory_local import NAME


def replay(store, work, history, ledger, records, group):
    """Use exactly the same first and second reader, with a model-call ceiling of zero."""
    return compile_book.run_group(store, store.check, None, store.current, work.book, work.plan,
        work.atlas, work.queue, history, ledger, records, group, 0)


class MeasuredBudget(shelf_session.BatchBudget):
    """Observe one last frame after the existing admission, pressure and keepalive checks."""

    def monitor(self, client, calls, check):
        guarded = super().monitor(client, calls, check)
        journal = self.parent.store

        class TimedStream:
            @contextmanager
            def stream(self, *args, **kwargs):
                started = monotonic_ns()
                with guarded.stream(*args, **kwargs) as response:
                    self.response, self.last = response, None
                    try:
                        yield self
                    finally:
                        elapsed = (monotonic_ns() - started) // 1_000_000
                        last, self.last = self.last, None
                        # The reader may return or raise on this frame without advancing the iterator.
                        if last is not None:
                            try:
                                frame = json.loads(last)
                            except (ValueError, RecursionError):
                                frame = None
                            if (isinstance(frame, dict) and frame.get("done") is True
                                    and frame.get("model") == NAME and "error" not in frame):
                                journal.observe_stream(elapsed, frame)

            def raise_for_status(self):
                return self.response.raise_for_status()

            def iter_lines(self):
                for line in self.response.iter_lines():
                    self.last = line
                    yield line

        return TimedStream()


def manual_locations(store, work, history, ledger, records, summary, root):
    """Use the shelf's split audit and reading desk cards. Do not store excerpts."""
    from books import pass_audit
    from catalog.services.academic_reading import digest, ensure
    from catalog.services.research import book_compilation as bc, reading_interruptions

    entry = bc.edition_entry(work.book, ledger, records)
    part = dict(entry=entry, summary=summary, ordinal=0, edition=work.book.source["edition"],
                queue=digest(work.queue), legacy=digest(history))
    snapshots = {digest(work.atlas):work.atlas, entry["ledger"]:ledger,
                 part["queue"]:work.queue, part["legacy"]:history}

    def fetch(handle, stamp=None):
        if stamp is None:
            return snapshots[handle]
        return store.fetch(handle, stamp)

    # This ledger belongs to one chapter only. No old trial or other book can satisfy a gap.
    interruptions = []
    counts, groups = pass_audit.analyze(work.book, part, work.queue, records, fetch, store,
                                         store.check, interruptions=interruptions)
    ensure(set(groups) <= {str(root)}, "foreign_chapter")
    gaps = [(r, h, a, b, kind) for _, r, h, a, b, kind in interruptions
            if kind == "manual" and b == a+1 and r == root]
    ensure(len(gaps) == counts["blocked_single"], "ambiguous_manual_gap")
    from catalog.services.research.subscription_review import locations
    cards = reading_interruptions.cards(work.book, part, gaps, fetch, "", store.check)
    places = locations(work.book, cards)
    ensure(len(places) == len(gaps), "missing_manual_location")
    return places


def manual_only(store, work, history, root, result):
    """Do not advance over any pending first reading, split, or retry."""
    from catalog.services.academic_reading import digest
    from catalog.services.research import book_compilation as bc
    ledger, records, summary = result
    group = bc.select(summary, root)
    pending = group["counts"]["need_second"]
    if group["counts"]["need_first"] or not pending:
        return False
    failures = sum(row.get("issue") == "incomplete" for row in store.cache.values())
    if failures < 2 * pending:
        return False
    # A normal unfinished packet is enough to continue. Avoid a full audit at each batch end.
    for index in group["runs"]:
        gaps = summary["runs"][index]["gaps"]
        if not gaps:
            continue
        rows = bc.rp.rq.reopen(work.book, work.plan, work.atlas, work.queue,
                               index, work.queue["model"], store.check)
        for _, _, start, stop in gaps:
            for a in range(start, stop):
                store.check()
                retry = bc.oc.retry_request(work.book, rows, a, a+1, work.queue["model"])[0]
                if store.get(digest(["ordered-truncation", retry])) is None:
                    return False
    places = manual_locations(store, work, history, ledger, records, summary, root)
    if len(places) != pending:
        return False
    store.manual = dict(code="ordered_manual", locations=places,
                        message=f"本组有 {pending} 处单句二读及补读均未完整返回，需核对原页。")
    return True


class Local:
    model = compile_book.MODEL

    def __init__(self, check):
        self.check = check

    def read(self, store, work, history, ledger, records, group):
        # Recover a committed answer even if the prior worker died before the group checkpoint.
        if store.recovery_required:
            updated, restored, summary = replay(store, work, history, ledger, records, group)
            result = updated, restored, summary
            if (manual_only(store, work, history, group["root"], result)
                    or updated != ledger or restored != records):
                return result
        watch, parent = shelf_session.limited(store, self.check)

        def admit(calls):
            preflight.before_stream(calls, watch, shelf_session.reading_pause, preflight.continuity,
                                    inactive, resident, self.model)
            store.current()

        preflight.reserve(session.Probe(), shelf_session.reading_pause, preflight.continuity,
                          lambda check: inactive() and not resident(check), heavy=True, watch=watch)
        budget = MeasuredBudget(parent, mac_level,
            ready=lambda: shelf_session.require_ready(store, work.book.snapshot), admit=admit)
        result = compile_book.run_group(store, watch, budget, store.current, work.book, work.plan,
            work.atlas, work.queue, history, ledger, records, group, 1)
        manual_only(store, work, history, group["root"], result)
        return result


@contextmanager
def local_session(config):
    if (config.provider != "ollama" or config.public_endpoint or config.api_key or
            config.base_url.rstrip("/") != "http://127.0.0.1:11434" or config.model != NAME or
            config.temperature != 0 or config.max_output_tokens < 1200):
        raise ValueError("ordered_local_profile_required")
    root = stl_schedule.BROKER
    stl_schedule.safe_dir(root)
    with (root/"book-session.lock").open("rb") as fence:
        try:
            fcntl.flock(fence, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise InterruptedError("busy") from None
        state = json.loads(stl_schedule.raw(stl_schedule.JOB/"progress.json"))
        if (state.get("phase") != "finished" or state.get("hold")
                or state.get("code") != stl_schedule.code_id()):
            raise InterruptedError("scheduled_work_first")
        if not (root/"queue.sock").is_socket() or shelf_session.reading_pause() or not preflight.continuity():
            raise InterruptedError("scheduler_unavailable")
        session.desk.verify_directory(session.ROOT)
        probe = session.Probe()

        def sample():
            return 1 if probe.read() == 1 else "pause"

        with session.TrialGuard(session.ROOT, "ordered-subscription", read=sample) as guard:
            yield Local(guard.check)


def install():
    """Call only at startup of the existing isolated worker with an explicit profile."""
    from django.conf import settings
    if not settings.MAC_ORDERED_INTAKE_PROFILE or settings.INTELLIGENCE_EXECUTION != "local":
        raise ValueError("ordered_profile_required")
    settings.MAC_ORDERED_READER = local_session
