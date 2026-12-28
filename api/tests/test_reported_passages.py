from collections import Counter
from copy import deepcopy

import pytest

from catalog.services.retrieval import reported_passages as rp
from .test_academic_reading import guard, volume
from .test_continuous_reading import family


def compile_rows(book, *, names=("张三",)):
    entries = {i:dict(kind="person",target=i+1,term=name) for i,name in enumerate(names)}
    forms = rp.Names(entries)
    result,states = [],[]
    counts = Counter()
    for plan,run,rows in family(book):
        audit = rp.marks.audit(book,plan,run,guard)
        states.extend(rp.line_scopes(rows,audit))
        result.extend(rp.passages(book,plan,run,audit,forms,guard,counts))
    return result,states,counts


def test_orphan_opener_never_inherits_and_mutating_an_old_line_is_unnecessary():
    book=volume("他说：“缺了末尾。后文。又一段。出现“另一个说法。第二句。”结束。")
    _,_,rows=next(family(book))
    assert "quoted_before" in rows[-1].flags
    result,states,counts=compile_rows(book)
    assert not result and counts["pair_uncertain"]==1
    assert "unmatched_open" in states[0] and "ambiguous" in states[3]
    assert not any("entered" in s for s in states)
    assert "quoted_before" in rows[-1].flags and "leaves" not in states[-1]
    assert rp.risk_counts(rows,states)["old_unsubstantiated"]>0


def test_nesting_and_reaction_have_distinct_evidence_with_exact_physical_spans():
    book=volume("张三指出：“原话。受访者回答：‘仅限","于本村。’这才是问题。”，但是我不同意。")
    items,states,_=compile_rows(book)
    outer,inner=items
    assert "nested" in outer["flags"] and "entered" in states[1]
    assert book.verify(outer["frames"][0]["speaker"])==["张三"]
    assert book.verify(inner["frames"][0]["speaker"])==["受访者"]
    assert book.verify(outer["passage"])==["“原话。受访者回答：‘仅限","于本村。’这才是问题。”"]
    assert book.verify(inner["passage"])==["‘仅限","于本村。’"]
    qualifier, = [v for v in inner["signals"] if v["kind"]=="condition"]
    assert book.verify(qualifier["trigger"])==["仅限","于"]
    assert not any(v["kind"]=="following" for v in inner["signals"])
    reply, = [v for v in outer["signals"] if v["kind"]=="following"]
    assert book.verify(reply["clause"])==["但是我不同意。"]
    assert all(v["stance"]==v["voice"]=="未明" and not v["speaker_verified"] for v in items)


@pytest.mark.parametrize("text",["他没说：“不能。”","张三未曾指出：“不是。”","“所谓术语”。","张三喜欢“引号”。"])
def test_no_speech_from_coincidence_or_negated_predicate(text):
    assert not compile_rows(volume(text))[0]


def test_role_forms_and_english_boundaries():
    book=volume("公民对他说：“这只是个例。”\n“Second case,” she replied. Jones writes: “We don’t know.”")
    items,_,stats=compile_rows(book,names=("Jones",))
    assert stats["single_marks"]==1
    assert [r["frames"][0]["category"] for r in items]==["predicate_only","literal_role","person_form"]
    assert not items[0]["frames"][0]["speaker"]
    assert book.verify(items[1]["frames"][0]["speaker"])==["she"]
    assert book.verify(items[-1]["frames"][0]["speaker"])==["Jones"]


def test_ambiguous_spelling_and_both_ends_preserved():
    book=volume("张三说：“我不同意。”他回答。")
    items,_,_=compile_rows(book,names=("张三","张三"))
    row,=items
    assert "multiple_frames" in row["flags"] and "ambiguous_name" in row["flags"]
    assert book.verify(row["frames"][0]["speaker"])==["张三"]
    assert book.verify(row["frames"][1]["speaker"])==["他"]


def test_heading_and_blank_page_block_both_directions():
    start="张三说：“引文。"
    stop="跨过断点。”"
    for book in (volume(start,"",stop),
                 volume(start+stop,headings=[dict(page=1,start=len(start),order=0,id="second")])):
        rows,states,stats=compile_rows(book)
        assert stats["single_marks"]==2 and not rows
        assert not any("entered" in s for s in states)


def test_all_endpoints_triggers_and_roles_invalidate_only_dependent_blocks():
    book=volume("张三说：“引文。仅限于这一次。”我不同意。他说：“另外一句。”")
    rows,_,_=compile_rows(book)
    before=rp.graph(book,rows)
    assert len(before.nodes)==4 and not before.collection(kind="reading_lead")
    for row in rows:
        for _,ref in rp.evidence(row):
            after=rp.graph(book,rows,withdrawn=[ref["id"]])
            assert before.nodes.keys()-after.nodes.keys()==before.affected([ref["id"]])
            assert row["id"] not in after.nodes and len(after.nodes)==2
    forged=deepcopy(rows)
    forged[0]["speaker_verified"]=True
    forged[0]["id"]=rp.digest({k:v for k,v in forged[0].items() if k!="id"})
    with pytest.raises(ValueError,match="changed_report"):
        rp.graph(book,forged)
    with pytest.raises(ValueError,match="evidence_changed"):
        rp.graph(volume(book.pages[0].text,rev="other"),rows)
