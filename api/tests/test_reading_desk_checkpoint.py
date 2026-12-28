"""The reading desk must not show another revision's unfinished lines."""
from pathlib import Path

import pytest

from catalog.services.research import reading_interruptions as gaps


@pytest.fixture
def desk(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for folder in ("evals/weknora", "apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/folder))
    import book_review_desk as ui
    from books import pass_audit
    from maintenance import stl_schedule
    from hashlib import sha256
    assert (ui.READING_START, ui.READING_DRIVER) == (stl_schedule.START, stl_schedule.DRIVER)
    assert ui.PASS_AUDIT == sha256(Path(pass_audit.__file__).read_bytes()).hexdigest()
    scope = dict(source="current", knowledge="graph", layout="image")
    pointer = {"checkpoint":"round"}
    attached = dict(scope, state=gaps.VERSION, checkpoint="attached", source="old")
    data = {
        "round":dict(start=ui.READING_START, program=ui.READING_DRIVER, publication=False,
                     academic_acceptance=None, state=dict(stage="ready", rounds=30, plan="plan")),
        "plan":dict(scope, priority="continuous", resume=None, published=False,
                    academic_acceptance=None, counts=dict(books=58), manual=[[12, 3, 1]], audit="audit"),
        "audit":dict(scope, program=ui.PASS_AUDIT, publication=False, academic_acceptance=None,
                     interruptions=[[12, 3, "packet", 0, 1, "manual"]],
                     counts=dict(blocked_single=1, after_failure=1))}
    monkeypatch.setattr(ui, "artifact", data.__getitem__)
    monkeypatch.setattr(ui, "last", lambda path:attached if path.name == gaps.STATUS else pointer)
    return lambda:ui.interruption_receipt(gaps, **scope), pointer, attached, data


def test_follow_completed_loop_only(desk):
    current, pointer, attached, data = desk
    assert current()["checkpoint"] == "audit" and attached["source"] == "old"
    data["round"]["state"]["stage"] = "reading"
    assert current() == {}
    pointer.clear()
    assert current() == {}
    attached["source"] = "current"
    assert current()["checkpoint"] == "attached"


@pytest.mark.parametrize("level,key,value", [
    ("round","program","old"), ("round","publication",True), ("round","academic_acceptance",False),
    ("plan","source","old"), ("plan","knowledge","old"), ("plan","layout","old"),
    ("plan","published",True), ("plan","priority","pilot"),
])
def test_incompatible_round_never_relabels_previous_list(desk, level, key, value):
    current, _, _, data = desk
    data[level][key] = value
    assert current() == {}


@pytest.mark.parametrize("level,key,value", [
    ("audit","source","old"), ("audit","program","old"), ("audit","publication",True),
    ("plan","manual",[]), ("plan","manual",[[12,4,1]]),
])
def test_unbound_gap_rejected(desk, level, key, value):
    current, _, _, data = desk
    data[level][key] = value
    with pytest.raises(ValueError):
        current()
