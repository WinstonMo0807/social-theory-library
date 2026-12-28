"""One current set of holds for the private reading guide and public-source Wiki drafts.

The caller reopens the authorized guide and worksheets on scope or catalogue change.
Use a single writer, durable per-projection journals and the existing isolated transport.
No edits, publications, model inferences or reader notes are generated here.
"""
from collections import defaultdict

from ..academic_reading import digest, ensure
from ..retrieval.ordered_wiki import ReadingPage
from ..retrieval.reading_dependencies import CurrentReadings
from ..retrieval.wiki_updates import synchronize


class DraftUpdates:
    def __init__(self, index, worksheets, public, read_state, check):
        self.pages = {}
        self.original = {}
        self.targets = {}
        self.state = None
        self.held = frozenset()
        extra = defaultdict(set)
        expected = set()
        for uid,refs in index.originals.items():
            for pid in refs:
                src = index.guide.positions[pid]["proof"]
                if (src["edition"],src["asset"],src["rev"]) in public:
                    expected.add(uid)
        for page in worksheets:
            check()
            ensure(isinstance(page,ReadingPage), "expected_machine_worksheet")
            group = page.spec["page_metadata"]["projection"]
            ensure(group not in self.pages and page.blocks.keys()==page.graph.nodes.keys(), "wrong_group")
            for uid in page.blocks:
                ensure(uid not in self.targets and uid in index.originals, "unmatched_block")
                self.targets[uid] = group
                refs = set(page.graph.nodes[uid]["refs"])
                for pid in index.originals[uid]:
                    proof = index.guide.positions[pid]["proof"]
                    ensure(pid in refs and (proof["edition"],proof["asset"],proof["rev"]) in public,
                           "unavailable_source")
                # The worksheet may also depend on a publication scope.
                for ref in refs - set(index.graph.nodes[uid]["refs"]) - {uid}:
                    extra[ref].add(uid)
            self.pages[group] = page
            self.original[group] = digest(page.render())
        ensure(self.targets.keys()==expected, "missing_worksheet")

        def authority():
            stamp, holds = read_state()
            keys = frozenset(holds)
            expanded = set(keys)
            for k in keys:
                expanded.update(extra.get(k,()))
            return stamp,expanded

        self.readings = CurrentReadings(index,authority)
        self.pending = set(self.pages)
        self.sync()

    def sync(self):
        state = self.readings.sync()
        if self.state!=state:
            blocked = self.readings.blocked.blocks & self.targets.keys()
            self.pending.update(self.targets[k] for k in blocked ^ self.held)
            self.held = frozenset(blocked)
            self.state = state
        return state

    def refresh(self, verify, check, *, limit):
        self.sync()
        done = self.readings.refresh(verify,check,limit=limit)
        self.sync()
        return done

    def desired(self, group):
        before = self.sync()
        page = self.pages[group]
        ensure(not page.blocks.keys() & self.readings.pending, "pending_recheck")
        ensure(digest(page.render())==self.original[group], "changed_worksheet")
        result = page.render(self.held)
        live = {k for k,_ in result["draft"]["dependencies"]}
        ensure(live==page.blocks.keys()-self.held and live<=self.readings.pages.keys(),
               "divergent_dependencies")
        ensure(self.sync()==before, "changed_during_render")
        return result

    def deliver(self, open_target, check, *, limit):
        """Reconcile missing acknowledgments before marking a whole group current."""
        ensure(type(limit) is int and limit>0, "invalid_batch")
        state = self.sync()
        done = []
        for group in sorted(self.pending)[:limit]:
            check()
            target = self.desired(group)
            journal, native = open_target(group)

            def fresh():
                check()
                current = self.desired(group)
                ensure(self.state==state and current==target, "changed_before_delivery")
                return digest([native.kb,current])

            result = synchronize(target,journal,native,fresh)
            if result=="recovered":
                # A recovered version might precede the withdrawal we are sending.
                result = synchronize(target,journal,native,fresh)
            ensure(result in ("written","complete") and self.sync()==state, "unsettled_delivery")
            self.pending.remove(group)
            done.append((group,result))
        return tuple(done)
