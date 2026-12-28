from copy import deepcopy

import pytest
from catalog.services.research import reading_passages as seq, book_review
from .test_reading_register import inputs


def example():
    args = inputs()
    book,_,part,records,fetch,check = args
    index = seq.register.collect(*args)
    atlas = fetch(fetch(part["queue"])["atlas"])
    visible = {e["unit"]["id"] for r in records for e in r["entries"]}
    def render(query="", hidden=(),disputed=()):
        view = book_review.EditionReview(book,records,visible-set(hidden),check)
        return list(seq.cards(view,part,index,atlas,disputed,query,check))
    return render,visible,index,part


def test_two_readings_of_one_line_remain_distinct():
    render,units,index,part = example()
    before = deepcopy((index,part))
    card, = render()
    assert len(units)==2 and "释义 1" in card["evidence"][0][1] and "释义 2" in card["evidence"][0][1]
    assert "机器拟问劳动分工" in card["text"] and "另一种研究问题" in card["text"]
    assert render("另一种研究问题")==[card] and not render("#仅初读")
    assert render("#已二读 家庭劳作")==[card]
    assert len([ref for ref,role in card["evidence"] if role.startswith("原句 ")])==1
    assert not render("无此文字")
    first, = render(hidden=units)
    assert first["id"]!=card["id"] and "释义 1" not in first["evidence"][0][1]
    assert "机器拟问" not in first["text"] and "无可用释义" in first["evidence"][0][1]
    mid = card["evidence"][0][0]["id"]
    with pytest.raises(ValueError,match="detached_interpretation"):
        render(disputed={mid})
    assert "待核图文" in render(hidden=units,disputed={mid})[0]["evidence"][0][1]
    assert before==(index,part)


def test_holes_streams_headings_and_disputes_break_the_display():
    def line(i,stream=0,run=0,state="已二读"):
        return [run,i,stream,str(i),[],"引述",[state],[]]
    rows = [line(i) for i in range(12)] + [line(12,state="仅初读"),line(13),line(14,1),
                                           line(15,1,1),line(18,1,1),line(19,1,1)]
    chunks = [[r[1] for r in chunk] for chunk in seq.segments(rows,{"10"})]
    assert chunks==[list(range(8)),[8,9],[10],[11],[13],[14],[15],[18,19]]


@pytest.mark.parametrize("fault",["revision","duplicate","link","role","omitted"])
def test_reject_outdated_register_or_detached_proof(fault):
    render,_,index,part = example()
    row, = [r for r in index["rows"] if r[7]]
    if fault=="revision":
        index["snapshot"]="draft"
    elif fault=="duplicate":
        index["rows"][1][3]=index["rows"][0][3]
    elif fault=="link":
        row[7][0][3]="other"
    elif fault=="role":
        row[7][1][1]="opposes"
    elif fault=="omitted":
        row[7].pop()
    with pytest.raises(ValueError):
        render()
