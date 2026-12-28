"""Unlisted source text stays quarantined and keeps both citation positions."""
import pytest
from catalog.services.research import book_wording as wording
from .test_book_revisit import sample, terms, watch


def review(target="所谓共同责任划分仅限于本地。", **options):
    return sample(target, origin="在当时的共同责任划分之中。", quote="共同责任划分", **options)


def test_unlisted_reading_requires_both_sides_and_loses_its_dependencies():
    view = review()
    units = set(view.source.parents)
    assert not list(view.candidates("", watch))
    graph, node, left, right, line, cues = next(wording.paths(view, units, watch))
    assert view.book.verify(left) == view.book.verify(right) == ["共同责任划分"]
    assert node["length"] == 6 and node["signals"] == ["definition", "condition"]
    assert node["target"] == line["id"] and node["subject"] in units
    assert not any(node[f] for f in ("publication_eligible","retrieval_eligible","speaker_verified"))
    for key in [*units, view.book.snapshot, "second", left["id"], right["id"], line["id"],
                cues["condition"]["id"], view.source.index.fingerprint]:
        assert node["id"] in graph.affected([key])
        assert not list(wording.paths(view, units, watch, withdrawn={key}))
    with pytest.raises(ValueError, match="unauthorized"):
        list(wording.paths(view, units | {"unknown"}, watch))


@pytest.mark.parametrize("options", [
    dict(flag=True), dict(hidden=True), dict(also_input=True), dict(hold=True), dict(role="opposes"),
    dict(target="所谓分层，涉及共同责任划分。"), dict(target="共同责任划分。"),
    dict(target="所谓在当时的附会内容。"), dict(index=terms(("共同责任划分","indexed"))),
    dict(target="所谓责任划分仅限于本地。", index=terms(("共同责任划分","indexed"))),
    dict(target="所谓共同责任划分仅限于本地。", index=terms(("共同责任划分仅限","longer"))),
])
def test_no_automatic_bridge(options):
    view = review(**options)
    assert not list(wording.paths(view, view.source.parents, watch))


def test_longer_overlap_must_not_bury_a_later_clause():
    view = review("共同责任划分很难，所谓责任划分仅限于本地。")
    hit, = wording.paths(view, view.source.parents, watch)
    assert hit[1]["length"] == 4
    assert view.book.verify(hit[2]) == ["责任划分"]


def test_glyphs_are_not_inferred_from_a_repeated_title(monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace
    import fitz
    from .test_academic_reading import volume
    from catalog.services.research import outline_evidence as oe, physical_quotation as glyph
    root = Path(__file__).resolve().parents[2]
    for path in ("evals/weknora", "apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/path))
    from books.outline_glyphs import verify
    with fitz.open() as doc:
        page = doc.new_page(width=200, height=300)
        for i, t in enumerate(("Theory", "Theory", "Body")):
            page.insert_text((10, 24+65*i), t)
        layer = glyph.Layer.from_page(page)
        book = volume("Theory\n\nBody")
        blocks = [dict(kind=k, text=t, id=str(i), order=i, bbox=[10, 20, 60, 40])
                  for i, (k, t) in enumerate(zip(["header", "paragraph", "paragraph"],
                                                ["Theory", "Theory", "Body"], strict=True))]
        snap = SimpleNamespace(pk=1, page_number=1, document_revision_id="rev", text=book.pages[0].text,
                               content_hash=book.pages[0].checksum, text_source="embedded",
                               blocks=blocks, geometry=layer.geometry)
        entry = dict(pdf_page=1, level=1, title="Theory", source="pdf_bookmark",
                     precision="position", normalized_position=layer.rectangles(0,6)[0][:2])
        row = oe.compare(book, entry, snap, page)
        result = verify(book, snap, page, layer, entry, row)
        assert result["state"] == "margins" and result["start"] == 8 and result["point"] == "different"
        snap.text_source = "ocr"
        assert verify(book, snap, page, None, entry, row)["state"] == "scan"
        snap.text_source = "embedded"
        snap.blocks[0]["text"] = "Other"
        with pytest.raises(ValueError, match="moved_title"):
            verify(book, snap, page, layer, entry, row)
