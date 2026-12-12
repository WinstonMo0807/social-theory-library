from dataclasses import dataclass, field
from pathlib import Path
import re

from django.db import transaction
from django.utils import timezone

from catalog.models import Asset, Edition, Page, Passage, TextBlock
from catalog.services.text import clean_page_label, normalize_search_text, sanitize_unicode
from catalog.services.page_geometry import native_geometry, ocr_geometry, validated_geometry
from .ocr_provider import (
    OCRConfigurationError,
    OCRServiceUnavailable,
    parse_pdf_pages_with_ocr,
    parse_pdf_with_ocr,
)


class OCRTextRegression(ValueError):
    """Stop a batch before replacing a usable transcription with a suspect one."""


class OCRRequired(RuntimeError):
    pass


@dataclass
class ExtractedBlock:
    order: int
    text: str
    bbox: list[float]
    block_type: str = "paragraph"
    confidence: float = 1


@dataclass
class ExtractedPage:
    index: int
    printed_label: str
    chapter_title: str
    width: float
    height: float
    text: str
    source: str
    confidence: float
    blocks: list[ExtractedBlock]
    label_source: str = Page.LabelSource.UNKNOWN
    label_confidence: float = 0
    raster_coverage: float = 0
    ocr_reasons: tuple[str, ...] = ()
    geometry: dict = field(default_factory=dict)
    ocr_metadata: dict = field(default_factory=dict)


def _explicit_page_labels(document) -> bool:
    try:
        rules = document.get_page_labels()
        # A scanner's 1..N file numbering is not evidence of printed pagination.
        # Leave it to observed page numbers or explicit manual calibration.
        return bool(rules) and rules != [{"startpage": 0, "prefix": "", "firstpagenum": 1, "style": "D"}]
    except (AttributeError, RuntimeError, ValueError):
        return False


def _page_label(page, *, explicit_labels: bool) -> tuple[str, str, float]:
    if not explicit_labels:
        return "", Page.LabelSource.FILE_INDEX, 0.25
    label = clean_page_label(page.get_label())
    if not label:
        return "", Page.LabelSource.UNKNOWN, 0
    return label, Page.LabelSource.PDF_PAGE_LABELS, 0.95


def _page_raster_coverage(page) -> float:
    import fitz
    page_area = max(float(page.rect.width) * float(page.rect.height), 1)
    coverage = 0.0
    try:
        for image in page.get_image_info():
            rectangle = fitz.Rect(image.get("bbox", (0, 0, 0, 0))) & page.rect
            if rectangle.is_empty:
                continue
            coverage = max(coverage, (rectangle.width * rectangle.height) / page_area)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return 0
    return round(max(0, min(1, coverage)), 4)


def _has_unmapped_composite_font(document, page) -> bool:
    unreliable_encodings = {
        "GB-EUC-H",
        "GB-EUC-V",
        "GBK-EUC-H",
        "GBK-EUC-V",
        "Identity-H",
        "Identity-V",
    }
    try:
        fonts = page.get_fonts(full=True)
    except (AttributeError, RuntimeError, ValueError):
        return False
    for font in fonts:
        if len(font) < 6 or str(font[2]).casefold() != "type0":
            continue
        encoding = str(font[5] or "")
        if encoding not in unreliable_encodings:
            continue
        try:
            value_type, value = document.xref_get_key(int(font[0]), "ToUnicode")
        except (RuntimeError, TypeError, ValueError):
            continue
        if value_type == "null" or not str(value or "").strip() or str(value).strip() == "null":
            return True
    return False


def _native_pages(path: str | Path) -> list[ExtractedPage]:
    import fitz
    document = fitz.open(str(path))
    try:
        explicit_labels = _explicit_page_labels(document)
        chapter_by_page = {}
        for _level, title, page_number, *_rest in document.get_toc(simple=True):
            if page_number > 0 and title:
                chapter_by_page.setdefault(page_number, sanitize_unicode(title).strip())
        pages: list[ExtractedPage] = []
        for page_index in range(1, len(document) + 1):
            if page_index > 1 and (page_index - 1) % 32 == 0:
                # store_shrink alone does not release document-owned PDF
                # resources. Bound their lifetime while retaining plain results.
                document.close()
                document = fitz.open(str(path))
            page = document[page_index - 1]
            printed_label, label_source, label_confidence = _page_label(
                page,
                explicit_labels=explicit_labels,
            )
            # Text extraction never consumes image bytes; decoding scan images
            # here can exhaust the worker before their blocks are discarded.
            raw = page.get_text("dict", sort=True, flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)
            blocks: list[ExtractedBlock] = []
            for raw_block in raw.get("blocks", []):
                if raw_block.get("type") != 0:
                    continue
                line_texts = []
                for line in raw_block.get("lines", []):
                    span_text = "".join(
                        sanitize_unicode(span.get("text", ""))
                        for span in line.get("spans", [])
                    )
                    if span_text.strip():
                        line_texts.append(span_text.strip())
                text = "\n".join(line_texts).strip()
                if text:
                    blocks.append(
                        ExtractedBlock(
                            order=len(blocks),
                            text=text,
                            bbox=[round(float(value), 2) for value in raw_block.get("bbox", (0, 0, 0, 0))],
                        )
                    )
            text = "\n\n".join(block.text for block in blocks)
            compact_length = len(re.sub(r"\s+", "", text))
            raster_coverage = _page_raster_coverage(page)
            reasons = []
            if raster_coverage >= 0.35 and compact_length < 40:
                reasons.append("scanned_page")
            if _has_unmapped_composite_font(document, page):
                reasons.append("missing_tounicode")
            pages.append(
                ExtractedPage(
                    index=page_index,
                    printed_label=printed_label,
                    chapter_title=chapter_by_page.get(page_index, ""),
                    width=float(page.rect.width),
                    height=float(page.rect.height),
                    text=text,
                    source=Page.TextSource.EMBEDDED if blocks else Page.TextSource.NONE,
                    confidence=1,
                    blocks=blocks,
                    label_source=label_source,
                    label_confidence=label_confidence,
                    raster_coverage=raster_coverage,
                    ocr_reasons=tuple(reasons),
                    geometry=native_geometry(page),
                )
            )
            # Each result owns plain text and coordinates, not MuPDF objects.
            # Release decoded scan/font resources instead of retaining the
            # document cache across hundreds of pages in the bounded worker.
            fitz.TOOLS.store_shrink(100)
        return pages
    finally:
        document.close()


def _document_text_is_insufficient(pages: list[ExtractedPage]) -> bool:
    if not pages:
        return True
    non_space = sum(len(re.sub(r"\s+", "", page.text)) for page in pages)
    populated = sum(1 for page in pages if len(re.sub(r"\s+", "", page.text)) >= 40)
    return non_space / len(pages) < 80 or populated / len(pages) < 0.35


def ocr_required_page_indexes(pages: list[ExtractedPage]) -> list[int]:
    explicit = [page.index for page in pages if page.ocr_reasons]
    if explicit:
        return explicit
    if not _document_text_is_insufficient(pages):
        return []
    # Compatibility fallback for image-only PDFs whose image metadata cannot
    # be inspected. Blank pages in an otherwise healthy born-digital PDF do
    # not reach this branch.
    return [page.index for page in pages if len(re.sub(r"\s+", "", page.text)) < 40]


def _needs_ocr(pages: list[ExtractedPage]) -> bool:
    return bool(ocr_required_page_indexes(pages))


def extract_native_pages(path: str | Path) -> tuple[list[ExtractedPage], bool]:
    pages = _mark_repeated_marginalia(_native_pages(path))
    return pages, _needs_ocr(pages)


def _ocr_pages(
    path: str | Path,
    *,
    page_numbers: list[int] | None = None,
    task_options: dict | None = None,
) -> tuple[list[ExtractedPage], str]:
    import fitz
    try:
        if page_numbers is None:
            payload, provider = parse_pdf_with_ocr(path)
        else:
            payload, provider = parse_pdf_pages_with_ocr(path, page_numbers, **({"task_options": task_options} if task_options else {}))
    except OCRServiceUnavailable:
        raise
    except OCRConfigurationError as exc:
        raise OCRRequired(f"文档需要 OCR，但解析服务当前不可用。{exc}") from exc
    source_document = fitz.open(str(path))
    explicit_labels = _explicit_page_labels(source_document)
    chapter_by_page = {}
    for _level, title, page_number, *_rest in source_document.get_toc(simple=True):
        if page_number > 0 and title:
            chapter_by_page.setdefault(page_number, sanitize_unicode(title).strip())
    pages = []
    for raw_page in payload.get("pages", []):
        page_index = int(raw_page["index"])
        source_page = source_document[page_index - 1]
        geometry = ocr_geometry(raw_page, source_page)
        printed_label, label_source, label_confidence = _page_label(
            source_page,
            explicit_labels=explicit_labels,
        )
        blocks = [
            ExtractedBlock(
                order=index,
                text=sanitize_unicode(block.get("text", "")),
                bbox=block.get("bbox", []),
                block_type=block.get("type", "paragraph"),
                confidence=float(block.get("confidence", 0)),
            )
            for index, block in enumerate(raw_page.get("blocks", []))
            if block.get("text", "").strip()
        ]
        pages.append(
            ExtractedPage(
                index=page_index,
                printed_label=printed_label,
                chapter_title=chapter_by_page.get(page_index, ""),
                width=float(raw_page.get("width", 0)),
                height=float(raw_page.get("height", 0)),
                text="\n\n".join(block.text for block in blocks),
                source=Page.TextSource.OCR,
                confidence=float(raw_page.get("confidence", 0)),
                blocks=blocks,
                label_source=label_source,
                label_confidence=label_confidence,
                geometry=geometry,
                ocr_metadata={"provider": provider, **{key: payload.get(key, "") for key in
                    ("engine", "model", "model_revision", "runtime", "runtime_version")}},
            )
        )
    source_document.close()
    if not pages:
        raise OCRServiceUnavailable("OCR 服务没有返回可索引页面。")
    return pages, provider


def extract_ocr_pages(path: str | Path) -> tuple[list[ExtractedPage], str]:
    pages, provider = _ocr_pages(path)
    return _mark_repeated_marginalia(pages), provider


def extract_ocr_page_batch(
    path: str | Path,
    page_numbers: list[int],
    *, task_options: dict | None = None,
) -> tuple[list[ExtractedPage], str]:
    pages, provider = _ocr_pages(path, page_numbers=page_numbers, task_options=task_options)
    return _mark_repeated_marginalia(pages), provider


def extract_pages(path: str | Path) -> tuple[list[ExtractedPage], str]:
    pages, needs_ocr = extract_native_pages(path)
    if needs_ocr:
        return extract_ocr_pages(path)
    return pages, "embedded"


def _mark_repeated_marginalia(pages: list[ExtractedPage]) -> list[ExtractedPage]:
    if len(pages) < 3:
        return pages
    occurrences: dict[str, set[int]] = {}
    for page in pages:
        for block in page.blocks:
            if len(block.bbox) != 4 or len(block.text) > 220:
                continue
            top, bottom = block.bbox[1], block.bbox[3]
            if top > page.height * 0.14 and bottom < page.height * 0.86:
                continue
            key = normalize_search_text(block.text)
            if key:
                occurrences.setdefault(key, set()).add(page.index)
    minimum = max(3, round(len(pages) * 0.3))
    repeated = {key for key, page_indexes in occurrences.items() if len(page_indexes) >= minimum}
    if not repeated:
        return pages
    for page in pages:
        retained = []
        for block in page.blocks:
            if normalize_search_text(block.text) in repeated and len(block.bbox) == 4:
                block.block_type = "header" if block.bbox[1] <= page.height * 0.14 else "footer"
            else:
                retained.append(block.text)
        page.text = "\n\n".join(retained)
    return pages


def _passage_chunks(blocks: list[ExtractedBlock], page_text: str, target_size: int = 700):
    # Page.text is the character-offset authority. Rejoining stripped blocks
    # invents a different string (including its paragraph separators).
    ranges = []
    cursor = 0
    for block in blocks:
        if block.block_type in {"header", "footer"}:
            continue
        text = block.text.strip()
        if not text:
            continue
        start = page_text.find(text, cursor)
        if start < 0:
            # Preserve the authoritative text without claiming block geometry
            # when an external extractor's blocks do not match its page text.
            if page_text.strip():
                yield 0, page_text, 0, len(page_text), []
            return
        cursor = start + len(text)
        ranges.append((start, cursor, block.bbox))
    chunk_boxes = []
    chunk_start = chunk_end = order = 0
    for start, end, bbox in ranges:
        if chunk_boxes and (end - chunk_start > target_size or page_text[chunk_end:start].strip()):
            yield order, page_text[chunk_start:chunk_end], chunk_start, chunk_end, _bbox_union(chunk_boxes)
            order += 1
            chunk_boxes = []
        if not chunk_boxes:
            chunk_start = start
        chunk_end = end
        chunk_boxes.append(bbox)
    if chunk_boxes:
        yield order, page_text[chunk_start:chunk_end], chunk_start, chunk_end, _bbox_union(chunk_boxes)


def _bbox_union(boxes: list[list[float]]) -> list[float]:
    valid = [box for box in boxes if len(box) == 4]
    if not valid:
        return []
    return [
        min(box[0] for box in valid),
        min(box[1] for box in valid),
        max(box[2] for box in valid),
        max(box[3] for box in valid),
    ]


@transaction.atomic
def persist_pages(
    asset: Asset,
    pages: list[ExtractedPage],
    *,
    replace_missing: bool = True,
    preserve_existing_labels: bool = False,
) -> None:
    """Replace derived text while preserving stable Page primary keys.

    OCR may finish after publication and after readers have created notes.
    Recreating Page rows would cascade those user records, so only derived
    blocks and passages are replaced.
    """

    from catalog.services.document_intelligence import document_asset_is_published

    Edition.objects.select_for_update().get(pk=asset.edition_id)
    asset = Asset.objects.select_for_update().get(pk=asset.pk)
    if document_asset_is_published(asset):
        raise ValueError("已发布正文不能原位改写，请先创建正文草稿文件。")
    # All import/OCR callers preserve confirmed human text, including missing
    # pages and their stable blocks/passages. Adoption owns explicit changes.
    protected = set(asset.pages.filter(is_text_manual=True).values_list("index", flat=True))
    protected.update(asset.pages.filter(manual_text_revision__isnull=False).values_list("index", flat=True))
    # A page absent from the provider response is not a confirmed blank page.
    if replace_missing:
        returned = {page.index for page in pages}
        protected.update(asset.pages.exclude(index__in=returned).exclude(text="").values_list("index", flat=True))
        protected.update(asset.pages.filter(reviewed_text_revision__isnull=False).values_list("index", flat=True))
    pages = [page for page in pages if page.index not in protected]
    page_indexes = {page.index for page in pages}
    persisted = {}
    for extracted in pages:
        extracted.printed_label = clean_page_label(extracted.printed_label)
        extracted.chapter_title = sanitize_unicode(extracted.chapter_title)
        extracted.text = sanitize_unicode(extracted.text)
        for block in extracted.blocks:
            block.text = sanitize_unicode(block.text)
        existing = Page.objects.filter(asset=asset, index=extracted.index).first()
        if existing and (not replace_missing or extracted.source in {Page.TextSource.OCR, Page.TextSource.HYBRID}):
            old_length = len("".join(existing.text.split()))
            new_length = len("".join(extracted.text.split()))
            if new_length * 2 < old_length:
                raise OCRTextRegression(
                    f"PDF 第 {extracted.index} 页识别文字骤减（{old_length} → {new_length} 字）。"
                    "已保留本批原文和定位，请核对原页及识别范围。"
                )
        preserve_label = bool(
            existing
            and (
                preserve_existing_labels
                or existing.is_label_manual
                or existing.label_source == Page.LabelSource.MANUAL
            )
        )
        page, _ = Page.objects.update_or_create(
            asset=asset,
            index=extracted.index,
            defaults={
                "printed_label": (
                    existing.printed_label if preserve_label else extracted.printed_label
                ),
                "chapter_title": extracted.chapter_title,
                "text": extracted.text,
                "reviewed_text_revision": None,
                "normalized_text": normalize_search_text(extracted.text),
                "text_source": extracted.source,
                "confidence": extracted.confidence,
                "label_source": (
                    existing.label_source if preserve_label else extracted.label_source
                ),
                "label_confidence": (
                    existing.label_confidence
                    if preserve_label
                    else extracted.label_confidence
                ),
                "width": extracted.width,
                "height": extracted.height,
                "geometry": validated_geometry(extracted.geometry),
            },
        )
        persisted[extracted.index] = page
    if replace_missing:
        # Page is a stable reader identity. A shorter or partially failed
        # extraction must not cascade-delete annotations and bookmarks. Keep
        # the row and clear only derived text for pages absent from this run.
        asset.pages.exclude(index__in=page_indexes | protected).update(
            chapter_title="",
            text="",
            normalized_text="",
            text_source=Page.TextSource.NONE,
            confidence=0,
            geometry={},
            reviewed_text_revision=None,
            updated_at=timezone.now(),
        )
        TextBlock.objects.filter(page__asset=asset).exclude(page__index__in=protected).delete()
        Passage.objects.filter(page__asset=asset).exclude(page__index__in=protected).delete()
    else:
        TextBlock.objects.filter(page__asset=asset, page__index__in=page_indexes).delete()
        Passage.objects.filter(page__asset=asset, page__index__in=page_indexes).delete()
    block_rows = []
    passage_rows = []
    for extracted in pages:
        page = persisted[extracted.index]
        for block in extracted.blocks:
            block_rows.append(
                TextBlock(
                    page=page,
                    order=block.order,
                    block_type=block.block_type,
                    text=block.text,
                    normalized_text=(
                        ""
                        if block.block_type in {"header", "footer"}
                        else normalize_search_text(block.text)
                    ),
                    bbox=block.bbox,
                    confidence=block.confidence,
                )
            )
        for order, text, start, end, bbox in _passage_chunks(extracted.blocks, extracted.text):
            passage_rows.append(
                Passage(
                    page=page,
                    order=order,
                    text=text,
                    normalized_text=normalize_search_text(text),
                    start_offset=start,
                    end_offset=end,
                    bbox_union=bbox,
                )
            )
    TextBlock.objects.bulk_create(block_rows, batch_size=1000)
    Passage.objects.bulk_create(passage_rows, batch_size=1000)


def persist_page_batch(asset: Asset, pages: list[ExtractedPage]) -> None:
    persist_pages(
        asset,
        pages,
        replace_missing=False,
        preserve_existing_labels=True,
    )
