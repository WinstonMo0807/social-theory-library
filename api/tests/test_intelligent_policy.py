"""Stub-only rehearsal. No provider addresses, accounts, real requests or policy writes."""
from dataclasses import replace
from uuid import uuid4

import pytest

from catalog.services.intelligent_policy import (
    Capacity, Proposal, Provider, ProviderAdapter, Snapshot, Turn, preview, review_change,
)


class Stub:
    def __init__(self, model):
        self.calls = 0
        self.model = model

    def capabilities(self):
        return Provider(self.model, True, True, True, "ready", frozenset({"answer"}),
                        frozenset({"structured", "evidence"}), 2048, 512)

    def invoke(self, turn, body):
        self.calls += 1
        raise AssertionError("a preview must never invoke a provider")

    def normalize_result(self, turn, result):
        raise AssertionError("no result exists for a preview")


@pytest.fixture
def snapshot():
    cloud: ProviderAdapter = Stub("fixture-cloud")
    local: ProviderAdapter = Stub("fixture-local")
    turn = Turn(7, uuid4(), 8, "answer", 1536, 512, frozenset({"structured", "evidence"}))
    yield Snapshot(turn, "auto", 8, 1, cloud.capabilities(), local.capabilities(),
                   Capacity(True, True, True, True, True, 1))
    assert cloud.calls == local.calls == 0


def test_modes_and_explicit_outage(snapshot):
    s = snapshot
    assert preview(s).reason == "requires_reservation"
    assert preview(s).candidate_model == "fixture-cloud"
    blocked = replace(s, lane_calls=0)
    assert preview(blocked).target == "local"
    assert preview(replace(blocked, mode="cloud")).target == "none"
    down = replace(s, cloud=replace(s.cloud, health="down"))
    assert preview(down).target == "local"
    assert preview(replace(down, mode="cloud")).target == "none"
    assert preview(replace(s, mode="local", lane_calls=None)).target == "local"
    assert preview(replace(s, mode="local", local=Provider())).target == "none"
    assert preview(replace(s, cloud=Provider())).target == "none"
    assert preview(replace(s, mode="other")).target == "none"
    assert preview(replace(s, version=9)).target == "none"
    assert preview(replace(s, turn=replace(s.turn, lane="unknown"))).target == "none"


@pytest.mark.parametrize("calls", [None, True, -1, 1.5])
def test_unreadable_or_invalid_ledger(snapshot, calls):
    assert preview(replace(snapshot, lane_calls=calls)).reason == "ledger_unknown"


@pytest.mark.parametrize("state", ["duplicate", "timeout", "partial", "unknown", "started",
                                   "cancelled", "side_effect", "429", "completed"])
def test_no_replay_even_if_route_changed(snapshot, state):
    for mode in ("cloud", "auto", "local"):
        changed = replace(snapshot, mode=mode, lane_calls=0, turn=replace(snapshot.turn, state=state))
        assert preview(changed).reason == "no_replay"


@pytest.mark.parametrize("diff", [dict(free=False), dict(verified=False), dict(approved=False),
                                   dict(health="unknown"), dict(context=2047), dict(max_output=511),
                                   dict(features=frozenset()), dict(lanes=frozenset()), dict(model="")])
def test_no_paid_unverified_or_unsupported_fallback(snapshot, diff):
    s = snapshot
    assert preview(replace(s, cloud=replace(s.cloud, **diff))).target == "none"
    assert preview(replace(s, lane_calls=0, local=replace(s.local, **diff))).target == "none"


@pytest.mark.parametrize("diff", [dict(pressure_normal=False), dict(memory_fits=False),
                                   dict(compute_available=False), dict(library_idle=False),
                                   dict(cooldown_over=False), dict(free_slots=0)])
def test_local_pressure_and_backoff(snapshot, diff):
    s = replace(snapshot, capacity=replace(snapshot.capacity, **diff))
    assert preview(replace(s, mode="local")).reason == "local_busy"
    assert preview(replace(s, lane_calls=0)).target == "none"
    assert preview(s).target == "cloud"


def test_change_preview_needs_owner_confirmation_version_and_receipt():
    p = Proposal(7, uuid4(), 5, "auto")
    args = dict(owner=True, confirmed=True, current_version=5)
    for field in ["owner", "confirmed"]:
        with pytest.raises(PermissionError):
            review_change(p, **{**args, field:False})
    with pytest.raises(ValueError):
        review_change(replace(p, version=4), **args)
    receipt = review_change(p, **args)
    assert review_change(p, previous=receipt, **args) is receipt
    with pytest.raises(ValueError):
        review_change(replace(p, mode="cloud"), previous=receipt, **args)
