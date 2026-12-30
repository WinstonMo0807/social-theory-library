from io import BytesIO

import fitz
from pypdf import PdfReader
import pytest

from ingestion.services.ocr_pdf_layer import write_ocr_page


def compact(text):
    return "".join(text.split())


@pytest.mark.parametrize("mode", [0, 3])
def test_matching_title_is_preserved_once(mode):
    with fitz.open() as doc:
        page = doc.new_page()
        title = "A short matching title"
        page.insert_text((24, 54), title, render_mode=mode)
        before = page.read_contents()
        lines = [(fitz.Rect(24, 40, 135, 60), title)]
        assert write_ocr_page(page, lines, fitz.Font("china-s")) == (0, 1, 0)
        assert page.read_contents() == before
        assert page.get_text().strip() == title


def test_adjacent_cells_and_overlapping_line_ends_keep_distinct_text():
    with fitz.open() as doc:
        page = doc.new_page()
        lines = [(fitz.Rect(182.8, 222, 219.6, 235.6), "Missing"),
                 (fitz.Rect(213.2, 222.8, 244, 234.8), "g Cases"),
                 (fitz.Rect(148.8, 123.2, 172.4, 135.6), "堂兄弟"),
                 (fitz.Rect(148.4, 131.2, 172.4, 144), "堂兄弟")]
        assert write_ocr_page(page, lines + [lines[-1]], fitz.Font("china-s")) == (4, 1, 0)
        assert compact(page.get_text()) == "MissinggCases堂兄弟堂兄弟"


def test_replace_stale_hidden_text_preserves_visible_text_art_and_link():
    with fitz.open() as doc:
        page = doc.new_page()
        page.draw_rect(fitz.Rect(10, 20, 260, 130), fill=(0.5, 0.3, 0.2))
        page.insert_text((24, 54), "Native title")
        page.insert_text((24, 84), "Stale OCR", render_mode=3)
        page.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(20, 50, 200, 95),
                          "uri": "https://example.org/"})
        page = doc.reload_page(page)
        pixels = page.get_pixmap().digest
        links = page.get_links()
        lines = [(fitz.Rect(24, 40, 135, 60), "Native title"),
                 (fitz.Rect(24, 70, 135, 90), "New OCR")]
        assert write_ocr_page(page, lines, fitz.Font("china-s")) == (1, 1, 1)
        assert compact(page.get_text()) == "NativetitleNewOCR"
        assert page.get_pixmap().digest == pixels
        assert page.get_links() == links


def test_incomplete_new_layer_cannot_remove_existing_text():
    with fitz.open() as doc:
        page = doc.new_page()
        page.insert_text((24, 54), "Old text", render_mode=3)
        before = page.read_contents()
        with pytest.raises(ValueError, match="坐标"):
            write_ocr_page(page, [(fitz.Rect(24, 40, 135, 60), "Partial")],
                           fitz.Font("china-s"), incomplete=True)
        assert page.read_contents() == before


def test_balanced_graphics_state_with_global_transform_does_not_shrink_ocr():
    with fitz.open() as doc:
        page = doc.new_page(width=240, height=320)
        xref = doc.get_new_xref()
        doc.update_object(xref, "<<>>")
        doc.update_stream(xref, b"0.24 0 0 0.24 0 0 cm q 30 30 200 220 re f Q")
        page.set_contents(xref)
        pixels = page.get_pixmap().digest
        lines = [(fitz.Rect(30, 40, 190, 65), "Sample title")]
        assert write_ocr_page(page, lines, fitz.Font("china-s")) == (1, 0, 0)
        payload = doc.tobytes(garbage=4, deflate=True)
    with fitz.open(stream=payload, filetype="pdf") as result:
        page = result[0]
        assert page.get_pixmap().digest == pixels
        assert page.get_text().strip() == "Sample title"
        box = page.get_text("dict")["blocks"][0]["bbox"]
        assert box[:2] == pytest.approx((30, 40), abs=.05)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_reading_order_and_tight_boxes_survive_rotation_and_asymmetric_crop(rotation):
    with fitz.open() as doc:
        page = doc.new_page(width=280, height=380)
        page.set_cropbox(fitz.Rect(40, 30, 240, 330))
        page.set_rotation(rotation)
        page.draw_rect(fitz.Rect(40, 60, 120, 95), color=(0.4, 0.3, 0.1))
        before = page.get_pixmap().digest
        edge = page.rect.width
        # Last line is too long for a fixed minimum size at the page edge.
        lines = [(fitz.Rect(5, 10, 80, 24), "Left"),
                 (fitz.Rect(5, 50, 80, 64), "Repeated"),
                 (fitz.Rect(edge - 70, 10, edge, 24), "Repeated"),
                 (fitz.Rect(edge - 35, 50, edge, 64), "结尾不能截断 École " + "Wide" * 12)]
        pairs = [(rect * page.derotation_matrix, text) for rect, text in lines]
        assert write_ocr_page(page, pairs + [pairs[-1]], fitz.Font("china-s")) == (4, 1, 0)
        payload = doc.tobytes(garbage=4, deflate=True)
    expected = compact("".join(text for _, text in lines))
    with fitz.open(stream=payload, filetype="pdf") as result:
        page = result[0]
        assert compact(page.get_text(sort=False)) == expected
        assert page.get_pixmap().digest == before
        assert all(s["type"] == 3 for s in page.get_texttrace())
        box = fitz.Rect(page.get_text("dict")["blocks"][0]["bbox"]) * page.rotation_matrix
        assert box.x0 == pytest.approx(5, abs=.01)
        assert box.y0 == pytest.approx(10, abs=.05)
    assert compact(PdfReader(BytesIO(payload)).pages[0].extract_text()) == expected
