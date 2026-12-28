from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def tool(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for sub in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/sub))
    from books import scan_remaining
    return scan_remaining


def page(name="p"):
    return dict(page=name,snapshot="snapshot",checksum="content",layout="layout",
                witness=None,visual_review=None,academic_acceptance=None,
                blocks={"a":dict(uses=[1,2],observation="unchecked"),
                        "b":dict(uses=[],observation="unchecked")})


def test_only_pages_without_previous_witness(tool):
    a,b = page("a"),page("b")
    b["witness"] = "ok"
    for c in b["blocks"].values():
        c["observation"] = "same"
    assert tool.pending(dict(pages=[a,b]))==[a]
    with pytest.raises(ValueError,match="bad_worklist"):
        tool.pending(dict(pages=[a,b,a]))
    a["blocks"]["a"]["observation"]="same"
    with pytest.raises(ValueError,match="partial_page"):
        tool.pending(dict(pages=[a]))
    b["blocks"]["a"]["observation"]="unchecked"
    with pytest.raises(ValueError,match="partial_witness"):
        tool.pending(dict(pages=[b]))


@pytest.mark.parametrize("limit",[0,-1,5,True,1.0])
def test_bounded_batches(tool,limit):
    with pytest.raises(ValueError,match="batch_limit"):
        tool.selected([],{},None,limit)


def test_resume_is_by_page_version_ignores_manual_cases(tool):
    order = list("abcdefgh")
    plan = dict(targets={u:dict(tag=None if u=="b" else u+"1") for u in order})
    store = {"a1":1,"g1":1}
    assert tool.selected(order,plan,store,4)==list("cdef")
    store["c1"]=1
    assert tool.selected(order,plan,store,4)==list("defh")
    with pytest.raises(ValueError,match="different_queue"):
        tool.selected(order[1:],plan,store,1)
    with pytest.raises(ValueError,match="different_queue"):
        tool.selected(order+["h"],plan,store,1)


def example():
    from catalog.services.research.image_crosscheck import VERSION
    snap = SimpleNamespace(blocks=[dict(id="a"),dict(id="b"),dict(id="c")])
    result = dict(version=VERSION,snapshot="snapshot",layout="layout",content="content",page="p",
                  states=dict(a="different",b="same",c="different"),approved=False,visual_review=None)
    return snap,dict(program="v1",result=result)


def test_counts_only_cited_block_once_even_if_shared(tool):
    snap,value = example()
    assert tool.witness(page(),snap,None,"v1",value)=={"different":1}
    boxes = [[0,1],[2,3]]
    with pytest.raises(ValueError,match="unusable_image"):
        tool.witness(page(),snap,boxes,"v1",value)
    value["result"].update(version="subpixel-1",frame=tool.key(boxes))
    assert tool.witness(page(),snap,boxes,"v1",value)=={"different":1}
    with pytest.raises(ValueError,match="unusable_image"):
        tool.witness(page(),snap,boxes[::-1],"v1",value)


@pytest.mark.parametrize("attr,value",[("approved",True),("visual_review",False),("states",{}),
    ("states",dict(a="unknown",b="different",c="same")),("content","old"),("layout","old"),
    ("page","sibling"),("snapshot","old"),("version","old"),("frame","wrong")])
def test_no_promotion_or_cross_version_reuse(tool,attr,value):
    snap,receipt = example()
    receipt["result"][attr]=value
    with pytest.raises(ValueError,match="unusable_image"):
        tool.witness(page(),snap,None,"v1",receipt)


def supplement_case(tool):
    from books import scan_worklist
    p,q,r = page("p"),page("q"),page("r")
    p["witness"]="old"
    original = dict(pages=[p,q,r],published=False,visual_review=None,academic_acceptance=None)
    targets = dict(q=dict(cited=1,tag="q-new"),r=dict(cited=1,tag=None))
    plan = dict(targets=targets,worklist=tool.key(original),code=["abc"],program="v")
    status = dict(plan=tool.key(plan),pointers={"q":["q-new","digest"]},counts=dict(available=1),batch=None,
                  visual_review=None,academic_acceptance=None,published=False)
    prior = {"p":["p-old","earlier"]}
    return scan_worklist.supplemental,[original,plan,status,prior,"v",["abc"]]


def test_extend_does_not_change_legacy_pages_or_assign_manual_pages(tool):
    merge,args = supplement_case(tool)
    assert merge(*args)=={"p":["p-old","earlier"],"q":["q-new","digest"]}
    assert list(args[3])==["p"]
    assert not args[0]["pages"][1]["witness"]


@pytest.mark.parametrize("fault",["batch","calls","needed","missing","wrong_tag","manual","old",
                                  "approved","superseded","program","code","worklist"])
def test_reject_incomplete_observations_or_unrelated_sources(tool,fault):
    merge,args = supplement_case(tool)
    original,plan,status,prior = args[:4]
    if fault=="batch":
        status["batch"]=1
    elif fault in ("calls","needed"):
        status["counts"][fault]=1
    elif fault=="missing":
        status["pointers"].clear()
    elif fault=="wrong_tag":
        status["pointers"]["q"][0]="old"
    elif fault=="manual":
        status["pointers"]["r"]=["r","digest"]
    elif fault=="old":
        prior["q"]=["q","old"]
    elif fault=="approved":
        status["academic_acceptance"]=True
    elif fault=="superseded":
        status["plan"]="earlier"
    elif fault=="program":
        args[4]="v2"
    elif fault=="code":
        args[5]=["other"]
    elif fault=="worklist":
        original["pages"][1]["snapshot"]="other"
    with pytest.raises(ValueError):
        merge(*args)


def test_empty_page_is_manual_without_forging_a_witness(tool):
    with pytest.raises(tool.EmptyPage):
        tool.check_empty(dict(pdfSha256="pdf",page=3,observations=[]),"pdf",3)
    tag = "x"*64
    mark = tool.empty_reply(tag,"pdf",3)
    store = {tool.empty_key(tag):mark}
    target = tool.manual_target(store,tag,"pdf",3,2)
    assert target==dict(tag=None,reason="empty_recognition",cited=2,attempt=tag,receipt=tool.key(mark))
    plan = dict(targets={"p":dict(tag=tag),"q":dict(tag="y")})
    assert tool.selected(["p","q"],plan,store,1)==["q"] and tag not in store
    assert tool.manual_target(store,"new","pdf",3,2) is None
    with pytest.raises(ValueError,match="conflicting"):
        tool.manual_target(store,tag,"pdf",4,2)
    with pytest.raises(ValueError,match="conflicting"):
        tool.manual_target(store,tag,"old",3,2)
    with pytest.raises(ValueError,match="conflicting"):
        tool.manual_target(dict(store,**{tag:mark}),tag,"pdf",3,2)
    mark.update(approved=True)
    with pytest.raises(ValueError,match="conflicting"):
        tool.manual_target(store,tag,"pdf",3,2)


@pytest.mark.parametrize("changes",[{"page":True},{"page":2},{"pdfSha256":"foreign"},{"observations":None},
                                    {"observations":[{}]},{"error":"timeout"},{"observations":[{}]*4097}])
def test_malformed_replies_still_reach_strict_comparison(tool,changes):
    reply = dict(pdfSha256="pdf",page=1,observations=[])
    reply.update(changes)
    assert tool.check_empty(reply,"pdf",1) is None
