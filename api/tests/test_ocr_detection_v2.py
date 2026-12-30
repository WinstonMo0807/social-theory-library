"""Automatic selection and front-matter retries share the same exclusions."""

from types import SimpleNamespace
from unittest.mock import patch

import fitz

from catalog.services.front_matter_intelligence import targeted_front_matter_ocr_pages
from catalog.services.page_mapping import _remap_ocr_targets
from catalog.services.publication_places import _publication_page_texts
from ingestion.services.extract import extract_native_pages, ocr_required_page_indexes
from ingestion.services.ocr_detection import auto_excluded_indexes, image_coverage, invalid_text_layer


BODY = "A sample of embedded text for a scanned page. " * 5


def _scan(text):
    with fitz.open() as doc:
        page = doc.new_page(width=300, height=400)
        page.insert_textbox(page.rect, text, fontsize=11)
        return page.get_pixmap().tobytes("png")


def test_tiled_rotated_and_hidden_layers(tmp_path):
    scan = _scan(BODY)
    path = tmp_path / "mixed.pdf"
    with fitz.open() as doc:
        page = doc.new_page(width=300, height=400)
        page.insert_textbox(page.rect, BODY, fontsize=11)
        page = doc.new_page(width=300, height=400)
        for y in range(0, 400, 100):
            page.insert_image((0, y, 300, y + 100), stream=scan, keep_proportion=False)
        page.set_rotation(90)
        for layer in ("X" * 60, BODY, "Watermark"):
            page = doc.new_page(width=300, height=400)
            page.insert_image(page.rect, stream=scan)
            page.insert_textbox(page.rect, layer, fontsize=8, render_mode=3)
        doc.save(path)
    pages, needed = extract_native_pages(path)
    assert needed and ocr_required_page_indexes(pages) == [2, 3, 5]
    assert pages[1].raster_coverage == 1.0
    assert pages[2].ocr_reasons == ("invalid_text_layer",)
    assert pages[3].text.strip()


def test_overlap_is_counted_once_and_clipped():
    scan = _scan(BODY)
    with fitz.open() as doc:
        page = doc.new_page(width=300, height=400)
        for y in (-20, 0, 0, 20):
            page.insert_image((0, y, 300, y + 80), stream=scan, keep_proportion=False)
        page.set_rotation(270)
        assert image_coverage(page) == 0.25


def test_dense_tile_fallback_does_not_sum_overlaps():
    page = SimpleNamespace(
        rect=fitz.Rect(0, 0, 100, 100),
        derotation_matrix=fitz.Matrix(1, 1),
        get_image_info=lambda: [{"bbox": (0, 0, 50, 100)}] * 600,
    )
    assert image_coverage(page) == 0.5


def test_document_fallback_does_not_requeue_blank_or_title(tmp_path):
    path = tmp_path / "short.pdf"
    with fitz.open() as doc:
        doc.new_page(width=300, height=400)
        page = doc.new_page(width=300, height=400)
        page.insert_image(page.rect, stream=_scan(""))
        page = doc.new_page(width=300, height=400)
        page.insert_image(page.rect, stream=_scan("Short title"))
        page.insert_textbox(page.rect, "Short title", fontsize=11, render_mode=3)
        page.set_rotation(90)
        page = doc.new_page(width=300, height=400)
        page.insert_text((40, 80), "1")
        doc.save(path)
    pages, needed = extract_native_pages(path)
    assert not needed and ocr_required_page_indexes(pages) == []
    assert auto_excluded_indexes(pages) == [1, 2, 3, 4]
    assert [page.ocr_exclusion for page in pages] == ["blank", "blank", "native_sparse", "native_sparse"]
    assert [page.text for page in pages[2:]] == ["Short title", "1"]


def test_visible_small_text_without_a_layer_is_not_blank(tmp_path):
    path = tmp_path / "sparse-scan.pdf"
    with fitz.open() as doc:
        page = doc.new_page(width=300, height=400)
        page.insert_image(page.rect, stream=_scan("1"))
        doc.save(path)
    pages, needed = extract_native_pages(path)
    assert needed and ocr_required_page_indexes(pages) == [1]


def test_unknown_preview_keeps_scan_eligible(tmp_path):
    path = tmp_path / "undecodable.pdf"
    with fitz.open() as doc:
        page = doc.new_page(width=300, height=400)
        page.insert_image(page.rect, stream=_scan(BODY))
        doc.save(path)
    with patch.object(fitz.Page, "get_pixmap", side_effect=RuntimeError("unsupported image")):
        pages, needed = extract_native_pages(path)
    assert needed and ocr_required_page_indexes(pages) == [1]


def test_encoding_damage_is_not_a_language_or_visibility_heuristic():
    for symbol in ("\ufffd", "\ue010", "\x01"):
        assert invalid_text_layer(("ABC" + symbol) * 30, raster_coverage=0)
    assert not invalid_text_layer("原生页码、中文正文与异体字\ue111" * 6, raster_coverage=1)
    assert not invalid_text_layer(BODY, raster_coverage=1)
    assert not invalid_text_layer("." * 100, raster_coverage=1)


def test_front_matter_respects_auto_exclusions_skip_and_force():
    asset = SimpleNamespace(validation_details={"ocr_auto_excluded_page_indexes": [1, "2"]})
    assessment = SimpleNamespace(critical_pages=[1, 2, 3])
    revision = SimpleNamespace(
        asset=asset,
        quality_assessments=SimpleNamespace(order_by=lambda *_: SimpleNamespace(first=lambda: assessment)),
    )
    rows = [SimpleNamespace(index=n, text_source="none") for n in (1, 2, 3)]
    with patch("catalog.services.front_matter_intelligence._page_window", return_value=rows):
        assert targeted_front_matter_ocr_pages(revision, missing_fields=["title"]) == [3]
        asset.validation_details["ocr_strategy"] = "skip"
        assert targeted_front_matter_ocr_pages(revision, missing_fields=["title"]) == []
        assert targeted_front_matter_ocr_pages(
            revision, missing_fields=["title"], ocr_strategy="force"
        ) == [1, 2, 3]


def test_publication_place_lookup_does_not_retry_excluded_pages():
    asset = SimpleNamespace(
        validation_details={"ocr_auto_excluded_page_indexes": [1, "2"]},
        file=SimpleNamespace(path="local.pdf"),
        extraction_method="native",
    )
    pages = [SimpleNamespace(index=i, text=text) for i, text in enumerate(("", "Title", "", BODY), 1)]
    with (
        patch("catalog.services.publication_places._page_scope", return_value=pages),
        patch("ingestion.services.ocr_provider.parse_pdf_pages_with_ocr", return_value=({}, "local")) as parse,
    ):
        assert _publication_page_texts(asset)[1]["text"] == "Title"
        parse.assert_called_once_with("local.pdf", [3])
        parse.reset_mock()
        asset.validation_details["ocr_strategy"] = "skip"
        _publication_page_texts(asset)
        parse.assert_not_called()
        asset.validation_details["ocr_strategy"] = "force"
        _publication_page_texts(asset)
        parse.assert_called_once_with("local.pdf", [1, 2, 3])


def test_physical_insertion_updates_exclusions_and_retry_indexes():
    details = {
        "ocr_required_page_indexes": [1, 4],
        "ocr_detected_page_indexes": [4],
        "front_matter_ocr_page_indexes": [1],
        "ocr_auto_excluded_page_indexes": ["3"],
        "physical_page_mapping": {"inserted_pages": [2]},
    }
    positions = {1: 1, 2: 3, 3: 4, 4: 6}
    inserted = [{"pdf_page": 2}, {"pdf_page": 5}]
    assert _remap_ocr_targets(details, positions, inserted) == [2, 3, 5]
    assert details["ocr_auto_excluded_page_indexes"] == [2, 3, 4, 5]
    assert details["ocr_required_page_indexes"] == [1, 6]
    assert details["ocr_detected_page_indexes"] == [6]
    assert details["front_matter_ocr_page_indexes"] == [1]
