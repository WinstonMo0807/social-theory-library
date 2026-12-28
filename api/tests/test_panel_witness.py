from copy import deepcopy
from pathlib import Path

import pytest


@pytest.fixture
def w(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for sub in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/sub))
    from scholar import panel_witness
    return panel_witness


def sample():
    def page(p,j,state):
        return dict(page=p,witness="seen" if state!="unchecked" else None,
                    blocks=dict(b=dict(observation=state,parents={"s":j},uses=[
                        ["d1","claim","r","s"],["d2","limits","r","s"]])),
                    visual_review=None,academic_acceptance=None)
    work = dict(pages=[page("left",0,"same"),page("right",1,"different")],
                visual_review=None,academic_acceptance=None,published=False)
    ref = dict(id="r",segments=[dict(page_id=p,start=1,end=5) for p in ("left","right")])
    loc = dict(evidence={"r":["s",[[0,"scan",["b"]],[1,"scan",["b"]]]]})
    return work,ref,loc


def test_cross_page_counts_each_block_once_and_each_question_once(w):
    work,ref,loc = sample()
    states,uses = w.index(work)
    mapping = {"r":w.bind(ref,loc,uses,set()),"text":frozenset(),"another":{("right","b")}}
    outcome = w.totals([("q","r"),("q","text"),("q","another"),("z","r")],mapping,states)
    assert outcome["pages"]==outcome["blocks"]==2 and outcome["layer_only"]==1
    assert outcome["block_states"]=={"same":1,"different":1}
    assert outcome["discrepancy_questions"]==outcome["text_diff_excerpts"]==2
    assert outcome["excerpts"]==3 and outcome["occurrences"]==4


def test_mixed_layer_and_missing_scan_is_neither_different_nor_agreement(w):
    work,ref,loc = sample()
    work["pages"].pop()
    work["pages"][0]["blocks"]["b"]["observation"]="unchecked"
    work["pages"][0]["witness"]=None
    loc["evidence"]["r"][1][1]=[1,"layer",[0,4]]
    states,uses = w.index(work)
    outcome = w.totals([("q","r")],{"r":w.bind(ref,loc,uses,set())},states)
    assert outcome["block_states"]=={"unchecked":1} and outcome["not_compared_questions"]==1
    assert outcome["discrepancy_questions"]==outcome["layer_only"]==0


@pytest.mark.parametrize("field",["page","parent","bid","part","approved","state","witness","repeated",
                                  "missing","off","unsupported","wrong_layer","same_words"])
def test_reject_if_changed_or_withdrawn(w,field):
    work,ref,loc = sample()
    page = work["pages"][0]
    block = page["blocks"]["b"]
    route = loc["evidence"]["r"][1]
    if field=="page":
        page["page"]="old"
    if field=="parent":
        block["parents"]={}
    if field=="bid":
        route[0][2]=["other"]
    if field=="part":
        block["parents"]["s"]=1
    if field=="approved":
        work["academic_acceptance"]=True
    if field=="state":
        block["observation"]="judgment"
    if field=="witness":
        page["witness"]=None
    if field=="repeated":
        work["pages"].append(deepcopy(page))
    if field=="missing":
        route.pop()
    if field=="unsupported":
        route[0][1]="ocr"
    if field=="wrong_layer":
        route[0]=[0,"layer",[1,12]]
    if field=="same_words":
        ref["segments"].reverse()
    with pytest.raises(ValueError):
        _,uses = w.index(work)
        w.bind(ref,loc,uses,{"right"} if field=="off" else set())

@pytest.mark.parametrize("state,query",[("same","11"),("unchecked","#未比对 11"),
                                         ("different","#文字差异 11"),("spaces","11")])
def test_desk_query_uses_selected_blocks_only(w,state,query):
    work,ref,loc = sample()
    for i,r in enumerate(work["pages"],11):
        r["number"]=i
    states,uses = w.index(work)
    states["left","b"]=state
    states["left","not_selected"]="different"
    spots={"r":w.bind(ref,loc,uses,set()),"r2":{("left","b")},"text":set()}
    a,b = w.page_tasks(work,spots,states)
    assert a[0]==query and a[2]=={"r","r2"}
    assert b[0]=="#文字差异 12" and b[2]=={"r"}
    with pytest.raises(ValueError,match="missing_work_page"):
        w.page_tasks(work,{"r":{("unknown","b")}},states)
