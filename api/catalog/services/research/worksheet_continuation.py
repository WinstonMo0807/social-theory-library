"""One frozen history, one append-only successor journal. Keep native checks in wiki_updates."""
import re

from ..academic_reading import digest, ensure
from .annotated_queue import VerifiedHistory


def location(base, slug):
    ensure(type(slug) is str and re.fullmatch(r"stl-d2-auto-[0-9a-f]{24}", slug), "invalid_draft_slug")
    return base / ("wiki-continuation-" + slug)


def historical_route(base, result):
    """Even an uncertain remote change prevents reuse of an old audit as a live shortcut."""
    if not result.get("slug"):
        return result
    try:
        location(base, result["slug"]).lstat()
    except FileNotFoundError:
        return result
    ensure(result.get("live") is False and result.get("matched") is True, "pending_wiki_audit")
    return dict(result, matched=False, kb="", slug="")


def successor(previous, page):
    """Calculate a proposed receipt, never evidence that the remote accepted it."""
    draft = page["draft"]
    body, dependencies = draft["content"], draft["dependencies"]
    ensure(page["spec"]["status"] == draft["status"] == "draft" and body.strip()
           and draft["publication_eligible"] is draft["retrieval_eligible"] is False
           and draft["revision"] == digest([body, dependencies]), "not_machine_draft")
    version = previous["version"] + 1
    proof = digest(dependencies)
    head = digest([previous["projection"], version, digest(body), proof])
    return dict(version=version, page=previous["page"], proof=proof, projection=head)


class Continuation:
    """Use under the existing exclusive writer. Only the immutable prefix may seed this tail.

    Tail storage lists every existing version/kind pair, including incomplete attempts.
    On reconnect the normal sender still checks all remote historical bodies and ownership.
    """
    def __init__(self, queue, group, history, tail):
        ensure(isinstance(history, VerifiedHistory) and queue.pins.get(group) == history.pin,
               "different_registration")
        self.queue, self.group, self.history, self.tail = queue, group, history, tail
        self.base = history.pin.version
        self.original = history.read(self.base, "verified")
        ensure(digest(self.original) == history.pin.acknowledgement, "changed_history")
        self.head = self.original
        self.open = None
        self.saved = {}
        for number, kind in sorted(tail.keys()):
            self._consume(number, kind, tail.read(number, kind))

    def _consume(self, number, kind, row):
        ensure(type(number) is int and number == self.head["version"] + 1
               and isinstance(row, dict) and set(row) == set(self.original)
               and type(row["version"]) is int and row["version"] == number
               and row["page"] == self.original["page"] and row["proof"] and row["projection"],
               "broken_continuation")
        if kind == "intent":
            ensure(self.open is None, "duplicate_attempt")
            self.open = dict(row)
        else:
            ensure(kind == "verified" and self.open == row, "unmatched_confirmation")
            self.head, self.open = dict(row), None
        self.saved[number, kind] = dict(row)

    def read(self, number, kind):
        ensure(type(number) is int and number > 0 and kind in ("intent", "verified"), "invalid_version")
        if number <= self.base:
            return self.history.read(number, kind)
        stored = self.tail.read(number, kind)
        ensure(stored == self.saved.get((number, kind)), "changed_continuation")
        return dict(stored) if stored is not None else None

    def proposal(self):
        page = self.queue.prepared(self.group).page
        original = self.queue.bound[self.group].original
        ensure(page["spec"] == original.page["spec"] and
               dict(page["draft"]["dependencies"]).keys() <= original.scope.keys(),
               "outside_selection")
        return successor(self.head, page)

    def put(self, number, kind, row):
        ensure(type(number) is int and number > self.base and kind in ("intent", "verified"),
               "sealed_history")
        ensure(self.tail.keys() == self.saved.keys(), "changed_continuation")
        if kind == "intent":
            ensure(row == self.proposal(), "different_projection")
        else:
            # Acknowledging an already committed prior state does not authorize resending it.
            self.queue.sync()
        old = self.read(number, kind)
        if old is not None:
            ensure(row == old, "different_attempt")
            return
        self._consume(number, kind, row)
        self.tail.put(number, kind, row)
        ensure(self.read(number, kind) == row, "missing_continuation")
