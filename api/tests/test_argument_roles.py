from copy import deepcopy

import pytest

from catalog.services.retrieval import argument_roles as roles
from .test_academic_reading import volume,guard
from .test_attribution_scope import vocabulary
from .test_chapter_lookups import prepare

ar=roles.ar


def example(*texts, flags=()):
    book=volume("标题",*texts)
    ref=book.evidence([(i,0,len(v)) for i,v in enumerate(texts,2)])
    title=book.evidence([(1,0,2)])
    text="".join(texts)
    frames=[ar.frame(book,ref,p,flags) for p in ar.parse(text)]
    turns=[(t,ar.speech.parts(book,ref,t)) for t in ar.speech.turns(text,vocabulary(),flags)]
    return book,roles.project(book,ref,frames,turns,title)


@pytest.mark.parametrize("text,expected",[
    ("只有规则公开，代表才能监督决议。","qualifies"),
    ("僅當程序公開，選民才會信任議會。","qualifies"),
    ("这并非互惠，而是法定义务。","distinguishes"),
    ("Not commerce, but rather patronage.","distinguishes"),
    ("梁蕊指出，结论不成立。","reports"),
    ("她说：“讨论结束。”","reports"),
])
def test_literal_directions_not_propositions(text,expected):
    book,r=example(text,flags=["structure_review"])
    edge,=r.edges()
    assert edge["predicate"]==expected and edge["parents"]==[v["id"] for v in r.records[:2]]
    assert all(row["state"]=="machine_candidate" and row["voice"]=="未明"
               and not any(row[k] for k in ("speaker_verified","publication_eligible","retrieval_eligible"))
               for row in r.records)
    for i,row in enumerate(r.records[:2]):
        part=row["evidence"][0]["ref"]
        assert r.roles(book,part)[0][:2]==(edge,i)
        assert part["id"] in edge["refs"] and r.parent["id"] in edge["refs"]


@pytest.mark.parametrize("sentence",[
    "除非程序公开，否则结果无效。","只有少数人，才能和贡献却很大。",
    "只有两人，才三岁。","不只有规则公开，代表才能监督决议。",
    "难道这并非互惠，而是义务？","这不是互惠，而是例外，但也有争议。",
    "这并非互惠，而是义务，情况另论。","梁蕊从未说过规则已改。",
    "如果梁蕊说规则已改。","谢明说不要改动。","梁蕊说她回答规则已改。",
    "梁蕊反对限制。","她说：“不成立。”但我赞成。","她说：“不成立。",
    "We can only infer a possibility.","Not just exchange but assistance.",
    "这仅限于村内。","作者修正旧说。","除学校之外，尚有医院。"
])
def test_reject_denied_ambiguous_incomplete_or_single_sided(sentence):
    assert not example(sentence)[1].edges()


def test_both_sides_preserve_negation_and_occurrences_across_pages():
    book,r=example("这并非村落","秩序，而是家族秩序。")
    edge,=r.edges()
    left,right=[v["evidence"][0]["ref"] for v in r.records[:2]]
    assert book.verify(left)==["村落","秩序"]
    assert book.verify(right)==["家族秩序"]
    a,b=book.literal("秩序",guard)
    assert r.roles(book,a)==[(edge,0,left,right)]
    assert r.roles(book,b)==[(edge,1,right,left)]
    assert not r.roles(book,r.parent)
    with pytest.raises(ValueError):
        r.roles(book,book.evidence([(1,0,1)]))
    with pytest.raises(ValueError):
        r.roles(book,dict(a,id=b["id"]))


def test_report_is_not_inherited_by_another_speaker_or_book():
    book,r=example("梁蕊说：“这不是仪式，而是契约。”")
    assert [edge["predicate"] for edge in r.edges()]==["reports","distinguishes"]
    word,=book.literal("契约",guard)
    assert [i for e,i,*_ in r.roles(book,word)]==[1,1]
    for risk in ("nested","entered","ambiguous","image_gap","leaves"):
        assert not example("她说规则已改。",flags=[risk])[1].records
        assert not example("这并非互惠，而是义务。",flags=[risk])[1].records


def test_private_wiki_and_backlinks_preserve_unrelated_explanations_after_withdrawal():
    b,plan,atlas,queue=prepare(["第一节。只有程序公开，代表才能监督决议。这并非互惠，而是法定义务。"],
          [dict(id="h",page=1,order=1,start=0,length=3,kind="chapter")])
    forms=vocabulary()
    turns=ar.speech.build(b,plan,atlas,queue,forms,guard)
    table=ar.build(b,plan,atlas,queue,turns,forms,guard)
    pos=roles.Positions(b,atlas,turns,forms,table)
    readings=[pos.read(b.evidence(row[3])) for row in table["rows"]]
    a,c=[v.edges()[0] for v in readings]
    view=pos.notebook(readings)
    assert view.notes[a["id"]] in view.graph.affected([a["subject"]])
    assert a in view.graph.backlinks(a["target"])
    assert "qualifies" in view.markdown([*a["parents"],a["id"]])
    assert not view.graph.collection(kind="reading_lead")
    for uid in [a["id"],*a["parents"],a["provenance"]["source"],*a["refs"]]:
        after=pos.notebook(readings,withdrawn=[uid])
        assert a["id"] not in after.notes and c["id"] in after.notes
    for uid in [a["provenance"]["title"],b.source["rev"],b.pages[0].key]:
        assert not pos.notebook(readings,withdrawn=[uid]).graph.nodes
    assert view.notes==pos.notebook(readings).notes
    bad=deepcopy(table)
    bad["rows"][0][7]=[]
    with pytest.raises(ValueError):
        roles.Positions(b,atlas,turns,forms,bad).read(readings[0].parent)


def test_do_not_use_heading_or_missing_title_to_assert_relation():
    b,r=example("这并非互惠，而是义务。")
    f=[ar.frame(b,r.parent,d) for d in ar.parse("".join(b.verify(r.parent)))]
    for title in (None,b.evidence([(2,0,4)])):
        assert not roles.project(b,r.parent,f,[],title).records


def test_clues_stay_in_the_right_occurrence_even_across_pages():
    b,r=example("所谓社会", "组织，须另查社会组织的历史。")
    first,second=b.literal("社会组织",guard)
    marks=roles.nearby(b,r.parent,first)
    assert b.verify(marks["definition"])==["所谓"]
    assert "definition" not in roles.nearby(b,r.parent,second)
    assert not roles.nearby(b,r.parent,marks["definition"])
    assert not roles.bound_cues(b,r.parent,first,b.evidence([(2,0,2)]))
    assert not roles.bound_cues(b,r.parent,first,None)
    assert not r.edges()


@pytest.mark.parametrize("text",["所谓“家庭组织”。","所谓（家庭组织）。","所谓。家庭组织。"])
def test_cues_do_not_escape_punctuation(text):
    b,r=example(text)
    part,=b.literal("家庭组织",guard)
    assert "definition" not in roles.nearby(b,r.parent,part)


@pytest.mark.parametrize("text",["这不是只有互助，而是合作。","这不是仅仅互助，而是合作。",
                                 "他引用‘这并非互助，而是分工’。"])
def test_complement_or_quotation_not_converted_to_rejection(text):
    assert not example(text)[1].edges()
