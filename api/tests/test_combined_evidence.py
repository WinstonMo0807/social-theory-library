"""All votes here are synthetic fixtures, never exported to a research folder."""
from copy import deepcopy
from pathlib import Path
import pytest


@pytest.fixture
def measure(monkeypatch):
    root=Path(__file__).resolve().parents[2]
    for sub in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/sub))
    from scholar import combined_evidence
    return combined_evidence


def ballot(m):
    refs={v:dict(anchor=v,edition=v,revision="r",segments=[dict(page_number=1,start=0,end=4)])
          for v in "abcd"}
    rec=dict(key="q",refs=refs,arms=dict(A=["a","d"],B=["a","b"],C=["c","a","d"],
                                         D=["a","c","d","b"],D2=["a","c"]),seal="fixed")
    card=m.masked(rec,"fixed")
    vote=deepcopy(card)
    vote.update(source="human",answerable=True,adjudicated=True)
    ids={}
    for v in vote["candidates"]:
        v.update(role="qualifies",relevance_grade=2,source="human",adjudicated=True,review_seconds=11.,
                 page_checked=True,quote_checked=True,conditions_checked=True,attribution_checked=True)
        ids[v["anchor"]]=v["id"]
    conditions=dict(question="q",assessment="parts")
    links=dict(question="q",assessment="parts",source="human",adjudicated=True,seconds=33,
               sets=[[[ids["a"]],[ids["b"]]],[[ids["c"]],[ids["d"]]]])
    return [rec,card,vote,conditions,links,"fixed",{"a":"w","b":"b","c":"w","d":"d"}]


def test_no_joining_across_explanations_or_arms(measure):
    args=ballot(measure)
    result=measure.judge(*args,require_pair=True)
    assert result["arms"]==dict(A=None,B=2,C=3,D=3,D2=None)
    scores=measure.summarize([result])
    assert scores["denominator"]==1 and scores["counts"]["A"]["20"]==0
    assert scores["counts"]["B"]["3"]==1 and scores["extra_seconds"]==33


def test_all_selected_segments_needed(measure):
    args=ballot(measure)
    a,b=args[4]["sets"]
    args[4]["sets"]=[[a[0]+b[0],a[1]]]
    assert measure.judge(*args)["arms"]==dict(A=None,B=None,C=None,D=4,D2=None)


def test_same_original_two_roles_but_not_two_different_works(measure):
    args=ballot(measure)
    first=args[4]["sets"][0][0]
    args[4]["sets"]=[[first,first]]
    assert measure.judge(*args)["arms"]["A"]==1
    with pytest.raises(ValueError,match="one_work"):
        measure.judge(*args,require_pair=True)
    args=ballot(measure)
    args[-1]["b"]="w"
    with pytest.raises(ValueError,match="one_work"):
        measure.judge(*args,require_pair=True)


def test_no_confirmed_combination_is_not_an_engine_miss(measure):
    args=ballot(measure)
    args[4]["sets"]=[]
    row=measure.judge(*args)
    assert row["arms"] is None and row["status"]=="no_complete_set"
    args[2]["answerable"]=False
    negative=measure.judge(*args)
    assert negative["status"]=="negative_control"
    assert measure.summarize([row,negative])["counts"] is None


@pytest.mark.parametrize("change",["source","adjudicated","missing","incomplete","repeat","seconds",
        "old","alien","conditions_checked","attribution_checked","quote_checked","page_checked","context"])
def test_cannot_inflate_evidence(measure,change):
    args=ballot(measure)
    v=args[2]["candidates"][0]
    link=args[4]
    if change=="source":link["source"]="model"
    elif change=="adjudicated":link["adjudicated"]=False
    elif change=="missing":link["sets"][0].pop()
    elif change=="incomplete":link["sets"][0][0]=[]
    elif change=="repeat":link["sets"].append(link["sets"][0])
    elif change=="seconds":link["seconds"]=True
    elif change=="old":link["assessment"]="stale"
    elif change=="alien":link["sets"][0][0]=["somebody_else"]
    elif change=="context":v["role"]="context"
    else:v[change]=False
    with pytest.raises(ValueError):
        measure.judge(*args)


def test_recover_parent_order_without_disclosing_work_or_group(measure):
    base="\n".join(f"kind\t{i}\tclaim-{i}" for i in range(1,41))
    variants="\n".join(f"{i}\tother-{i}" for i in measure.study.prior.first.VERSIONS)
    queries={measure.key(["trial-2",row.split("\t")[-1]]):row.split("\t")[-1]
             for row in [*base.splitlines(),*variants.splitlines()][::-1]}
    cards={k:dict(question=k,assessment="v") for k in queries}
    needs={n:[str(n),"support"] for n in range(1,41)}
    out=measure.prompts(base,variants,needs,queries,cards)
    assert len(out)==48
    for qid,r in out.items():
        assert set(r)=={"question","assessment","parts"} and r["parts"][0]==queries[qid].split("-")[1]
    qid=next(iter(queries))
    queries[qid]="wrong"
    with pytest.raises(ValueError):
        measure.prompts(base,variants,needs,queries,cards)
