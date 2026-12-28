from copy import deepcopy
import re

import pytest

from catalog.services.research import book_review, selected_notebook as notes
from catalog.services.retrieval import ordered_compilation
from .test_book_review import sample, guard


def sheet():
    book, record, ids = sample()
    book.source["access"] = "public"
    view = book_review.EditionReview(book,[record],ids,guard)
    view.test_sources=({uid:dict(hold=False,voice="未明",publication_eligible=False,
                       retrieval_eligible=False,reasons=[]) for uid in ids}, [record])
    cards = list(notes.cards(view, "测试书", "", guard, *view.test_sources))
    canonical = ordered_compilation.project(book,[record])
    assert [c["id"] for c in cards] == [canonical.notes[uid] for uid in ids]
    return view, cards


def test_machine_blocks_keep_both_roles_but_only_one_locator_per_shared_passage():
    view, cards = sheet()
    selected = [r["id"] for r in reversed(cards)]
    body = notes.render(cards,selected)
    refs = {r["id"]:r for c in cards for r,_ in c["evidence"]}
    assert body.count("](https://books.winstonmo.com/reader/")==sum(len(p["segments"]) for p in refs.values())
    assert any(len(p["segments"])>1 for p in refs.values())
    assert "反证" in body and "依据" in body and "未核实" in body
    assert body.index(selected[0]) < body.index(selected[1])
    assert all(body.count(" ^"+rid+"\n")==1 for rid in refs)
    assert set(re.findall(r"\[\[#\^([a-f0-9]+)\|",body))==set(selected)|refs.keys()
    assert all(p.text not in body for p in view.book.pages)


def test_no_other_drafts_titles_private_links_or_hidden_counts():
    view, cards=sheet()
    one,two=cards
    body=notes.render([one],[one["id"]])
    assert two["id"] not in body and "档案缺失能否推断相同" not in body
    assert all(c["id"]!=two["id"] for c in notes.cards(view,"测试书","比较收入需要完整档案",guard,*view.test_sources))
    with pytest.raises(ValueError):
        notes.render([one],[one["id"],two["id"]])
    with pytest.raises(ValueError):
        notes.render(cards,[one["id"]])
    view.book.source["access"]="authenticated"
    with pytest.raises(ValueError):
        list(notes.cards(view,"", "",guard,*view.test_sources))


@pytest.mark.parametrize("value",[[],None,["a"],[True],["0"*64]*2,["0"*64]*25,[{}]])
def test_require_real_explicit_bounded_selection(value):
    with pytest.raises(ValueError):
        notes.selected(value)


def test_authored_text_cannot_add_destinations_or_blocks():
    _, cards=sheet()
    card=dict(cards[0],title="[[目标]]",text="![[未选页]]\n![](https://example.org)\n<iframe> ^foreign")
    body=notes.render([card],[card["id"]])
    assert "[[目标]]" not in body and "![[未选页]]" not in body and " ^foreign" not in body
    assert "<iframe>" not in body and "https://example.org" not in body


def test_reject_tampering_even_after_selection():
    view, cards=sheet()
    copy=deepcopy(cards)
    shared=set(r["id"] for r,_ in copy[0]["evidence"]) & set(r["id"] for r,_ in copy[1]["evidence"])
    ref=next(r for r,_ in copy[1]["evidence"] if r["id"] in shared)
    ref["segments"][0]["start"]+=1
    with pytest.raises(ValueError):
        notes.render([cards[0],copy[1]],[r["id"] for r in cards])
    next(iter(view.entries.values()))["unit"]["scope"]="改变"
    with pytest.raises(ValueError):
        list(notes.cards(view,"","",guard,*view.test_sources))


def test_heading_hold_and_voice_dispute_travel_with_selection():
    view,cards=sheet()
    findings,records=view.test_sources
    kept,held=findings
    findings[kept]["reasons"]=["interview"]
    findings[held]["hold"]=True
    rows=list(notes.cards(view,"书","",guard,findings,records))
    assert len(rows)==1
    body=notes.render(rows,[cards[0]["id"]])
    assert "初读访谈" in body and "范围核引" in body and cards[1]["id"] not in body
    assert "机器释义" in body.split(" ^"+cards[0]["id"])[0]
    with pytest.raises(ValueError):
        list(notes.cards(view,"书","",guard,{},records))

def test_shared_parts_do_not_merge_references_and_do_not_export_text():
    view,cards=sheet()
    book=view.book
    full=book.evidence([(1,0,6),(2,0,2)])
    partial=book.evidence([(1,2,6)])
    nested=book.evidence([(1,4,6),(2,0,1)])
    chosen=[dict(cards[0],evidence=[(full,"依据"),(nested,"限定")]),
            dict(cards[1],evidence=[(partial,"反证"),(nested,"依据")])]
    parts={ref["id"]:book.verify(ref) for ref in (full,partial,nested)}
    refs={ref["id"]:ref for ref in (full,partial,nested)}
    intervals=list(notes.shared_ranges(refs,parts))
    assert intervals==[(1,2,4,{full["id"],partial["id"]}),
                       (1,4,6,set(parts)),(2,0,1,{full["id"],nested["id"]})]
    text=notes.render(chosen,[row["id"] for row in chosen],fragments=parts)
    assert text.count("同一处引据在所选稿件中的用途不同")==1
    assert text.count("* PDF 第 ")==3 and text.count("## 引据重叠处")==1
    assert all(text.count(" ^"+rid+"\n")==1 for rid in refs)
    assert all(p.text not in text for p in book.pages)
    with pytest.raises(ValueError,match="different_selection"):
        notes.render(chosen[:1],[chosen[0]["id"]],fragments=parts)
    parts[partial["id"]]=["篡改"]
    with pytest.raises(ValueError,match="changed_fragment"):
        notes.render(chosen,[row["id"] for row in chosen],fragments=parts)


def test_distinct_revisions_and_whitespace_never_make_an_overlap():
    from catalog.services.academic_reading import Volume, Page
    view,_=sheet()
    t="甲乙  丙丁"
    page=Page(1,"p","1",t,notes.digest(t))
    def cut(rev,left,right):
        book=Volume(dict(view.book.source,pages=1,rev=rev),[page],[])
        ref=book.evidence([(1,left,right)])
        return ref,book.verify(ref)
    a,b,c,d=cut("a",0,4),cut("a",2,5),cut("a",5,6),cut("b",0,6)
    refs={r["id"]:r for r,_ in [a,b,c,d]}
    parts={r["id"]:p for r,p in [a,b,c,d]}
    assert list(notes.shared_ranges(refs,parts))==[]
    changed=deepcopy(refs)
    changed[a[0]["id"]]["segments"][0]["start"]+=1
    with pytest.raises(ValueError,match="changed_proof"):
        list(notes.shared_ranges(changed,parts))

def test_same_sentence_different_ranges_export_only_selected_references():
    view,cards=sheet()
    book=view.book
    parent=book.evidence([(1,0,7),(2,0,2)])
    one=book.evidence([(1,0,3)])
    two=book.evidence([(2,0,2)])
    chosen=[dict(card,evidence=[(ref,"依据")]) for card,ref in zip(cards,(one,two),strict=True)]
    keys=[r["id"] for r in chosen]
    parts={ref["id"]:book.verify(ref) for ref in (one,two)}
    parents={rid:parent for rid in parts}
    text=notes.render(chosen,keys,parents=parents,fragments=parts)
    assert text.count("* 同一原句 · ")==1 and "## 引据重叠处" not in text
    assert parent["id"] not in text and all(p.text not in text for p in book.pages)
    with pytest.raises(ValueError,match="different_selection"):
        notes.render(chosen[:1],keys[:1],parents=parents)
    parents[one["id"]]=dict(parent,revision="changed")
    with pytest.raises(ValueError,match="foreign_parent"):
        notes.render(chosen,keys,parents=parents)
