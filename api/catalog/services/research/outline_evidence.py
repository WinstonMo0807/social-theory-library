"""Reconcile a navigation proposal with an authorized revision, without changing its structure."""
from collections import Counter
import math
import re

from ..academic_reading import ensure, digest
from . import revision_boxes

VERSION = "outline-evidence-1"


def bind(book, proposal, ordinal, withdrawn):
    s = book.source
    ensure(type(ordinal) is int and type(proposal["id"]) is int and proposal["id"] == ordinal
           and proposal["eid"] == s["edition"] and proposal["asset"] == s["asset"]
           and proposal["revision"] == s["rev"] and proposal["sha"] == s["asset_hash"]
           and proposal["pages"] == len(book.pages), "different_edition")
    ensure(not set(withdrawn).intersection([book.snapshot, s["edition"], s["asset"], s["rev"],
                                           s["revision"], *(p.key for p in book.pages)]), "retired")
    for row in proposal["proposed"]:
        ensure(type(row["pdf_page"]) is int and 0 < row["pdf_page"] <= len(book.pages)
               and type(row["level"]) is int and row["level"] > 0
               and isinstance(row["title"], str) and row["title"].strip()
               and row["precision"] in ("page", "position"), "bad_proposal")


def compact(text):
    return "".join(text.split())


def variant(text):
    # Only for review. Never apply these replacements to an evidence string or a citation.
    return re.sub("—+", "—", compact(text).replace("：", ":"))


def title_span(text, title):
    """Match complete lines only, preserving whitespace in original Unicode offsets."""
    needle = variant(title)
    if len(needle) < 2:
        return "short", None
    lines = []
    for m in re.finditer(r"[^\r\n]+", text):
        if m.group().strip():
            a = m.start() + len(m.group()) - len(m.group().lstrip())
            b = m.start() + len(m.group().rstrip())
            lines.append((a, b))
    found = []
    for i, (a, _) in enumerate(lines):
        for _, b in lines[i:i+4]:
            part = variant(text[a:b])
            if part == needle:
                found.append((a, b))
                break
            if not needle.startswith(part):
                break
    if not found:
        return ("inline" if needle in variant(text) else "absent"), None
    if len(found) > 1:
        return "ambiguous", None
    a, b = found[0]
    return ("literal" if compact(text[a:b]) == compact(title) else "punctuation"), (a, b)


def compare(book, proposal, snap, page):
    """Return coordinates, dependencies and flags only. A PDF bookmark is not an independent witness."""
    n = proposal["pdf_page"]
    source = book.pages[n-1]
    ensure(page.number + 1 == n == snap.page_number and str(snap.pk) == source.key
           and str(snap.document_revision_id) == book.source["rev"] and snap.text == source.text
           and snap.content_hash == source.checksum, "wrong_snapshot")
    state, span = title_span(source.text, proposal["title"])
    row = dict(page=n, level=proposal["level"], origin=proposal["source"], nav=digest(proposal),
               match=state, anchor=None, relation="unknown", block="unresolved", point="unchecked",
               repeats=[], aligned=False, dependency=digest([source.key, snap.blocks, snap.geometry]))
    if not span:
        return row
    a, b = span
    ref = book.evidence([(n, a, b)])
    original, = book.verify(ref)
    ensure(variant(original) == variant(proposal["title"]), "broken_title_span")
    row["anchor"] = ref
    here = [h for h in book.headings if h["page"] == n and h["start"] == a]
    if len(here) == 1:
        row.update(relation=here[0]["kind"], heading=here[0]["id"],
                   aligned=compact(here[0]["title"]) == compact(original))
    elif here:
        row["relation"] = "multiple"
    else:
        row["relation"] = "other_start" if any(h["page"] == n for h in book.headings) else "unmapped"
    for p in book.pages[max(0, n-7):n+6]:
        if p.number != n and variant(p.text[:256]).startswith(variant(original)):
            row["repeats"].append(p.number)
    hint = revision_boxes.locate(book, ref, 0, snap, page)
    row["block"] = hint["state"]
    if hint["state"] != "block_hint":
        return row
    blocks = hint["blocks"]
    if len(blocks) != 1 or not blocks[0]["whole"]:
        return dict(row, block="partial_or_many")
    block, = blocks
    meta, = [part for part in snap.blocks if part["id"] == block["id"]]
    if meta.get("kind") in ("header", "footer"):
        return dict(row, block="margin")
    row.update(block="whole", bbox=block["bbox"])
    pos = proposal.get("normalized_position")
    if proposal["precision"] != "position":
        return dict(row, point="page_only")
    if not (isinstance(pos, list) and len(pos) == 2 and all(
            type(v) in (int, float) and math.isfinite(v) and 0 <= v <= 1 for v in pos)):
        return dict(row, point="invalid")
    # Compare top-left coordinates, with rounding allowance of 0.001 of the page on each axis.
    delta = max(abs(v - w) for v, w in zip(pos, block["bbox"][:2]))
    return dict(row, point="same" if delta <= .001 else "different")


def triage(rows):
    """Never infer the speaker from a title. Keep duplicated and repeating titles visible."""
    counts = Counter(r["anchor"]["id"] for r in rows if r["anchor"])
    for row in rows:
        if row["match"] != "literal" or row["point"] != "same":
            yield "inspect"
        elif counts[row["anchor"]["id"]] > 1 or row["relation"] == "multiple":
            yield "shared"
        elif row["repeats"]:
            yield "repeating"
        elif row["relation"] in ("unmapped", "other_start"):
            yield "additional"
        elif not row["aligned"]:
            yield "label_difference"
        else:
            yield "coincident"
