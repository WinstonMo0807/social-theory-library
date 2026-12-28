"""Find existing working notes when an editor resizes reading windows.

Build once per *authorized* volume and current PageProjection. The resulting
table contains only positions and IDs, is local to this operation, and cannot
be used as a source, publication decision, or authorization to fetch a note.
"""
from collections import defaultdict

from ..academic_reading import digest, ensure


class ReadingWindows:
    def __init__(self, book, width, check):
        self._book = book
        self._pages = defaultdict(list)
        self._parts = {}
        plan = book.plan(check, width)
        self.layout = digest([plan["version"], book.snapshot, width])
        for part in plan["parts"]:
            key = part["proof"]
            ensure(key not in self._parts, "duplicate_window")
            ranges = tuple(tuple(seg) for seg in part["ranges"])
            self._parts[key] = ranges
            for i, (page, a, b) in enumerate(ranges):
                self._pages[page].append((a, b, key, i))

    @property
    def count(self):
        return len(self._parts)

    def _cut(self, proof):
        """Offsets within each physical part. Never join a gap or strip whitespace."""
        for seg in proof["segments"]:
            n, lo, hi = seg["page_number"], seg["start"], seg["end"]
            pieces, cursor = [], lo
            for a, b, key, index in self._pages.get(n, ()):
                if a >= hi:
                    break
                if b <= lo:
                    continue
                left, right = max(a, lo), min(b, hi)
                ensure(left == cursor < right, "window_gap")
                pieces.append((key, index, left-a, right-a))
                cursor = right
            ensure(cursor == hi, "source_not_in_plan")
            yield tuple(pieces)

    def route(self, proof):
        self._book.verify(proof)
        return (self.layout, proof["id"], tuple(self._cut(proof)))

    def reopen(self, proof, route):
        """Require the original selection, even if a new window has identical words."""
        exact = self._book.verify(proof)
        expected = (self.layout, proof["id"], tuple(self._cut(proof)))
        ensure(route == expected and digest(route) == digest(expected), "stale_route")
        chunks, lines = {}, []
        for pieces in route[2]:
            parts = []
            for key, i, a, b in pieces:
                if key not in chunks:
                    window = self._book.evidence(self._parts[key])
                    ensure(window["id"] == key, "window_changed")
                    chunks[key] = self._book.verify(window)
                parts.append(chunks[key][i][a:b])
            lines.append("".join(parts))
        ensure(lines == exact, "different_quote")
        return lines

    def backlinks(self, projection, check, authorize):
        """Only follow live Wiki blocks, including their attribution context.

        Losing an anchor suppresses dependent blocks in the supplied projection.
        Re-segmenting must never silently replace a lost source with a nearby one.
        """
        ensure(authorize() is not False, "access_changed")
        reverse, routes = defaultdict(set), {}
        for i, block in enumerate(projection.graph.collection(kind="wiki_block")):
            if i % 16 == 0:
                check()
            draft = projection.draft(block["id"])
            ensure(draft and draft["edition"] == self._book.source["edition"]
                   and draft["state"] == "machine_draft" and not draft["publication_eligible"]
                   and not draft["retrieval_eligible"], "unexpected_note")
            for source, item in draft["sources"].items():
                for role, value in item["roles"].items():
                    proof = self._book.evidence(value["spans"])
                    key = value["evidence"]
                    ensure(proof["id"] == key, "foreign_proof")
                    if key not in routes:
                        routes[key] = self.route(proof)
                        ensure(self.reopen(proof, routes[key]) == value["segments"], "different_reading")
                    else:
                        ensure(self._book.verify(proof) == value["segments"], "inconsistent_reading")
                    for segment in routes[key][2]:
                        for window, _, _, _ in segment:
                            reverse[window].add((block["id"], source, role, key))
        check()
        ensure(authorize() is not False, "access_changed")
        return {k:tuple(sorted(rows)) for k, rows in reverse.items()}, routes
