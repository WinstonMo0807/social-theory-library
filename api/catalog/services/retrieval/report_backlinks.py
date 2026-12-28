"""Find the original quotations around live Wiki drafts, without inferring speakers."""
from collections import defaultdict

from ..academic_links import ResearchLinks
from ..academic_reading import digest, ensure
from . import reported_passages as reports

VERSION = "wiki-quote-review-1"


def _segments(proof, inside=False):
    spans = proof["segments"]
    for i, s in enumerate(spans):
        lo = s["start"] + int(inside and i == 0)
        hi = s["end"] - int(inside and i == len(spans)-1)
        if lo < hi:
            yield s["page_id"], lo, hi


def _covers(outer, inner):
    """Every character must be covered, including any intervening physical pages."""
    for page, lo, hi in inner:
        for key, start, end in outer:
            if key == page and start <= lo < end:
                lo = end
            if lo >= hi:
                break
        if lo < hi:
            return False
    return True


def review_graph(book, render, records, check, authorize, *, withdrawn=()):
    """Join the authorized PageProjection and verified reports for one revision only.

    The renderer must recompute the live draft projection for the supplied exclusions.
    Both parent blocks keep their own independent lifetimes. Only their intersection
    depends on both. The caller must refresh this short-lived view after any change.
    """
    check()
    ensure(authorize() is not False, "access_changed")
    off = set(withdrawn)
    src = book.source
    if any(src[k] in off for k in ("work", "edition", "asset", "rev", "revision", "scope") if k in src):
        return ResearchLinks([], [])
    view = render(off)
    by_page = defaultdict(list)
    by_id = {}
    for i, row in enumerate(records):
        if i % 32 == 0:
            check()
        for _, proof in reports.evidence(row):
            if any(s["page_id"] in off for s in proof["segments"]):
                off.add(proof["id"])
        by_id[row["id"]] = row
    quoted = reports.graph(book, records, withdrawn=off)
    blocks = {b["about"]:b["id"] for b in quoted.collection(kind="wiki_block")}
    for rid in blocks:
        for page, start, end in _segments(by_id[rid]["passage"], inside=True):
            by_page[page].append((start, end, rid))
    nodes = [*view.graph.nodes.values(), *quoted.nodes.values()]
    proofs = {p for n in nodes for p in n["refs"]}
    for i, block in enumerate(view.graph.collection(kind="wiki_block")):
        if i % 16 == 0:
            check()
        draft = view.draft(block["id"])
        ensure(draft and draft["edition"] == src["edition"] and draft["state"] == "machine_draft"
               and not any(draft[k] for k in ("publication_eligible", "retrieval_eligible", "speaker_verified")),
               "wrong_draft")
        matches = defaultdict(set)
        roles = draft["sources"][draft["focus"]]["roles"]
        spans = {}
        for kind in ("context", "term", "proposition", "reply"):
            if kind not in roles:
                continue
            value = roles[kind]
            proof = book.evidence(value["spans"])
            ensure(proof["id"] == value["evidence"] and book.verify(proof) == value["segments"],
                   "changed_evidence")
            spans[kind] = tuple(_segments(proof))
            for page, a, b in spans[kind]:
                for lo, hi, rid in by_page.get(page, ()):
                    if a < hi and lo < b:
                        matches[rid].add(kind)
        for rid, kinds in sorted(matches.items()):
            quote = by_id[rid]["passage"]
            # Retain punctuation in the completeness check, not in the overlap test.
            complete = _covers(spans["context"], _segments(quote))
            primary = "term" if "term" in roles else "proposition"
            where = "outside_focus"
            if primary in kinds:
                where = "inside" if _covers(tuple(_segments(quote)), spans[primary]) else "partial"
            evidence = [roles[k]["evidence"] for k in sorted(kinds | {"context"})]
            entry = dict(kind="quotation_review", source=VERSION, state="machine_candidate",
                         edition=src["edition"], parents=[block["id"], blocks[rid]],
                         refs=list(dict.fromkeys([quote["id"], *evidence])), roles=sorted(kinds),
                         focus=primary, position=where, complete_context=complete,
                         voice="未明", speaker_verified=False, retrieval_eligible=False, publication_eligible=False)
            nodes.append(dict(entry, id=digest(entry)))
    result = ResearchLinks(nodes, proofs, withdrawn=off)
    check()
    ensure(authorize() is not False, "access_changed")
    return result
