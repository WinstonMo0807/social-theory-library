from copy import deepcopy
from types import SimpleNamespace

import fitz
import pytest

from catalog.services.academic_reading import Volume
from catalog.services.page_geometry import native_geometry
from catalog.services.research import outline_evidence as oe
from .test_academic_reading import volume


@pytest.fixture
def case():
    raw = volume("书前\n\n🌱第 二章\n论证\n\n原句", "正文")
    book = Volume(dict(raw.source, asset_hash="file"), raw.pages, [])
    with fitz.open() as doc:
        page = doc.new_page(width=200, height=300)
        entry = dict(pdf_page=1, level=1, title="🌱第二章 论证", source="pdf_bookmark",
                     precision="position", normalized_position=[.15, .2])
        blocks = [dict(id=str(i), text=t, kind="paragraph", order=i, bbox=[30, i*60, 100, i*60+50])
                  for i, t in enumerate(book.pages[0].text.split("\n\n"))]
        snap = SimpleNamespace(page_number=1, pk=1, content_hash=book.pages[0].checksum,
                               text=book.pages[0].text, text_source="embedded", document_revision_id="rev",
                               blocks=blocks, geometry=native_geometry(page))
        yield book, entry, snap, page


def test_binding_and_retirement(case):
    book, entry, *_ = case
    row = dict(eid="e", asset="a", sha="file", revision="rev", pages=2, id=1, proposed=[entry])
    oe.bind(book, row, 1, [])
    for k in ("id", "eid", "asset", "sha", "revision", "pages"):
        with pytest.raises(ValueError, match="different_edition"):
            oe.bind(book, dict(row, **{k:"stale"}), 1, [])
    for k in ("e", "a", "rev", "ed-v", book.snapshot, book.pages[0].key):
        with pytest.raises(ValueError, match="retired"):
            oe.bind(book, row, 1, [k])
    for n in (True, 0, 3):
        with pytest.raises(ValueError, match="bad_proposal"):
            oe.bind(book, dict(row, proposed=[dict(entry, pdf_page=n)]), 1, [])


def test_original_codepoints_and_duplicate_proposals(case):
    book, *rest = case
    before = deepcopy(book.headings), book.snapshot
    row = oe.compare(book, *rest)
    assert row["point"] == "same" and row["block"] == "whole" and not row["repeats"]
    assert row["anchor"]["segments"][0]["start"] == 4
    assert book.verify(row["anchor"]) == ["🌱第 二章\n论证"]
    assert list(oe.triage([row])) == ["additional"]
    assert list(oe.triage([row, row])) == ["shared", "shared"]
    assert before == (book.headings, book.snapshot)


@pytest.mark.parametrize(("text", "title", "expected"), [
    ("第一章：限度", "第一章:限度", "punctuation"),
    ("后记—\n1969", "后记——1969", "punctuation"),
    ("第二章\n第二章", "第二章", "ambiguous"),
    ("第一章:范围\n第一章：范围", "第一章：范围", "ambiguous"),
    ("正如第二章所述", "第二章", "inline"),
    ("第二章甲", "第二章", "inline"),
    ("第三章", "第二章", "absent"),
    ("序", "序", "short"),
    ("甲\n乙\n丙\n丁\n戊", "甲乙丙丁戊", "inline"),
])
def test_title_controls(text, title, expected):
    state, span = oe.title_span(text, title)
    assert state == expected and bool(span) == (state == "punctuation")


def test_repeating_header_and_wrong_label(case):
    book, entry, snap, page = case
    same = dict(page=1, start=4, order=0, id="hint", kind="provisional", title=entry["title"])
    current = Volume(book.source, book.pages, [same])
    row = oe.compare(current, entry, snap, page)
    assert row["aligned"] and row["relation"] == "provisional"
    assert list(oe.triage([row])) == ["coincident"]
    wrong = Volume(book.source, book.pages, [dict(same, title="另题")])
    assert list(oe.triage([oe.compare(wrong, entry, snap, page)])) == ["label_difference"]
    repeated = volume(snap.text, "🌱第二章 论证 12\n\n正文", headings=[same])
    result = oe.compare(repeated, entry, snap, page)
    assert result["repeats"] == [2] and list(oe.triage([result])) == ["repeating"]


@pytest.mark.parametrize(("point", "result"), [
    (None, "invalid"), ([], "invalid"), ([True, 0], "invalid"), ([.15, float("nan")], "invalid"),
    ([.15, .5], "different"), ([.15, 2], "invalid"),
])
def test_missing_or_different_position(case, point, result):
    book, entry, snap, page = case
    row = oe.compare(book, dict(entry, normalized_position=point), snap, page)
    assert row["point"] == result and list(oe.triage([row])) == ["inspect"]


def test_page_only_or_missing_geometry(case):
    book, entry, snap, page = case
    assert oe.compare(book, dict(entry, precision="page"), snap, page)["point"] == "page_only"
    snap.blocks[1]["kind"] = "header"
    assert oe.compare(*case)["block"] == "margin"
    snap.geometry.clear()
    assert oe.compare(*case)["block"] == "geometry"
    snap.pk = 99
    with pytest.raises(ValueError, match="wrong_snapshot"):
        oe.compare(*case)
