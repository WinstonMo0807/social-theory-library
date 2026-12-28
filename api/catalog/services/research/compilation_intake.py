"""Open one current publication for ordered reading, without an experimental shelf.

Planning is local and read-only. Neither an admission nor a historical answer
confers permission to send text to a model, edit a Wiki or publish a claim.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
import os

from django.conf import settings

from catalog.models import KnowledgeCompilation
from ..academic_reading import Volume, authorized_volume, current_structure, digest, ensure
from ..discovery_sources import edition_revision, source_queryset
from ..intelligence import is_whole_book_scope
from ..knowledge_core import require_editor
from ..knowledge_sources import require_revision_access
from ..retrieval import chapter_map, discourse_reading, reading_queue
from ..semantic_search import viewer_access_statuses
from . import book_compilation as compiler, compilation_receipts


def current_item(edition, revision, statuses):
    """A queued revision cannot redirect a worker to another revision of the same book."""
    ed = source_queryset("edition", statuses).filter(pk=edition,
        active_catalog_revision__document_revision_id=revision).select_related(
        "active_catalog_revision__reader_asset", "active_catalog_revision__document_revision").first()
    ensure(ed is not None, "withdrawn_or_revised")
    pub = ed.active_catalog_revision
    asset, doc = pub.reader_asset, pub.document_revision
    ensure(doc.is_active and doc.asset_id == asset.pk and doc.source_checksum == asset.sha256
           and asset.access_status in statuses, "source_changed")
    token = edition_revision(pub.pk, doc.pk, doc.text_checksum, asset.access_status)
    return dict(edition=str(ed.pk), work=str(ed.work_id), asset=str(asset.pk), rev=str(doc.pk),
                revision=token, access=asset.access_status, scope=f"edition:{ed.pk}:{token}")


def _subscription(run_id, version):
    ensure(settings.MAC_INTELLIGENCE_ENABLED, "compilation_disabled")
    sub = KnowledgeCompilation.objects.filter(enabled=True, pending_refresh=False,
        latest_run_id=run_id, latest_run__version=version,
        latest_run__status__in=("waiting", "waiting_configuration", "waiting_resource", "running")
    ).select_related("updated_by", "latest_run__document_revision__asset").first()
    ensure(sub is not None, "inactive_subscription")
    return subscription_source(sub)


def subscription_source(sub):
    """Shared authority checks after callers restrict status to execution or review."""
    ensure(sub.enabled and not sub.pending_refresh and sub.latest_run_id, "inactive_subscription")
    run = sub.latest_run
    doc = run.document_revision
    require_editor(sub.updated_by)
    require_revision_access(doc, sub.updated_by, editorial=True)
    ensure(run.created_by_id == sub.updated_by_id and run.edition_id == sub.edition_id
           and run.execution_mode == sub.execution_mode == "provider"
           and run.scope.get("compilation_id") == str(sub.pk)
           and is_whole_book_scope(sub.scope, doc.asset.page_count)
           and is_whole_book_scope(run.scope, doc.asset.page_count)
           and {k:v for k,v in run.scope.items() if k not in
                ("compilation_id", "target_page_ids", "wiki_target_batches")} == sub.scope
           and run.input_hash == digest([str(doc.pk), run.scope, sub.profile_key]), "wrong_subscription")
    statuses = viewer_access_statuses(authenticated=True)
    item = current_item(sub.edition_id, doc.pk, statuses)
    structure = current_structure(doc)
    ensure(item["work"] == str(run.work_id) and structure is not None and
           run.structure_id in (None, structure.pk), "source_changed")
    return item, statuses, str(structure.pk), structure.input_hash, sub.requested_hash, run.model_identity


def _assign(book, plan, check):
    """Preserve old window fingerprints while deriving every slot from the corrected pages."""
    assignments = []
    for i, part in enumerate(plan["parts"]):
        if i % 32 == 0:
            check()
        data, proofs = discourse_reading.prepare(book, plan, i)
        blocks = list(discourse_reading.portions(data))
        focus = [line for block in blocks for line in block["focus"]]
        ensure(focus == data["focus"] and [line[0] for line in focus] == list(proofs), "lost_sentence")
        assignments.append([part["proof"], digest(blocks), len(focus), len(blocks)])
    return dict(snapshot=book.snapshot, assignments=assignments)


@dataclass(frozen=True)
class Intake:
    book: Volume
    plan: dict
    atlas: dict
    queue: dict

    def start(self):
        """No experiment baseline. Even page windows already indexed start unread."""
        history = dict(snapshot=self.book.snapshot, visited=[],
                       counts=dict(visited=0, blocked=0, eligible=0, partial=0, touched=0))
        ledger = compiler.rp.project(self.queue, self.atlas, history, {})
        return history, ledger, compiler.summarize(self.atlas, self.queue, ledger, [])

    def recover(self, history, ledger, entry, fetch, check):
        """Do not accept a count, answer or a graph until rebound against this plan."""
        ensure(all(type(i) is int and 0 <= i < len(self.plan["parts"]) and
                   self.plan["parts"][i]["proof"] == proof for i, proof in history["visited"]),
               "changed_legacy_proof")
        return compiler.replay(self.book, self.plan, self.atlas, self.queue, history,
                               ledger, entry, compilation_receipts.bound(fetch, ledger, entry), check)


class QueueSlot:
    """One worker-local continuation. Only hashes, counts and ordinal ranges survive a step."""
    limit = 1024 * 1024
    entry = None

    def load(self, key):
        previous = self.entry
        if previous is not None:
            tag, data = previous
            if len(data) <= self.limit and tag == sha256(key.encode() + data).digest():
                return json.loads(data)
            self.entry = None

    def save(self, key, assignment, queue):
        self.entry = None
        if len(assignment["assignments"]) * 128 > self.limit:
            return
        # The model is bound in the key and supplied afresh. Never retain provider configuration.
        data = json.dumps([assignment, dict(queue, model=None)], separators=(",", ":")).encode()
        if len(data) <= self.limit:
            self.entry = sha256(key.encode() + data).digest(), data


def prepare(book, model, check, *, slot=None, owner=None):
    """Accept a freshly authorized volume. Revalidate the active text even on a continuation."""
    check()
    ensure(isinstance(model, str) and model.strip(), "missing_model_identity")
    plan = book.plan(check)
    ensure(plan["characters"] and plan["parts"], "no_readable_pages")
    saved = None
    if slot is not None:
        ensure(owner, "missing_queue_owner")
        key = digest([os.getpid(), owner, model, book.snapshot, digest(plan), compiler.signature()])
        saved = slot.load(key)
    assignment = saved[0] if saved else _assign(book, plan, check)
    atlas = chapter_map.intervals(book, plan, assignment, check)
    atlas["pointers"] = list(chapter_map.pointers(book, atlas, check))
    units = reading_queue.sequence.groups(atlas)
    if saved:
        reading_queue.anchors(book, plan, atlas)
        queue = dict(saved[1], model=model)
        ensure(queue["version"] == reading_queue.VERSION and queue["snapshot"] == book.snapshot
               and queue["atlas"] == digest(atlas) and queue["units"] == digest(units),
               "changed_queue")
    else:
        queue = reading_queue.prepare(book, plan, atlas, units, model, check)
    check()
    if slot is not None and not saved:
        slot.save(key, assignment, queue)
    return Intake(book, plan, atlas, queue)


def subscription_plan(run_id, version, check):
    """Only return non-text planning data. Permit planning while awaiting configuration."""
    check()
    ticket = _subscription(run_id, version)
    item, statuses, structure, fingerprint, request, identity = ticket
    book = authorized_volume(item, statuses, check)
    ensure((book.source["structure"], book.source["structure_hash"]) ==
           (structure, fingerprint), "source_changed")
    work = prepare(book, digest(identity), check)
    _, _, summary = work.start()
    check()
    ensure(ticket == _subscription(run_id, version), "changed_during_planning")
    return dict(run=str(run_id), version=version, request=request, snapshot=book.snapshot,
                queue=digest(work.queue), model=work.queue["model"], counts=work.queue["counts"],
                next_group=compiler.select(summary)["root"], state="planned")
