from types import SimpleNamespace

import fitz
import pytest

from catalog.services.page_geometry import native_geometry
from catalog.services.research.revision_boxes import locate
from .test_academic_reading import volume


@pytest.fixture
def sample():
    book = volume("first\n\nagain\nagain")
    source = book.pages[0]
    with fitz.open() as doc:
        page = doc.new_page(width=200, height=300)
        page.set_rotation(90)
        geometry = native_geometry(page)
        blocks = [dict(id=str(i), order=i, text=v, bbox=[10, 20*i, 30, 20*i+15])
                  for i, v in enumerate(["first", "again", "again"])]
        snap = SimpleNamespace(pk=1, page_number=1, document_revision_id="rev",
                               text=source.text, content_hash=source.checksum, text_source="ocr",
                               blocks=blocks, geometry=geometry)
        yield book, snap, page


def test_containing_blocks_no_claim_of_glyph_coverage(sample):
    book, snap, page = sample
    row = locate(book, book.evidence([(1, 8, 18)]), 0, snap, page)
    assert row["state"] == "block_hint"
    assert [b["id"] for b in row["blocks"]] == ["1", "2"]
    assert [b["whole"] for b in row["blocks"]] == [False, True]
    assert row["blocks"][1]["span"] == [13, 18]
    assert not row["visual_confirmation"] and not row["character_positions"]
    assert row["semantic_acceptance"] is None
    assert locate(book, book.evidence([(1, 5, 7)]), 0, snap, page)["state"] == "blank"


def test_rotated_pixel_image(sample):
    book, snap, page = sample
    snap.geometry.update(coordinate_space="rendered_pixels", render_width=600, render_height=400,
                         render_dpi=144, render_matrix=[2, 0, 0, 2, 0, 0], pixmap_origin=[0, 0])
    snap.blocks[2]["bbox"] = [150, 100, 300, 200]
    row = locate(book, book.evidence([(1, 13, 18)]), 0, snap, page)
    assert row["blocks"][0]["bbox"] == [.25, .25, .5, .5]


@pytest.mark.parametrize("key,value", [
    ("pk", 2), ("page_number", 2), ("document_revision_id", "old"),
    ("text", "updated"), ("content_hash", "old")
])
def test_reject_wrong_revision(sample, key, value):
    book, snap, page = sample
    setattr(snap, key, value)
    with pytest.raises(ValueError, match="wrong_snapshot"):
        locate(book, book.evidence([(1, 0, 18)]), 0, snap, page)


@pytest.mark.parametrize("key,value,state", [
    ("order", True, "metadata"), ("order", 1, "metadata"), ("id", "0", "metadata"),
    ("text", "aga", "text"), ("text", "gain", "text"), ("bbox", None, "bbox"),
    ("bbox", [1, 2, 3, float("nan")], "bbox"), ("bbox", [-1, 0, 12, 7], "bounds"),
    ("bbox", [1, 0, 201, 19], "bounds"),
])
def test_damaged_end_must_not_return_partial_overlay(sample, key, value, state):
    book, snap, page = sample
    snap.blocks[2][key] = value
    row = locate(book, book.evidence([(1, 0, 18)]), 0, snap, page)
    assert row["state"] == state and not row["blocks"]


def test_incomplete_blocks_or_different_crop(sample):
    book, snap, page = sample
    ref = book.evidence([(1, 1, 4)])
    snap.blocks.pop(1)
    assert locate(book, ref, 0, snap, page)["state"] == "text"
    page.set_cropbox(fitz.Rect(1, 1, 199, 299))
    assert locate(book, ref, 0, snap, page)["state"] == "geometry"
    with pytest.raises(ValueError, match="bad_segment"):
        locate(book, ref, False, snap, page)


@pytest.mark.parametrize("case", ["exact", "middle", "page", "order", "ocr", "changed", "space"])
def test_imported_margins_require_both_complete_joins(case):
    from catalog.services.research.physical_quotation import Layer
    from catalog.services.research.revision_boxes import margin_layer
    texts = ["first", "again", "again", "first"]
    with fitz.open() as doc:
        page = doc.new_page(width=200, height=300)
        for i, t in enumerate(texts):
            page.insert_text((10, 24+65*i), t)
        layer = Layer.from_page(page)
        assert layer.text == "\n\n".join(texts)
        kinds = ["header", "paragraph", "paragraph", "footer"]
        if case == "middle":
            kinds[0], kinds[1] = kinds[1], kinds[0]
        body = "\n\n".join(t for t, k in zip(texts, kinds, strict=True) if k == "paragraph")
        book = volume(body+" " if case == "space" else body)
        blocks = [dict(kind=k, text=t, id=str(i), order=i, bbox=[10, 20, 60, 40])
                  for i, (k, t) in enumerate(zip(kinds, texts, strict=True))]
        if case == "order":
            blocks[-1]["order"] = 2
        if case == "changed":
            blocks[0]["text"] = "updated"
        snap = SimpleNamespace(pk=1, page_number=1, document_revision_id="rev", text=book.pages[0].text,
                               content_hash=book.pages[0].checksum, text_source="ocr" if case == "ocr" else "embedded",
                               blocks=blocks, geometry=native_geometry(page))
        if case == "page":
            page.set_rotation(90)
        row = margin_layer(book, book.evidence([(1, 7, 12)]), 0, snap, page, layer)
        if case == "exact":
            assert row["state"] == "exact_after_margins" and row["start"] == 14
            assert row["boxes"] and row["character_positions"] and not row["visual_confirmation"]
            assert row["excluded"] == [1, 1] and not row["blocks"]
        else:
            assert not row["character_positions"] and not row.get("boxes")
