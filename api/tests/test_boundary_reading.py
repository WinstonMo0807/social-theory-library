"""No opening the study or assuming relevance from coverage."""
from pathlib import Path

import pytest
from catalog.services.knowledge_sources import digest


@pytest.fixture
def b(monkeypatch):
    root=Path(__file__).resolve().parents[2]
    for sub in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/sub))
    from scholar import boundary_reading
    return boundary_reading


def ref(a,b,uid,page=1,**changes):
    part=dict(page_number=page,start=a,end=b,content_hash=digest("文"*(b-a)))
    return dict(dict(anchor=uid,edition="e",asset="f",revision="r",segments=[part]),**changes)


def test_same_location_clipped_twice_counts_once_and_check_full_top20(b):
    refs=dict(a=ref(1,3,"x"),b=ref(3,5,"y"),c=ref(0,2,"z",page=7),d=ref(5,6,"u"))
    original=ref(0,8,"p",id="sentence")
    rows=b.count(refs,["a","b","c","d"],dict(x=[original],y=[original],z=[]))
    assert rows["extended"]==2 and rows["distinct"]==1 and rows["first"]==6
    assert rows["extra"]==4 and rows["outside"]==3 and rows["more"]==rows["beyond"]==1


def test_empty_and_already_covered(b):
    refs=dict(a=ref(1,3,"x"),b=ref(3,5,"y"))
    result=b.count(refs,list(refs),dict(x=[ref(1,5,"p",id="sentence")],y=[]))
    assert result["more"]==result["extra"]==result["outside"]==0
    assert b.count({},[],{})["hits"]==0


def test_all_paths_are_matched_and_first_three_only(b):
    r=dict(refs={str(i):ref(i,i+1,str(i)) for i in range(5)},
           arms={arm:["1","2","3","4"] for arm in b.ARMS})
    assert b.controls({"q":r}).keys()=={"1","2","3"}
    del r["arms"]["A"]
    with pytest.raises(ValueError,match="unmatched_groups"):
        b.controls({"q":r})


def sample():
    r=ref(2,4,"a")
    proof=dict(id="pid",edition="e",asset="f",rev="r",segments=ref(1,4,"p")["segments"])
    view=dict(evidence=proof,status="context_only",requires_review=True,overlap=[1,2,4],anchor_id="a",
              segments=[dict(proof["segments"][0],exact="文文文",reader_url="/reader/f")])
    return r,view


def test_does_not_write_text_into_the_proof(b):
    r,view=sample()
    fact=b.stripped(r,view)
    assert fact["segments"]==view["evidence"]["segments"]
    assert not {"reader_url","exact","geometry","anchor","prefix","suffix"}&fact["segments"][0].keys()


@pytest.mark.parametrize("change",["revision","source","status","whole","overlap","text","same_anchor","different_proof"])
def test_refuse_cross_revision_ambiguous_and_corrupted(b,change):
    r,view=sample()
    if change=="revision": r.update(revision="new")
    elif change=="source": r.update(edition="other")
    elif change=="status": view.update(requires_review=False)
    elif change=="whole": r["segments"][0].update(start=1)
    elif change=="overlap":view.update(overlap=[1,1,4])
    elif change=="text":view["segments"][0]["exact"]="xxx"
    elif change=="same_anchor":
        records={"q":dict(refs=dict(a=r,b=ref(10,12,"a")),arms={arm:["a","b"] for arm in b.ARMS})}
        with pytest.raises(ValueError,match="ambiguous_origin"):
            b.controls(records)
        return
    else:
        refs={"a":r,"b":ref(1,3,"b")}
        with pytest.raises(ValueError,match="changed_evidence"):
            b.count(refs,list(refs),dict(a=[ref(1,5,"p",id="same")],b=[ref(1,6,"p",id="same")]))
        return
    with pytest.raises(ValueError):
        b.stripped(r,view)
