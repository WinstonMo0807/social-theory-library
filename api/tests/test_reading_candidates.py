from types import SimpleNamespace
from unittest.mock import patch

import pytest

from catalog.services.research import reading_candidates as rc
from catalog.services.retrieval import route_documents as docs
from .test_reading_dependencies import fixture
from .test_reading_routes import guard


@pytest.fixture
def sample():
    src, original, _, status, live = fixture()
    p = original.positions["line"]["proof"]
    p["segments"][0].update(start=1,end=8,page_number=2)
    actor = object()
    gen = SimpleNamespace(pk="g")

    def scope(user, view, generation):
        if user is not actor:
            raise PermissionError
        view.check_scope(view.scope, generation.pk)
        return ["public"], list(view.scope)

    with patch.object(docs,"expected_scope",side_effect=scope):
        yield src, original, status, live, actor, gen


def test_scoped_candidates_filter_before_scoring_and_restore_only_after_refresh(sample):
    src, original, status, live, actor, g = sample
    index = rc.BookCandidates(live, {}, guard, guard)
    both = index.restrict(actor,g,["other","e"])
    assert original.weights == both.weights
    assert original.positions == both.positions and original.documents == both.documents
    phrase = "正当性"
    def match(view):
        return view.suggest(phrase, view.scope, g.pk)
    hit, = match(both)
    assert hit.link == "cross"
    for edition in ["e","other"]:
        one = index.restrict(actor,g,[edition])
        assert not match(one) and "line" not in one.positions and "w2" not in one.documents
        assert all(k in one.positions for rows in one.postings.values() for k in rows)
        if edition=="other":
            assert not one.weights and not one.positions
        else:
            assert set(one.positions)=={src}
            assert all(w == 1 for w in one.weights.values())
    status[:] = [2, {"input"}]
    with pytest.raises(ValueError,match="changed_readings"):
        match(both)
    held = index.restrict(actor,g,["e","other"])
    assert not match(held) and src in held.positions and "line" not in held.positions
    status[:] = [3, set()]
    pending = index.restrict(actor,g,["e","other"])
    assert not match(pending)
    assert live.refresh(lambda _:True,guard,limit=1)==("u",)
    with pytest.raises(ValueError,match="changed_readings"):
        match(pending)
    assert match(index.restrict(actor,g,["e","other"])) == [hit]


@pytest.mark.parametrize("hold,expected",[
    ({"other":{2:[(8,9)]}},True), ({"other":{2:[(0,2)]}},False),
    ({"e":{1:[(1,2)]}},False), ({"other":{1:[(1,2)]}},True),
])
def test_overlaps_in_either_edition_close_comparison(sample,hold,expected):
    _, _, _, live, actor, g = sample
    current = rc.BookCandidates(live, hold, guard, guard).restrict(actor,g,["e","other"])
    assert ("line" in current.positions) == expected
    assert bool(current.suggest("正当性",current.scope,g.pk)) == expected


@pytest.mark.parametrize("editions",[[],["e","e"],["e","x"],"e",None])
def test_no_implicit_widening(sample,editions):
    _, _, _, live, actor, g = sample
    with pytest.raises(ValueError):
        rc.BookCandidates(live,{},guard,guard).restrict(actor,g,editions)


def test_denied_before_postings_and_changed_authority_during_reconstruction(sample):
    _, _, _, live, actor, g = sample
    index = rc.BookCandidates(live,{},guard,guard)
    with patch.object(rc,"_View",side_effect=AssertionError("scored")):
        with pytest.raises(PermissionError):
            index.restrict(object(),g,["e"])
        with pytest.raises(ValueError,match="scope_changed"):
            index.restrict(actor,SimpleNamespace(pk="stale"),["e"])
    active = True
    def check():
        if not active:
            raise ValueError("changed_head")
    view = rc.BookCandidates(live,{},check,guard).restrict(actor,g,["e","other"])
    def change(*args):
        nonlocal active
        active = False
        return {"w2":{"id":"w2"}}
    with patch.object(docs,"reconstruct",side_effect=change):
        with pytest.raises(ValueError,match="changed_head"):
            docs.resolve(actor,view,g,"正当性",guard)
