"""Measure exact source coverage in a caller-authorized, freshly verified passage set.

The proof is authoritative. Window mappings are disposable and never confer
publication, attribution or ranking eligibility. No normalized offsets.
"""
from collections import defaultdict

from ..academic_reading import digest, ensure


def _index(book, windows, withdrawn):
    by_page = defaultdict(list)
    src = book.source
    for uid, loc in windows.items():
        ensure((loc["edition"], loc["asset"], loc["revision"]) ==
               (src["edition"], src["asset"], src["rev"]), "different_volume")
        if uid in withdrawn or loc["anchor"] in withdrawn:
            continue
        spans = loc["segments"]
        proof = book.evidence([(s["page_number"], s["start"], s["end"]) for s in spans])
        for a, b in zip(spans, proof["segments"], strict=True):
            ensure(a["content_hash"] == b["content_hash"], "different_segment")
            if b["page_id"] not in withdrawn:
                by_page[b["page_number"]].append((b["start"], b["end"], uid))
    return by_page


def _segment(segment, intervals):
    """Resolve all overlaps. Never bridge a gap, even if it contains only whitespace."""
    start, end = segment["start"], segment["end"]
    pieces = []
    reaches = {}
    for a, b, uid in intervals:
        if a < end and b > start:
            pieces.append((max(a, start), min(b, end), uid))
    gaps = []
    cursor = start
    pieces.sort()
    for left, right, uid in pieces:
        previous = reaches.get(uid, start)
        if left <= previous:
            reaches[uid] = max(previous, right)
        if left > cursor:
            gaps.append((cursor, left))
        cursor = max(cursor, right)
    if cursor < end:
        gaps.append((cursor, end))
    singles = {uid for uid, right in reaches.items() if right == end}
    return dict(page=segment["page_id"], pieces=pieces, gaps=gaps), singles


def resolve(book, proofs, windows, *, generation, withdrawn=()):
    """Resolve only the selected excerpts, never the text between separate ranges."""
    gone = set(withdrawn)
    src = book.source
    ensure(generation, "missing_generation")
    if gone.intersection([generation, src["rev"], src["revision"], src["edition"], src["asset"], src["work"]]):
        return {}
    index = _index(book, windows, gone)
    result = {}
    for ref in proofs:
        book.verify(ref)
        uid = ref["id"]
        if uid in gone or any(s["page_id"] in gone for s in ref["segments"]):
            continue
        rows, through = [], None
        for s in ref["segments"]:
            row, whole = _segment(s, index.get(s["page_number"], ()))
            rows.append(row)
            through = whole if through is None else through & whole
        docs = sorted({k for row in rows for _, _, k in row["pieces"]})
        complete = not any(row["gaps"] for row in rows)
        state = "single" if through else "combined" if complete else "partial" if docs else "absent"
        result[uid] = dict(state=state, generation=generation, ranges=rows, whole=sorted(through),
                           dependencies={k:digest(windows[k]) for k in docs})
    return result
