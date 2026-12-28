"""Negative controls distinguish the absence of a reading path from contradictory evidence."""
from pathlib import Path

import pytest

from .test_book_revisit import sample, terms, watch


@pytest.mark.parametrize(("changes", "reason"), [
    ({}, "linked"),
    ({"flag": True}, "unavailable_context"),
    ({"index": terms(("语词", "unknown"))}, "no_matching_term"),
    ({"index": terms(("分层", "first"), ("分层", "second"))}, "non_object_or_work"),
    ({"also_input": True}, "same_context_only"),
    ({"target": "分層仍在；例外另述。"}, "no_local_cue"),
    ({"target": "分層仍在。所谓分層仅见于本地。"}, "linked"),
])
def test_first_unmet_condition(monkeypatch, changes, reason):
    root = Path(__file__).resolve().parents[2]
    for path in ("evals/weknora", "apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/path))
    from books.revisit_losses import explain
    view = sample(**changes)
    result = explain(view, watch)
    assert list(result.values()) == [reason]
    assert bool(list(view.candidates("", watch))) == (reason == "linked")


def test_no_replay_after_hold_scope_or_result_change(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    monkeypatch.syspath_prepend(str(root/"evals/weknora"))
    from books.revisit_losses import validated
    row = dict(edition="e",rule="code",reasons={"x":"linked","y":"layout_hold"})
    args = ("code","e",2,{"x":1,"y":2},set(),{"x"},{"x"})
    assert validated(row,*args)==row["reasons"]
    for change in (dict(edition="f"),dict(rule="old"),
                   dict(reasons={"x":"linked","y":"attribution_hold"}),
                   dict(reasons={"x":"linked","y":"unknown"})):
        with pytest.raises(ValueError):
            validated(dict(row,**change),*args)
    for i,v in [(2,3),(3,{"x":1}),(4,{"x"}),(5,set()),(6,{"x","y"})]:
        with pytest.raises(ValueError):
            validated(row,*args[:i],v,*args[i+1:])


def test_wording_delta_excludes_old_held_and_already_linked_drafts(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for path in ("evals/weknora", "apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/path))
    from books.check_wording import select_units

    steps = {"old":"no_matching_term", "fresh":"no_matching_term", "a":"layout_hold", "b":"linked"}
    old = {"old"}
    counts = {"counts":{"no_matching_term":2}, "added":{"no_matching_term":1}}
    assert select_units(steps, old, counts, False) == {"old", "fresh"}
    assert select_units(steps, old, counts, True) == {"fresh"}
    with pytest.raises(ValueError):
        select_units(steps, set(), counts, True)
    with pytest.raises(ValueError):
        select_units(dict(steps, a="no_matching_term"), old, counts, False)
