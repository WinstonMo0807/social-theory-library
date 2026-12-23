"""Offline routing contract. No runtime registration, endpoint, policy writes or inference."""
from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import UUID

from distribution.intelligent_budget import CEILINGS

Mode = Literal["auto", "cloud", "local"]
MODES = ("auto", "cloud", "local")


@dataclass(frozen=True)
class Turn:
    actor: int
    request_id: UUID
    version: int
    lane: str
    input_tokens: int
    output_tokens: int
    requires: frozenset[str]
    state: str = "new"


@dataclass(frozen=True)
class Provider:
    # A verified deployment alias and exact task contract, never a client URL.
    model: str = ""
    verified: bool = False
    approved: bool = False
    free: bool = False
    health: Literal["ready", "down", "unknown"] = "unknown"
    lanes: frozenset[str] = frozenset()
    features: frozenset[str] = frozenset()
    context: int = 0
    max_output: int = 0

    def accepts(self, turn: Turn) -> bool:
        return (self.verified is True and self.approved is True and self.free is True
                and bool(self.model) and self.health == "ready" and turn.lane in self.lanes
                and turn.requires <= self.features and turn.output_tokens <= self.max_output
                and turn.input_tokens + turn.output_tokens <= self.context)


class ProviderAdapter(Protocol):
    """Future adapters must enforce the same task validator before returning any result."""
    def capabilities(self) -> Provider: ...
    def invoke(self, turn: Turn, body: bytes) -> object: ...
    def normalize_result(self, turn: Turn, result: object) -> dict: ...


@dataclass(frozen=True)
class Capacity:
    # Admission factors are supplied by the host and scheduler after calibration.
    pressure_normal: bool = False
    memory_fits: bool = False
    compute_available: bool = False
    library_idle: bool = False
    cooldown_over: bool = False
    free_slots: int = 0

    def ready(self) -> bool:
        return (type(self.free_slots) is int and self.free_slots > 0
                and all(v is True for v in (self.pressure_normal, self.memory_fits,
                                            self.compute_available, self.library_idle, self.cooldown_over)))


@dataclass(frozen=True)
class Snapshot:
    """One server observation for this actor, request and policy version."""
    turn: Turn
    mode: Mode
    version: int
    # From the same actor's specific lane after all ceilings and stop flags.
    # No prediction ever substitutes for reserve_model at execution.
    lane_calls: int | None = None
    cloud: Provider = Provider()
    local: Provider = Provider()
    capacity: Capacity = Capacity()


@dataclass(frozen=True)
class Preview:
    turn: Turn
    mode: Mode
    reason: str
    target: Literal["none", "local", "cloud"] = "none"
    candidate_model: str = ""


def preview(s: Snapshot) -> Preview:
    """Evaluate a hypothetical new request only. Unknown acceptance is never replayable."""
    t = s.turn
    def stop(reason):
        return Preview(t, s.mode, reason)

    if (s.mode not in MODES or t.lane not in CEILINGS or not isinstance(t.request_id, UUID)
            or t.version != s.version or type(s.version) is not int
            or any(type(n) is not int or n <= 0 for n in (t.actor, t.version, t.input_tokens, t.output_tokens))):
        return stop("invalid_or_stale")
    if t.state != "new":
        return stop("no_replay")
    if s.mode != "local":
        if type(s.lane_calls) is not int or s.lane_calls < 0:
            return stop("ledger_unknown")
        if s.lane_calls == 0:
            reason = "lane_blocked"
        elif s.cloud.health == "down":
            reason = "cloud_down"
        elif s.cloud.accepts(t):
            return Preview(t, s.mode, "requires_reservation", "cloud", s.cloud.model)
        else:
            return stop("cloud_unverified")
        if s.mode == "cloud":
            return stop(reason)
    else:
        reason = "local_requested"
    if not s.local.accepts(t):
        return stop("local_unverified")
    if not s.capacity.ready():
        return stop("local_busy")
    return Preview(t, s.mode, reason, "local", s.local.model)


@dataclass(frozen=True)
class Proposal:
    actor: int
    request_id: UUID
    version: int
    mode: Mode


def review_change(change: Proposal, *, owner: bool, confirmed: bool, current_version: int,
                  previous: Proposal | None = None) -> Proposal:
    """Only validate a proposal. The server must supply identity and any prior receipt."""
    if owner is not True or confirmed is not True:
        raise PermissionError
    if (type(change.actor) is not int or change.actor <= 0 or not isinstance(change.request_id, UUID)
            or change.mode not in MODES or type(change.version) is not int or change.version < 1):
        raise ValueError
    if previous is not None:
        if change != previous:
            raise ValueError("conflicting receipt")
        return previous
    if change.version != current_version:
        raise ValueError("stale proposal")
    return change
