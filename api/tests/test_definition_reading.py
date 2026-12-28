from copy import deepcopy

import pytest

from catalog.services.retrieval import definition_reading as uses
from .test_continuous_reading import family
from .test_academic_reading import volume, guard


def notes(book):
    return [v for _, r, lines in family(book) for v in uses.collect(book, lines, r, guard)]


def test_two_terms_may_span_pages_without_becoming_authorial_judgments():
    book = volume("这里谈“分", "层”是指位置有别。", "但仅限于这次调查。")
    row, = notes(book)
    assert row["term"] == "分层"
    parts = {p["role"]:book.verify(p["ref"]) for p in row["evidence"]}
    assert parts["word"] == ["分","层"] and parts["marker"] == ["是指"]
    assert "condition" in row["context_signals"] and "after" in parts
    view, groups = uses.project([row], {"e":book})
    assert groups == {"分层":[row["id"]]} and len(view.notes) == 1
    assert not view.graph.collection(kind="reading_lead") and row["voice"] == "未明"
    assert not row["publication_eligible"] and not row["retrieval_eligible"]
    for p in row["evidence"]:
        changed, visible = uses.project([row], {"e":book}, [p["ref"]["id"]])
        assert not changed.notes and not visible
    assert uses.project([row], {"e":book})[1] == groups


def test_adjacent_matching_definitions_remain_independent_even_when_negative():
    book = volume("研究者称之为“分化”。“分化”并不是指两组完全隔离。所谓分化，是指职能有别。")
    rows = notes(book)
    assert [n["group"] for n in rows] == ["naming","explanation","expression"]
    view, groups = uses.project(rows, {"e":book})
    assert len(groups["分化"]) == 3 and len(view.notes) == 3
    assert not view.graph.collection(kind="relation")
    assert not uses.project(rows, {})[1]
    assert len(uses.project(rows, {"e":book}, [rows[0]["id"]])[1]["分化"]) == 2
    original = view.dependency_map()
    assert uses.project(rows, {"e":book})[0].dependency_map() == original


def test_cannot_bridge_an_empty_page_or_borrow_a_neighboring_marker():
    book = volume("所谓资本是指可用的资源。"," ","然而也有争议。“对象”"," ","是指他人。")
    row, = notes(book)
    assert row["term"] == "资本" and "after" not in {v["role"] for v in row["evidence"]}
    altered = deepcopy(row)
    altered["evidence"][1]["ref"] = book.evidence([(5,0,2)])
    with pytest.raises(ValueError):
        uses.project([altered], {"e":book})
    with pytest.raises(ValueError):
        uses.project([dict(row, voice="作者")], {"e":book})


@pytest.mark.parametrize("text", ["“分化”的用法不同。","所谓含义。","“甲乙”是指。","“术语」是指甲。"])
def test_quotes_alone_or_missing_body_cannot_create_a_definition(text):
    assert not notes(volume(text))


def test_english_spelling_preserves_word_boundaries_and_negation():
    book = volume('“Social Order” does not mean consensus.')
    row, = notes(book)
    assert row["term"] == "social order" and row["group"] == "explanation"
    assert uses.spelling("SocialOrder") != row["term"]
    assert book.verify(row["evidence"][1]["ref"]) == ["does not mean"]
