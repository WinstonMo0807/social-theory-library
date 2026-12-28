"""Same revision, optional direct source navigation, including unmarked destination pages."""
import pytest

from catalog.services.research import wording_inventory as wi
from .test_book_wording import review, watch, terms


def test_no_glossary_or_cue_required_to_return_to_originals():
    view = review("记录之前共同责任划分已经确定。")
    assert not list(view.cards("", watch))
    assert not list(view.cards("#异页原话 附会", watch))  # the model's paraphrase
    assert not list(view.cards("#异页原话 在当时", watch))  # outside the selected evidence
    assert not list(view.cards("#异页原话其他", watch))
    a, = view.cards("#异页原话", watch)
    assert a == next(view.cards("#异页原话 责任划分", watch))
    assert a == next(view.cards("#异页原话 已经确定", watch))
    row, = a["origins"]
    path, = row["paths"]
    assert "句内未检出独立提示" in path["label"]
    assert set(view.source.parents) == {row["id"]}
    assert a["evidence"][0][0]["id"] == a["id"]
    refs = {name:ref for ref,name in path["evidence"]}
    assert all(view.book.verify(r) == ["共同责任划分"] for r in
               (refs["出发原话"],refs["另一处原话"]))
    assert all(view.book.verify(r) for r in refs.values())
    for dependency in (row["id"], path["id"], a["id"], view.book.snapshot, "second",
                       "ainput", view.source.index.fingerprint, *(r["id"] for r in refs.values())):
        assert not list(wi.cards(view, "", watch, withdrawn={dependency}))
    assert list(wi.cards(view, "", watch, withdrawn={"another"})) == [a]


def test_same_sentence_grouping_signal_boundaries_and_paging():
    view = review("共同责任划分已经实施，所谓共同责任划分仅限于本地。"
                  "共同责任划分也曾讨论。所谓分层，涉及共同责任划分。")
    tag = "#异页原话"
    a,b,c = view.cards(tag, watch)
    paths = a["origins"][0]["paths"]
    assert len(paths) == len({p["id"] for p in paths}) == 2
    assert "隔着标点" in paths[0]["label"] and "同分句" in paths[1]["label"]
    assert not any(role.endswith("措辞") for _,role in paths[0]["evidence"])
    assert any(role.endswith("措辞") for _,role in paths[1]["evidence"])
    assert "隔着标点" in c["origins"][0]["paths"][0]["label"]
    assert next(wi.bw.paths(view, view.source.parents, watch))[1]["id"] == paths[1]["id"]
    assert list(view.cards(tag, watch, take=1)) == [a]
    assert list(view.cards(tag, watch, skip=1, take=2)) == [b, c]
    assert not list(view.cards(tag, watch, skip=3))
    assert list(wi.cards(view, "", watch, withdrawn={a["id"]}, skip=1)) == [c]
    assert list(view.cards(tag+" 也曾", watch)) == [b]


@pytest.mark.parametrize("opts", [
    dict(hidden=True), dict(hold=True), dict(flag=True), dict(also_input=True), dict(role="opposes"),
    dict(index=terms(("共同责任划分","known"))), dict(target="共同责。"),
])
def test_new_route_does_not_open_a_disallowed_draft_or_held_page(opts):
    assert not list(review(**opts).cards("#异页原话", watch))
