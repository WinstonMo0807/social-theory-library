from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def trial(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for folder in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/folder))
    from books import verify_reading_increment as impl
    return impl


def pair():
    before = {"ed":dict(edition="ed",revision="old",generation="g",positions={"p":1},documents={"w":2},
                        paths=[["p","a"]],groups={"a":dict(edition="ed",scope="one")})}
    after = deepcopy(before)
    after["ed"]["groups"]["b"] = dict(edition="ed",scope="two")
    after["ed"]["paths"].append(["p","b"])
    return before,after


def test_change_is_a_new_interpretation_over_a_shared_excerpt(trial):
    before,after = pair()
    change,all_units = trial.added(before,after,lambda:None)
    assert change=={"b"} and set(all_units)=={"a","b"}


@pytest.mark.parametrize("bad",["scope","revision","generation","edition","positions","documents",
                                "paths","repeat","meaning","foreign"])
def test_missing_or_changed_evidence_is_not_an_increment(trial,bad):
    left,right = pair()
    item = right["ed"]
    if bad=="scope":
        right.clear()
    elif bad=="meaning":
        item["groups"]["a"]["scope"]="other"
    elif bad=="foreign":
        item["groups"]["b"]["edition"]="other"
    elif bad in ("paths","positions","documents"):
        item[bad].clear()
    elif bad=="repeat":
        left["ed"]["paths"] *= 2
    else:
        item[bad]="wrong"
    with pytest.raises(ValueError):
        trial.added(left,right,lambda:None)


def test_use_a_live_public_example_and_keep_the_roles(trial):
    links={"new":SimpleNamespace(evidence=[("p","supports"),("q","limits")])}
    peers={"p":[("new","supports"),("a","supports")],"q":[("a","supports"),("new","limits")]}
    assert trial.choose({"new"},{"a","new"},links,{"new":1},peers)==("new","q",True)


@pytest.mark.parametrize("bad",["held","other","private","existing","only_self"])
def test_no_substitution_of_an_unrelated_or_held_draft(trial,bad):
    links={"new":SimpleNamespace(evidence=[("p","supports")])}
    peers={"p":[("new","supports"),("a","supports")]}
    new,active,targets={"new"},{"a","new"},{"new":1}
    if bad=="held":
        active.remove("new")
    elif bad=="other":
        active.remove("a")
    elif bad=="private":
        targets.clear()
    elif bad=="existing":
        new.clear()
    else:
        peers["p"]=[("new","limits")]
    with pytest.raises(ValueError,match="need_shared_new_evidence"):
        trial.choose(new,active,links,targets,peers)
