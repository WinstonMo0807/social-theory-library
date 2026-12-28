from types import SimpleNamespace

import pytest

from catalog.services.research import held_readings as held


def fixture():
    def ref(uid,n,start=0,end=8):
        return dict(id=uid,segments=[dict(page_number=n,page_id=str(n),start=start,end=end)])
    def part(parent,ref):
        return dict(parent=parent,ref=ref,role="supports")
    def entry(uid,*uses):
        return dict(selected=uses,unit=dict(id=uid,question="问题",statement="机稿",scope="适用范围"))
    suspect,ordinary=ref("s",1),ref("c",2)
    other=part(ordinary,ref("b",2,0,4))
    entries=[entry("u",part(suspect,ref("x",1,0,2)),part(suspect,ref("y",1,6,8)),other),
             entry("v",other)]
    book=SimpleNamespace(source=dict(edition="e"),pages=[SimpleNamespace(checksum="h")]*2,
                         verify=lambda r:["原句"+r["id"]])
    view=SimpleNamespace(book=book,entries={e["unit"]["id"]:e for e in entries})
    records=[dict(entries=entries,context=[suspect,ordinary],coverage=[])]
    policy=dict(contexts=dict(s=dict(direct=["u"],context=["v"])),by_edition=dict(e=["s"]),
                disputed=dict(units={}),holds=["u"])
    pages={str(n):dict(number=n,page=str(n),state="columns" if n==1 else "no_signal",
                       checksum="h",rows=[[[0,3]]]) for n in (1,2)}
    return view,records,policy,pages


def test_one_quote_can_be_held_for_different_reasons():
    args=fixture()
    rows=list(held.reasons(*args,lambda:None))
    assert {uid:[why for _,_,why in uses] for uid,uses,_ in rows}=={
        "u":["area","sentence","companion"],"v":["context"]}
    cards=list(held.cards(*args,"原句s",lambda:None))
    assert len(cards)==2 and "输入语境，未用作引据" in cards[1]["evidence"][-1][-1]
    assert len(cards[0]["evidence"])==4 and not list(held.cards(*args,"3",lambda:None))
    assert list(held.cards(*args,"1",lambda:None))==cards
    assert list(held.cards(*args,"适用范围",lambda:None))==cards
    assert list(held.cards(*args,"#语境 1",lambda:None))==cards[1:]
    assert list(held.cards(*args,"#选段",lambda:None))==cards[:1]
    assert "共 1 份引用、1 份仅作输入" in cards[0]["evidence"][-1][-1]
    assert not list(held.cards(*args,"#原句",lambda:None))


def test_cursor_order_does_not_follow_set_iteration():
    args=fixture()
    args[0].entries=dict(reversed(args[0].entries.items()))
    args[1][0]["entries"].reverse()
    assert [uid for uid,_,_ in held.reasons(*args,lambda:None)]==["u","v"]


@pytest.mark.parametrize("change",["layout","exposure","withdrawal","parent","missing","role"])
def test_changed_input_suppresses_the_whole_response(change):
    view,records,policy,pages=fixture()
    if change=="layout":
        pages["1"]["state"]="no_signal"
    elif change=="exposure":
        policy["contexts"]["s"]["context"]=[]
    elif change=="withdrawal":
        policy["disputed"]["units"]["u"]=1
    elif change=="parent":
        records[0]["context"].pop()
    elif change=="missing":
        policy["by_edition"]["e"].append("foreign")
    else:
        policy["holds"].append("v")
    with pytest.raises(ValueError):
        list(held.cards(view,records,policy,pages,"",lambda:None))


def test_first_reading_alert_does_not_imply_the_excerpt_touches_a_column():
    view,records,policy,pages=fixture()
    pages["1"]["state"]="outside"
    records[0]["coverage"]=[dict(id="s",state="原文异常")]
    cards=list(held.cards(view,records,policy,pages,"问题",lambda:None))
    assert "初读异常提示" in cards[0]["evidence"][-1][-1]
    assert "所引原句" in cards[0]["kind"] and "仅输入语境" in cards[1]["kind"]
