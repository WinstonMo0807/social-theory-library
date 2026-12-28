from pathlib import Path

import pytest

from .test_academic_reading import volume


@pytest.fixture
def body(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for folder in ("evals/weknora", "apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/folder))
    from books import body_priority
    return body_priority


def group(i, kind="chapter", stage="second", **fields):
    return dict(dict(root=i, kind=kind, stage=stage, first=10, lines=10, second=0), **fields)


def test_late_first_read_or_running_header_cannot_displace_opening(body):
    runs = [dict(kind="chapter",start=[n,0]) for n in (7, 26, 52, 107, 108, 126)]
    rows = [group(i, second=1 if i in (0,2) else 0) for i in range(5)]
    rows.append(group(5, stage="first", first=4))
    chapters = [((108,0),"first","glyph"), ((126,0),"second","glyph")]
    chosen = body.pick(rows,runs,chapters)
    assert chosen["root"] == 4 and chosen["opening"] == "first" and chosen["exact_start"]
    assert body.pick(rows[:4],runs,chapters) is None
    assert body.pick([group(4,stage="review")],runs,chapters) is None
    with pytest.raises(ValueError,match="duplicate_opening"):
        body.pick(rows,runs,chapters*2)


def test_scan_start_is_only_a_hint_for_the_same_page(body):
    run = dict(kind="provisional", start=[30, 21])
    row = group(0, "provisional", issues=["structure_review"])
    for pos, kind in [((30,22),"block"), ((29,10),"block"), ((30,10),"glyph")]:
        assert body.pick([row],[run],[(pos,"candidate",kind)]) is None
    result = body.pick([row],[run],[((30,3),"hint","block")])
    assert result["exact_start"] is False and result["issues"] == row["issues"]


def test_bound_and_unbound_title_and_mismatched_revision(body):
    book = volume("导读","第一章 前言")
    before = book.evidence([(1,0,2)])
    title = book.evidence([(2,0,6)])
    data = [dict(anchor=before, match="literal",page=1),
            dict(anchor=title, match="literal",block="whole",point="same",page=2)]
    sample = dict(state="margins", point="same", page=2, ref=title["id"])
    assert body.starts(book,data,{"1":sample}) == [((2,0),title["id"],"glyph")]
    assert not body.starts(book,data,{"1":dict(sample,point="different")})
    assert body.starts(book,data,{"1":dict(state="scan")})[0][-1] == "block"
    with pytest.raises(ValueError,match="different_title"):
        body.starts(book,data,{"1":dict(sample,ref=before["id"])})
    with pytest.raises(ValueError,match="evidence_changed"):
        body.starts(volume("导读","第一章 正文"),data,{"1":sample})
