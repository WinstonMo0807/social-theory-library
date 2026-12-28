"""No model or private test material required."""
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def study(monkeypatch):
    project = Path(__file__).resolve().parents[2]
    for sub in ("evals/weknora", "apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(project / sub))
    from scholar import theory_replication
    return theory_replication


def test_no_previous_study_or_guard_mutated_on_interruption(study):
    s = study.paired
    before = (s.ROOT, s.SOURCE, s.INPUTS, s.RULE, s.pin, s.trial.ROOT, s.trial.pin,
              s.review.ROOT, s.exclusions, s.session.Probe, s.session.TrialGuard)
    with pytest.raises(InterruptedError), study.study():
        assert s.ROOT == s.review.ROOT == s.trial.ROOT == study.ROOT
        assert s.ROOT not in {root for root, _ in study.PREVIOUS}
        assert s.trial.RULE["version"] == "scholar-4"
        assert s.trial.RULE["excluded"] == 615
        assert s.trial.pin is study.pin
        assert s.session.TrialGuard is study.BatchGuard
        assert s.session.Probe is s.trial.StrictProbe
        assert s.RULE["arms"] == before[3]["arms"]
        raise InterruptedError()
    assert before == (s.ROOT, s.SOURCE, s.INPUTS, s.RULE, s.pin, s.trial.ROOT, s.trial.pin,
                      s.review.ROOT, s.exclusions, s.session.Probe, s.session.TrialGuard)


def test_old_prompt_reuse_in_prior_set_or_shard_rejected(study):
    def batch(start):
        texts = (f"theory item {i}" for i in range(start, start+24))
        return {study.key(["trial-2", t]): t for t in texts}
    a, b = batch(0), batch(24)
    assert len(study.extend_history(["older"], [a, b])) == 49
    for groups in ([a], [a, a], [a, b, b], [a, {}]):
        with pytest.raises(ValueError):
            study.extend_history([], groups)
    with pytest.raises(ValueError):
        study.extend_history(["theoryitem45"], [a, b])
    b[next(iter(b))] = "wrong digest"
    with pytest.raises(ValueError):
        study.extend_history([], [a, b])


def test_reading_panel_must_match_active_trial(study, monkeypatch):
    mod = study.paired_review
    previous = mod.PLAN, mod.BINDING, mod.COMPANION
    args = SimpleNamespace(mode="prepare", plan="p", binding="b", companion="c")
    seen = []
    def attest(check, plan, binding, companion):
        assert (plan, binding, companion) == ("p", "b", "c")
        seen.append("checked")
    def packet(check, store, request):
        assert seen == ["checked"] and request is args
        assert (mod.PLAN, mod.BINDING, mod.COMPANION) == ("p", "b", "c")
        raise InterruptedError()
    monkeypatch.setattr(study.paired, "paired", attest)
    monkeypatch.setattr(mod, "work", packet)
    with pytest.raises(InterruptedError):
        study.work(None, None, args)
    assert (mod.PLAN, mod.BINDING, mod.COMPANION) == previous
    args.mode = "pilot"
    with pytest.raises(ValueError):
        study.work(None, None, args)

@pytest.mark.parametrize("change", [
    {"pilot": True}, {"exposure": "foreign"}, {"origin": "wrong"},
    {"publication": True}, {"academic_scores": {}},
])
def test_fourth_panel_refuses_pilot_different_study_and_grading(study, change):
    from scholar import theory_receipts as receipts
    args = SimpleNamespace(exposure="masked", comparison="both")
    panel = dict(pilot=False, exposure="masked", origin="both",
                 academic_scores=None, publication=False)
    receipts.require_packet(panel, study.key(panel), args)
    rejected = panel | change
    with pytest.raises(ValueError, match="different_replication_panel"):
        receipts.require_packet(rejected, study.key(rejected), args)
    with pytest.raises(ValueError, match="different_replication_panel"):
        receipts.require_packet(panel, "wrong", args)


def test_positions_refuse_new_reading_snapshot_even_when_trial_and_bindings_match(study, monkeypatch):
    from scholar import theory_receipts as receipts
    review = study.paired_review
    args = SimpleNamespace(exposure="x", comparison="y", mode="positions", source="next")
    old = review.PLAN, review.BINDING, review.COMPANION
    monkeypatch.setattr(study.paired, "paired", lambda *a: ({"source": "sealed"},))
    monkeypatch.setattr(review, "read_comparison", lambda *a: {})
    with pytest.raises(ValueError, match="different_replication_reading"):
        receipts.work(None, None, args)
    assert (review.PLAN, review.BINDING, review.COMPANION) == old

def test_graph_supplement_preserves_overlap_and_does_not_count_attached_twice(study):
    from scholar.graph_companion import account
    page = ("ed", "file", "v1", 6)
    alt = ("ed", "file", "v0", 6)
    result = account({page: [(0, 10)]}, {page: [(4, 22)]}, {page: [(16, 24)]},
                     {page: [(9, 14)]}, {page: [(6, 20), (22, 28)], alt: [(6, 9)]})
    # New in D is [14,20), [22,28) plus three historical positions.
    # Distinct revisions are never matched, even at the same offsets.
    assert result["extra"] == 15 and result["outside"] == 7
    assert result["C_missing"] == 12 and result["C_attached"] == 4
    assert result["C_optional"] == 6 and result["D2_optional"] == 6
    assert result["D2_touched"] == result["C_touched"] == 1


def test_graph_supplement_does_not_claim_coverage_for_existing_hits(study):
    from scholar.graph_companion import account
    p = ("ed", "file", "v1", 5)
    result = account({p: [(1, 5)]}, {}, {p: [(5, 10)]}, {p: [(5, 8)]}, {p: [(2, 8)]})
    assert result["extra"] == result["novel_questions"] == result["D2_touched"] == 0
    assert result["D2_missing"] == 5 and result["D2_attached"] == 3
