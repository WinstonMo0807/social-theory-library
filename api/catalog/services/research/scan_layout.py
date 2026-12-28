"""Find recurring gutters in original OCR rows. A warning is not an inferred table or a correction."""
from collections import defaultdict
from statistics import median

from ..academic_reading import digest, ensure
from ..page_geometry import validated_geometry

VERSION = "scan-columns-1"


def bands(rects, width):
    """Same horizontal break in three nearby rows. Do not assume source block order is row order."""
    if len(rects) < 6:
        return []
    rows = []
    for i in sorted(range(len(rects)), key=lambda j: (rects[j][1]+rects[j][3], rects[j][0])):
        x, y, end, bottom = rects[i]
        if rows:
            _, a, _, b = rects[rows[-1][0]]
            if 2*(min(b, bottom)-max(a, y)) >= max(b-a, bottom-y):
                rows[-1].append(i)
                continue
        rows.append([i])
    # Work in display pixels. A large blank area between fragments must repeat at
    # the same horizontal location across nearby rows before raising a warning.
    gaps = []
    for line, row in enumerate(rows):
        line_gaps = []
        rightmost = 0
        for i in sorted(row, key=lambda j:rects[j][0]):
            x, y, end, bottom = rects[i]
            if rightmost and x-rightmost >= max(width*.02, bottom-y):
                line_gaps.append((rightmost, x))
            rightmost = max(end, rightmost)
        if line_gaps:
            gaps.append((line, line_gaps))
    out = set()
    for group in zip(gaps, gaps[1:], gaps[2:]):
        first, last = group[0][0], group[-1][0]
        if last-first > 3:
            continue
        indices = [i for line, _ in group for i in rows[line]]
        em = median(rects[i][3]-rects[i][1] for i in indices)
        if max(rects[i][3] for i in indices)-min(rects[i][1] for i in indices) > 7*em:
            continue
        common = group[0][1]
        for _, intervals in group[1:]:
            common = [(max(a, x), min(b, y)) for a, b in common for x, y in intervals
                      if min(b, y)-max(a, x) >= max(width*.01, em*.5)]
        if common:
            out.update(line for line, _ in group)
    return [sorted(rows[i], key=lambda j:rects[j][0]) for i in sorted(out)]


def inspect(book, snap):
    """Only use coordinates that belong to the same immutable text and file."""
    number = snap.page_number
    ensure(type(number) is int and 1 <= number <= len(book.pages), "bad_page")
    page = book.pages[number-1]
    ensure(page.key == str(snap.pk) and page.checksum == snap.content_hash and page.text == snap.text
           and str(snap.document_revision_id) == book.source["rev"], "changed_revision")
    meta = dict(page=page.key, number=number, source=snap.text_source, checksum=page.checksum,
                geometry=digest([snap.blocks, snap.geometry]), rows=[])
    if snap.text_source != "ocr":
        return dict(meta, state="outside")
    space = validated_geometry(snap.geometry)
    if not space or space["coordinate_space"] != "rendered_pixels":
        return dict(meta, state="geometry")
    width, height = space["render_width"], space["render_height"]
    if not isinstance(snap.blocks, list) or not 0 < len(snap.blocks) <= 1024:
        return dict(meta, state="blocks")
    boxes, positions, seen = [], [], set()
    cursor, previous = 0, -1
    for row in snap.blocks:
        if not isinstance(row, dict):
            return dict(meta, state="blocks")
        uid, order, text, box = (row.get(k) for k in ("id", "order", "text", "bbox"))
        if (not isinstance(uid, str) or not uid.strip() or uid in seen or type(order) is not int
                or order <= previous or not isinstance(text, str) or not text.strip()):
            return dict(meta, state="blocks")
        seen.add(uid)
        previous = order
        if row.get("kind") in {"header", "footer"} and text not in page.text:
            continue
        start = page.text.find(text, cursor)
        if start < 0 or page.text[cursor:start].strip():
            return dict(meta, state="text")
        cursor = start+len(text)
        if (not isinstance(box, list) or len(box) != 4 or
                not all(type(v) in (int, float) for v in box) or
                not (0 <= box[0] < box[2] <= width and 0 <= box[1] < box[3] <= height)):
            return dict(meta, state="bounds")
        boxes.append(box)
        positions.append([start, cursor])
    if page.text[cursor:].strip() or not boxes:
        return dict(meta, state="text")
    groups = bands(boxes, width)
    return dict(meta, state="columns" if groups else "no_signal",
                rows=[[positions[i] for i in row] for row in groups])


def assess(book, ref, pages):
    """Identify the exact affected pieces without treating any untested page as safe."""
    book.verify(ref)
    warnings = []
    for seg in ref["segments"]:
        page = pages[seg["page_id"]]
        ensure(page["page"] == seg["page_id"] and page["number"] == seg["page_number"]
               and page["checksum"] == book.pages[page["number"]-1].checksum, "different_page")
        if page["state"] in {"outside", "no_signal"}:
            continue
        state = "layout_unknown"
        if page["state"] == "columns":
            counts = [sum(a < seg["end"] and seg["start"] < b for a, b in row) for row in page["rows"]]
            if not any(counts):
                continue
            state = "same_row" if max(counts) > 1 else "column_area"
        warnings.append([page["page"], state])
    return warnings


def risks(review, records, pages, check):
    """One case per source sentence. Keep all distinct uses and distinguish context from direct use."""
    out = {}
    for record in records:
        check()
        context = {r["id"]:r for r in record["context"]}
        selected = defaultdict(list)
        for e in record["entries"]:
            uid = e["unit"]["id"]
            if uid not in review.entries:
                continue
            for part in e["selected"]:
                mid, ref = part["parent"]["id"], part["ref"]
                ensure(part["parent"] == context[mid], "changed_parent")
                selected[mid].append([uid, part["role"], ref["id"], assess(review.book, ref, pages)])
        for line in record["coverage"]:
            mid = line["id"]
            ref = context[mid]
            flags = assess(review.book, ref, pages)
            if not flags and line["state"] != "原文异常":
                continue
            ensure(mid not in out, "repeat_sentence")
            out[mid] = dict(record=record["id"], ref=ref, alerts=flags, uses=selected[mid],
                            flagged=line["state"] == "原文异常")
    return out
