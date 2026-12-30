"""Build only the search layer of the download, in OCR reading order."""
from __future__ import annotations

import unicodedata


LAYER_VERSION = "ocr-pdf-v2.1"


def _key(text):
    return "".join(unicodedata.normalize("NFKC", text).split())


def _remove_hidden_text(page):
    """Strip type 3 text shows only. Never redact pixels, links or annotations."""
    import fitz
    from pypdf.generic import ContentStream, DecodedStreamObject

    # A page can have several content streams and share them with other pages.
    # Parse PDF operators (including strings and inline images), then attach a
    # private stream to this page. Never edit a shared stream or Form XObject.
    data = DecodedStreamObject()
    data.set_data(page.read_contents())
    stream = ContentStream(data, None)
    stack, kept = [], []
    mode = 0
    for args, op in stream.operations:
        if op == b"q":
            stack.append(mode)
        elif op == b"Q":
            mode = stack.pop() if stack else 0
        elif op == b"Tr":
            mode = int(args[0])
        elif mode == 3 and op in (b"Tj", b"TJ", b"'", b'"'):
            continue
        kept.append((args, op))
    stream.operations = kept
    # Guard against unsupported nested text, and visible text depending on
    # the advance of a previous hidden glyph in the same text object.
    scale = min(1, 1024 / max(page.rect.width, page.rect.height))
    matrix = fitz.Matrix(scale, scale)
    before = page.get_pixmap(matrix=matrix).digest
    doc = page.parent
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, stream.get_data())
    page.set_contents(xref)
    if (any(span["type"] == 3 for span in page.get_texttrace())
            or before != page.get_pixmap(matrix=matrix).digest):
        raise ValueError("旧隐藏文字无法安全替换，已停止生成下载副本。")


def _covered(rect, key, spans):
    # Coordinates here are unrotated PDF points, both for trace and OCR.
    parts = []
    for box, value in spans:
        if not box.intersects(rect):
            continue
        overlap = (box & rect).get_area() / max(.001, min(box.get_area(), rect.get_area()))
        if key == value and overlap >= .30:
            return True
        if overlap >= .45:
            parts.append(value)
    return bool(parts) and key in "".join(parts)


def _append_line(writer, font, box, text):
    import fitz
    # Fit the entire line using the exact embedded font, including mixed
    # accented Latin and CJK. A hard minimum size clips narrow/right-edge boxes.
    size = min(18, box.height / (font.ascender - font.descender),
               box.width / max(font.text_length(text, fontsize=1), 0.01)) * 0.99
    writer.append(fitz.Point(box.x0, box.y0 + size * font.ascender),
                  text, font=font, fontsize=size)


def write_ocr_page(page, lines, font, *, incomplete=False):
    """Return counts of inserted blocks, existing matches and replaced layers."""
    import fitz
    if not lines:
        return 0, 0, 0
    traces = page.get_texttrace()
    if traces and _key(page.get_text(sort=False)) == _key("".join(text for _, text in lines)):
        return 0, len(lines), 0
    hidden = any(item["type"] == 3 for item in traces)
    if hidden and incomplete:
        # No safe way to replace only a subset of a shared hidden layer.
        raise ValueError("部分 OCR 文字缺少坐标，无法安全替换原隐藏文字层。")
    if hidden:
        _remove_hidden_text(page)
    # One drawing span may cover many printed lines, and one line may use
    # several fonts. Match the actual lines, excluding image bytes entirely.
    visible = []
    if any(item["type"] != 3 for item in traces):
        for block in page.get_text("dict", flags=0, sort=False)["blocks"]:
            for line in block.get("lines", []):
                text = "".join(span["text"] for span in line["spans"])
                visible.append((fitz.Rect(line["bbox"]), _key(text)))
    writer = fitz.TextWriter(page.rect)
    inserted = 0
    seen = {}
    for index, (rect, text) in enumerate(lines):
        key = _key(text)
        # Adjacent cells often repeat a short value. Loose matching is for
        # native text vs OCR only; require the same footprint within OCR.
        repeated = any((rect & other).get_area() >= .90 * max(rect.get_area(), other.get_area())
                       for other in seen.get(key, ()))
        if repeated or _covered(rect, key, visible):
            continue
        seen.setdefault(key, []).append(rect)
        box = rect * page.rotation_matrix
        # Two nearly superimposed glyphs at the join look like simulated
        # bold to PDF parsers. Fit the first run before its neighbour without
        # changing the saved OCR boxes, content or inter-line spacing.
        if index + 1 < len(lines):
            following = lines[index + 1][0] * page.rotation_matrix
            if (box.x0 + .55 * box.width < following.x0 < box.x1
                    and abs(box.y0 - following.y0) < .4 * min(box.height, following.height)):
                box.x1 = following.x0
        _append_line(writer, font, box, text)
        inserted += 1
    if inserted:
        # TextWriter uses bottom-up displayed coordinates. Derotate them and
        # compensate for its top-margin offset on asymmetric crop boxes.
        flip = fitz.Matrix(1, 0, 0, -1, 0, page.rect.height)
        transform = flip * page.derotation_matrix * flip
        transform.f += page.mediabox.height - page.cropbox.y1 - page.cropbox.y0
        if page.get_contents():
            # PyMuPDF 1.26 wrap_contents only balances unpaired q/Q. A global
            # cm or clip can still leak past an already balanced image stream.
            # Enclose the whole original page without decoding image streams.
            page.wrap_contents()
            fitz.TOOLS._insert_contents(page, b"q\n", False)
            fitz.TOOLS._insert_contents(page, b"\nQ\n", True)
        writer.write_text(page, matrix=transform, render_mode=3, overlay=True)
    return inserted, len(lines) - inserted, int(hidden)
