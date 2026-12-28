from copy import deepcopy
import json

import pytest

from catalog.services.academic_reading import digest
from catalog.services.research import book_review, packet_layout, scan_layout
from .test_ordered_routes import inputs, guard


@pytest.fixture
def data():
    book, record, _, _, _ = inputs()
    visible = {entry["unit"]["id"] for entry in record["entries"]}
    review = book_review.EditionReview(book, [record], visible, guard)
    pages = {p.key:dict(page=p.key, number=p.number, checksum=p.checksum, state="geometry",
                        geometry="digest", rows=[]) for p in book.pages}
    return review, record, pages


def exercise(data, check=guard):
    review, record, pages = data
    archive = {}

    def new(prev=None, rule="rule"):
        return packet_layout.PacketChecks(rule, prev.pointers if prev else {}, archive.get,
            lambda uid,body:archive.setdefault(uid, deepcopy(body)))

    cold = new()
    result = cold.assess(review, [record], pages, check)
    assert result and result == scan_layout.risks(review, [record], pages, check)
    assert cold.counts == {"computed":1}
    return new, cold, archive, result


def test_cached_decisions_never_restore_private_text_or_copy_the_model_answer(data, monkeypatch):
    review, record, pages = data
    new, cold, archive, result = exercise(data)
    raw = json.dumps(archive, ensure_ascii=False)
    assert all(page.text not in raw for page in review.book.pages)
    assert all(entry["unit"]["statement"] not in raw for entry in record["entries"])
    assert "ref" not in raw and "context" not in raw
    monkeypatch.setattr(scan_layout, "risks", lambda *_:pytest.fail("recomputed"))
    warm = new(cold)
    assert warm.assess(review, [record], pages, guard) == result
    assert warm.counts == {"reused":1} and warm.pointers == cold.pointers


@pytest.mark.parametrize("changed", ["geometry","permissions","source","program","input"])
def test_changed_authority_recalculates_an_interpretation(data, changed):
    review, record, pages = data
    new, cold, _, _ = exercise(data)
    newer = new(cold, "other" if changed == "program" else "rule")
    if changed == "geometry":
        for p in pages.values():
            p.update(geometry="other", state="no_signal")
    if changed == "permissions":
        review.entries.pop(next(iter(review.entries)))
    if changed == "source":
        review.book.snapshot = "new"
    if changed == "input":
        record["coverage"][0]["state"] = "原文异常"
        record["id"] = digest({k:v for k,v in record.items() if k != "id"})
    actual = newer.assess(review, [record], pages, guard)
    assert actual == scan_layout.risks(review, [record], pages, guard)
    assert newer.counts == {"computed":1} and cold.pointers.keys().isdisjoint(newer.pointers)


@pytest.mark.parametrize("failure", ["bad_hash","swap","missing_page","changed_record","duplicate","stop"])
def test_refuse_unverified_cached_decision(data, failure):
    review, record, pages = data
    new, cold, archive, _ = exercise(data)
    records = [record]
    if failure == "bad_hash":
        next(iter(archive.values()))["risks"].clear()
    if failure == "swap":
        other = dict(packet="other", risks={})
        archive[digest(other)] = other
        cold.pointers[next(iter(cold.pointers))] = digest(other)
    if failure == "changed_record":
        record["coverage"][0]["state"] = "原文异常"
    if failure == "missing_page":
        pages.clear()
    if failure == "duplicate":
        records *= 2

    def check():
        if failure == "stop":
            raise InterruptedError

    with pytest.raises(InterruptedError if failure == "stop" else ValueError):
        new(cold).assess(review, records, pages, check)
