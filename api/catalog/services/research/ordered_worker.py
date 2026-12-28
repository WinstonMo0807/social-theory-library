"""One bounded chapter step on the original subscription, demand and worker.

Raw replies and split decisions are immutable. A chapter checkpoint is usable
only after replay against the authorized original. No response is publishable.
"""
from collections import Counter
from contextlib import contextmanager
import logging

from django.db import transaction
from django.utils import timezone

from catalog.models import CurationArtifact, KnowledgeCompilation
from common.task_runtime import complete_demand
from ingestion.services.ai_client import AIServiceUnavailable
from ..academic_reading import authorized_volume, digest, ensure
from ..intelligence import _guard, identity, schedule
from . import book_compilation as bc, compilation_intake as intake
from . import subscription_review as review

VERSION = review.VERSION
LOG = logging.getLogger(__name__)
_QUEUE = intake.QueueSlot()


class Journal(review.Chapter):
    """The existing reader's store interface scoped to one run and physical group."""
    def __init__(self, run, lease, ticket, group, binding, check):
        super().__init__(run, group, binding, check)
        self.check = check
        self.run, self.lease, self.ticket = run, lease, ticket
        self.writes = 0
        self.recovery_required = True
        self.manual = {}
        self._request = self._meter = None

    def resume(self, prior_key):
        """Only elide the extra no-inference sweep, never the source or binding checks."""
        self.recovery_required = (bool(self.cache) if prior_key is None
                                  else prior_key != self._inventory())

    def checkpoint_key(self, used):
        # Never mark a receipt outside the verified chapter as already incorporated.
        return self._inventory() if self.answer_keys() == used else digest(self.manifest)

    def current(self):
        self.check()
        _guard(self.run, self.lease)
        ensure(self.ticket == intake._subscription(self.run.pk, self.run.version), "source_changed")

    @contextmanager
    def locked(self):
        with transaction.atomic():
            KnowledgeCompilation.objects.select_for_update().get(pk=self.run.scope["compilation_id"])
            now = _guard(self.run, self.lease, lock=True)
            ensure(now.status == "running" and now.input_hash == self.run.input_hash
                   and now.model_identity == self.run.model_identity, "changed_run")
            self.current()
            yield now

    def event(self, job, key, status, **fields):
        LOG.info("ordered reader %s %s %s %s", self.run.pk, job, status, fields)

    def observe_stream(self, elapsed_ms, metrics):
        """No prompts or client data. Missing provider counters remain unknown."""
        ensure(self._request is not None and self._meter is None, "unbound_stream")
        fields = ("prompt_eval_count", "eval_count", "load_duration", "prompt_eval_duration",
                  "eval_duration", "total_duration")
        tokens = {k:metrics[k] for k in fields
                  if type(metrics.get(k)) is int and 0 <= metrics[k] < 2**63}
        self._meter = (self._request, elapsed_ms, tokens)

    def put(self, key, value):
        if key in self.cache:
            ensure(self.cache[key] == value, "conflicting_answer")
            return
        measurement = {}
        if self._meter is not None:
            handle, duration, tokens = self._meter
            cutoff = (key == digest(["ordered-truncation", handle]) and
                      value == {"request":handle, "issue":"incomplete"})
            if key == handle or cutoff:
                measurement = dict(elapsed_ms=duration, usage=dict(
                    model_calls=1, tokens=tokens, cost=None, incomplete=cutoff))
        stamp = digest(value)
        with self.locked() as now:
            CurationArtifact.objects.create(run=now, stage=2, unit="answer:"+key,
                input_manifest=self.manifest, schema_version=VERSION, status="waiting",
                model_identity=now.model_identity, executor_id=self.lease.executor_id,
                output=value, output_hash=stamp, cache_key=key, **measurement)
        if measurement:
            self._meter = None
        self.cache[key] = value
        self._stamps[key] = stamp
        self.writes += 1

    def step(self, job, key, infer, current):
        current()
        if key not in self.cache:
            self._request, self._meter = key, None
            try:
                value = infer()
            finally:
                self._request = None
            current()
            ensure(value["input"] == key, "wrong_input")
            self.put(key, value)
        return self.cache[key]


def replay(work, store, history, empty, group, state):
    if state is None:
        return empty, [], group
    ensure(state["root"] == group["root"], "wrong_chapter")
    ledger = bc.rp.project(work.queue, work.atlas, history, state["replies"])
    records, _, summary = work.recover(history, ledger, state["entry"], store.fetch, store.check)
    current = bc.select(summary, group["root"])
    ensure(current["counts"] == state["counts"] and current["id"] == group["id"], "changed_counts")
    return ledger, records, current


def advance(work, store, history, empty, group, prior, read):
    """Only the selected group has replies in this projection. Other groups stay untouched."""
    ledger, records, current = replay(work, store, history, empty, group, prior)
    store.current()
    updated, bound, summary = read(store, work, history, ledger, records, current)
    ensure(ledger["replies"].items() <= updated["replies"].items(), "lost_answer")
    result = bc.select(summary, group["root"])
    state = dict(root=group["root"], counts=result["counts"], replies=updated["replies"],
                 entry=bc.edition_entry(work.book, updated, bound))
    replay(work, store, history, empty, group, state)
    ensure(result["stage"] == "review" or store.writes or updated != ledger or bound != records
           or getattr(store, "manual", None),
           "no_progress")
    return state, result["stage"] == "review"


def _finish(store, state, ordinal, last, advance_cursor, counts, binding):
    with store.locked() as run:
        manifest = store.manifest
        used = set(state["replies"]) | {r[3] for r in state["entry"]["bindings"]}
        key = store.manual_key(state, store.manual) if store.manual else store.checkpoint_key(used)
        CurationArtifact.objects.update_or_create(run=run, stage=1, unit=f"ordered-group:{ordinal}",
            defaults=dict(input_manifest=manifest, output=state, output_hash=digest(state),
                          cache_key=key, error=store.manual, schema_version=VERSION, status="succeeded",
                          executor_id=store.lease.executor_id, model_identity=run.model_identity))
        run.artifacts.filter(stage=2, input_manifest=manifest, cache_key__in=used).update(status="succeeded")
        complete_demand(store.lease.demand_id, store.lease.lease_token, executor_id=store.lease.executor_id)
        cursor = ordinal + int(advance_cursor)
        run.coverage = dict(run.coverage, ordered_reader=binding, next_group=cursor,
                            ordered_counts=dict(counts), analysis_complete=False,
                            interpretation_status="pending_human_review" if cursor == last else "reading")
        if cursor == last:
            ensure(counts["first"] == counts["lines"], "lost_first_pass")
            pending = counts["lines"] - counts["second"]
            if pending:
                run.error = dict(code="ordered_manual", message=f"仍有 {pending} 处单句需核对原页，未计入二读。")
            run.status, run.finished_at, run.stage = "partial", timezone.now(), 2
        else:
            run.status = "waiting"
            run.version += 1
        run.save(update_fields=["version","stage","coverage","status","error","finished_at","updated_at"])
        if cursor != last:
            schedule(run)


def execute(run, config, lease, session):
    """One owner. An interrupted or resumed ordered run must never fall through to legacy analysis."""
    ensure(config.enabled and config.profile_key == run.profile_key
           and identity(config) == run.model_identity, "changed_profile")
    if not run.coverage.get("ordered_owner"):
        # Reserve even if the very first admission is deferred. A worker restart
        # without the reader plugin must not silently switch the job to legacy.
        with transaction.atomic():
            now = _guard(run, lease, lock=True)
            ensure(not now.artifacts.exists() and not now.coverage.get("ordered_reader"), "existing_work")
            now.coverage = dict(now.coverage, ordered_owner=VERSION, analysis_complete=False)
            now.save(update_fields=["coverage","updated_at"])
    else:
        ensure(run.coverage["ordered_owner"] == VERSION, "ordered_protocol_changed")
    continuing = False
    try:
        with session(config) as reader:
            reader.check()
            ticket = intake._subscription(run.pk, run.version)
            item, access, structure, signature, requested, model = ticket
            book = authorized_volume(item, access, reader.check)
            ensure((book.source["structure"], book.source["structure_hash"]) ==
                   (structure, signature), "changed_structure")
            owner = digest([VERSION, str(run.pk), str(run.created_by_id), requested, run.input_hash,
                            structure, signature, model])
            work = intake.prepare(book, reader.model, reader.check, slot=_QUEUE, owner=owner)
            binding = review.binding(requested, run, model, work.queue)
            history, empty, summary = work.start()
            groups = [g for g in summary["groups"] if g["counts"]["lines"]]
            ordinal = run.coverage.get("next_group", 0)
            ensure(type(ordinal) is int and 0 <= ordinal < len(groups), "wrong_cursor")
            group = groups[ordinal]
            store = Journal(run, lease, ticket, group, binding, reader.check)
            with store.locked() as now:
                if "ordered_reader" not in now.coverage:
                    ensure(not now.artifacts.exists() and not ordinal, "existing_work")
                    now.coverage = dict(now.coverage, ordered_reader=binding, next_group=0,
                                        analysis_complete=False, interpretation_status="reading")
                    now.save(update_fields=["coverage","updated_at"])
                ensure(now.coverage["ordered_reader"] == binding and
                       now.coverage["next_group"] == ordinal, "changed_queue")
            saved = {a.unit:a for a in run.artifacts.filter(stage=1, unit__startswith="ordered-group:")}
            counts = Counter(lines=work.queue["counts"]["lines"], first=0, second=0, drafts=0)
            prior = prior_key = None
            for index, row in enumerate(groups[:ordinal+1]):
                previous = saved.pop(f"ordered-group:{index}", None)
                if index == ordinal and previous is None:
                    break
                ensure(previous is not None, "missing_group")
                state = review.receipt(previous, dict(group=row["id"], binding=binding))
                if index == ordinal:
                    prior, prior_key = state, previous.cache_key
                    break
                if state["counts"]["second"] != row["counts"]["lines"] or previous.error:
                    prior_store = review.Chapter(run, row, binding, reader.check)
                    ensure(state["counts"]["lines"] == row["counts"]["lines"]
                           and state["root"] == row["root"]
                           and previous.cache_key == prior_store.manual_key(state, previous.error),
                           "changed_manual_gap")
                    del prior_store
                counts.update({k:state["counts"][k] for k in ("first","second","drafts")})
            ensure(not saved, "unexpected_group")
            store.resume(prior_key)
            state, done = advance(work, store, history, empty, group, prior, reader.read)
            counts.update({k:state["counts"][k] for k in ("first","second","drafts")})
            reader.check()
            advance_cursor = done or bool(store.manual)
            _finish(store, state, ordinal, len(groups), advance_cursor, counts, binding)
        continuing = not (advance_cursor and ordinal + 1 == len(groups))
    except InterruptedError:
        raise AIServiceUnavailable("顺读暂停，保留已收回的答复。") from None
    finally:
        if not continuing:
            _QUEUE.entry = None
