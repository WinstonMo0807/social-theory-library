"""Synchronize a selected set of already verified annotated drafts with the live reading graph.

Caller supplies a fresh authorized BookKnowledge task, independently verified worksheet
baselines, exclusive writer and private version journals. Never send a bare, expanded
chapter in place of an earlier annotated selection. No publication or permission changes.
"""
from dataclasses import dataclass

from ..academic_reading import digest, ensure
from ..retrieval.wiki_updates import synchronize
from . import worksheet_evidence as evidence


@dataclass(frozen=True)
class Destination:
    """Use trusted values from the successful delivery audit, never from an IPC request."""
    knowledge_base: str   # digest of the isolated knowledge base ID
    version: int
    acknowledgement: str  # digest of the corresponding local verification receipt
    projection: str       # digest of the complete annotated page


class VerifiedHistory:
    """Read-only journal from authenticated local receipts. Recheck all bodies against
    the private service with synchronize before considering an online match."""
    def __init__(self, kb, page, versions, read):
        ensure(type(versions) is int and versions>0, "invalid_length")
        self._rows = {}
        previous = None
        for n in range(1,versions+1):
            attempt = read(n,"intent")
            ack = read(n,"verified")
            ensure(ack and set(ack)=={"version","page","projection","proof"}
                   and type(ack["version"]) is int and ack["version"]==n and ack["page"]
                   and (previous is None or ack["page"]==previous["page"])
                   and attempt==dict(ack,page=previous["page"] if previous else None),
                   "incomplete_receipts")
            self._rows[n,"intent"] = dict(attempt)
            self._rows[n,"verified"] = dict(ack)
            previous = ack
        spec, draft = page["spec"], page["draft"]
        base = (self._rows[versions-1,"verified"]["projection"] if versions>1 else
                digest(["continuous-wiki-1",kb,spec]))
        body, deps = draft["content"], draft["dependencies"]
        proof = digest(deps)
        ensure(draft["status"]==spec["status"]=="draft" and draft["publication_eligible"] is False
               and draft["retrieval_eligible"] is False and draft["revision"]==digest([body,deps])
               and previous["proof"]==proof
               and previous["projection"]==digest([base,versions,digest(body),proof]),
               "changed_terminal_revision")
        self.pin = Destination(digest(kb),versions,digest(previous),digest(page))

    def read(self, n, kind):
        ensure(type(n) is int and 1<=n<=self.pin.version+1 and kind in ("intent","verified"),
               "outside_history")
        return dict(self._rows[n,kind]) if n<=self.pin.version else None

    def put(self, n, kind, value):
        raise ValueError("read_only_history")

    def compare(self, page, native, current):
        def check():
            current()
            ensure(digest(native.kb)==self.pin.knowledge_base and digest(page)==self.pin.projection,
                   "changed_destination")
            return digest([native.kb,page])
        check()
        row = native.read()
        ensure(row and row["version"]==self.pin.version
               and digest(row["id"])==self.read(self.pin.version,"verified")["page"],
               "changed_destination")
        ensure(synchronize(page,self,native,check)=="complete","different_history")
        check()
        ensure(native.read()==row,"changed_during_read")
        check()


class AnnotatedQueue:
    """One bounded queue for the existing sentence, edge, evidence and reading authorities.

    Reopening queues all registered targets for reconciliation, without replaying a
    confirmed write. During a session only the changed selections become due again.
    Private readings without an explicitly registered public-source sheet stay local.
    """
    def __init__(self, task, bindings, current):
        current()
        self.task = task
        self.current = current
        self.bound = {}
        self.dependencies = {}
        self.pins = {}
        self.affected = {}
        self.state = None
        for view,pin in bindings:
            view.current()
            page = view.original.page
            group = page["spec"]["page_metadata"]["projection"]
            ensure(group not in self.bound and group in task.pages and view.original.scope
                   and type(pin.version) is int and pin.version>0 and pin.knowledge_base
                   and pin.acknowledgement and digest(page)==pin.projection, "invalid_destination")
            self.bound[group] = view
            self.pins[group] = pin
            graph = view.original.graph
            self.dependencies[group] = frozenset(graph.nodes) | frozenset(graph.incoming)
            self._basis(group)
        ensure(self.bound,"empty_registration")
        self.pending = set(self.bound)
        self.sync()

    def _basis(self, group):
        view = self.bound[group]
        view.current()
        book,_,sheet,_,_,_ = view.inputs
        active = self.task.pages[group]
        ensure(view.identity==view.fingerprint()
               and digest(view.original.page)==self.pins[group].projection
               and sheet.spec==active.spec==view.original.page["spec"] and sheet.heading==active.heading
               and book.source["access"]=="public"
               and all(self.task.targets.get(u)==group and sheet.blocks[u]==active.blocks[u]
                       and sheet.sections[u]==active.sections[u]
                       and sheet.graph.nodes[u]==active.graph.nodes[u] for u in view.original.scope),
               "worksheet_changed")

    def sync(self):
        self.current()
        state = self.task.sync()
        if state!=self.state:
            for key,view in self.bound.items():
                holds = (state[1] & self.dependencies[key]) | (self.task.held & view.original.scope.keys())
                if holds!=self.affected.get(key):
                    self.pending.add(key)
                    self.affected[key] = frozenset(holds)
            self.state = state
        return state

    def ready(self, group):
        self.sync()
        ensure(group in self.bound,"unregistered_group")
        return not self.bound[group].original.scope.keys() & self.task.readings.pending

    def prepared(self, group):
        """Only return current verified material. Co-citations can change on surviving blocks."""
        ensure(self.ready(group),"pending_recheck")
        start = self.state
        self._basis(group)
        view = self.bound[group]
        held = self.affected[group]
        original = view.original
        affected = original.graph.affected(held) | held
        expected = original.scope.keys()-affected
        ensure(expected<=self.task.readings.pages.keys(),"stale_readings")
        result = evidence.project(*view.inputs,withdrawn=held)
        draft = result.page["draft"]
        ensure(result.scope.keys()==expected==dict(draft["dependencies"]).keys()
               and result.page["spec"]==original.page["spec"]
               and all(not result.graph.backlinks(k) and k not in result.graph.nodes for k in held)
               and (held or result.page==original.page),"wrong_annotated_scope")
        self.current()
        ensure(self.sync()==start and self.ready(group),"moved")
        return result

    def _verify(self, group, journal, native):
        pin = self.pins[group]
        ensure(digest(native.kb)==pin.knowledge_base,"foreign_knowledge_base")
        receipt = journal.read(pin.version,"verified")
        orig = self.bound[group].original.page
        ensure(receipt and digest(receipt)==pin.acknowledgement and receipt["version"]==pin.version
               and receipt["proof"]==digest(orig["draft"]["dependencies"]),"missing_baseline")
        remote = native.read()
        ensure(remote and remote["version"]>=pin.version and digest(remote["id"])==receipt["page"],
               "missing_or_replaced_page")
        row = remote if remote["version"]==pin.version else native.history(pin.version)
        ensure(row["content"]==orig["draft"]["content"],"different_baseline")

    def deliver(self, open_target, check, *, limit=1):
        """The transport rechecks ownership and every native revision under its existing lock."""
        ensure(type(limit) is int and limit>0,"invalid_batch")
        before = self.sync()
        completed = []
        for group in sorted(self.pending):
            check()
            ensure(self.sync()==before,"changed_before_delivery")
            if not self.ready(group):
                continue
            target = self.prepared(group).page
            journal,native = open_target(group)
            self._verify(group,journal,native)
            expected = digest([native.kb,target])

            def fresh():
                check()
                ensure(self.sync()==before and self.ready(group),"changed_before_delivery")
                self._basis(group)
                ensure(self.sync()==before and digest([native.kb,target])==expected,"changed_before_delivery")
                return expected

            status = synchronize(target,journal,native,fresh)
            if status=="recovered":
                # The missing receipt may be for an older state than the current hold.
                status = synchronize(target,journal,native,fresh)
            ensure(status in ("written","complete") and fresh()==expected,"unsettled_delivery")
            self.pending.remove(group)
            completed.append((group,status))
            if len(completed)==limit:
                break
        return tuple(completed)
