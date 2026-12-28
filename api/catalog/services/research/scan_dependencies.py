"""Hold local derivatives on a disputed reading, including unquoted context in model inputs."""
from collections import defaultdict

from ..academic_reading import digest, ensure
from . import scan_layout

VERSION = "layout-context-1"
STATUS = "layout-review.status.jsonl"


class Dependencies:
    def __init__(self):
        self.seen = set()
        self.exposed = defaultdict(set)
        self.selected = defaultdict(set)
        self.concerns = set()

    def include(self, view, records, pages, cases, check):
        self.concerns.update(cases)
        for record in records:
            check()
            entries = [entry for entry in record["entries"] if entry["unit"]["id"] in view.entries]
            group = {entry["unit"]["id"] for entry in entries}
            ensure(len(group) == len(entries) and not group & self.seen, "repeated_entry")
            self.seen.update(group)
            local = set()
            for ref in record["context"]:
                mid = ref["id"]
                local.add(mid)
                if scan_layout.assess(view.book, ref, pages):
                    self.concerns.add(mid)
                self.exposed[mid].update(group)
            for entry in entries:
                for p in entry["selected"]:
                    mid = p["parent"]["id"]
                    ensure(mid in local, "missing_input")
                    self.selected[mid].add(entry["unit"]["id"])

    def affected(self, mids):
        ensure(set(mids) <= self.exposed.keys(), "unknown_source")
        return {u for mid in mids for u in self.exposed[mid]}

    def trace(self, graph, active):
        """Check the semantic dependency model against the model input manifest."""
        ensure(self.seen == active, "different_units")
        index = graph.task.readings.index
        result = {}
        for mid in sorted(self.concerns):
            found = index.impact([mid]).blocks & self.seen
            ensure(found == self.exposed[mid], "different_context")
            result[mid] = dict(direct=sorted(self.selected[mid]),
                               context=sorted(found-self.selected[mid]))
        return result


def render(graph, expected, check):
    """Expose only revalidated machine work. No content is copied into the status receipt."""
    task = graph.task
    revision = task.sync()
    readings = task.readings
    ensure(not readings.pending and readings.pages.keys() == expected, "pending_or_withdrawn")
    guide = readings.available(check)
    paths = {(p["unit"], p["origin"], p["end"], p["edge"])
             for values in guide.paths.values() for p in values}
    ensure({u for u, _, _, _ in paths} == expected, "incorrect_routes")
    ensure(all(set(pids) <= guide.positions.keys() for pids in guide.postings.values()), "stale_terms")
    sheets = {}
    for group in sorted(task.pages):
        check()
        draft = task.desired(group)["draft"]
        actual = {uid for uid, _ in draft["dependencies"]}
        ensure(draft["status"] == "draft" and draft["publication_eligible"] is False
               and draft["retrieval_eligible"] is False
               and actual == set(task.pages[group].blocks) & expected
               and draft["revision"] == digest([draft["content"], draft["dependencies"]]), "unsafe_wiki")
        sheets[group] = [draft["revision"], sorted(actual)]
    ensure(task.sync() == revision, "moved")
    return dict(sheets=sheets, routes=len(paths), positions=len(guide.positions),
                index=digest([sorted(map(str, paths)), sorted(guide.positions)]))
