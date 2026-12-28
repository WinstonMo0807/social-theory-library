from collections import defaultdict
from types import SimpleNamespace

import pytest

from catalog.services.research.source_use_impact import Exposure, InputRanges, preview, role_difference
from .test_academic_reading import volume


def scenario():
    book = volume("是  是", "条件", "另有记载")
    parent = book.evidence([(1,0,4),(2,0,2)])
    first = book.evidence([(1,0,1)])
    last = book.evidence([(1,3,4),(2,0,2)])
    other = book.evidence([(3,0,4)])
    entries,citations = {},defaultdict(list)
    for uid,role,ref in (("a","supports",first),("b","opposes",first),("c","qualifies",last),("d","supports",other)):
        citations[ref["id"]].append((uid,role))
        entries[uid] = dict(unit=dict(id=uid),
            selected=[dict(ref=ref,role=role,parent=other if uid=="d" else parent)])
    records = [dict(context=[parent,other],entries=list(entries.values()))]
    return SimpleNamespace(book=book,entries=entries,citations=citations),records


def index():
    view,records = scenario()
    return InputRanges(view,records,lambda:None)


def test_only_actual_interval_counts_as_direct_use():
    source = index()
    left = source.affected("1",1,0,1)
    assert left.direct=={"a","b"} and left.same_sentence=={"c"} and left.context=={"d"}
    assert role_difference(left.uses)==(True,False)
    right = source.affected("1",1,3,4)
    assert right.direct=={"c"} and right.same_sentence=={"a","b"} and right.context=={"d"}
    assert left.affected==right.affected=={"a","b","c","d"}
    assert right==source.affected("2",2,0,2)
    assert not source.affected("1",1,1,3).affected
    assert role_difference(left.uses | right.uses)==(True,True)
    assert role_difference([("a","supports","left","s"),("b","qualifies","right","s")])==(False,True)


def test_overlap_cannot_double_count_or_cancel_another_cause():
    source = index()
    left = source.affected("1",1,0,1)
    right = source.affected("1",1,3,4)
    other = source.affected("3",3,0,4)
    merged = Exposure.merge([left,right,left])
    assert merged.direct=={"a","b","c"} and not merged.same_sentence and merged.context=={"d"}
    complete = Exposure.merge([merged,other])
    assert complete.direct==complete.affected and not complete.same_sentence and not complete.context
    assert complete.dependencies==merged.dependencies|other.dependencies
    assert not Exposure.merge([]).affected


def test_comparison_only_removes_the_edge_and_no_draft():
    source = index()
    gap = source.book.evidence([(1,1,3)])
    source.compare(gap)
    assert not source.affected("1",1,1,3).targets
    book = source.book
    independent = InputRanges(SimpleNamespace(book=book,entries={},citations={}),[],lambda:None)
    target = book.evidence([(1,3,4)])
    independent.compare(target)
    lost = independent.affected("1",1,3,4)
    assert lost.targets==lost.dependencies=={target["id"]} and not lost.affected
    assert not independent.affected("1",1,0,1).targets


@pytest.mark.parametrize("part",[("1",2,0,1),("1",1,-1,1),("1",1,0,5),("1",1,4,4),("1",True,0,1)])
def test_changed_interval_fails(part):
    with pytest.raises(ValueError):
        index().affected(*part)


def test_missing_context_or_graph_disagreement_must_not_pass():
    view,records = scenario()
    view.entries["c"]["selected"][0]["role"]="supports"
    with pytest.raises(ValueError,match="unbound_quotation"):
        InputRanges(view,records,lambda:None)
    effect = index().affected("1",1,0,1)
    idx = SimpleNamespace(originals={k:{} for k in "abcd"},
                          impact=lambda keys:SimpleNamespace(blocks={"a","b","edge"}))
    with pytest.raises(ValueError,match="inconsistent_exposure"):
        preview(idx,effect)
    idx.impact = lambda keys:SimpleNamespace(blocks={"a","b","c","d","edge"})
    assert "edge" in preview(idx,effect).blocks
