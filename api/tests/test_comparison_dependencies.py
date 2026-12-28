"""Cross-book text stays readable. Eligibility for derived paths is checked separately."""
from copy import deepcopy

import pytest

from catalog.services.research import reading_echoes as echo,reading_terms as rt
from .test_reading_terms import edition,raw,terms,watch


def record(*refs,flag=False):
    return dict(context=list(refs),entries=[],
                coverage=[dict(id=r["id"],state="原文异常" if flag else "语境") for r in refs])


def test_later_sentence_and_each_page_are_independent_dependencies():
    index = terms(("层次","a"))
    src = rt.Edition(*edition(index,"a","分析层次问题。","层次问题"))
    view,_,*args = edition(index,"b","所谓层次问题。另有材料。")
    target = view.book
    ref = target.evidence([(1,4,9)])  # starts at the word's right boundary, ends past the row
    other = target.evidence([(1,7,11)])
    dst = rt.Edition(view,[record(ref,other)],*args)
    row, = rt.matches(src,dst,"",watch)
    graph,node,(left,right,line) = rt.bind(*row)
    assert ref["id"] not in (right["id"],line["id"]) and not rt.contains(ref,right)
    for key in (ref["id"],"apage","bpage"):
        assert node["id"] in graph.affected([key])
        assert rt.bind(*row,withdrawn={key}) is None
    assert rt.bind(*row,withdrawn={other["id"]})[1]==node
    for flag in (True,False):
        held = rt.Edition(view,[record(ref,flag=flag)],*args,disputed=[] if flag else [ref["id"]])
        assert not list(rt.matches(src,held,"",watch))
        assert len(list(held.book.literal("层次",watch)))==1
        with pytest.raises(ValueError,match="disputed_target"):
            rt.bind(src,held,*row[2:])
    assert rt.bind(*row)[1]==node


def test_withheld_context_in_source_not_just_the_selected_words():
    voc = terms(("分层","strata"))
    view,records,*args = edition(voc,"a","这里讨论分层问题。","分层")
    other = view.book.evidence([(1,0,2)])
    src = rt.Edition(view,records+[record(other)],*args,disputed={other["id"]})
    dst = rt.Edition(*edition(voc,"b","分层。"))
    assert not list(rt.matches(src,dst,"",watch))
    assert len(list(view.book.literal("分层",watch)))==1
    with pytest.raises(ValueError,match="missing_layout_case"):
        rt.Edition(view,records,*args,disputed={"moved"})


def test_exclude_the_unquoted_part_of_a_target_row_but_not_the_next_row():
    voc = terms()
    a = rt.Edition(*edition(voc,"a","责任划分问题。","责任划分"))
    view,_,*args = edition(voc,"b","所谓责任划分是甲。所谓责任划分是乙。")
    ref = view.book.evidence([(1,0,2)])
    b = rt.Edition(view,[record(ref)],*args,disputed=[ref["id"]])
    row, = echo.compare(a,b,"",watch)
    assert b.book.verify(row[5])==["所谓责任划分是乙。"]
    g,node,(_,_,line) = echo.bind(*row)
    assert row[5]==line and node["id"] not in g.affected([ref["id"]])
    restored = rt.Edition(view,[record(ref)],*args)
    first,second = echo.compare(a,restored,"",watch)
    assert echo.bind(*first,withdrawn={ref["id"]}) is None
    assert echo.bind(*second)[1]==node


def test_exact_quotation_retains_only_safe_context_across_pages():
    index = terms()
    a = rt.Quoted(*edition(index,"a","一个问题","一个问题")[:2])
    b = raw(index,"b",["另一个","问题在这里。"])
    adjacent = b.book.evidence([(2,2,5)])
    inside = b.book.evidence([(2,1,3)])
    records = [record(adjacent,inside)]
    target = rt.Quoted(b.view,records,disputed={adjacent["id"]})
    row, = rt.quoted_matches(a,target,"一个问题",watch)
    _,node,(_,word,line) = rt.bind(*row)
    assert word==line and len(word["segments"])==2
    for ref in ("b1","b2",inside["id"]):
        assert rt.bind(*row,withdrawn=[ref]) is None
    assert rt.bind(*row,withdrawn=[adjacent["id"]])[1]==node
    assert not list(rt.quoted_matches(a,rt.Quoted(b.view,records,disputed=[inside["id"]]),"一个问题",watch))
    assert list(b.book.literal("一个问题",watch))==[word]


def test_private_layout_selection_is_local_and_checks_identity():
    local = {"by_edition":{"a":["same"]},"contexts":{"other":{},"same":{},"extra":{}}}
    packets = [{"context":[{"id":"same"},{"id":"extra"}]}]
    assert rt.disputed_for(local,"a",packets)=={"same","extra"}
    bad = deepcopy(local)
    bad["by_edition"]["a"].append("other")
    with pytest.raises(ValueError):
        rt.disputed_for(bad,"a",packets)
    with pytest.raises(ValueError):
        rt.disputed_for(dict(local,contexts={}),"a",packets)
