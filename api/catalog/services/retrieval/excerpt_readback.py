"""Return exact excerpts in private verification, never synthetic text made by joining search hits."""
from .excerpt_windows import resolve


def from_windows(book, proofs, windows, *, generation, withdrawn=()):
    """Caller must supply an authorized current volume and live verified anchors.

    Keep the original segment boundaries, including every source whitespace
    character. Reject an uncovered non-space even if other characters match.
    A removed search hint may disappear without invalidating a historic quote.
    """
    proofs = tuple(proofs)
    coverage = resolve(book, proofs, windows, generation=generation, withdrawn=withdrawn)
    readings = {}
    for proof in proofs:
        uid = proof["id"]
        mapping = coverage.get(uid)
        if not mapping or mapping["state"] == "absent":
            continue
        texts = book.verify(proof)
        gaps = [(span["page_id"], a, b, exact[a-span["start"]:b-span["start"]])
                for span, row, exact in zip(proof["segments"], mapping["ranges"], texts, strict=True)
                for a, b in row["gaps"]]
        if any(len(value) != b-a or not value.isspace() for _, a, b, value in gaps):
            continue
        readings[uid] = dict(proof=uid, segments=tuple(texts), coverage=mapping,
                             source_spaces=tuple((page, a, b) for page, a, b, _ in gaps))
    return readings
