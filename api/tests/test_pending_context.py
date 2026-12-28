from copy import deepcopy

import pytest

from catalog.services.research import pending_context as pc
from .test_pending_readings import menu
from .test_ordered_compilation import setup, answer, guard, oc, volume, family, digest


def hold():
    book, rows, packet, thesis = setup()
    item = dict(thesis, 释义="部分村落没有档案", 依据=[], 限定=["1"], 举例=[])
    reply = answer(oc.request(book,rows,0,1,"m"), dict(判断=[item],待查=""))
    record = oc.bind(book,rows,packet,0,1,"m",reply)
    assert record["holds"] == [[0, "missing_basis"]]
    _, parts = oc.clauses.sections(book, rows[:1])
    return book, record, reply["reply"], rows[:1], parts


def test_same_words_across_pages_remain_unassigned_and_preserve_card(menu):
    args = hold()
    book, record, raw, rows, parts = args
    source = deepcopy(record)
    card = menu.pending_card(*args, "", disputed=set())
    assert "后文有相同字句" in card["text"]
    assert "发言归属待核" in card["text"] and "限定　1" in card["text"]
    proof, = [r for r, label in card["evidence"] if "释义有相同字句" in label]
    assert book.verify(proof) == ["部分村落没","有档案"]
    assert record == source and not record["entries"]
    assert card == menu.pending_card(*args,"后文有相同字句",disputed=set())
    for mask in (None, {rows[0].proof["id"]}, {record["context"][-1]["id"]}):
        blocked = menu.pending_card(*args,"",disputed=mask)
        assert blocked["id"] == card["id"] and "暂不提供同文提示" in blocked["text"]
        assert all("后文" not in label for _,label in blocked["evidence"])
        assert menu.pending_card(*args,"后文有相同字句",disputed=mask) is None


def test_only_the_visible_hundred_characters_can_match():
    before = "甲乙丙丁戊己" + "前"*120 + "。"
    after = "后"*120 + "甲乙丙丁戊己。"
    book = volume(before, "当前句子。", after)
    rows = next(family(book, width=780))[2]
    assert len(rows) == 3
    row = dict(source=dict(edition=book.source["edition"]), coverage=[dict(id=rows[1].proof["id"])],
               context=[r.proof for r in rows])
    row["id"] = digest(row)
    slots = list(pc.visible(book, row, rows[1:2]))
    assert [(k,"".join(book.verify(p))) for k,p in slots] == [
        ("before",before[-100:]), ("body","当前句子。"), ("after",after[:100])]
    assert not list(pc.overlap(book, slots, "甲乙丙丁戊己"))
    row["context"] = row["context"][:1] + row["context"][2:]
    row.pop("id")
    row["id"] = digest(row)
    with pytest.raises(ValueError, match="unbound_context"):
        list(pc.visible(book, row, rows[1:2]))


def test_identical_phrases_return_the_sentence_without_arbitrary_position():
    book = volume("原文相同的说法，原文相同的说法。")
    ref = next(family(book))[2][0].proof
    assert list(pc.overlap(book, [("body",ref)], "原文相同的说法")) == [("body",ref,True)]
    for text in ("另有说法","原文相同","！！，，。。？？"):
        assert not list(pc.overlap(book,[("body",ref)],text))


def test_one_clause_cannot_silently_become_another_role(menu):
    from .test_repeat_review import sample
    book, record, packet, rows, model, reply = sample("other")
    _, parts = oc.clauses.sections(book,rows)
    card = menu.pending_card(book,record,reply["reply"],rows,parts,"",disputed=set())
    assert "同时列为依据和限定" in card["text"] and not record["entries"]


def test_neighbour_filter_keeps_visible_machine_readings_and_original_support_separate():
    from catalog.services.research.book_review import EditionReview
    book, rows, packet, item = setup()
    other = dict(item, 释义="部分村落没有档案", 举例=[])
    original = dict(item, 释义="只有档案齐备才能比较收入。部分村落没有档案", 举例=[])
    reply = answer(oc.request(book,rows,0,1,"m"), dict(判断=[other,original],待查=""))
    record = oc.bind(book,rows,packet,0,1,"m",reply)
    u,v = [e["unit"]["id"] for e in record["entries"]]
    prior = deepcopy(record)

    def read(visible, term="", masked=()):
        view = EditionReview(book,[record],visible,lambda:None)
        return list(pc.cards(view,[record],term,masked,lambda:None))

    card, = read([u,v])
    assert card["kind"] == "邻句同文 · 1 份机稿待核"
    assert original["释义"] not in card["text"] and "发言者待核" in card["text"]
    assert read([u],"村落") == [card] and not read([v]) and not read([u],"别处")
    assert not read([u],masked=[record["context"][-1]["id"]])
    assert not read([u],masked=[record["context"][0]["id"]])
    with pytest.raises(ValueError, match="missing_disputes"):
        read([u],masked=None)
    assert any("后文" in label and book.verify(p)==["部分村落没","有档案。"] for p,label in card["evidence"])
    assert record==prior and other["依据"]==["2"]


def test_search_does_not_match_an_unshown_neighbour():
    from catalog.services.research.book_review import EditionReview
    book, rows, packet, item = setup()
    one = dict(item, 释义="只有档案齐备", 问题="什么条件？", 范围="", 依据=["1"],限定=[],举例=[])
    response = answer(oc.request(book,rows,1,2,"m"), dict(判断=[one],待查=""))
    rec = oc.bind(book,rows,packet,1,2,"m",response)
    uid = rec["entries"][0]["unit"]["id"]
    view = EditionReview(book,[rec],[uid],lambda:None)
    assert len(list(pc.cards(view,[rec],"只有档案",(),lambda:None)))==1
    assert not list(pc.cards(view,[rec],"人口外流",(),lambda:None))
