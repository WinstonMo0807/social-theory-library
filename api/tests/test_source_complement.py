from pathlib import Path

import pytest

from catalog.services.academic_reading import Volume
from catalog.services.research import unseen_sources as src
from .test_academic_reading import volume, guard, digest


@pytest.fixture
def scan(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for sub in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/sub))
    from scholar import source_complement
    return source_complement


def test_no_false_phrase_across_removed_section_and_no_loss_of_other_pages(scan):
    book = volume("因旧话", "新果", "  ", "因", "果")
    queries = dict(first="因果",second="因果",third="Absent")
    masks = scan.checked(book,dict(first=[[1,1,3,digest("旧话")],[2,0,1,digest("新")],
                                          [1,1,2,digest("旧")],[5,0,1,digest("果")]]))
    report = src.coverage("locked",book,queries,masks,guard)
    scan.confirm(book,report,masks,queries,src)
    assert report["counts"]["first"]["excluded"]==4
    assert report["counts"]["first"]["remaining"]==3
    assert report["lengths"]["blank_pages"]==1
    assert set(report["best"]["first"])=={"control"}
    assert set(report["best"]["third"])=={"control"}
    other=report["best"]["second"]
    assert set(other)=={"wording","control","boundary"}
    assert book.verify(other["boundary"]["source"])==["因","果"]
    assert report==src.coverage("locked",book,dict(reversed(list(queries.items()))),masks,guard)


def test_disjoint_union_and_fragment_coverage():
    spans=[(1,2,9),(2,0,8),(3,0,2)]
    masks={1:src.union([(1,4),(2,4),(5,6),(6,7)],10),2:[[3,4],[5,6]],3:[[0,1]]}
    assert list(src.uncovered(spans,masks))==[
        [(1,4,5)],[(1,7,9),(2,0,3)],[(2,4,5)],[(2,6,8)],[(3,1,2)]]
    for bits in range(256):
        covered=[(i,i+1) for i in range(8) if bits & (1<<i)]
        left=list(src.uncovered([(1,0,8)],{1:src.union(covered,8)}))
        actual=[i for piece in left for _,a,b in piece for i in range(a,b)]
        assert actual==[i for i in range(8) if not bits & (1<<i)]


@pytest.mark.parametrize("spans",[[[0,0,1]],[[True,0,1]],[[2,0,1]],[[1,True,2]],[[1,-1,2]],
                                  [[1,2,3]], [[1,1,1]]])
def test_invalid_coordinates_cannot_be_ignored(spans):
    with pytest.raises(ValueError):
        src.coverage("seed",volume("资料"),{"q":"资料"},{"q":spans},guard)


def test_reject_bad_scope_and_changed_hash(scan):
    book = volume("一页")
    with pytest.raises(ValueError,match="foreign_question"):
        src.coverage("x",book,{"q":"一页"},{"other":[]},guard)
    with pytest.raises(ValueError,match="bad_original"):
        scan.checked(book,{"q":[[1,0,1,digest("二")]]})
    with pytest.raises(ValueError,match="outside_revision"):
        scan.ranges([book.source],{"q":{"refs":{"n":dict(edition="e",revision="old",asset="a")}}})
    with pytest.raises(InterruptedError):
        src.coverage("x",book,{"q":"一页"},{},lambda:(_ for _ in ()).throw(InterruptedError()))


def test_scan_checks_overlap_even_if_a_cached_reference_is_literal(scan):
    book = volume("原本已召回")
    queries={"q":"原本"}
    record=src.coverage("x",book,queries,{},guard)
    with pytest.raises(ValueError,match="overlaps_previous"):
        scan.confirm(book,record,{"q":[[1,3,4]]},queries,src)
    with pytest.raises(ValueError,match="wrong_scan"):
        scan.confirm(volume("新文"),record,{},queries,src)
    record["best"]["q"]["wording"]["score"]+=1
    with pytest.raises(ValueError,match="bad_match"):
        scan.confirm(book,record,{},queries,src)


def test_one_blind_queue_across_languages_and_controls(scan):
    queries = {"q":"社会 Policy", "other":"找不到"}
    books = []
    scope = {}
    for i in range(6):
        original = volume("社 \n会","Ｐｏｌｉｃｙ",rev=f"rev-{i}")
        book = Volume(dict(original.source,work=str(i//2 if i<2 else i),edition=str(i),asset=f"a{i}"),
                        original.pages,[])
        scope[str(i)]="ed-v"
        books.append(src.coverage("frozen",book,queries,{},guard))
    packet,details = scan.prepare(queries,scope,books,src,"seal")
    assert (packet,details)==scan.prepare(queries,scope,list(reversed(books)),src,"seal")
    main = next(q["candidates"] for q in packet["items"] if q["question"]=="q")
    assert len(main)==len({c["page_source"]["work"] for c in main})==4
    assert {v["kind"] for v in details.values()}=={"wording","boundary","control"}
    assert all(v["score"]==2 for v in details.values() if v["kind"]!="control")
    assert all(not set(c)&{"paths","kind","role_hint","rank","score","arm","grade","text"} and
               not c["adjudicated"] and c["role"] is None for c in main)
    assert len(details)==5
    with pytest.raises(ValueError,match="different_source"):
        scan.prepare(queries,{},books,src,"seal")
    with pytest.raises(ValueError,match="no_controls"):
        scan.prepare(queries,scope,[],src,"seal")


def test_recovery_count_even_when_whole_source_is_masked(scan):
    book=volume("上卷", "下卷", " ", "未完")
    words=dict(first="上卷",second="下卷")
    mask=dict(first=[[1,0,2],[2,0,2],[4,0,2]],second=[[2,0,1]])
    report=src.coverage("x",book,words,mask,guard)
    scan.confirm(book,report,mask,words,src)
    assert report["best"]["first"]=={} and report["counts"]["first"]["excluded"]==6
    assert report["counts"]["second"]["remaining"]==5
    assert report["counts"]["second"]["excluded"]==1
    assert "wording" not in report["best"]["second"]


def test_header_barrier_and_no_score_from_hidden_middle(scan):
    book=volume("前半", "后半", headings=[dict(id="c",order=1,page=2,start=0)])
    record=src.coverage("id",book,{"q":"半后"},{},guard)
    assert record["counts"]["q"]["units"]==2
    assert set(record["best"]["q"])=={"control"}
    shifted=volume("前半","后半",rev="updated")
    with pytest.raises(ValueError,match="evidence_changed"):
        shifted.verify(record["best"]["q"]["control"]["source"])


def test_raw_proposal_must_not_disappear_when_documents_share_one_location(scan):
    book=volume("重点段落。另有一段。")
    ref=book.evidence([(1,0,4)])
    loc=dict(edition="e",revision="rev",asset="a",segments=ref["segments"])
    more=dict(loc,segments=book.evidence([(1,3,6)])["segments"])
    mapping=scan.ranges([book.source],{"q":{"refs":{"a":loc,"b":loc,"c":more}}})
    blocked=scan.checked(book,mapping["e"])
    record=src.coverage("x",book,{"q":"重点"},blocked,guard)
    assert record["counts"]["q"]["excluded"]==6
    assert book.verify(record["best"]["q"]["control"]["source"])==["有一段。"]
