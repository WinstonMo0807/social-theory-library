"""Review hints from immutable revision blocks. Never assign a character box or approve OCR."""
from ..academic_reading import ensure, digest
from ..page_geometry import normalized_bbox, validated_geometry

VERSION = "revision-boxes-1"


def locate(book, ref, index, snap, page):
    words = book.verify(ref)
    ensure(type(index) is int and 0 <= index < len(words), "bad_segment")
    seg = ref["segments"][index]
    n = seg["page_number"]
    source = book.pages[n-1]
    ensure(page.number+1 == n == snap.page_number and str(snap.pk) == source.key
           and str(snap.document_revision_id) == ref["rev"] and snap.text == source.text
           and snap.content_hash == source.checksum, "wrong_snapshot")
    result = dict(version=VERSION, ref=ref["id"], part=index, snapshot=book.snapshot,
                  page_id=source.key, page=n, source=snap.text_source, blocks=[],
                  block_digest=digest(snap.blocks), geometry=digest(snap.geometry),
                  visual_confirmation=False, character_positions=False, semantic_acceptance=None)
    geometry = validated_geometry(snap.geometry, source_page=page)
    if not geometry:
        return dict(result, state="geometry")
    if not isinstance(snap.blocks, list) or not snap.blocks:
        return dict(result, state="missing")
    # Only white space may sit outside blocks. Trust neither a substring search across
    # a skipped paragraph nor a guessed block ordering when the stored order is absent.
    left, right = seg["start"], seg["end"]
    seen, hits = set(), []
    cursor, previous = 0, -1
    for block in snap.blocks:
        if not isinstance(block, dict):
            return dict(result, state="metadata")
        uid, order, text = (block.get(k) for k in ("id", "order", "text"))
        if (not isinstance(uid, str) or not uid.strip() or uid in seen or
                type(order) is not int or order <= previous or not isinstance(text, str) or not text.strip()):
            return dict(result, state="metadata")
        seen.add(uid)
        previous = order
        start = snap.text.find(text, cursor)
        if start < 0 or snap.text[cursor:start].strip():
            return dict(result, state="text")
        cursor = start+len(text)
        a, b = max(left, start), min(right, cursor)
        if a >= b or not snap.text[a:b].strip():
            continue
        raw = block.get("bbox")
        rect = normalized_bbox(raw, geometry)
        if not rect or rect[0] >= rect[2] or rect[1] >= rect[3]:
            return dict(result, state="bbox")
        # normalized_bbox clips for display. Reject a partly off-page source as well.
        width, height = ((geometry["render_width"], geometry["render_height"])
                         if geometry["coordinate_space"] == "rendered_pixels"
                         else (page.cropbox.width, page.cropbox.height))
        if raw[0] < 0 or raw[1] < 0 or raw[2] > width or raw[3] > height:
            return dict(result, state="bounds")
        hits.append(dict(id=uid, bbox=rect, span=[a, b], whole=(a, b) == (start, cursor)))
    if snap.text[cursor:].strip():
        return dict(result, state="text")
    if not hits:
        return dict(result, state="blank")
    return dict(result, state="block_hint", blocks=hits)


def margin_layer(book, ref, index, snap, page, layer):
    """Map a complete, contiguous body using the original importer's recorded exclusions.

    Require both exact joins. A margin in the middle, a changed PDF block order, or a
    different layout vetoes the offset calculation, even for a unique short quote.
    """
    from ..page_geometry import native_geometry

    fallback = locate(book, ref, index, snap, page)
    if (fallback["state"] != "text" or snap.text_source != "embedded"
            or layer.page != snap.page_number or len(layer.text) != len(layer.glyphs)
            or layer.geometry != validated_geometry(native_geometry(page), source_page=page)
            or layer.geometry != validated_geometry(snap.geometry, source_page=page)):
        return fallback
    values, selected, seen = [], [], set()
    for i, block in enumerate(snap.blocks):
        if not isinstance(block, dict):
            return fallback
        value, uid = block.get("text"), block.get("id")
        if (not isinstance(value, str) or not value.strip() or not isinstance(uid, str) or not uid.strip()
                or uid in seen or type(block.get("order")) is not int or block["order"] != i):
            return fallback
        seen.add(uid)
        values.append(value)
        if block.get("kind") not in {"header", "footer"}:
            selected.append(i)
    if not selected or len(selected) == len(values):
        return fallback
    start, stop = selected[0], selected[-1]+1
    if (selected != list(range(start, stop)) or "\n\n".join(values) != layer.text
            or "\n\n".join(values[start:stop]) != snap.text):
        return fallback
    seg = ref["segments"][index]
    offset = sum(len(t)+2 for t in values[:start])
    a, b = seg["start"]+offset, seg["end"]+offset
    if layer.text[a:b] != book.verify(ref)[index] or not layer.text[a:b].strip():
        return fallback
    rectangles = layer.rectangles(a, b)
    if not rectangles or any(not (0 <= x < u <= 1 and 0 <= y < v <= 1) for x, y, u, v in rectangles):
        return fallback
    return dict(fallback, state="exact_after_margins", start=a, end=b, character_positions=True,
                excluded=[start, len(values)-stop], layer=digest(layer.text), boxes=rectangles)
