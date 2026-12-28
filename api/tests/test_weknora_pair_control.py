"""Crossed anchors estimate incidental matches, not relevance."""
from pathlib import Path

import pytest


@pytest.fixture
def compare(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from pair_control import compare_locations
    return compare_locations


def test_one_hit_per_topic_with_multiple_matching_overlaps(compare):
    targets = {"x":["a","b"],"y":["c"],"z":["d"]}
    windows = {"x":["a","b","c"],"y":[],"z":["a","b","d"]}
    result = compare(targets, windows, 4)
    assert result["assigned"] == 2 and result["off_diagonal"] == 2
    assert result["excess_percentage_points"] == 33.33
    assert result["mean_fraction"] == .5 and result["min_size"] == 0


def test_returning_everything_has_no_discrimination(compare):
    result = compare({"x":["a"],"y":["b"]},{"x":["a","b"],"y":["b","a"]},2)
    assert result["assigned"] == 2 and result["excess_percentage_points"] == 0


def test_reject_nonindependent_topics_and_missing_or_duplicate_hits(compare):
    targets = {"x":["a"],"y":["b"]}
    for t,w in [(dict(targets,y=["a"]),targets),(targets,{"x":[]}),
                (targets,dict(targets,x=["a","a"])),(targets,dict(targets,x=["c"]))]:
        with pytest.raises(ValueError):
            compare(t,w,2)
