"""Page selection for automatic OCR only. No changes to manual OCR targets."""

from collections import Counter
import re


OCR_DETECTION_VERSION = "per-page-v2"
_UNDECODABLE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\uf8ff\ufffd"
    r"\U000f0000-\U000ffffd\U00100000-\U0010fffd]"
)
_INK = bytes(int(value < 242) for value in range(256))


def auto_excluded_indexes(pages) -> list[int]:
    return [p.index for p in pages if getattr(p, "ocr_exclusion", "")]


def supplemental_ocr_exclusions(details: dict | None, *, strategy: str | None = None) -> set[int] | None:
    """None disables metadata OCR. An empty set allows all otherwise eligible pages."""
    details = details or {}
    strategy = strategy or details.get("ocr_strategy")
    if strategy == "skip":
        return None
    if strategy == "force":
        return set()
    return {
        int(value) for value in (details.get("ocr_auto_excluded_page_indexes") or [])
        if str(value).isdigit()
    }


def invalid_text_layer(text: str, *, raster_coverage: float) -> bool:
    """Strong evidence only. Invisible but usable OCR overlays are common."""
    compact = "".join(text.split())
    length = len(compact)
    if length < 6:
        return False
    damaged = len(_UNDECODABLE.findall(compact))
    if damaged >= 6 and damaged * 5 >= length:
        return True
    if raster_coverage >= 0.35 and length >= 40:
        # A repeated placeholder can defeat a simple character-count test.
        symbol, count = Counter(compact).most_common(1)[0]
        return count >= length * 0.9 and (symbol.isalpha() or symbol == "?")
    return False


def image_coverage(page) -> float:
    """Union of displayed image rectangles, clipped in unrotated page coordinates."""
    import fitz

    try:
        bounds = page.rect * page.derotation_matrix
        boxes = []
        for info in page.get_image_info():
            box = fitz.Rect(info["bbox"]) & bounds
            if not box.is_empty:
                boxes.append(box)
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
        return 0.0
    if not boxes or bounds.is_empty:
        return 0.0
    if len(boxes) > 512:
        # Bound work for pathological PDFs with thousands of tiny image tiles.
        # Store one row per integer; repainting overlapping large boxes as
        # individual pixels is prohibitively expensive on some PyMuPDF builds.
        rows = [0] * 256
        transform = bounds.torect(fitz.Rect(0, 0, 256, 256))
        for box in boxes:
            x0, y0, x1, y1 = (max(0, min(256, round(v))) for v in (box * transform))
            mask = (1 << x1) - (1 << x0)
            for row in range(y0, y1):
                rows[row] |= mask
        return round(sum(row.bit_count() for row in rows) / (256 * 256), 4)
    xs = sorted({x for box in boxes for x in (box.x0, box.x1)})
    area = 0.0
    for left, right in zip(xs, xs[1:]):
        bottom = bounds.y0
        for start, end in sorted(
            (b.y0, b.y1) for b in boxes if b.x0 < right and b.x1 > left
        ):
            area += max(0, end - max(start, bottom)) * (right - left)
            bottom = max(bottom, end)
    return round(min(1.0, area / bounds.get_area()), 4)


def _visual_exclusion(page, blocks, *, reliable: bool) -> str:
    """Exclude empty paper or an already transcribed title, never unknowns."""
    import fitz

    try:
        # A small output pixmap does not guarantee a small source decode.
        if sum(i["width"] * i["height"] for i in page.get_image_info()) > 32_000_000:
            return ""
        scale = 640 / max(page.rect.width, page.rect.height, 1)
        matrix = fitz.Matrix(scale, scale)
        preview = page.get_pixmap(matrix=matrix, colorspace=fitz.csGRAY, alpha=False, annots=False)
        ink = preview.samples.translate(_INK).count(1)
        if ink <= 2:
            # Even a very small page number can leave just a few faint pixels.
            if preview.samples.count(255) >= preview.width * preview.height - 2:
                return "blank"
            return ""
        if not reliable or not blocks:
            return ""
        # Short text alone cannot distinguish a title from a watermark over
        # a scan. Only skip when small native boxes cover the actual ink.
        transform = page.rotation_matrix * matrix
        boxes = [
            ((fitz.Rect(b.bbox) * transform) + (-3, -3, 3, 3)).irect & preview.irect
            for b in blocks
        ]
        if sum(b.get_area() for b in boxes) > preview.width * preview.height * 0.20:
            return ""
        for box in boxes:
            if not box.is_empty:
                preview.set_rect(box, (255,))
        if preview.samples.translate(_INK).count(1) <= 2:
            return "native_sparse"
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, OverflowError):
        pass
    return ""


def automatic_page_decision(page, text: str, blocks, *, coverage: float, unmapped: bool):
    short = len("".join(text.split())) < 40
    damaged = invalid_text_layer(text, raster_coverage=coverage)
    if short or unmapped or damaged:
        exclusion = _visual_exclusion(page, blocks, reliable=not (unmapped or damaged))
        if exclusion:
            return (), exclusion
    reasons = []
    if coverage >= 0.35 and short:
        reasons.append("scanned_page")
    if unmapped:
        reasons.append("missing_tounicode")
    if damaged:
        reasons.append("invalid_text_layer")
    return tuple(reasons), ""
