import copy

import pytest

from catalog.services.retrieval.excerpt_windows import resolve
from catalog.services.retrieval.excerpt_readback import from_windows
from .test_academic_reading import volume


def locate(book, *parts):
    ref = book.evidence(parts)
    return dict(edition="e", asset="a", revision="rev", anchor="anchor-"+ref["id"],
                segments=ref["segments"])


def test_two_pages_overlap_and_rechunking_leave_the_reference_and_roles_unchanged():
    book = volume("甲乙🌿丁", "戊己庚")
    proof = book.evidence([(1, 1, 4), (2, 0, 2)])
    original = copy.deepcopy(proof)
    chunks = {"x":locate(book, (1, 0, 3)), "y":locate(book, (1, 2, 4), (2, 0, 1)),
              "z":locate(book, (2, 1, 3))}
    def view(*gone):
        return resolve(book, [proof, proof], chunks, generation="g", withdrawn=gone)
    combined = view()[proof["id"]]
    assert combined["state"] == "combined" and len(combined["dependencies"]) == 3
    assert view("y")[proof["id"]]["ranges"][0]["gaps"] == [(3, 4)]
    assert view(chunks["y"]["anchor"])[proof["id"]]["ranges"][1]["gaps"] == [(0, 1)]
    assert view("x", "y", "z")[proof["id"]]["state"] == "absent"
    for k in ["g", "w", "a", "e", "rev", "ed-v", "2", proof["id"]]:
        assert not view(k)
    assert view()[proof["id"]] == combined
    merged = {"new":locate(book, (1, 0, 4), (2, 0, 2))}
    replacement = resolve(book, [proof], merged, generation="new-generation")
    assert replacement[proof["id"]]["whole"] == ["new"]
    assert proof == original and book.verify(proof) == ["乙🌿丁", "戊己"]


def test_discontinuous_evidence_is_not_normalized_and_adjacent_ranges_do_not_leak():
    book = volume("甲 乙丙丁戊")
    whole = book.evidence([(1, 0, 3)])
    separate = book.evidence([(1, 0, 1), (1, 2, 3)])
    chunks = {"a1":locate(book, (1, 0, 1)), "a2":locate(book, (1, 2, 3)),
              "out":locate(book, (1, 3, 6))}
    result = resolve(book, [whole, separate], chunks, generation="g")
    a, b = result[whole["id"]], result[separate["id"]]
    assert a["state"] == "partial" and a["ranges"][0]["gaps"] == [(1, 2)]
    assert b["state"] == "combined" and set(b["dependencies"]) == {"a1","a2"}


def test_mismatched_authority_is_refused():
    book = volume("甲乙丙丁")
    original = book.evidence([(1, 0, 3)])
    loc = locate(book, (1, 0, 4))
    for name in ("revision", "edition", "asset"):
        with pytest.raises(ValueError):
            resolve(book, [original], {"x":dict(loc, **{name:"new"})}, generation="g")
    with pytest.raises(ValueError):
        resolve(book, [dict(original, revision="changed")], {"x":loc}, generation="g")
    loc["segments"][0]["content_hash"] = "changed"
    with pytest.raises(ValueError):
        resolve(book, [original], {"x":loc}, generation="g")


def test_adjacent_segments_in_one_window_and_a_partial_second_window():
    book = volume("甲乙丙丁")
    proof = book.evidence([(1, 0, 4)])
    chunks = {"first":locate(book, (1, 0, 2), (1, 2, 4)),
              "second":locate(book, (1, 0, 1), (1, 2, 4))}
    result = resolve(book, [proof], chunks, generation="g")
    assert result[proof["id"]]["whole"] == ["first"]
    without = resolve(book, [proof], chunks, generation="g", withdrawn=["first"])
    assert without[proof["id"]]["ranges"][0]["gaps"] == [(1, 2)]


@pytest.mark.parametrize("omitted", ["\n\n", "　 ", "\t", "，", " 乙", "不", "1", "\u200b"])
def test_window_readback_preserves_only_verified_spaces(omitted):
    book = volume("甲"+omitted+"丙", "丁")
    end = len(omitted)+2
    proof = book.evidence([(1, 0, end), (2, 0, 1)])
    refs = {"x":locate(book, (1, 0, 1)), "y":locate(book, (1, end-1, end), (2, 0, 1))}
    assert not from_windows(book, [proof], refs, generation="g", withdrawn=["x"])
    assert not from_windows(book, [proof], refs, generation="g", withdrawn=["2"])
    result = from_windows(book, [proof], refs, generation="g")
    if omitted.isspace():
        item = result[proof["id"]]
        assert item["segments"] == ("甲"+omitted+"丙", "丁")
        assert item["source_spaces"] == (("1", 1, end-1),)
        assert item["coverage"]["state"] == "partial"
    else:
        assert not result
