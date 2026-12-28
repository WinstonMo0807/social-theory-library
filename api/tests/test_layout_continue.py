from pathlib import Path
from types import SimpleNamespace

import pytest

from .test_academic_reading import volume


@pytest.fixture
def local(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for folder in ("evals/weknora", "apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/folder))
    from books.layout_continue import coordinate
    return coordinate


@pytest.mark.parametrize("synced,requested,advance", [
    (True, True, True), (False, True, False), (True, False, False), (False, False, False)
])
def test_repair_before_another_local_call(local, synced, requested, advance):
    state = ["a", "b", "old" if synced else None]
    steps = []

    def chapter(generate):
        steps.append(generate)
        if generate:
            state[:] = ["next", "new-work", None]

    def refresh():
        steps.append("refresh")
        state[2] = "current"

    result = local("a", requested, lambda:tuple(state), chapter, refresh)
    assert steps[0] == advance
    assert ("refresh" in steps) == (advance or not synced)
    assert result[0] == ("next" if advance else "a")


def test_unchanged_source_after_cancel_and_stale_receipts(local):
    state = ["a", "b", "old"]
    events = []
    def partial(generate):
        events.append(generate)
        state[:] = ["x","y",None]
    def stop():
        raise InterruptedError("paused")
    with pytest.raises(InterruptedError):
        local("a", True, lambda:tuple(state), partial, stop)
    with pytest.raises(ValueError, match="stale_chapter"):
        local("a", True, lambda:tuple(state), partial, stop)
    with pytest.raises(ValueError, match="projection_incomplete"):
        local("x", True, lambda:tuple(state), events.append, lambda:None)
    assert events == [True, False]


def test_adjacent_input_is_searchable_but_never_relabelled_as_quotation(local):
    from scan_followup import annotated
    book = volume("甲乙丙丁")
    ref = book.evidence([(1,0,2)])
    another = book.evidence([(1,2,4)])
    entries = [dict(unit=dict(id=uid, statement=text), selected=[dict(parent=p)])
               for uid,text,p in (("one","入选",ref),("two","别处",another),("three","已撤",another))]
    view = SimpleNamespace(book=book, entries={e["unit"]["id"]:e for e in entries[:2]})
    cases = {ref["id"]:dict(ref=ref, alerts=[], flagged=True, uses=[["one","supports","k",[]]])}
    def cards(query):
        return list(annotated(view,[dict(context=[ref,another], entries=entries)],cases,{},query,{},lambda:None))
    block, = cards("别处")
    assert block == cards("甲乙")[0]
    assert "仅作语境 1 份" in block["kind"] and "直接选用 1 份" in block["kind"]
    assert "语境 1 · 别处" in block["text"] and not cards("已撤")
    assert block["evidence"][0][0] == ref
    entries[1]["selected"] = [dict(parent=ref)]
    with pytest.raises(ValueError, match="changed_roles"):
        cards("")
    entries[1]["selected"] = [dict(parent=another)]
    entries[0]["selected"] = []
    with pytest.raises(ValueError, match="duplicate_role"):
        cards("")


@pytest.mark.parametrize("assignment,expected", [
    ({"依据":["1","1"]},"repeat_in_field"),
    ({"依据":["1"],"限定":["1"]},"multiple_functions"),
    ({"依据":["1"],"反证":["1"]},"support_opposition")
])
def test_distinguish_multiple_functions_from_same_field_duplicate(local, assignment, expected):
    from books.held_roles import classify
    from catalog.services.retrieval.ordered_compilation import FUNCTIONS
    data = {k:assignment.get(k,[]) for k in FUNCTIONS}
    assert classify(data, FUNCTIONS, {"1":None})["1"][0] == expected
    data["限定"] = ["2"]
    with pytest.raises(ValueError, match="bad_clause"):
        classify(data, FUNCTIONS, {"1":None})
