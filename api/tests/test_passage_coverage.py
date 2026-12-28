from pathlib import Path

import pytest


@pytest.fixture
def coverage(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for folder in ("evals/weknora", "apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/folder))
    from scholar import passage_coverage
    return passage_coverage


def ref(a=0,b=10,page=1,**changes):
    data = dict(edition="A", asset="pdf", rev="r", revision="r",
                segments=[dict(page_number=page,start=a,end=b,content_hash="h")])
    data.update(changes)
    return data


def test_cross_page_overlaps_and_multiple_uses(coverage):
    both = ref()
    both["segments"] += ref(0,6,page=2)["segments"]
    mask = coverage.layers([both],[ref(2,10),ref(0,3,page=2)],[ref(0,2,page=2)]*3)
    result = coverage.compare(dict(a=both,b=ref(4,10),c=ref(3,7,page=2)),
                              ["a","b","a"],["b"],["b","c"],mask)
    assert result["initial"]["points"]==16
    assert result["final"]==dict(points=10,questions=1,first=9,first_questions=1,
                                  second=6,second_questions=1,cited=0,cited_questions=0)
    assert result["kept"]["points"]==9 and result["added"]["points"]==1
    assert result["early"]["cited"]==2 and result["early"]["points"]==7
    assert result["late"]["points"]==0


def test_surviving_tail_and_partial_exit(coverage):
    mask = coverage.layers([ref()],[ref(1,6)],[ref(2,5)])
    row = coverage.compare(dict(a=ref(),b=ref(0,6),c=ref(4,9)),["a"],["b"],["c"],mask)
    assert [row[k]["points"] for k in ("early","late","kept","added")]==[1,4,5,0]
    assert row["late"]["cited"]==2 and row["kept"]["cited"]==1


@pytest.mark.parametrize("change",[dict(asset="x"),dict(edition="x"),dict(rev="x"),dict(page=2)])
def test_same_text_elsewhere_cannot_count(coverage,change):
    masks = coverage.layers([ref()],[ref()],[ref()])
    other = ref(**change)
    other["revision"] = other["rev"]
    result = coverage.compare(dict(a=other),["a"],["a"],["a"],masks)
    assert result["final"]["first"]==result["final"]["cited_questions"]==0
    with pytest.raises(ValueError,match="outside_reading"):
        coverage.layers([ref()],[other],[])


@pytest.mark.parametrize("bad",[([],[],[ref()]),([ref()],[ref(2,7)],[ref(1,4)]),
                                ([ref(1,4)],[ref()],[])])
def test_only_nested_intervals(coverage,bad):
    with pytest.raises(ValueError,match="outside_reading"):
        coverage.layers(*bad)


@pytest.mark.parametrize("final",[["a","a"],["b"],list(range(21))])
def test_invalid_final(coverage,final):
    with pytest.raises(ValueError,match="invalid_rank"):
        coverage.compare(dict(a=ref()),[],[],final,{})


def test_variants_and_controls_remain_separate(coverage):
    masks=coverage.layers([ref()],[],[])
    row=dict(arms={name:["a"] for name in coverage.ARMS},refs={"a":ref()})
    traces={name:(["a"],["a"]) for name in coverage.ARMS}
    first=dict(parent=None,category="原话",catalogue_hypotheses=["one"])
    labels=dict(q=first,v=dict(first,parent="q"),u=dict(first,category="缺证核查",catalogue_hypotheses=[]))
    rows={q:row for q in labels}
    stages={q:traces for q in labels}
    observed=coverage.aggregate(rows,stages,labels,masks,lambda:None,{})
    for group,n in (("all",3),("base",1),("control",1),("variant",1)):
        for arm in coverage.ARMS:
            final=observed[group][arm]["final"]
            assert final["first"]==10*n and final["questions"]==n and not final["second"]
    labels["v"]["catalogue_hypotheses"]=["other"]
    with pytest.raises(ValueError,match="different_parent"):
        coverage.aggregate(rows,stages,labels,masks,lambda:None,{})


def test_whole_quote_cannot_be_inferred_from_complementary_hits(coverage):
    excerpt = ref(5,10,id="cross")
    excerpt["segments"] += ref(0,3,page=2)["segments"]
    index = coverage.indexed_quotes([excerpt,excerpt])
    docs = dict(a=ref(),b=ref(0,6,page=2),c=excerpt,d=excerpt)
    assert not coverage.whole_quotes(docs,["a","b"],index)["whole_questions"]
    assert coverage.whole_quotes(docs,["c","d"],index)==dict(whole_questions=1,whole_excerpts=1)

def test_layout_permission_alone_does_not_make_a_group_searchable(coverage):
    def entry(*roles):
        return dict(selected=[dict(ref=dict(id=k),role=v) for k,v in roles])
    raw = dict(title=entry(("a","supports")), text=entry(("b","supports"),("c","limits")),
               held=entry(("d","supports"),("e","limits")))
    groups = dict(text=dict(evidence=[["b","supports"],["c","limits"]]))
    arguments = ({"held","text"},raw,lambda r:r["id"]!="e")
    assert coverage.checked_sources(groups,*arguments)=={"text"}
    for wrong in (dict(groups,title=dict(evidence=[["a","supports"]])),
                  dict(groups,held=dict(evidence=[["d","supports"]])),
                  dict(text=dict(evidence=[["b","supports"]])),
                  dict(text=dict(evidence=[["b","supports"],["c","supports"]]))):
        with pytest.raises(ValueError,match="different_sources"):
            coverage.checked_sources(wrong,*arguments)


def test_an_unbound_answer_is_not_a_read_sentence(coverage):
    queue = dict(runs=[dict(packets=[dict(input=h,start=2*i,stop=2*i+2)
                                     for i,h in enumerate("abc")])])
    store = dict(a=dict(input="a"),c=dict(input="c"))
    ledger = dict(replies={"a":coverage.key(store["a"])})
    calls = []
    data = coverage.pending(queue,ledger,store,lambda:calls.append(1))
    assert data==dict(bound=1,pending=2,unbound=1,unread=4)
    assert len(calls)==3 and len(ledger["replies"])==1
    store["c"]["input"]="b"
    with pytest.raises(ValueError,match="foreign_first_reply"):
        coverage.pending(queue,ledger,store,lambda:None)
    store["a"]["new"]=True
    with pytest.raises(ValueError,match="different_first_reply"):
        coverage.pending(queue,ledger,store,lambda:None)
