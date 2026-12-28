from types import SimpleNamespace

import fitz
import pytest

from catalog.services.page_geometry import native_geometry
from catalog.services.research import scan_layout as layout, scan_queue as queue, image_crosscheck as image
from .test_academic_reading import volume


@pytest.fixture
def raster():
    rows = ["first", "right", "other", "block", "third", "aside", "Body plain text."]
    book = volume("\n\n".join(rows))
    book.source["asset_hash"] = "source"
    with fitz.open() as doc:
        page = doc.new_page(width=200, height=300)
        geom = native_geometry(page)
        geom.update(coordinate_space="rendered_pixels", render_width=200, render_height=300,
                    render_dpi=72, render_matrix=[1, 0, 0, 1, 0, 0], pixmap_origin=[0, 0])
        blocks = []
        for i, text in enumerate(rows):
            y = 20+15*(i//2)
            x = 20+100*(i%2)
            blocks.append(dict(id=str(i), text=text, order=i, kind="paragraph", bbox=[x,y,x+60,y+10]))
        snap = SimpleNamespace(pk="1", document_revision_id="rev", page_number=1, geometry=geom,
                               text=book.pages[0].text, content_hash=book.pages[0].checksum, blocks=blocks,
                               text_source="ocr")
        yield book, snap, page


def test_detect_repeated_gaps_without_joining_cells(raster):
    book, snap, _ = raster
    row = layout.inspect(book, snap)
    assert row["state"] == "columns" and len(row["rows"]) == 3
    assert row["rows"][0] == [[0,5],[7,12]]
    pages = {"1":row}
    assert layout.assess(book, book.evidence([(1,1,9)]), pages) == [["1","same_row"]]
    assert layout.assess(book, book.evidence([(1,1,7)]), pages) == [["1","column_area"]]
    ref = book.evidence([(1,42,55)])
    assert not layout.assess(book, ref, pages)
    card, = queue.early_page_alerts(book, pages, "third", lambda:None)
    assert [book.verify(ref)[0] for ref,label in card["evidence"]] == ["third","aside"]
    assert not list(queue.early_page_alerts(book, pages, "absent", lambda:None))
    with pytest.raises(ValueError):
        layout.assess(book, ref, {"1":dict(row, checksum="old")})


@pytest.mark.parametrize("case", ["isolated", "variable", "vertical", "space", "same"])
def test_weak_geometry_not_enough(case):
    rs = [[x, y, x+40, y+10] for y in (0, 18, 34) for x in (10,120)]
    if case == "isolated":
        rs.pop()
    elif case == "variable":
        rs[:2] = [[5,0,135,10],[151,0,179,10]]
    elif case == "vertical":
        for r in rs[-2:]:
            r[1] += 100
            r[3] += 100
    elif case == "space":
        rs[-1][0] = 52
    else:
        rs[1] = rs[0][:]
    assert not layout.bands(rs, 200)


@pytest.mark.parametrize("case,state", [
    ("partial","text"),("metadata","blocks"),("order","blocks"),
    ("bbox","bounds"),("empty","blocks"),("coordinates","geometry")])
def test_unknown_layout_requires_review(raster, case, state):
    book, snap, page = raster
    if case == "partial":
        snap.blocks[0]["text"] = "firs"
    elif case == "metadata":
        snap.blocks[2]["id"] = "0"
    elif case == "order":
        snap.blocks[0]["order"] = False
    elif case == "bbox":
        snap.blocks[0]["bbox"][1] = -1
    elif case == "empty":
        snap.blocks = []
    else:
        snap.geometry = {}
    row = layout.inspect(book, snap)
    assert row["state"] == state and row["rows"] == []
    assert layout.assess(book, book.evidence([(1,1,3)]), {"1":row}) == [["1","layout_unknown"]]
    snap.content_hash = "new"
    with pytest.raises(ValueError):
        layout.inspect(book, snap)


def test_subpixel_alignment_must_keep_all_correspondences(raster,monkeypatch):
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from books import scan_frames as frames
    book,snap,page = raster
    assert frames.frame(page,snap) is None
    page.set_cropbox(fitz.Rect(0,.002,200,300))
    frame = frames.frame(page,snap)
    sample = dict(text="first", bbox=[.1,1-30/300,.3,10/300],confidence=.98)
    reply = dict(pdfSha256="source",page=1,observations=[sample])
    with pytest.raises(ValueError):
        image.compare(book,snap,page,reply)
    result = frames.compare(book,snap,page,reply,frame)
    assert result["states"]["0"]=="same" and "first" not in str(result) and not result["approved"]
    # The overlap exceeds half the height in the crop, but falls below half in the media box.
    sample["bbox"][1] = 1-25.001/300
    with pytest.raises(ValueError,match="ambiguous_alignment"):
        frames.compare(book,snap,page,reply,frame)
    page.set_cropbox(fitz.Rect(0,.01,200,300))
    with pytest.raises(ValueError,match="unsupported_crop"):
        frames.frame(page,snap)
    page.set_rotation(90)
    with pytest.raises(ValueError):
        frames.frame(page,snap)


def test_crosscheck_one_to_one_no_typographic_assumption(raster):
    book, snap, page = raster
    def sample(text, x, y, w=60):
        return dict(text=text, bbox=[x/200,1-(y+10)/300,w/200,10/300], confidence=.99)
    observations = [sample("first",20,20), sample("Right",120,20), sample("other block",20,35,160),
                    sample("thi rd",20,50)]
    result = image.compare(book, snap, page, dict(pdfSha256="source",page=1,observations=observations))
    assert list(result["states"].values()) == [
        "same","different","segmentation","segmentation","spaces","not_aligned","not_aligned"]
    assert not result["approved"] and result["visual_review"] is None
    assert "other block" not in str(result) and "first" not in str(result)


@pytest.mark.parametrize("case", ["file", "page", "rotation", "empty", "number", "bad_rect", "bad_confidence"])
def test_no_image_reading_for_different_source(raster, case):
    book, snap, page = raster
    item = dict(text="word", bbox=[0,0,.1,.1], confidence=.95)
    reply = dict(pdfSha256="source",page=1,observations=[item])
    if case == "file":
        reply["pdfSha256"] = "other"
    elif case == "page":
        reply["page"] = 2
    elif case == "rotation":
        page.set_rotation(90)
    elif case == "empty":
        reply["observations"] = []
    elif case == "number":
        reply["page"] = True
    elif case == "bad_rect":
        item["bbox"] = [0,0,.1,float("nan")]
    else:
        item["confidence"] = 2
    with pytest.raises(ValueError):
        image.compare(book, snap, page, reply)


def test_only_visible_uses_held_without_changing_source(raster):
    book, snap, _ = raster
    ref = book.evidence([(1,0,12)])
    review = SimpleNamespace(book=book, entries={"shown":dict(unit=dict(statement="hypothesis"))})
    record = dict(id="r", context=[ref], coverage=[dict(id=ref["id"],state="待补读")],
                  entries=[dict(unit=dict(id=uid), selected=[dict(parent=ref, ref=ref, role="supports")])
                           for uid in ("shown","hidden")])
    pages = {"1":layout.inspect(book, snap)}
    cases = layout.risks(review, [record], pages, lambda:None)
    assert queue.blocked(cases) == {"shown"}
    card, = queue.cards(review, cases, pages, "", {}, lambda:None)
    assert "hypothesis" in card["text"] and "hidden" not in str(card)
    assert book.verify(ref) == ["first\n\nright"]
    with pytest.raises(ValueError):
        layout.risks(review, [record,record], pages, lambda:None)
