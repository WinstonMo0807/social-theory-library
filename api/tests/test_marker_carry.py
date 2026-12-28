from pathlib import Path
from copy import deepcopy
import pytest


@pytest.fixture
def reusable(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    from marker_review import reusable
    return reusable


def fixture():
    o = dict(edits="rev",preview="p",model="local")
    source = dict(checkpoint="new")
    knowledge = dict(checkpoint="new_view")
    origin = dict(edits="rev",preview="p",source="old",knowledge="old_view")
    receipt = dict(origin=o,books={"A":"changed","B":"unchanged"})
    old = dict(source="old",state="private_only",code=["private"],result=dict(version="v",
               generation="g",scope="scope",units={"unit":"digest"}))
    records = dict(old=dict(origin=dict(o),books={"A":"earlier","B":"unchanged"}),
                   old_view=old,new_view=dict(deepcopy(old),source="new"))
    records["new_view"]["result"]["units"]["new_unit"]="other"
    return origin,source,knowledge,receipt,records


def test_progress_allows_only_identical_prior_bindings(reusable):
    origin,source,knowledge,receipt,records = fixture()
    assert reusable(origin,source,knowledge,receipt,records.get)
    assert reusable(origin,dict(checkpoint="old"),dict(checkpoint="old_view"),receipt,records.get)
    assert not reusable(origin,dict(checkpoint="old"),knowledge,receipt,records.get)
    for name in ("edits","preview","model"):
        assert not reusable(origin,source,knowledge,dict(receipt,origin=dict(receipt["origin"],
                            **{name:"changed"})),records.get)
    assert not reusable(origin,source,knowledge,dict(receipt,books={"A":"different"}),records.get)
    for name,new in (("scope","private"),("generation","new"),("version","new"),
                     ("units",{"unit":"recompiled"}),("units",{})):
        db=deepcopy(records)
        db["new_view"]["result"][name]=new
        assert not reusable(origin,source,knowledge,receipt,db.get)
    for name in ("source","code","state"):
        db=deepcopy(records)
        db["new_view"][name]="changed"
        assert not reusable(origin,source,knowledge,receipt,db.get)
