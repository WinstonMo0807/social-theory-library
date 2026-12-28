from collections import defaultdict
from types import SimpleNamespace

import pytest

from catalog.services.research import sentence_uses as su
from .test_academic_reading import volume, guard, digest
from .test_attribution_scope import vocabulary


def review(text, works, split=0):
    book = volume(text[:split],text[split:]) if split else volume(text)
    def clip(word):
        pos = text.index(word)
        end = pos+len(word)
        if not split or end<=split:
            return book.evidence([[1,pos,end]])
        if pos>=split:
            return book.evidence([[2,pos-split,end-split]])
        return book.evidence([[1,pos,split],[2,0,end-split]])

    parent = clip(text)
    key = parent["id"]
    form = vocabulary()
    view = SimpleNamespace(book=book, entries={}, parents={}, lines={key:parent}, citations=defaultdict(list))
    for i,(word, role, voice) in enumerate(works):
        uid = str(i)
        unit = dict(id=uid,edition="e",statement="释义"+uid,question="拟问"+uid,scope="",suggested_voice=voice,
                    approval="unreviewed",speaker_verified=False,publication_eligible=False,
                    retrieval_eligible=False,revisit=[])
        ref = clip(word)
        view.entries[uid] = dict(unit=unit,selected=[dict(parent=parent,ref=ref,role=role)])
        view.parents[ref["id"]] = key
        view.citations[ref["id"]].append((uid,role))
    end = list(su.quotes.edge(parent,True))
    atlas = dict(snapshot=book.snapshot,edition="e",runs=[dict(start=[1,0],end=end)])
    rows = []
    ids = [su.speech.record_id(book,parent,t) for t in su.speech.turns(text,form)]
    if ids:
        coords = [[s["page_number"],s["start"],s["end"]] for s in parent["segments"]]
        rows.append([0,0,coords,key,[],ids])
    table = dict(snapshot=book.snapshot,lexicon=form.lexicon,atlas=digest(atlas),
                 version=su.speech.protocol(),rows=rows)
    return view,atlas,table,dict(table,version=su.quotes.VERSION,rows=[]),form,guard


def cards(args, query=""):
    return list(su.cards(args[0],su.groups(*args),query,guard))


def test_same_line_and_same_position_mean_different_things():
    a = review("突然停工，报酬也变了。",[("突然停工","supports","作者"),("报酬","qualifies","行动者")])
    group, = su.groups(*a)
    assert group["flags"]==["shared"]
    assert not cards(a,"#归属不同") and not cards(a,"#作用不同")
    b = review("突然停工，报酬也变了。",[("突然停工","supports","作者"),("突然停工","qualifies","行动者")])
    card, = cards(b,"#作用不同 报酬")
    assert card == cards(b,"#归属不同 拟问1")[0] and "不能默认是作者本人" in card["text"]
    assert card["id"] == group["id"] and "稿 1 作依据，稿 2 作限定" in card["text"]
    assert "稿 2" not in cards(a,"#共用")[0]["text"].split("选段〔")[1]
    assert not cards(b,"#归属不同 不存在")
    del b[0].entries["1"]
    assert not cards(b)


def test_reporter_hearer_and_reply_stay_apart_across_pages():
    line = "梁蕊对梁瑾说：“同业团体不必然团结。”，但梁瑾反驳了这点。"
    a = review(line,[("同业团体","supports","作者"),("这点","opposes","他人"),("对梁瑾","illustrates","未明")],1)
    row, = su.groups(*a)
    assert row["clips"][0]["routes"]==["inside","elsewhere"]
    assert row["clips"][1]["routes"]==["elsewhere","inside"]
    assert row["clips"][2]["routes"]==["elsewhere","elsewhere"]
    card, = cards(a,"#回应")
    assert not cards(a,"#跨界")
    assert "回应不必然是反对" in card["text"] and "可能听者" in card["text"]
    assert any(a[0].book.verify(ref)==["梁","蕊"] for ref,_ in card["evidence"])
    assert len({r["id"] for r,_ in card["evidence"]}) == len(card["evidence"])


def test_denial_and_not_adopting_a_claim():
    a = review("梁蕊不曾主张社区必然衰落。",[("主张社区","supports","作者")])
    b = review("梁蕊主张社区并不必然衰落。",[("社区","supports","作者")])
    assert "发言行为被否定" in cards(a,"#跨界")[0]["text"]
    content = cards(b,"#发言")[0]["text"]
    assert "内容中的否定" in content and "发言行为被否定" not in content
    assert not cards(b,"#跨界")


def test_cross_quote_alert_is_a_location_only():
    a = review("“第一种。第二种。”",[("第二种","supports","未明")])
    assert not cards(a)
    ref, = a[0].lines.values()
    row = dict(start=[1,0],stop=a[1]["runs"][0]["end"],passage=ref["id"],run=0)
    a[3]["rows"] = [row]
    card, = cards(a,"#跨句")
    assert "勿把整句归给同一人" in card["text"] and "可能主语" not in card["text"]
    row["passage"] = "gone"
    with pytest.raises(ValueError,match="wrong_pair"):
        cards(a)


@pytest.mark.parametrize("bad",["binding","approved","voice","dictionary","stale","frames","replica","excerpt"])
def test_changed_source_or_promoted_claim_fails_closed(bad):
    a = review("梁蕊主张每个团体各有规则。",[("每个团体","supports","未明")])
    view,_,table,continued,_,_ = a
    unit = view.entries["0"]["unit"]
    if bad=="binding":
        view.citations.clear()
    if bad=="approved":
        unit["approval"] = "approved"
    if bad=="voice":
        unit["speaker_verified"] = True
    if bad=="dictionary":
        table["lexicon"] = "old"
    if bad=="stale":
        continued["snapshot"] = "other"
    if bad=="frames":
        table["rows"][0][-1] = ["changed"]
    if bad=="replica":
        table["rows"] *= 2
    if bad=="excerpt":
        view.entries["0"]["selected"][0]["ref"]["segments"][0]["end"] -= 1
    with pytest.raises(ValueError):
        cards(a)
