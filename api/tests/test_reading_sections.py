from copy import deepcopy

import pytest

from catalog.services.research import reading_sections as rs
from .test_academic_reading import guard, volume
from .test_reading_terms import edition, terms


def assess(book, *spans, voice="作者"):
    unit = dict(voice="未明", suggested_voice=voice, speaker_verified=False,
                retrieval_eligible=False, publication_eligible=False)
    evidence = [dict(role="supports", ref=book.evidence([span])) for span in spans]
    return rs.Sections(book, guard).assess(dict(unit=unit,selected=evidence))


@pytest.mark.parametrize("title,role", [
    ("《某学术丛书》总序","series"), ("“读书丛书”总序","series"),
    ("譯者序","translator"), ("译者说明","translator"), ("译后记","translator"),
    ("Translator’s Preface","translator"), ("编者前言","editor"), ("序 布·某某","named"),
    ("著者前言","signed"), ("自序","signed"), ("1978年再版前言","preface"),
    ("第一章 前言","boundary"), ("第一部分 概念","boundary"), ("Chapter IX","boundary"),
    ("名师点评","comment"), ("图书在版编目（CIP）数据","imprint"),
    ("导读这篇文章可以看到",""), ("参阅本书附录",""), ("序列与过程",""),
    ("第一章讨论的是谁？",""), ("乡村社会的秩序",""),
])
def test_titles_are_not_substrings(title, role):
    assert rs.classify(title) == (role or None)


def test_split_title_and_two_roles_are_not_an_inferred_byline():
    book = volume("译\n后记\n\n各处的称谓。", "译后记\n\n文字。", "自序\n\n原来的问题。")
    a = assess(book,(2,5,7))
    assert not a["mixed"] and a["roles"] == ["translator"] and a["review_owner"]
    assert book.verify(a["anchors"][0][1]) == ["译\n后记"]
    pair = assess(book,(2,5,7),(3,4,6))
    assert pair["mixed"] and pair["roles"] == ["signed","translator"]
    assert not pair["speaker_verified"] and not pair["publication_eligible"] and not pair["retrieval_eligible"]
    assert not assess(book,(3,4,6))["review_owner"]


def test_signature_does_not_cross_into_another_text():
    book = volume("《研究丛书》总序\n\n论述。", "结尾。\n\n王某某\n2 0 0 4 年 8 月于北京\n其他说明。",
                  "导读\n甲·乙（J. B.）\n文本", "第一章 前言\n\n本章提出的问题。")
    signed = assess(book, (1,10,12))
    assert [x for x,_ in signed["anchors"]] == ["相邻篇题","篇末疑似落款"]
    assert book.verify(signed["anchors"][1][1])[0].startswith("王某某")
    at = book.pages[1].text.index("其他")
    assert assess(book,(2,at,at+2)) is None
    intro = assess(book,(3,0,2))
    assert intro["roles"] == ["guide"] and book.verify(intro["anchors"][1][1]) == ["甲·乙（J. B.）"]
    assert assess(book,(4,9,12)) is None
    crossed = assess(book,(3,0,2),(4,9,12))
    assert crossed["mixed"] and crossed["review_owner"]


def test_contents_page_is_not_the_foreword_it_lists():
    book = volume("序 甲·乙\n第一章 前言\n第二章 观察", "序 甲·乙\n本文题目", "第一章 前言\n要点")
    assert assess(book,(1,0,2))["navigation"]
    assert assess(book,(2,0,2))["roles"] == ["named"]
    assert assess(book,(3,2,4)) is None


@pytest.mark.parametrize("line", ["第二章已经说过，下面另谈一事。", "第二章是讨论社会关系的", "第二章的要点"])
def test_previous_chapter_mentioned_at_the_start_is_not_an_index(line):
    book = volume("导读", "第三章 观察\n"+line+"\n本章论述", "继续论述。")
    assert assess(book,(2,1,3)) is None and assess(book,(3,0,2)) is None


def test_recurring_bilingual_margin_retains_original_title_offsets():
    top = "。社会科学研究资料。\nSHEHUI KEXUE YANJIU ZILIAO\n"
    book = volume("自序", top+"目录\n本章", top+"若干页码", top+"第一章 论述\n作者自述。")
    info = assess(book,(3,len(top),len(top)+3))
    assert info["navigation"] and book.verify(info["anchors"][0][1]) == ["目录"]
    assert info["anchors"][0][1]["segments"][0]["start"] == len(top)
    assert assess(book,(4,len(top)+4,len(top)+6)) is None
    assert rs.marker(book.pages[1]) is None


def test_numbered_list_requires_distinct_adjacent_titles():
    book = volume("第一章 分工\n第二章 组织\n第三章 交换", "第四章 实践\n第三章 分工\n第三章 分工")
    assert assess(book,(1,0,2))["navigation"]
    assert assess(book,(2,0,2)) is None


def test_exclude_non_support_and_reject_detached_or_stale_ref():
    book = volume("导读\n作者", "第一章 标题\n正文")
    marks = rs.Sections(book,guard)
    unit = dict(voice="未明",speaker_verified=False,publication_eligible=False,
                retrieval_eligible=False,suggested_voice="作者")
    entry = dict(unit=unit,selected=[dict(role="opposes",ref=book.evidence([(1,0,2)])),
                                   dict(role="supports",ref=book.evidence([(2,7,9)]))])
    assert marks.assess(entry) is None
    unit["speaker_verified"] = True
    with pytest.raises(ValueError,match="not_draft"):
        marks.assess(entry)
    unit["speaker_verified"] = False
    entry["selected"][1]["ref"]["rev"] = "stale"
    with pytest.raises(ValueError,match="evidence_changed"):
        marks.assess(entry)


def test_case_is_single_searchable_card_with_stable_anchors_and_no_claim_of_authorship():
    view, records, *_ = edition(terms(), "b", "导读\n甲·乙\n共同责任分配。", "共同责任分配")
    # The retrieval fixture omits the machine voice. Bind it as the real compiler does.
    packet, = records
    unit = packet["entries"][0]["unit"]
    unit.pop("id")
    unit["suggested_voice"] = "作者"
    uid = unit["id"] = rs.digest(unit)
    packet.pop("id")
    packet["id"] = rs.digest(packet)
    view = rs.ra.book_review.EditionReview(view.book,records,{uid},guard)
    old = deepcopy(records)
    contexts = rs.analyze(view, guard)
    row = dict(reasons=[],hold=False,clauses=[])
    def cards(q):
        return list(rs.cards(view, {uid:row}, contexts, q, guard))
    first, = cards("甲·乙")
    assert first == cards("导读")[0] and "不能确认本句归属" in first["text"]
    assert len([r for r,label in first["evidence"] if label.startswith("篇章〔")]) == 2
    assert not cards("其他署名")
    row.update(reasons=["reported"])
    card, = cards("初读引述")
    assert card["id"] != first["id"] and card["kind"].startswith("导读")
    assert old == records
    contexts[uid]["anchors"][0][1]["rev"] = "other"
    with pytest.raises(ValueError, match="evidence_changed"):
        cards("")
    contexts[uid]["snapshot"] = "different"
    with pytest.raises(ValueError, match="stale_section"):
        cards("")
