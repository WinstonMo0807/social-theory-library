from pathlib import Path

import pytest
from tests.test_academic_reading import volume, guard


@pytest.fixture
def trace(monkeypatch):
    base=Path(__file__).resolve().parents[2]
    monkeypatch.syspath_prepend(str(base/"apps/stl-operations-macos"))
    import work_trace_desk
    return work_trace_desk


def test_evidence_never_combines_across_blank_pages_and_uses_real_offsets(trace):
    book=volume("材料甲乙丙", "丁戊己甲 乙丙丁戊己", "甲乙丙", "", "丁戊己")
    matches=list(trace.trace(book,"甲乙丙丁戊己",[],guard))
    assert [kind for kind,_ in matches]==["exact","spacing"]
    assert book.verify(matches[0][1])==["甲乙丙","丁戊己"]
    assert book.verify(matches[1][1])==["甲 乙丙丁戊己"]
    assert not list(trace.trace(book,"甲乙丙丁戊庚",[],guard))


def test_multiple_identical_occurrences_are_not_collapsed(trace):
    book=volume("aaaaaaa","", "aaaaaa"*22)
    matches=list(trace.trace(book,"aaaaaa",[],guard))
    assert len(matches)==129 and len({m["id"] for _,m in matches})==129
    assert [m["segments"][0]["start"] for _,m in matches[:2]]==[0,1]
    assert all("".join(book.verify(m))=="aaaaaa" for _,m in matches)


def test_never_treat_a_label_as_a_pdf_position(trace):
    book=volume("one","two","three")
    labels=trace.labels("第８—１０頁")
    assert labels==["8","10"] and trace.labels("pp. 8–8")==["8"]
    matches=list(trace.trace(book,"",labels,guard))
    assert [(k,p.number) for k,p in matches]==[("label",1),("label",3)]
    assert list(trace.trace(book,"",["1"],guard))==[]


@pytest.mark.parametrize("bad",["第十页","", "第1,2,3页"])
def test_dont_guess_unparsed_label(trace,bad):
    with pytest.raises(ValueError):
        trace.labels(bad)


def test_two_pages_with_the_same_label_are_distinct(trace):
    book=volume("first","second")
    from dataclasses import replace
    from catalog.services.academic_reading import Volume
    changed=Volume(book.source,[book.pages[0],replace(book.pages[1],label="8")],[])
    result=list(trace.trace(changed,"",["8"],guard))
    assert [p.number for _,p in result]==[1,2]


@pytest.mark.parametrize("changed",["actor","rev","scope","id","manifest"])
def test_reject_modified_origin_even_when_title_remains(trace,changed,monkeypatch):
    scope={"a":{"rev":"1"},"b":{"rev":"2"}}
    actor="staff"
    uid="x"
    stamp=trace.seal(actor,scope,uid)
    if changed=="actor":
        actor="another"
    elif changed=="rev":
        scope["a"]["rev"]="new"
    elif changed=="scope":
        scope.pop("b")
    elif changed=="manifest":
        monkeypatch.setattr(trace.desk,"WORK_MENTIONS","another")
    else:
        uid="y"
    assert stamp!=trace.seal(actor,scope,uid)


def test_every_hit_rebound_on_access_before_showing_text(trace,monkeypatch):
    book=volume("第一句与第二句。")
    kind,ref=next(trace.trace(book,"第一句与第二句",[],guard))
    def blocked(*args):
        raise PermissionError()
    monkeypatch.setattr(trace,"research_reference",blocked)
    with pytest.raises(PermissionError):
        trace.original(object(),book,ref,kind)


def test_typed_payload_available_to_desk_decoder(trace,monkeypatch):
    base=Path(__file__).resolve().parents[2]
    monkeypatch.syspath_prepend(str(base/"evals/weknora"))
    import d2_desk_decode
    code=d2_desk_decode.swift()
    assert code.count("struct WorkTraceSeed: Decodable")==1 and "let workTrace: WorkTraceSeed?" in code
    assert "struct WorkTrace: View" not in code
