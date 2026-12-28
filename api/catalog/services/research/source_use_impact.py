"""Trace a disputed OCR block to its quotations, surrounding model inputs and reading links.

Only construct from an authorized EditionReview and its own immutable input records.
The resulting dependencies are for private preview. No text, decisions or holds are saved.
"""
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations

from ..academic_reading import ensure
from .worksheet_sources import witnesses

VERSION = "source-use-impact-1"


def role_difference(uses):
    """Two roles attached to the same characters differ from two roles in the same block."""
    same, other = False, False
    for (uid,role,rid,_),(vid,kind,sid,_) in combinations(uses,2):
        if role!=kind:
            same |= rid==sid
            other |= rid!=sid
    return same,other


def intersects(s, a, b, text):
    return max(s["start"],a)<min(s["end"],b) and bool(text[max(s["start"],a):min(s["end"],b)].strip())


@dataclass(frozen=True)
class Exposure:
    uses: frozenset
    same_sentence: frozenset
    context: frozenset
    parents: frozenset
    targets: frozenset

    @property
    def direct(self):
        return frozenset(row[0] for row in self.uses)

    @property
    def affected(self):
        return self.direct | self.same_sentence | self.context

    @property
    def dependencies(self):
        return self.parents | self.targets | {row[2] for row in self.uses}

    @classmethod
    def merge(cls, effects):
        """A draft spanning blocks appears once, with the strongest actual dependency."""
        evidence, selected, exposed, parents, targets = set(),set(),set(),set(),set()
        for e in effects:
            evidence.update(e.uses)
            selected.update(e.same_sentence)
            exposed.update(e.context)
            parents.update(e.parents)
            targets.update(e.targets)
        direct = {u[0] for u in evidence}
        return cls(frozenset(evidence),frozenset(selected-direct),frozenset(exposed-selected-direct),
                   frozenset(parents),frozenset(targets))


class InputRanges:
    """Retain all input sentences, including the uncited neighbours that a draft could depend on."""

    def __init__(self, view, records, check):
        book = self.book = view.book
        self.exposure = witnesses(records,view.entries.keys())
        self.context = defaultdict(list)
        self.clips = defaultdict(list)
        self.other = defaultdict(list)
        known = {}
        for record in records:
            check()
            for ref in record["context"]:
                mid = ref["id"]
                if mid in known:
                    ensure(known[mid]==ref,"changed_input")
                    continue
                book.verify(ref)
                known[mid] = ref
                for s in ref["segments"]:
                    self.context[s["page_id"]].append((mid,s))
        for uid,entry in view.entries.items():
            check()
            for p in entry["selected"]:
                rid,mid = p["ref"]["id"],p["parent"]["id"]
                ensure(known[mid]==p["parent"] and uid in self.exposure[mid][0]
                       and (uid,p["role"]) in view.citations[rid], "unbound_quotation")
                book.verify(p["ref"])
                for s in p["ref"]["segments"]:
                    ensure(any(segment["page_id"]==s["page_id"] and segment["start"]<=s["start"]
                               and segment["end"]>=s["end"] for segment in known[mid]["segments"]),
                           "outside_input")
                    self.clips[s["page_id"]].append(((uid,p["role"],rid,mid),s))

    def compare(self, proof):
        """An otherwise uncited target can disable a comparison, never its independent origin."""
        self.book.verify(proof)
        for s in proof["segments"]:
            self.other[s["page_id"]].append((proof["id"],s))

    def affected(self, page_id, number, a, b):
        ensure(type(number) is int and 1<=number<=len(self.book.pages),"wrong_page")
        page = self.book.pages[number-1]
        ensure(page.key==page_id and type(a) is type(b) is int and 0<=a<b<=len(page.text),"wrong_location")
        def matches(table):
            return frozenset(k for k,s in table.get(page_id,()) if intersects(s,a,b,page.text))
        parents,uses,targets = matches(self.context),matches(self.clips),matches(self.other)
        selected,exposed = set(),set()
        for mid in parents:
            direct,other = self.exposure.get(mid,((),()))
            selected.update(direct)
            exposed.update(other)
        actual = {u[0] for u in uses}
        ensure(actual<=selected and all(u[3] in parents for u in uses),"orphan_use")
        return Exposure(uses,frozenset(selected-actual),frozenset(exposed-selected),parents,targets)


def preview(index, effect):
    """Return the existing dependency cut. A disagreement must not be resolved by silently dropping a draft."""
    impact = index.impact(effect.dependencies)
    ensure(impact.blocks & index.originals.keys()==effect.affected,"inconsistent_exposure")
    return impact
