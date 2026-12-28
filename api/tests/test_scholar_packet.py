"""No corpus access or synthetic votes in the real queue."""
from copy import deepcopy
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def modules(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for sub in ("evals/weknora", "apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/sub))


def example():
    from d2_scholar_review import ARMS, masked
    ref = dict(edition="e", asset="file", revision="doc", checksum="checksum", anchor="same",
               segments=[dict(page_number=p, start=0, end=3, content_hash=str(p)) for p in (9,10)])
    row = dict(key="question", seal="sealed", arms={a:["one"] for a in ARMS}, refs={"one":ref})
    return row, masked(row,"sealed")


def test_preserve_assessment_without_unmasking():
    from scholar.desk_packet import attach
    row, template = example()
    original = deepcopy(template)
    card = attach(row, template, "sealed", {"e":"version"})
    assert template == original
    c, = card["candidates"]
    assert c == dict(original["candidates"][0], asset="file", checksum="checksum",
                     source_revision="version", segment_hashes=["9","10"])
    assert c["segments"] == [[9,0,3],[10,0,3]]
    assert set(card) == {"candidates","assessment","question","answerable"}
    assert card["assessment"] == original["assessment"] and card["answerable"] is None


@pytest.mark.parametrize("failure", ["binding", "leak", "missing", "grade", "scope", "empty", "checksum", "hash"])
def test_refuse_partial_or_altered(failure):
    from scholar.desk_packet import attach
    from d2_scholar_review import masked
    row, template = example()
    c = template["candidates"][0]
    if failure == "binding":
        c["id"] = "different"
    elif failure == "leak":
        c["arm"] = "A"
    elif failure == "missing":
        c["segments"].pop()
    elif failure == "grade":
        c["role"] = "direct"
    elif failure == "empty":
        row["refs"]["one"]["segments"][0]["end"] = 0
        template = masked(row,"sealed")
    elif failure == "checksum":
        row["refs"]["one"]["checksum"] = ""
    elif failure == "hash":
        row["refs"]["one"]["segments"][1]["content_hash"] = None
    with pytest.raises(ValueError):
        attach(row,template,"sealed",{} if failure=="scope" else {"e":"version"})


def test_work_counts_include_edition_duplicates_and_intermediate_losses():
    from scholar.diagnostics import ARMS, inspect, summarize, paired
    works = dict(a="X", b="X", c="Y", d="Z", e="U", f="V")
    row = dict(refs={ed:dict(edition=ed) for ed in works})
    arms = {k:list("ab") for k in ARMS}
    stages = {k:(list("abcde"),list("abd")) for k in ARMS}
    arms["D2"] = list("acdf")
    stages["D2"] = (list("abcdef"),list("acdf"))
    expected = ["X","Y","Z","V"]
    result = inspect(row,arms,stages,works,expected)
    assert result["A"]["losses"] == dict(found=1,absent=1,before_shortlist=1,after_shortlist=1)
    assert result["D2"]["losses"] == {"found":4}
    report = summarize([result])
    assert report["A"]["all20"] == 0 and report["A"]["any20"] == 1
    assert report["D2"]["all20"] == report["D2"]["pool"] == 1
    assert paired([result["A"]],[result["D2"]]) == {"gained":1}
    assert paired([result["D2"]],[result["A"]]) == {"lost":1}
    for invalid in ([], ["not-in-scope"]):
        with pytest.raises(ValueError):
            inspect(row,arms,stages,works,invalid)
    with pytest.raises(ValueError):
        paired([result["A"]],[])
