from copy import deepcopy
from pathlib import Path

import pytest

from catalog.services.academic_reading import digest
from catalog.services.research.annotated_holds import AnnotatedHolds
from .test_worksheet_evidence import fixture,render,guard


def opened(args):
    return AnnotatedHolds(*args,guard,guard,expected=digest(render(args).page))


def test_cases_share_one_input_without_exposing_an_annotated_sibling():
    args=fixture()
    view=opened(args)
    key=next(iter(view.uses))
    before=deepcopy(view.original.page)
    x,counts=view.project({"review":key,"erratum":key})
    y,residual=view.project({"erratum":key})
    assert x.page==y.page and counts["open_cases"]==2 and residual["open_cases"]==1
    assert counts["sources"]==1 and counts["held"]==2 and not x.graph.nodes and not x.scope
    assert "https://" not in x.page["draft"]["content"]
    assert view.project({})[0].page==before and view.original.page==before


@pytest.mark.parametrize("why",["unknown","stamp","visible","decision","access","authority","source","events"])
def test_never_accept_other_source_or_changed_inputs(why):
    args=fixture()
    if why=="stamp":
        with pytest.raises(ValueError):
            AnnotatedHolds(*args,guard,guard,expected="other")
        return
    view=opened(args)
    key=next(iter(view.uses))
    uid=next(iter(view.original.scope))
    cases={"a":key}
    if why=="unknown":
        cases={"a":"foreign"}
    elif why=="source":
        view.uses.pop(key)
    elif why=="visible":
        args[-1].remove(uid)
    elif why=="decision":
        args[3][uid]["hold"]=True
    elif why=="access":
        args[0].source["access"]="private"
    elif why=="authority":
        def revoked():
            raise PermissionError()
        view.current=revoked
    elif why=="events":
        calls=[]
        def moved():
            if calls:
                cases.clear()
            calls.append(True)
        view.current=moved
    with pytest.raises((ValueError,PermissionError)):
        view.project(cases)


def test_machine_page_revision_identity_is_rechecked():
    args=fixture()
    view=opened(args)
    view.original.page["draft"]["content"]+="后加的意见"
    with pytest.raises(ValueError,match="changed_basis"):
        view.project({})


@pytest.fixture
def history(monkeypatch):
    root=Path(__file__).resolve().parents[2]
    for folder in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/folder))
    import wiki_review_desk
    return wiki_review_desk


def audit(history):
    journal={str(i):str(i) for i in range(22)}
    previous=dict(versions=10,links=16,restored=9)
    initial=dict(selection="chosen")
    old=dict(seal=history.PLAN,journal=dict(list(journal.items())[:20]),vue=dict(end=5))
    proof=dict(journal=journal,delivery=dict(start=8))
    plan=dict(stages=list(range(10)),target="one")
    note=dict(baseline=history.PLAN,history=history.OVERLAP,publication=False,
              selection="chosen",target="one",stages=list(range(11)),
              counts=dict(pages=1,available=1,drafts=9,blocked=0,groups=3,voice=1,
                          scope_ranges=2,blank=4,written=5,links=21))
    done=dict(verified=dict(versions=11,writes=1,first=10,repeat_writes=0,publication=False,states=["written"]))
    page=dict(rows=11,automatic=11,active=1,manual=0,checks=[True]*10,
              draft=True,notice=True,readerMatch=True,links=21)
    browser=dict(wikiDraft=dict(response=dict(value=page)),verified=dict(urls=21))
    return old,plan,previous,initial,proof,note,done,browser


def test_the_annotation_and_earlier_drill_are_separate(history):
    value=history.annotated(*audit(history))
    assert value["versions"]==11 and value["exerciseVersion"]==10
    assert value["links"]==21 and value["exerciseLinks"]==16 and value["blankScope"]==4


@pytest.mark.parametrize("fault",["intent","timing","prior","recipient","added","scope","release","edit",
                                  "incomplete","unverified","duplicate","links"])
def test_annotation_requires_both_independent_receipts(history,fault):
    args=audit(history)
    proof,note,delivery,browser=args[-4:]
    page=browser["wikiDraft"]["response"]["value"]
    if fault=="intent": proof["journal"].pop("1")
    if fault=="timing": proof["delivery"]["start"]=3
    if fault=="prior": note["stages"][0]=5
    if fault=="recipient": note["target"]="second"
    if fault=="added": note["counts"]["drafts"]+=1
    if fault=="scope": note["counts"]["blank"]+=1
    if fault=="release": note["publication"]=True
    if fault=="edit": page["manual"]=1
    if fault=="incomplete": page["checks"].pop()
    if fault=="unverified": page["readerMatch"]=False
    if fault=="duplicate": delivery["verified"]["repeat_writes"]=1
    if fault=="links": page["links"]-=1
    with pytest.raises(ValueError):
        history.annotated(*args)
