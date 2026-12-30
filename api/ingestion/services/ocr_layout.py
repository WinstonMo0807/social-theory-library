"""Reading order of horizontal book scans, in the OCR engine's own coordinates."""

from math import isfinite
from statistics import median

LAYOUT_VERSION = "horizontal-v2"
NON_PROSE = frozenset({"figure_label", "table_cell"})


def _short_grid(boxes, width):
    # A repeated grid of small cells has row semantics, even with a wide gutter.
    if len(boxes) < 9 or len(boxes) > 800:
        return False
    rows = []
    tolerance = median(y1 - y0 for x0, y0, x1, y1 in boxes) * 0.55
    for x0, y0, x1, y1 in sorted(boxes, key=lambda b: b[1] + b[3]):
        y = (y0 + y1) / 2
        if not rows or y - rows[-1][0] > tolerance:
            rows.append((y, []))
        rows[-1][1].append(x0)
    clusters = {}
    for _, xs in rows:
        if len(xs) >= 3:
            for x in set(round(x / width * 30) for x in xs):
                clusters[x] = clusters.get(x, 0) + 1
    return (sum(count >= 3 for count in clusters.values()) >= 3
            and sum(len(xs) for _, xs in rows if len(xs) >= 3) >= len(boxes) * 0.75)


def _non_prose(blocks, boxes, width, height):
    if len(blocks) < 9:
        return ""
    lengths = [len("".join(b.text.split())) for b in blocks]
    # A turned map can have a long caption down its edge and many short
    # labels inside. Never extend this classification to the facing prose.
    if (len(boxes) >= 12 and median(lengths) <= 5
            and sum(n <= 8 for n in lengths) >= len(boxes) * .85
            and any(y1 - y0 > .3 * height and x1 - x0 < .07 * width for x0, y0, x1, y1 in boxes)
            and len({int(b[0] / width * 10) for b in boxes}) >= 5):
        return "figure_label"
    if max(lengths) > 24 or median(lengths) > 10:
        return ""
    if _short_grid(boxes, width):
        if sum(y1 - y0 > x1 - x0 for x0, y0, x1, y1 in boxes) > len(boxes) / 2:
            return "figure_label"
        return "table_cell"
    if (len(boxes) >= 16 and max(lengths) <= 16
            and median(x1 - x0 for x0, _, x1, _ in boxes) < width * 0.16
            and max(b[1] for b in boxes) - min(b[1] for b in boxes) > height * 0.4
            and len({int(b[0] / width * 10) for b in boxes}) >= 5
            and 0 < sum(b.confidence for b in blocks) / len(blocks) < 0.82):
        return "figure_label"
    return ""


def _gutter(boxes, width, height):
    if not 1.08 <= width / height <= 1.95 or len(boxes) < 5:
        return None
    # A wraparound cover has a narrow vertical spine between two broad gaps.
    if any(x0 < width * .5 < x1 and y1 - y0 > height * .12
           and x1 - x0 < width * .06 for x0, y0, x1, y1 in boxes):
        return None
    # Project all rectangles onto x. Do not cut a spanning line, title or spine.
    right = 0
    gaps = []
    for x0, _, x1, _ in sorted(boxes):
        if x0 - right >= 0.022 * width and right < 0.57 * width and x0 > 0.43 * width:
            gaps.append((right + x0) / 2)
        right = max(right, x1)
    for cut in sorted(gaps, key=lambda x: abs(x / width - 0.5)):
        if not 0.39 * width <= cut <= 0.61 * width:
            continue
        left = [b for b in boxes if b[2] <= cut]
        right_side = [b for b in boxes if b[0] >= cut]
        if min(len(left), len(right_side)) < 2:
            continue
        if max(b[2] for b in left) < width * 0.23 or min(b[0] for b in right_side) > width * 0.77:
            continue
        # Normal body, a chapter opener opposite prose, or paired running heads
        # on facing illustration plates. Landscape dimensions alone never suffice.
        def lines(side):
            return [b for b in side if b[2] - b[0] >= width * .20 and b[3] - b[1] < height * .09]

        a, b = lines(left), lines(right_side)
        heads = any(r[0] < width * .18 and r[1] < height * .10 for r in left)
        heads = heads and any(r[2] > width * .82 and r[1] < height * .10 for r in right_side)
        if min(len(a), len(b)) >= 3 or max(len(a), len(b)) >= 6 or heads:
            return cut
    return None


def arrange_ocr_blocks(blocks, width, height):
    """Reorder whole boxes in place. Keep the provider's order within each row."""
    if not blocks or not width or not height or min(width, height) <= 0:
        return "original"
    boxes = [b.bbox for b in blocks]
    if any(not box or len(box) != 4 or not all(isinstance(x, (int, float)) and isfinite(x) for x in box)
           or not 0 <= box[0] < box[2] <= width + 1 or not 0 <= box[1] < box[3] <= height + 1
           for box in boxes):
        return "original"
    category = _non_prose(blocks, boxes, width, height)
    if category:
        for block in blocks:
            if block.block_type == "paragraph":
                block.block_type = category
        return category
    cut = _gutter(boxes, width, height)
    if cut is None:
        return "original"
    for block in blocks:
        block.column = int(block.bbox[0] >= cut)
    for col, span in ((0, cut), (1, width - cut)):
        side = [b for b in blocks if b.column == col]
        kind = _non_prose(side, [b.bbox for b in side], span, height)
        if kind:
            for b in side:
                if b.block_type == "paragraph":
                    b.block_type = kind
    # The recognizer may emit entire lines in arbitrary order. Preserve a line's
    # inline tokens when their bounding boxes differ slightly in vertical position.
    blocks.sort(key=lambda b: (b.column, b.bbox[1]))
    start = 0
    while start < len(blocks):
        first = blocks[start]
        limit = first.bbox[1] + 0.45 * (first.bbox[3] - first.bbox[1])
        end = start + 1
        while end < len(blocks) and blocks[end].column == first.column and blocks[end].bbox[1] < limit:
            end += 1
        blocks[start:end] = sorted(blocks[start:end], key=lambda b: b.bbox[0])
        start = end
    for order, block in enumerate(blocks):
        block.order = order
    return "spread"
