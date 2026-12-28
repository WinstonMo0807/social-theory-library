"""Scoped candidate view over a verified private book graph. Never index the draft's prose."""
from collections import defaultdict

from ..academic_reading import ensure
from ..retrieval import route_documents
from ..retrieval.route_search import ReadingGuide, VERSION


class _Selection:
    """Ask the catalogue about the requested editions before opening any postings."""
    def __init__(self, scope, generation):
        self.scope = scope
        self.generation = generation

    def check_scope(self, scope, generation):
        ensure(scope == self.scope and generation == self.generation, "scope_changed")


class _View(ReadingGuide):
    def __init__(self, *args, validate, readings, **kwargs):
        self.validate = validate
        self.readings = readings
        super().__init__(*args, **kwargs)
        validate()

    def check_scope(self, scope, generation):
        self.validate()
        super().check_scope(scope, generation)

    def suggest(self, *args, **kwargs):
        offers = super().suggest(*args, **kwargs)
        ensure(all(self.readings.allows(o) for o in offers), "withdrawn_offer")
        self.validate()
        return offers


class BookCandidates:
    """Session-local partition of existing primary sources. Supply only an authorized graph.

    'current' checks its original reading, knowledge and layout receipts. A scope change
    or any dependency change invalidates a previously returned view, even during readback.
    """
    def __init__(self, readings, excluded, current, check):
        current()
        self.readings = readings
        self.current = current
        self.check = check
        self.by_edition = defaultdict(list)
        source = readings.index.guide
        ensure(excluded.keys() <= source.scope.keys(), "unknown_dispute")
        self.omitted = set()
        for i, (pid, row) in enumerate(source.positions.items()):
            if i % 128 == 0:
                check()
            ref = row["proof"]
            ed = ref["edition"]
            ranges = excluded.get(ed, {})
            ensure(ref["segments"] and ref["revision"] == source.scope[ed], "wrong_source")
            if any(a < s["end"] and s["start"] < b for s in ref["segments"]
                   for a,b in ranges.get(s["page_number"], ())):
                self.omitted.add(pid)
                continue
            self.by_edition[ed].append(pid)
        current()

    def restrict(self, user, generation, editions):
        """Recompute frequencies in scope. A comparison requires both a live origin and target."""
        self.current()
        index = self.readings.index
        source = index.guide
        ensure(isinstance(editions, (list, tuple)) and editions and
               len(editions) == len(set(editions)) and set(editions) <= source.scope.keys(),
               "invalid_editions")
        scope = {ed:source.scope[ed] for ed in sorted(editions)}
        selection = _Selection(scope, source.generation)
        access = route_documents.expected_scope(user, selection, generation)
        state = self.readings.sync()
        pending = frozenset(self.readings.pending)

        def validate():
            self.current()
            ensure(self.readings.sync() == state and self.readings.pending == pending,
                   "changed_readings")

        def volumes(wanted):
            for ed in wanted:
                self.check()
                positions, documents, paths = {}, {}, []
                for i, pid in enumerate(self.by_edition.get(ed, ())):
                    if i % 128 == 0:
                        self.check()
                    for path in source.paths[pid]:
                        if path["origin_edition"] not in wanted or path["origin"] in self.omitted:
                            continue
                        uid = path["unit"]
                        rid = index.route_keys[uid,path["origin"],pid,path["edge"]]
                        if uid not in self.readings.pages or rid in self.readings.blocked.routes:
                            continue
                        paths.append(path)
                        positions[pid] = source.positions[pid]
                        for doc in positions[pid]["windows"]:
                            documents[doc] = source.documents[doc]
                yield dict(edition=ed, revision=wanted[ed], version=VERSION, generation=source.generation,
                           positions=positions, documents=documents, paths=paths)

        result = _View(volumes, scope, source.generation, self.check, withdrawn=state[1],
                       validate=validate, readings=self.readings)
        ensure(route_documents.expected_scope(user, result, generation) == access, "changed_access")
        validate()
        return result
