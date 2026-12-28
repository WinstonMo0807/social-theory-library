"""Matched-source audit. Reuse the actual ordered reader's packet and raw response format."""
from copy import deepcopy
from pathlib import Path

import pytest

from .test_ordered_compilation import bind, setup, answer


@pytest.fixture
def trial(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from books import scope_pairs
    return scope_pairs


def fixture(t):
    b,rows,p,item = setup()
    record = bind(b,rows,p,item)
    req,parents,parts = t.base_request(b,record)
    return b,item,req,parents,parts


@pytest.mark.parametrize("pos",[1,2,3])
def test_unchanged_source_only_citable_sentence_moves(trial,pos):
    b,unit,req,parents,parts = fixture(trial)
    snap = deepcopy(req)
    new = trial.split(b,req,"m",pos)
    assert req==snap and new[0]!=req[0] and req[1]==new[1] and req[4]==new[4]==770
    texts = ["".join(b.verify(parent)) for parent in parents]
    body = new[2]
    assert body["前文"]=="".join(texts[:pos-1])
    assert body["后文"]=="".join(texts[pos:])
    assert "".join(row[2] for row in body["原文"])==texts[pos-1]
    actual = [x[0] for x in body["原文"]]
    assert actual==[code for code,v in parts.items() if int(v[0])==pos]
    assert all(row[1]==str(pos) for row in body["原文"])
    assert unit["释义"] not in str(body)
    for k in ("依据","限定","反证","修正","举例"):
        assert new[3]["properties"]["判断"]["items"]["properties"][k]["items"]["enum"]==actual
    with pytest.raises(ValueError,match="wrong_reply"):
        trial.inspect(new,"m",answer(req,dict(判断=[unit],待查="")),parts,parents[pos-1]["id"],[0,2])


@pytest.mark.parametrize("index",[0,4])
def test_unknown_target(trial,index):
    b,_,req,_,_ = fixture(trial)
    with pytest.raises(ValueError,match="single_target"):
        trial.split(b,req,"m",index)


def test_blank_scope_selected_and_statement_are_separate(trial):
    b,item,req,parents,parts = fixture(trial)
    new = trial.split(b,req,"m",1)
    def observe(*entries):
        return trial.inspect(new,"m",answer(new,dict(判断=list(entries),待查="")),parts,parents[0]["id"],[0,6])
    blank = dict(item,范围="",举例=[])
    row = observe(blank)
    assert row["flags"]["basis"] and row["flags"]["qualifier"] and row["flags"]["preserved"]
    assert not row["flags"]["specified"] and not row["flags"]["statement"]
    omitted = dict(blank,限定=[],释义="只有档案齐备才能比较收入。")
    flags = observe(omitted)["flags"]
    assert flags["statement"] and flags["basis"] and not flags["selected"] and not flags["preserved"]
    assert observe(item)["rejected"]==[[0,"codes"]]
    assert observe(blank,blank)["rejected"]==[[1,"repeated"]]
    assert observe(dict(blank,依据=["1"]))["rejected"]==[[0,"same_clause"]]
    assert not observe()["flags"]["used"]
    assert observe(dict(blank,范围="时点未明"))["flags"]["specified"]


def test_no_aggregation_across_two_incompatible_drafts(trial):
    b,item,req,parents,parts = fixture(trial)
    both = [dict(item,范围="",限定=[],依据=["1"]),dict(item,范围="只有档案齐备",限定=[])]
    parsed = trial.inspect(req,"m",answer(req,dict(判断=both,待查="")),parts,parents[0]["id"],[0,6])
    assert parsed["flags"]["scope"] and parsed["flags"]["selected"]
    assert not parsed["flags"]["preserved"]


def test_prediction_not_used_to_select_and_stop_is_never_a_negative(trial):
    cases = [dict(anchor=f"line-{i}",span=[0,8],ordinal=n,input=f"packet-{n}-{i//2}",response=str(i))
             for n in range(3) for i in range(6)]
    before = trial.choose(cases)
    after = trial.choose([dict(c,response="other") for c in reversed(cases)])
    assert [c["input"] for c in before]==[c["input"] for c in after]
    assert len({c["ordinal"] for c in before[:3]})==3 and len({c["input"] for c in before})==8
    left,right = [dict(flags=dict(used=v)) for v in (False,True)]
    result = trial.compare([dict(batch=a,single=b) for a in (left,right) for b in (left,right,None)])
    assert result["used"]==dict(both=1,neither=1,batch_only=1,single_only=1)
