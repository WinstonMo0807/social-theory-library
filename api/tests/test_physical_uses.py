from pathlib import Path

import pytest

from .test_academic_reading import volume


@pytest.mark.parametrize("case", ["correct", "gap", "page", "wrong_layer", "wrong_parent", "length", "outside"])
def test_subrange_inherits_only_its_actual_segments(monkeypatch, case):
    root = Path(__file__).resolve().parents[2]
    for path in ("evals/weknora", "apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/path))
    from books.physical_uses import trace
    book = volume("line line", "word words")
    parent = book.evidence([(1, 5, 9), (2, 0, 10)])
    ref = book.evidence([(1, 6, 9), (2, 1, 8)])
    rows = [dict(ref=parent["id"], snapshot=book.snapshot, page_id=str(i+1), part=i, state=s)
            for i, s in enumerate(("ambiguous", "no_text_layer"))]
    fallback = {"0":dict(rows[0], state="text"),
                "1":dict(rows[1], source="ocr", state="block_hint", character_positions=False,
                         blocks=[dict(id="a", span=[0, 4]), dict(id="b", span=[5, 10])])}
    corrected = {"0":dict(rows[0], state="exact_after_margins", boxes=[[0, 0, 1, 1]], start=50, end=54)}
    if case == "correct":
        assert trace(book, ref, parent, rows, fallback, corrected) == [
            [0, "layer", [51, 54]], [1, "scan", ["a", "b"]]]
        only = book.evidence([(2, 5, 9)])
        assert trace(book, only, parent, rows, fallback, corrected) == [[1, "scan", ["b"]]]
        return
    if case == "gap":
        fallback["1"]["blocks"][1]["span"][0] += 1
    elif case == "page":
        fallback["1"]["page_id"] = "1"
    elif case == "wrong_layer":
        corrected["0"]["snapshot"] = "new"
    elif case == "wrong_parent":
        corrected["0"]["ref"] = ref["id"]
    elif case == "length":
        corrected["0"]["end"] += 1
    else:
        ref = book.evidence([(1, 0, 4)])
    with pytest.raises(ValueError):
        trace(book, ref, parent, rows, fallback, corrected)
