from copy import deepcopy

import pytest

from catalog.services.research.reading_comparison import compare
from .test_ordered_compilation import setup, bind, guard, digest, answer, oc


def test_same_excerpt_same_role_set_different_thesis_is_visible():
    book, rows, packet, thesis = setup()
    other = dict(thesis, 问题="比较什么？", 释义="研究范围待查。", 限定=[])
    left = bind(book, rows, packet, thesis, other)
    right = bind(book, rows, packet, dict(thesis, 限定=[]), dict(other, 限定=["1"]))

    def union(record):
        return {(p["ref"]["id"], p["role"]) for item in record["entries"] for p in item["selected"]}

    assert union(left) == union(right)
    change = compare(book, [left], [right], guard)
    assert change["differences"]["qualifies"] == {"absent": 1, "added": 1}
    assert change["differences"]["judgments"] == {"absent": 2, "added": 2}
    assert len(change["affected"]) == 4
    assert change["academic_acceptance"] is None and change["publication"] is False


@pytest.mark.parametrize("field,keyword,value", [
    ("suggested_voice","发言","被引学者"), ("scope","范围","某年某地"),
    ("stance","语气","否定"), ("kind","类别","理论命题"),
    ("illustrates","举例",[]), ("opposes","反证",["4"]), ("revises","修正",["4"]),
])
def test_shifted_attributes_or_functions_need_individual_recheck(field, keyword, value):
    book, rows, packet, thesis = setup()
    x = bind(book, rows, packet, thesis)
    y = bind(book, rows, packet, dict(thesis, **{keyword:value}))
    result = compare(book, [x], [y], guard)
    assert field in result["differences"] and "judgments" in result["differences"]
    assert thesis["释义"] not in str(result)


def test_permutation_does_not_fake_loss_and_voice_swaps_are_detected():
    book, rows, packet, thesis = setup()
    other = dict(thesis, 释义="另一种解释。", 发言="受访者")
    x = bind(book, rows, packet, thesis, other)
    y = bind(book, rows, packet, other, thesis)
    assert not compare(book, [x], [y], guard)["differences"]
    z = bind(book, rows, packet, dict(other, 发言="作者"), dict(thesis, 发言="受访者"))
    result = compare(book, [x], [z], guard)
    assert result["differences"]["suggested_voice"] == dict(absent=2, added=2)


def test_context_does_not_hide_lost_claim_or_rejection():
    book, rows, packet, thesis = setup()
    x = bind(book, rows, packet, thesis)
    held = dict(thesis, 限定=thesis["依据"])
    y = bind(book, rows, packet, held)
    raw = answer(oc.request(book, rows, 0, len(rows), "m"), dict(判断=[held], 待查=""))
    with pytest.raises(ValueError, match="unresolved_holds"):
        compare(book, [x], [y], guard)
    with pytest.raises(ValueError, match="changed_hold"):
        compare(book, [x], [y], guard, resolve=lambda uid: dict(raw, reply={}))
    result = compare(book, [x], [y], guard, resolve=lambda uid: raw)
    assert result["after"] == 0 and result["differences"]["holds"]["added"] == 1
    assert result["differences"]["judgments"]["absent"] == 1
    assert result["differences"]["coverage"]["absent"] > 0


def test_scope_must_match_and_no_missing_or_changed_inputs():
    book, rows, packet, thesis = setup()
    x = bind(book, rows, packet, thesis)
    with pytest.raises(ValueError, match="missing_reading"):
        compare(book, [x], [], guard)
    corrupted = deepcopy(x)
    corrupted["coverage"][0]["id"] = "changed"
    with pytest.raises(ValueError, match="invalid_record"):
        compare(book, [x], [corrupted], guard)
    corrupted.pop("id")
    corrupted["id"] = digest(corrupted)
    with pytest.raises(ValueError, match="different_sentences"):
        compare(book, [x], [corrupted], guard)
    with pytest.raises(InterruptedError):
        compare(book, [x], [x], lambda: (_ for _ in ()).throw(InterruptedError()))


@pytest.fixture
def control(monkeypatch):
    from pathlib import Path
    base = Path(__file__).resolve().parents[2]
    for folder in ("evals/weknora", "apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(base / folder))
    from maintenance import reading_comparison
    return reading_comparison


def test_format_only_preserves_exact_request_identity_and_separates_new_sources(control):
    book, rows, packet, thesis = setup()
    args = (oc, book, rows, packet, 0, len(rows), "m")
    original = oc.request(book, rows, 0, len(rows), "m")
    saved = oc.request
    new = control.request(*args)
    assert new[0] != original[0] and new[1] == original[1] + control.RULE
    assert new[2:] == original[2:]
    reply = dict(判断=[thesis], 待查="")
    with pytest.raises(ValueError, match="wrong_reply"):
        control.bind(*args, new, answer(original, reply))
    assert oc.request is saved
    row = control.bind(*args, new, answer(new, reply))
    assert oc.request is saved
    assert row["source"]["input"] == new[0] and row["source"]["response"] == digest(answer(new, reply))
    prior = bind(book, rows, packet, thesis)
    assert prior["id"] != row["id"] and not compare(book, [prior], [row], guard)["differences"]
    with pytest.raises(ValueError, match="changed_format"):
        control.bind(*args, original, answer(original, reply))


def test_no_inference_while_original_run_pending(control, monkeypatch):
    from maintenance import stl_schedule
    monkeypatch.setattr(stl_schedule, "raw", lambda path: b'{"phase":"batch1"}')
    with pytest.raises(InterruptedError, match="scheduled_work_first"):
        control.permit()
    with pytest.raises(ValueError, match="unregistered"):
        control.run(guard, None, generate=True)


def test_real_reader_without_model_reports_pending_unmetered_and_incomplete(control, monkeypatch):
    from dataclasses import replace
    from contexts import preflight

    b, rows, packet, item = setup()
    trial = control.trial
    model = trial.MODEL
    packet = replace(packet, handle=oc.cr.request(b, rows, 0, len(rows), model)[0])
    args = (oc, b, rows, packet, 0, len(rows))
    previous = oc.request(b, rows, 0, len(rows), model)
    raw = dict(判断=[item], 待查="")

    def message(req):
        return dict(input=req[0], model=model, request=digest([model, *req[1:]]), reply=raw)

    old = oc.bind(b, rows, packet, 0, len(rows), model, message(previous))
    new = control.request(*args, model)
    high = trial.proposal(*args)
    case = dict(original=previous[0], allowance=high[0], compact=new[0])
    live = {previous[0]:(b, rows, packet, 0, len(rows), [old])}
    store = {}
    monkeypatch.setattr(trial, "limited", lambda store, check: (check, None))
    monkeypatch.setattr(preflight, "continuity", lambda: True)
    monkeypatch.setattr(trial.shelf_session, "scheduled_pause", lambda: None)
    report, calls = control.results(guard, store, dict(cases=[case]), live, guard)
    assert calls == 0 and report["counts"] == {"allowance_pending":1, "compact_pending":1}
    store[new[0]] = message(new)
    store[digest([trial.TRIAL, "usage", high[0]])] = dict(
        request=high[0], response=None, status="incomplete", cost=dict(ms=999, tokens=1240))
    report, calls = control.results(guard, store, dict(cases=[case]), live, guard)
    assert calls == 0 and report["counts"]["compact_unmetered"] == 1
    assert report["counts"]["allowance_incomplete"] == 1 and report["net_savings"] is None
    assert report["cases"][0]["result"] is None and not report["cases"][1]["result"]["differences"]
