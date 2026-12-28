"""Source-only checks shared by the local reading worker and the authorized Mac desk."""
from django.db.models import F
from django.db.models.functions import Length

from catalog.models import KnowledgeCompilation
from ..academic_reading import authorized_volume, digest, ensure
from ..discovery_sources import source_queryset
from ..knowledge_core import require_editor
from ..knowledge_sources import require_revision_access
from ..semantic_search import viewer_access_statuses
from . import book_compilation as bc, compilation_intake as intake, reading_interruptions as gaps

VERSION = "ordered-worker-1"


def binding(requested, run, model, queue):
    return digest([VERSION, requested, run.input_hash, model, queue, bc.signature()])


class Chapter:
    def __init__(self, run, group, binding, check):
        self.manifest = dict(group=group["id"], binding=binding)
        self.cache = {}
        self._stamps = {}
        for row in run.artifacts.filter(stage=2, schema_version=VERSION,
                                        input_manifest=self.manifest):
            check()
            ensure(row.unit == "answer:"+row.cache_key and digest(row.output) == row.output_hash
                   and row.model_identity == run.model_identity, "damaged_answer")
            self.cache[row.cache_key] = row.output
            self._stamps[row.cache_key] = row.output_hash

    def _inventory(self):
        # Include truncation and split decisions. The full answers were verified on load.
        return digest(["ordered-journal-1", self.manifest, self._stamps])

    def answer_keys(self):
        return {k for k, value in self.cache.items() if "input" in value}

    def manual_key(self, state, notice):
        """An unfinished chapter may only be passed with a bound, non-empty review list."""
        counts = state["counts"]
        locations = notice.get("locations", [])
        ensure(not counts["need_first"] and counts["first"] == counts["lines"]
               and 0 < counts["need_second"] == counts["lines"] - counts["second"] == len(locations)
               and notice.get("code") == "ordered_manual"
               and len({loc["evidence"] for loc in locations}) == len(locations),
               "incomplete_chapter")
        used = set(state["replies"]) | {b[3] for b in state["entry"]["bindings"]}
        ensure(self.answer_keys() == used, "unbound_answer")
        return digest(["ordered-manual-1", self._inventory(), state, notice])

    def get(self, key):
        return self.cache.get(key)

    def fetch(self, key, stamp):
        value = self.get(key)
        ensure(value is not None and digest(value) == stamp, "missing_answer")
        return value


def receipt(row, manifest):
    ensure(row.schema_version == VERSION and row.input_manifest == manifest
           and row.output_hash == digest(row.output) and row.status == "succeeded", "changed_checkpoint")
    return row.output


def subscriptions(actor):
    """Only explicitly enabled, current, published whole-book subscriptions with actual gaps."""
    require_editor(actor)
    allowed = source_queryset("edition", viewer_access_statuses(authenticated=True))
    return KnowledgeCompilation.objects.filter(
        enabled=True, pending_refresh=False, updated_by__is_active=True,
        execution_mode="provider", edition__in=allowed, latest_run__edition_id=F("edition_id"),
        latest_run__created_by_id=F("updated_by_id"), latest_run__execution_mode="provider",
        latest_run__profile_key=F("profile_key"), latest_run__scope__mode="whole",
        latest_run__document_revision_id=F("edition__active_catalog_revision__document_revision_id"),
        latest_run__coverage__ordered_owner=VERSION, latest_run__plan_version=2,
        latest_run__status__in=("partial", "running", "waiting", "waiting_resource", "waiting_executor"),
        latest_run__artifacts__stage=1, latest_run__artifacts__schema_version=VERSION,
        latest_run__artifacts__status="succeeded", latest_run__artifacts__error__code="ordered_manual",
    ).distinct()


def shelf(actor):
    fields = ("edition_id", "edition__work__title", "latest_run_id", "latest_run__version",
              "latest_run__coverage__next_group", "latest_run__document_revision_id",
              "edition__active_catalog_revision_id",
              "edition__active_catalog_revision__reader_asset_id")
    return {str(ed):dict(title=title, task=str(run), version=version, next_group=position, rev=str(rev),
                         publication=str(pub), asset=str(asset))
            for ed, title, run, version, position, rev, pub, asset in subscriptions(actor).values_list(*fields)}


def _current(actor, edition, item):
    sub = subscriptions(actor).filter(edition_id=edition, latest_run_id=item["task"],
        latest_run__version=item["version"], latest_run__coverage__next_group=item["next_group"],
        edition__active_catalog_revision_id=item["publication"]).select_related(
        "updated_by", "latest_run__document_revision__asset").get()
    run = sub.latest_run
    require_revision_access(run.document_revision, actor, editorial=True)
    ticket = intake.subscription_source(sub)
    ensure(ticket[0]["rev"] == item["rev"] and ticket[0]["asset"] == item["asset"]
           and run.coverage.get("ordered_owner") == VERSION, "changed_task")
    return run, ticket


def _locations(work, group, chapter, row, history, check):
    """Recreate the actual chapter's missing intervals and the original review card IDs."""
    book, queue = work.book, work.queue
    state = receipt(row, chapter.manifest)
    ensure(row.cache_key == chapter.manual_key(state, row.error)
           and state["root"] == group["root"], "changed_manual_gap")
    ledger = bc.rp.project(queue, work.atlas, history, state["replies"])
    _, _, summary = work.recover(history, ledger, state["entry"], chapter.fetch, check)
    ensure(bc.select(summary, group["root"])["counts"] == state["counts"], "changed_group")
    part = dict(entry=state["entry"], summary=summary, edition=book.source["edition"],
                queue=digest(queue), legacy=digest(history))
    snapshots = {part["queue"]:queue, part["legacy"]:history, queue["atlas"]:work.atlas,
                 state["entry"]["ledger"]:ledger}

    def fetch(handle, stamp=None):
        return snapshots[handle] if stamp is None else chapter.fetch(handle, stamp)

    pending = []
    for index in group["runs"]:
        slices = summary["runs"][index]["gaps"]
        if not slices:
            continue
        rows = bc.rp.rq.reopen(book, work.plan, work.atlas, queue, index, queue["model"], check)
        for stage, j, a, b in slices:
            ensure(stage == "second", "incomplete_first")
            parent = queue["runs"][index]["packets"][j]["input"]
            for i in range(a, b):
                check()
                for request in (bc.oc.request, bc.oc.retry_request):
                    handle = request(book, rows, i, i+1, queue["model"])[0]
                    ensure(chapter.get(handle) is None and
                           chapter.get(digest(["ordered-truncation", handle])) ==
                           dict(request=handle, issue="incomplete"), "retry_still_available")
                pending.append((group["root"], parent, i, i+1, "manual"))
    cards = list(gaps.cards(book, part, pending, fetch, "", check))
    ensure(locations(book, cards) == row.error["locations"], "changed_locations")
    return cards


def locations(book, cards):
    out = []
    for card in cards:
        ref, = (ref for ref, role in card["evidence"] if role == "待核原句")
        book.verify(ref)
        out.append(dict(card=card["id"], evidence=ref["id"], segments=ref["segments"]))
    return out


def reopen(actor, edition, item, check):
    """No trial directory, provider session, model download or compilation write."""
    run, ticket = _current(actor, edition, item)
    source, statuses, structure, signature, requested, model = ticket
    book = authorized_volume(source, statuses, check)
    ensure((book.source["structure"], book.source["structure_hash"]) == (structure, signature),
           "changed_structure")
    work = None
    cards = []
    holds = run.artifacts.filter(stage=1, error__code="ordered_manual")
    for row in holds.order_by(Length("unit"), "unit").iterator(chunk_size=1):
        check()
        index = int(row.unit.removeprefix("ordered-group:"))
        ensure(0 <= index < item["next_group"] and row.unit == f"ordered-group:{index}"
               and row.model_identity == model, "wrong_group")
        chapter = Chapter(run, dict(id=row.input_manifest["group"]),
                          run.coverage["ordered_reader"], check)
        if work is None:
            handle, stamp = next(iter(row.output["replies"].items()))
            identity = chapter.fetch(handle, stamp)["model"]
            work = intake.prepare(book, identity, check)
            ensure(binding(requested, run, model, work.queue) == run.coverage["ordered_reader"],
                   "different_reader")
            history, _, initial = work.start()
            groups = [g for g in initial["groups"] if g["counts"]["lines"]]
        ensure(index < len(groups) and groups[index]["id"] == chapter.manifest["group"], "wrong_group")
        cards.extend(_locations(work, groups[index], chapter, row, history, check))
    ensure(cards and len({c["id"] for c in cards}) == len(cards), "missing_or_duplicate")
    check()
    fresh, current = _current(actor, edition, item)
    ensure(current == ticket and fresh.coverage == run.coverage, "changed_run")
    return book, cards
