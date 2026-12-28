from collections import Counter
from pathlib import Path

import pytest


@pytest.fixture
def queue(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for folder in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/folder))
    from books.shelf_step import inventory
    return inventory


def part(n,*specs):
    groups = []
    total = Counter(groups=len(specs))
    for i,(lines,first,second,chapter) in enumerate(specs):
        counts=dict(lines=lines,first=first,second=second,need_first=lines-first,need_second=first-second)
        total.update(counts)
        groups.append(dict(id=str((n,i)),root=i,kind="chapter" if chapter else "unassigned",
                           stage="first" if first<lines else "second" if second<lines else
                                 "review" if lines else "no_text",
                           issues=[] if chapter else ["missing_heading","outside_chapter"],counts=counts))
    return dict(ordinal=n,summary=dict(groups=groups,counts=dict(total)))


def fixture():
    parts=[part(1,(30,20,10,True),(0,0,0,False)),part(2,(6,6,6,True)),
           part(3,(30,0,0,False)),part(4,(100,100,0,True),(200,200,30,True))]
    totals=Counter()
    for p in parts:
        totals.update(p["summary"]["counts"])
    return parts,totals


def test_unassigned_text_is_readable_even_if_the_chapter_cannot_be_claimed(queue):
    a,b=fixture()
    plan=queue(a,b)
    assert [r["book"] for r in plan["order"]]==[3,1,4]
    assert plan["order"][0]["issues"]==["missing_heading","outside_chapter"]
    assert plan["order"][-1]["root"]==1
    assert plan["counts"]["stage_no_text"]==1 and len(plan["groups"])==6
    assert plan["counts"]["without_chapter"]==1
    resumed=queue(a,b,(4,0))
    assert [(r["book"],r["root"]) for r in resumed["order"]]==[(4,0),(3,0),(1,0)]
    assert plan["groups"]==resumed["groups"]


@pytest.mark.parametrize("resume",[(2,0),(1,1),(99,0),(3,42)])
def test_no_retry_on_completed_or_missing_group(queue,resume):
    a,b=fixture()
    with pytest.raises(ValueError,match="not_open"):
        queue(a,b,resume)


@pytest.mark.parametrize("bad",["root","count","stage","order","shelf"])
def test_do_not_call_partial_progress_complete(queue,bad):
    a,b=fixture()
    target=a[0]["summary"]["groups"][0]
    if bad=="root":
        target["root"]=1
    if bad=="count":
        target["counts"]["first"]+=1
    if bad=="order":
        a.reverse()
    if bad=="shelf":
        b["lines"]+=1
    if bad=="stage":
        target["stage"]="review"
    with pytest.raises(ValueError):
        queue(a,b)


def test_no_open_work_does_not_drop_notes_or_empty_groups(queue):
    end=part(1,(0,0,0,False),(5,5,5,True))
    plan=queue([end],end["summary"]["counts"])
    assert not plan["order"] and len(plan["groups"])==2 and plan["counts"]["stage_review"]==1
