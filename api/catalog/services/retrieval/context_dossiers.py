"""Private reading lists from the intersection of verified Wiki mentions and context guides.

Only the input vocabulary is curated. An occurrence is not a disambiguation.
Never produce an assertion, a citation relation or a rank signal here.
"""
from collections import defaultdict
from dataclasses import dataclass

from ..academic_links import ResearchLinks
from ..academic_reading import digest, ensure
from ..academic_wiki import page_link
from . import scholarly_context as ctx


@dataclass(frozen=True, slots=True)
class Occurrence:
    edition: str
    work: str
    page: int
    start: int
    end: int
    term: str
    mention: str
    proof: str
    left: int
    right: int
    sentence: str
    cues: tuple

    def dependencies(self):
        return (self.mention, self.proof, self.sentence, *(p for _, p, _, _ in self.cues))


def bind(book, index, guide, wiki, check):
    """Validate both projections independently against the same revision. No text retained."""
    ensure(guide["protocol"] == ctx.PROTOCOL and guide["classification"] == "navigation_only"
           and guide["source"] == book.source and guide["lexicon"] == index.fingerprint
           and wiki["status"] == "unlinked_mentions" and wiki["edition"] == book.source["edition"]
           and wiki["revision"] == book.source["revision"]
           and wiki["snapshot"] == guide["snapshot"] == book.snapshot, "stale_dossier")
    remaining = {}
    for group in wiki["entries"]:
        for loc in group["locations"]:
            ensure(loc["id"] not in remaining, "duplicate_mention")
            remaining[loc["id"]] = (group["kind"], group["target"], loc)
    result = []
    for page, uid, checksum, row in ctx.browse(guide["pages"], "term", None, check):
        original = book.pages[page - 1]
        ensure((uid, checksum) == (original.key, original.checksum), "wrong_page")
        ctx.verify_row(original.text, row, index.entries)
        left, right, marks, terms = row
        sentence = book.evidence([(page, left, right)])
        book.verify(sentence)
        cues = []
        for k, a, b in marks:
            cue = book.evidence([(page, a, b)])
            book.verify(cue)
            cues.append((ctx.ROLES[k], cue["id"], a, b))
        for key, a, b in terms:
            entry = index.entries[key]
            proof = book.evidence([(page, a, b)])
            book.verify(proof)
            mid = digest(["mention", proof["id"], key])
            expected = dict(id=mid, proof=proof["id"], label=entry["term"], form=entry["role"],
                            page=page, start=a, end=b, link=page_link(proof))
            ensure(remaining.pop(mid, None) == (entry["kind"], entry["target"], expected),
                   "mention_substitution")
            result.append(Occurrence(wiki["edition"], book.source["work"], page, a, b, key,
                                     mid, proof["id"], left, right, sentence["id"], tuple(cues)))
    ensure(not remaining and len(result) == guide["counts"]["mentions"], "incomplete_dossier")
    return result


def examples(rows, *, distance=10):
    """Two independent works, or distant pages within one edition. Linear in positions."""
    first, alternate = None, None
    by_edition = {}
    for row in rows:
        # A cut through the term cannot support a same-sentence comparison.
        if row.end > row.right or not any(c[0] == "definition" for c in row.cues):
            continue
        if first is None:
            first = row
        elif alternate is None and row.work != first.work:
            alternate = row
        by_edition.setdefault(row.edition, [row, row])[1] = row
    pairs = {}
    if not first:
        return pairs
    for row in rows:
        if row.end > row.right or not any(c[0] in {"condition", "revision", "objection"} for c in row.cues):
            continue
        definition = first if first.work != row.work else alternate
        if definition:
            pairs.setdefault("other_work", [definition.mention, row.mention])
        for other in by_edition.get(row.edition, ()):
            if abs(other.page - row.page) >= distance:
                pairs.setdefault("same_edition", [other.mention, row.mention])
    return pairs


class Dossiers:
    """Construct anew per authorized snapshot. Rebuild only groups affected by a hold."""

    def __init__(self, index, allowed):
        self.index = index
        self.scope = {ed: tuple(item[k] for k in ("work", "asset", "rev", "revision"))
                      for ed, item in allowed.items()}
        self.works = {s[0] for s in self.scope.values()}
        self.groups = defaultdict(list)
        self.reverse = defaultdict(set)
        self.seen = set()
        meanings = defaultdict(set)
        for key, entry in index.entries.items():
            meanings["".join(entry["term"].split())].add((entry["kind"], entry["target"]))
        self.ambiguous = {k for k, e in index.entries.items() if not e["target"] or e["target"] == "None"
                          or len(meanings["".join(e["term"].split())]) > 1}

    def add(self, book, guide, wiki, check):
        ed = book.source["edition"]
        stamp = tuple(book.source[k] for k in ("work", "asset", "rev", "revision"))
        ensure(self.scope.get(ed) == stamp and ed not in self.seen, "inactive_or_duplicate_volume")
        rows = bind(book, self.index, guide, wiki, check)
        self.seen.add(ed)
        for row in rows:
            entry = self.index.entries[row.term]
            target = (entry["kind"], entry["target"])
            if target[0] == "work" and target[1] not in self.works:
                continue
            self.groups[target].append(row)
            for key in row.dependencies():
                self.reverse[key].add(target)
        return len(rows)

    def view(self, target, *, withdrawn=()):
        ensure(self.seen == self.scope.keys(), "incomplete_scope")
        held = set(withdrawn)
        rows = [r for r in self.groups.get(target, ()) if held.isdisjoint(r.dependencies())]
        if not rows:
            return None
        rows.sort(key=lambda r: (r.work, r.edition, r.page, r.start, r.mention))
        unique = [r for r in rows if r.term not in self.ambiguous]
        return dict(kind=target[0], target=target[1], state="unlinked_mentions",
                    blocks=[r.mention for r in rows], works=len({r.work for r in rows}),
                    editions=len({r.edition for r in rows}), uncertain_forms=len(rows)-len(unique),
                    examples=examples(unique))

    def affected(self, withdrawn):
        return {t for key in withdrawn for t in self.reverse.get(key, ())}

    def notebook(self, target, *, withdrawn=()):
        """Materialize just this object's navigation graph, including cue-level backlinks."""
        page = self.view(target, withdrawn=withdrawn)
        if not page:
            return ResearchLinks([], [])
        nodes, verified = [], set()
        selected = set(page["blocks"])
        parents = {}
        for r in self.groups[target]:
            if r.mention not in selected:
                continue
            refs = list(dict.fromkeys(r.dependencies()[1:]))
            verified.update(refs)
            nodes.append(dict(id=r.mention, state="machine_candidate", kind="mention",
                              edition=r.edition, refs=[r.proof], parents=[]))
            block = dict(kind="context_note", state="machine_draft", edition=r.edition,
                         parents=[r.mention], refs=refs, term=r.term, page=r.page,
                         span=[r.left, r.right], occurrence=[r.start, r.end],
                         cues=[list(c) for c in r.cues])
            parents[r.mention] = dict(block, id=digest(block))
            nodes.append(parents[r.mention])
        for mode, items in page["examples"].items():
            pair = [parents[k] for k in items]
            note = dict(kind="reading_pair", state="machine_draft", group=mode,
                        parents=[r["id"] for r in pair], refs=[r["refs"][0] for r in pair])
            nodes.append(dict(note, id=digest(note)))
        return ResearchLinks(nodes, verified, withdrawn=withdrawn)
