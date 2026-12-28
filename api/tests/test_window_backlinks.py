import pytest

from catalog.services.retrieval.edition_proofs import Projection, compile_book
from catalog.services.retrieval.window_backlinks import ReadingWindows
from .test_academic_reading import volume, guard
from .test_edition_proofs import sample


def test_noncontiguous_repeated_words_and_split_page_keep_original_proof():
    book = volume("甲🌿"*50, "  乙。", "丙丁"*50)
    proof = book.evidence([(1, 15, 40), (1, 44, 69), (2, 0, 4), (3, 50, 81)])
    large, small = (ReadingWindows(book, n, guard) for n in (780, 32))
    before, after = large.route(proof), small.route(proof)
    assert before[1] == after[1] == proof["id"] and before[0] != after[0]
    assert (large.count, small.count) == (1, 7)
    assert small.reopen(proof, after) == large.reopen(proof, before) == book.verify(proof)
    with pytest.raises(ValueError, match="stale_route"):
        small.reopen(proof, before)
    one, two, *other = after[2]
    with pytest.raises(ValueError, match="stale_route"):
        small.reopen(proof, (*after[:2], (two, one, *other)))


def test_blank_gap_is_explicit_and_version_change_cannot_migrate_by_text():
    book = volume("甲", "  ", "乙")
    win = ReadingWindows(book, 40, guard)
    ref = book.evidence([(1, 0, 1), (3, 0, 1)])
    assert win.reopen(ref, win.route(ref)) == ["甲", "乙"]
    with pytest.raises(ValueError, match="source_not_in_plan"):
        win.route(book.evidence([(2, 0, 2)]))
    changed = volume("甲", "  ", "乙", rev="next")
    with pytest.raises(ValueError, match="evidence_changed"):
        ReadingWindows(changed, 40, guard).route(ref)


def test_backlinks_removed_on_anchor_loss_can_return_without_mutating_past():
    book, rows, plan, locs = sample()
    receipt = compile_book(book, plan, rows, guard)
    win = ReadingWindows(book, 32, guard)
    def mapped(off):
        return win.backlinks(Projection(receipt, rows, book, locs, guard, off), guard, guard)
    links, routes = mapped([])
    assert links and set(routes) == set(receipt["proofs"])
    assert {v[3] for group in links.values() for v in group} == set(routes)
    assert mapped(["a"]) == ({}, {})
    assert mapped([]) == (links, routes)


def test_changed_scope_during_read_denies_output():
    book, rows, plan, locs = sample()
    view = Projection(compile_book(book, plan, rows, guard), rows, book, locs, guard)
    checks = iter([True, False])
    def authorize():
        if not next(checks):
            raise PermissionError
    with pytest.raises(PermissionError):
        ReadingWindows(book, 32, guard).backlinks(view, guard, authorize)


def test_denied_before_opening_a_draft():
    book = volume("页内原句")
    with pytest.raises(ValueError, match="access_changed"):
        ReadingWindows(book, 32, guard).backlinks(None, guard, lambda: False)
