"""Independent, bounded controls for original coverage. No ranking labels or catalogue access."""
from pathlib import Path
from random import Random

import pytest


@pytest.fixture
def compare(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from scholar.exit_coverage import compare
    return compare


def location(*ranges, asset="a", revision="r", edition="e", proof=False):
    segments = [dict(page_number=p, start=a, end=b, content_hash="verified-upstream") for p,a,b in ranges]
    ref = dict(edition=edition, asset=asset, segments=segments)
    if proof:
        ref.update(rev=revision, revision="catalogue-stamp")
    else:
        ref.update(revision=revision)
    return ref


def test_companion_recovers_only_a_lost_part_and_keeps_the_hole(compare):
    refs = dict(early=location((1,3,10),(2,0,9)), late=location((2,4,16)),
                shown=location((1,5,11),(2,0,2)), alternate=location((2,12,15)))
    reading = [location((1,3,5),(2,5,7), proof=True),location((2,5,7), proof=True)]
    row = compare(refs, ["early","late"], ["shown","alternate","late"], ["shown"], reading)
    assert row["early_partial"] == row["late_absent"] == 1
    assert (row["before_points"], row["lost_points"], row["added_points"]) == (23,16,1)
    assert (row["early_points"], row["late_points"]) == (4,12)
    assert (row["early_recovered"], row["companion_points"], row["remaining_points"]) == (2,4,12)


def test_overlapping_windows_never_count_as_an_independent_whole(compare):
    refs = dict(orig=location((1,0,6)), copy=location((1,0,6)),
                left=location((1,0,4)), right=location((1,3,6)))
    for shown,label in ((["left","right"],"several"),(["copy"],"one")):
        row = compare(refs, ["orig"], shown, shown, [])
        assert row["early_"+label] == 1 and row["early_windows"] == 1
        assert row["lost_points"] == row["added_points"] == row["any_loss"] == 0
    # An unranked tail can come back into the final result.
    row = compare(refs, ["orig"], ["left"], ["orig"], [])
    assert row["skipped"] == row["bypass"] == row["returned"] == 1
    assert row["early_windows"] == row["lost_points"] == 0


@pytest.mark.parametrize("change", [dict(edition="translation"),dict(asset="replaced"),dict(revision="old")])
def test_different_witnesses_never_recover_an_exit(compare, change):
    ref = (1,0,7)
    refs = dict(original=location(ref), other=location(ref, **change))
    row = compare(refs, ["original"], ["other"], ["other"], [location(ref, proof=True, **change)])
    assert row["early_absent"] == 1 and row["remaining_points"] == row["added_points"] == 7
    assert row["companion_points"] == 0


def test_empty_and_corrupt_inputs(compare):
    assert compare({}, [], [], [], [])["any_loss"] == 0
    with pytest.raises(ValueError, match="unbound_rankings"):
        compare({}, ["unknown"], [], [], [])
    for bad in ((1,4,4),(True,0,2),(0,0,1),(1,False,2)):
        with pytest.raises(ValueError,match="invalid_source_interval"):
            compare({"a":location(bad)}, ["a"], [], [], [])
    with pytest.raises(ValueError,match="invalid_rankings"):
        compare({"a":location((1,0,5))}, ["a","a"], [], [], [])


def test_interval_counts_against_independent_codepoint_sets(compare):
    rng = Random(1197)
    for _ in range(200):
        refs,points = {},{}
        for i in range(15):
            page = rng.randint(1,3)
            start = rng.randint(0,9)
            end = rng.randint(start+1,16)
            refs[i] = location((page,start,end))
            points[i] = {(page,n) for n in range(start,end)}
        def pick():
            keys = rng.sample(range(15), rng.randint(0,10))
            return keys, set().union(*(points[i] for i in keys))
        before,a = pick()
        pool,b = pick()
        after,c = pick()
        extra,d = pick()
        result = compare(refs,before,pool,after,[dict(refs[i],rev="r") for i in extra])
        assert result["lost_points"] == len(a-c)
        assert result["added_points"] == len(c-a)
        assert result["early_points"] == len(a-c-b)
        assert result["late_points"] == len((a-c)&b)
        assert result["companion_points"] == len((a-c)&d)
        assert result["early_recovered"] == len((a-c-b)&d)
        assert result["remaining_points"] == len(a-c-d)
        assert result["early_windows"] == len(set(before)-set(pool)-set(after))
        assert result["late_windows"] == len((set(before)-set(after))&set(pool))
