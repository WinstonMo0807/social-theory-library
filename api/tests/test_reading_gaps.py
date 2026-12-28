from dataclasses import replace

from catalog.services.academic_reading import digest
from catalog.services.research import reading_gaps as gaps
from .test_ordered_compilation import setup,bind


def render(book,r,query="",skip=()):
    visible = {e["unit"]["id"] for e in r["entries"]}-set(skip)
    check = lambda: None
    view = gaps.br.EditionReview(book,[r],visible,check)
    return list(gaps.cards(view,[r],query,check))


def test_packet_without_drafts_still_reopens():
    b,rows,p,item = setup()
    r = bind(b,rows,p)
    block, = render(b,r)
    assert "3 句未选用" in block["kind"]
    assert len(block["evidence"])==3
    assert render(b,r,"村落没有")[0]["id"]==block["id"]
    assert not render(b,r,"另一本书")


def test_anomaly_selected_by_multiple_interpretations():
    b,rows,p,item = setup()
    edited = replace(p,roles=tuple((uid,"原文异常" if not k else label) for k,(uid,label) in enumerate(p.roles)))
    r = bind(b,rows,edited,item,dict(item,释义="另一判断",限定=[],举例=[]))
    block, = render(b,r)
    assert "2 份释义选用" in block["evidence"][0][1]
    assert all(e["unit"]["statement"] in block["text"] for e in r["entries"])
    assert not render(b,r,skip=[r["entries"][0]["unit"]["id"]])
    # Avoid changing previously published ids or mutating original proofs.
    proof = r["context"][0]
    card = dict(id=digest("card"),evidence=[(proof,"共引原文")],text="原始说明")
    flagged, = gaps.caution([card],[r])
    assert flagged["id"]==card["id"] and "异常" in flagged["text"]
    assert "异常" in flagged["evidence"][0][1] and card["evidence"]==[(proof,"共引原文")]


def test_no_basis_is_not_treated_as_a_valid_interpretation():
    b,rows,p,item = setup()
    r = bind(b,rows,p,dict(item,依据=[]))
    card, = render(b,r)
    assert "缺少直接依据" in card["text"] and item["释义"] not in card["text"]


def unselected(b,r,term="",hidden=(),disputed=()):
    visible = {e["unit"]["id"] for e in r["entries"]}-set(hidden)
    check = lambda:None
    view = gaps.br.EditionReview(b,[r],visible,check)
    return list(gaps.unselected(view,[r],term,disputed,check))


def test_omitted_scope_reopens_without_a_draft_and_cannot_attribute_it():
    b,rows,p,item = setup()
    r = bind(b,rows,p)
    block, = unselected(b,r)
    cue, parent = (ref for ref,label in block["evidence"])
    assert "".join(b.verify(cue))=="只有档案齐备"
    assert parent==rows[0].proof
    assert "没有可核的工作稿" in block["text"] and item["释义"] not in str(block)
    assert unselected(b,r,"比较收入")==[block]
    assert not unselected(b,r,"人口外流")
    for ref in (cue,parent,rows[1].proof):
        assert not unselected(b,r,disputed=[ref["id"]])


def test_scope_gap_is_not_hidden_by_use_elsewhere_in_sentence():
    b,rows,p,item = setup()
    r = bind(b,rows,p,dict(item,限定=[]))
    block, = unselected(b,r)
    assert "只选了同句别处" in block["text"]
    assert not unselected(b,r,hidden=[r["entries"][0]["unit"]["id"]])
    assert not unselected(b,bind(b,rows,p,item))
    other = bind(b,rows,p,dict(item,依据=["3"],限定=[],举例=[]))
    unused, = unselected(b,other)
    assert "这句未被选用" in unused["text"]


def test_two_drafts_do_not_jointly_cover_a_cue(monkeypatch):
    from catalog.services.research import scope_evidence as se
    b,rows,p,item = setup()
    monkeypatch.setattr(se,"wording",lambda text: [("condition",0,10,False)] if "只有" in text else [])
    r = bind(b,rows,p,dict(item,限定=[]),dict(item,依据=["1"],限定=[]))
    card, = unselected(b,r)
    assert "没有一份稿件完整选中" in card["text"]
    assert not unselected(b,bind(b,rows,p,item))
