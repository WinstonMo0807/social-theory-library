import pytest

from catalog.services.retrieval import edition_proofs as ep, report_backlinks as links
from catalog.services.retrieval.page_witness import PageProjection
from .test_academic_reading import volume, guard, digest
from .test_reported_passages import compile_rows
from .test_wording_passages import named


def pair(*pages):
    book = volume(*pages)
    book.source.update(access="registered", scope="s", text_hash="test")
    records, _, _ = compile_rows(book)
    assert records
    rows = [named(book)]
    info = dict(source=book.source, text_hash="test", expected=len(pages))
    parts, locs = [], {}
    for n, text in enumerate(pages, 1):
        anchor = f"a{n}"
        parts.append([str(n), n, 0, len(text), anchor, digest(text), "input"])
        span = dict(page_number=n, start=0, end=len(text), exact=text,
                    validation="verified_text", offset_unit="unicode_code_point")
        locs[anchor] = dict(anchor_id=anchor, work_id="w", edition_id="e", asset_id="a",
                            document_revision_id="rev", exact=text, segments=[span], content_hash=digest([text]))
    plan = dict(info=info, groups=[dict(id=digest([info, parts]), rows=parts)], source_complete=True)
    receipt = ep.compile_book(book, plan, rows, guard)
    def render(off):
        return PageProjection(receipt, rows, book, locs, guard, off)
    def join(*off, authorize=guard):
        return links.review_graph(book, render, records, guard, authorize, withdrawn=off)
    return book, records, join


def test_quote_with_missing_tail_and_independent_dependencies():
    book, records, join = pair("张三指出：“所谓‘家庭’只是分析的起点。", "不能据此解释所有情况。”")
    view = join()
    edge, = view.collection(kind="quotation_review")
    old, new = edge["parents"]
    assert edge["position"] == "inside" and not edge["complete_context"]
    assert edge["focus"] == "term" and edge["voice"] == "未明"
    assert not any(edge[k] for k in ("speaker_verified","retrieval_eligible","publication_eligible"))
    assert edge in view.backlinks(new) and edge in view.backlinks(old)
    for value in (records[0]["id"], new, records[0]["passage"]["id"], book.pages[1].key):
        held = join(value)
        assert not held.collection(kind="quotation_review")
        assert old in held.nodes and new not in held.nodes
    for value in ("a1", old):
        held = join(value)
        assert new in held.nodes and old not in held.nodes and edge["id"] not in held.nodes
    assert join().nodes == view.nodes
    assert not join("s").nodes and not join("rev").nodes


def test_surrounding_phrase_cannot_become_quoted_term():
    _, _, join = pair("所谓“家户”，张三说：“只有部分例子适用。”")
    edge, = join().collection(kind="quotation_review")
    assert edge["position"] == "outside_focus" and edge["roles"] == ["context"]
    assert edge["complete_context"]


def test_same_text_elsewhere_does_not_create_links():
    _, _, join = pair("所谓“家户”只供参考。另有文字。张三说：“家户。”")
    assert not join().collection(kind="quotation_review")


def test_authorization_change_or_revision_change():
    book, records, join = pair("张三指出：“所谓‘家庭’需要辨析。”")
    for values in ([False], [True, False]):
        it = iter(values)
        with pytest.raises(ValueError, match="access_changed"):
            join(authorize=lambda:next(it))
    records[0]["edition"] = "another"
    with pytest.raises(ValueError, match="changed_report"):
        join()


def test_no_stitching_over_an_uncovered_gap():
    assert not links._covers([("1",0,4),("1",6,12)], [("1",1,11)])
    assert links._covers([("1",0,4),("1",4,12)], [("1",1,11)])
    assert not links._covers([("1",0,4)], [("1",0,4),("2",0,1)])
