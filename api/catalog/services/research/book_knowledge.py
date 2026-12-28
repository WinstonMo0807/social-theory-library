"""Private, reversible chapter and citation links over replayed book readings.

Use only in the authorized reading session. Question text, model paraphrases and
proposed speakers do not become search terms. A link has no approval semantics.
"""
from collections import defaultdict
from dataclasses import dataclass

from ..academic_reading import digest, ensure
from ..retrieval import ordered_routes, ordered_wiki
from ..retrieval.reading_dependencies import ReadingDependencies
from .reading_updates import DraftUpdates

VERSION = "book-knowledge-1"
STATUS = "book-knowledge.status.jsonl"


@dataclass(frozen=True)
class DraftLink:
    edition: str
    root: int
    section: int
    note: str
    evidence: tuple
    record: str
    needs_scope: bool
    needs_context: bool


def project(book, records, view, queue, summary, previous, generation, windows, title, check):
    """Re-use original anchors. Only new excerpts need current discovery windows."""
    check()
    src = book.source
    ensure(queue["snapshot"] == book.snapshot and len(queue["runs"]) == len(summary["runs"]),
           "wrong_chapters")
    locations = {}
    for i, run in enumerate(queue["runs"]):
        for packet in run["packets"]:
            handle = packet["input"]
            ensure(handle not in locations, "ambiguous_packet")
            locations[handle] = i
    links = {}
    for record in records:
        check()
        source = record["source"]
        ensure(source["model"] == queue["model"] and source["initial"] in locations, "wrong_packet")
        section = locations[source["initial"]]
        root = summary["runs"][section]["root"]
        for entry in record["entries"]:
            uid = entry["unit"]["id"]
            ensure(uid not in links, "duplicate_unit")
            roles = tuple((p["ref"]["id"], p["role"]) for p in entry["selected"])
            unit = entry["unit"]
            ensure(roles == tuple((e["ref"]["id"], e["role"]) for e in unit["evidence"]
                                  if e["role"] != "context"), "different_roles")
            links[uid] = DraftLink(src["edition"], root, section, view.notes[uid], roles, record["id"],
                                   not unit["scope"].strip(), bool(unit["revisit"]))
    routes = ordered_routes.extend(book, records, view, previous, generation, windows, check)
    pages = []
    if src["access"] == "public":
        ensure(title and title.strip(), "missing_title")
        pages = list(ordered_wiki.pages(book, records, queue, title, check))
    return routes, links, pages


class BookKnowledge:
    """One dependency check for direct citations, backlinks, comparisons and working pages."""
    def __init__(self, guide, links, pages, public, read_state, check):
        index = ReadingDependencies(guide, check)
        ensure(index.originals.keys() == links.keys(), "different_units")
        self.links = dict(links)
        self.backlinks = defaultdict(list)
        self.chapters = defaultdict(list)
        for uid, link in links.items():
            refs = {pid for pid, _ in link.evidence}
            ensure(index.originals[uid] == refs and len(refs) == len(link.evidence)
                   and all(guide.positions[pid]["proof"]["edition"] == link.edition for pid in refs)
                   and {link.record, link.note} <= set(index.graph.nodes[uid]["refs"]), "different_source")
            self.chapters[link.edition, link.root].append(uid)
            for pid, role in link.evidence:
                self.backlinks[pid].append((uid, role))
        self.task = DraftUpdates(index, pages, public, read_state, check)
        self.check = check

    def lookup(self, *, excerpt=None, chapter=None):
        """No role inference from a nearby paragraph. Never expose a pending or held link."""
        ensure((excerpt is None) != (chapter is None), "choose_one")
        before = self.task.sync()
        rows = (self.backlinks.get(excerpt, ()) if excerpt is not None else
                ((uid, None) for uid in self.chapters.get(chapter, ())))
        result = []
        for uid, role in rows:
            self.check()
            page = self.task.readings.get(uid)
            if page:
                result.append((role, self.links[uid], page))
        ensure(self.task.sync() == before, "changed_during_lookup")
        return tuple(result)

    def review(self):
        """Group shared citations once. Preserve each proposed use and each separate reading."""
        state = self.task.sync()
        ensure(not self.task.readings.pending, "pending_recheck")
        active = self.task.readings.pages
        shared = {}
        for pid, rows in self.backlinks.items():
            local = tuple((uid, role) for uid, role in rows if uid in active)
            if len(local) > 1:
                shared[pid] = local
        result = dict(shared=shared,
                      multiple_roles={pid for pid, rows in shared.items() if len({r for _,r in rows}) > 1},
                      no_scope={u for u in active if self.links[u].needs_scope},
                      revisit={u for u in active if self.links[u].needs_context})
        ensure(self.task.sync() == state, "changed_during_review")
        return result

    def snapshot(self):
        """Text-free comparison receipt, never used as authorization to reopen a source."""
        state = self.task.sync()
        readings = self.task.readings
        ensure(not readings.pending, "pending_recheck")
        guide = readings.index.guide
        units = {}
        for uid, page in readings.pages.items():
            link = self.links[uid]
            units[uid] = digest([link.edition, link.root, link.section, link.note,
                                 link.record, link.evidence, page.version])
        pages = {}
        for group in self.task.pages:
            self.check()
            target = self.task.desired(group)
            pages[group] = target["draft"]["revision"]
        ensure(self.task.sync() == state, "changed_during_snapshot")
        return dict(version=VERSION, scope=digest(guide.scope), generation=guide.generation,
                    units=units, pages=pages)


def delta(before, after):
    """Report changed interpretations separately from changed Wiki containers."""
    ensure(before["version"] == after["version"] == VERSION
           and before["scope"] == after["scope"] and before["generation"] == after["generation"],
           "incompatible_scope")
    result = {}
    for kind in ("units", "pages"):
        old, new = before[kind], after[kind]
        result[kind] = dict(added=sorted(new.keys()-old.keys()), removed=sorted(old.keys()-new.keys()),
                            changed=sorted(k for k in new.keys() & old.keys() if old[k] != new[k]))
    return result
