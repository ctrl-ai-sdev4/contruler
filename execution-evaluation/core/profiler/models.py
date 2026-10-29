"""Shared data structures for the profiler.

An analyzer never states a result, only a Claim: a proposed value carrying the
Evidence that suggested it. What a set of competing claims means is decided in
one place, `classify.py`, over the belief functions of `belief.py`.

A classified axis is therefore not a value plus a confidence number but a value
plus the interval [Bel, Pl] and the ignorance left over (rev.2 §67). FieldResult
below is only the small carrier the derivation and impact stages read an already
classified axis through; it is not an output format.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

AXES: tuple[str, ...] = (
    "action", "resource", "data", "scope",
    "side_effect", "potential_egress", "required_capability", "potential_impact",
)

#: The readable label of each axis as a profile entry carries it: no circled
#: numerals, no scores. SHARED: the static profiler writes these labels and the
#: SPS consumer (`capability_supply/validate.py`) checks a served profile against
#: the same eight, so they live beside AXES rather than in the classifier.
AXIS_LABELS: dict[str, str] = {
    "action": "action",
    "resource": "resource",
    "data": "data",
    "scope": "scope",
    "side_effect": "side_effect",
    "potential_egress": "egress",
    "required_capability": "privilege",
    "potential_impact": "impact",
}


@dataclass(frozen=True)
class Evidence:
    """A single piece of evidence supporting some value.

    source/tier/weight follow source_trust_order in taxonomy/_meta.json.

    `channel` names the observation channel the evidence came through (§65):
    the first token of the name, any token of the name, a description keyword, a
    parameter name, a schema structure. Reliability is a property of the channel,
    not only of the source: a verb in the name's first position is a far better
    predictor than the same word buried in the name, yet both are NAME_HEURISTIC.
    The classifier reads `reliability` as the Shafer discount factor, falling back
    to the source's cap when a channel is not recorded.
    """

    source: str
    tier: int
    weight: float
    detail: str = ""
    rule_id: str | None = None
    supports: str | None = None
    channel: str | None = None
    reliability: float | None = None

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "source": self.source, "tier": self.tier, "weight": round(self.weight, 4),
        }
        if self.detail:
            out["detail"] = self.detail
        if self.rule_id:
            out["rule_id"] = self.rule_id
        if self.supports is not None:
            out["supports"] = self.supports
        if self.channel:
            out["channel"] = self.channel
        if self.reliability is not None:
            out["reliability"] = round(self.reliability, 4)
        return out


@dataclass(frozen=True)
class Claim:
    """A single claim emitted by an analyzer.

    key   : hashable identifier used for grouping (e.g. "SEND", "SINGLE|USER")
    value : the rich value carried into the profile (may be a dict)
    """

    axis: str
    key: str
    value: Any
    evidence: Evidence


@dataclass
class Conflict:
    """State in which evidence supporting different values coexists (§67.4)."""

    axis: str
    claims: list[Evidence]
    tier_gap: int
    severity: str  # INFO | WARN | ESCALATE


@dataclass
class FieldResult:
    """One classified axis, as the derivation and impact stages read it."""

    axis: str
    value: Any = None
    confidence: float = 0.0
    resolution: str = "UNKNOWN"
    evidence: list[Evidence] = field(default_factory=list)
    note: str | None = None


# §13 RUNTIME PROFILE — values that cannot be known statically.
# They are not classified here; **only the slots are reserved.** Runtime fills them.
# The first seven mirror the axis order: which operation actually ran, on which
# resource, over which data, at which sensitivity, in which scope, with which side
# effect and to which destination.
RUNTIME_SLOTS: tuple[str, ...] = (
    "actual_action", "actual_resource", "actual_resource_identity",
    "actual_data", "actual_sensitivity",
    "actual_scope", "actual_side_effect", "actual_egress",
    "current_authorization", "runtime_impact", "intent", "trajectory",
    "workflow_deviation", "data_provenance", "tool_relationship", "anomaly",
)


def empty_runtime_profile() -> dict[str, Any]:
    """Empty slots for Runtime to fill. A null value means 'not known yet' (§10, §24)."""
    return {slot: None for slot in RUNTIME_SLOTS}
