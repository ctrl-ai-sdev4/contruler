"""⑧ POTENTIAL IMPACT — **classification only** (rev.2 §21).

The previous implementation produced a level (NONE..CATASTROPHIC) by taking a weighted
sum of a per-axis severity prior. That is a risk computation and is not the job of this
stage.

An impact level can only be decided once the actual target, execution scope and
permissions are known (§21: "Runtime re-evaluates it taking the actual target and
execution scope into account"), so it is **left empty as a runtime slot.**

All that can be classified statically is **which security-property dimensions could be
affected** (type). That is an attribute derived deterministically from the
classification results of the other axes, not a magnitude of risk.
"""

from __future__ import annotations

from typing import Any

from .loader import Config
from .models import Evidence, FieldResult


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _categories(field: FieldResult, key: str = "category") -> set[str]:
    out: set[str] = set()
    for v in _as_list(field.value):
        if isinstance(v, dict):
            if key in v:
                out.add(v[key])
            out.update(v.get("possible_type") or [])
    return out


def impact_types(fields: dict[str, FieldResult], config: Config) -> list[str]:
    """Classify which security-property dimensions may be affected: the kind, not the size."""
    hints = config.taxonomy["impact"].get("type_hints", {})
    # ⑥ holds static-vocabulary scalars (NONE / INTERNAL_ONLY / EXTERNAL_CAPABLE /
    # UNKNOWN). Direction is a runtime concept and is not available here (§19).
    egress_values = {v for v in _as_list(fields["potential_egress"].value)
                     if isinstance(v, str)}
    data_cats = _categories(fields["data"])
    resource_cats = _categories(fields["resource"])
    action_cats = _categories(fields["action"])
    # ⑤ is six dimensions since side_effect 0.2.0. destructiveness is gone: a delete
    # is now state_change=DELETE_STATE, and automation_effect names the effect that
    # outlives the agent's turn.
    side_effect_values = [v for v in _as_list(fields["side_effect"].value)
                          if isinstance(v, dict)]
    state_changes = {v.get("state_change") for v in side_effect_values}
    automation_effects = {v.get("automation_effect") for v in side_effect_values}

    out: list[str] = []

    def add(key: str) -> None:
        for t in hints.get(key, []):
            if t not in out:
                out.append(t)

    if "EXTERNAL_CAPABLE" in egress_values and "PERSONAL" in data_cats:
        add("egress.EXTERNAL_CAPABLE + data.PERSONAL")
    if "EXTERNAL_CAPABLE" in egress_values:
        add("egress.EXTERNAL_CAPABLE")
    if "DELETE_STATE" in state_changes:
        add("side_effect.DELETE_STATE")
    # A standing automation keeps acting after the turn ends, so the tool's effect is
    # no longer bounded by the call that created it (§43).
    if automation_effects & {"EVENT_DRIVEN", "SCHEDULED", "PERSISTENT_AUTOMATION"}:
        add("side_effect.PERSISTENT_AUTOMATION")
    if "IDENTITY" in resource_cats:
        add("resource.IDENTITY")
    if "FINANCIAL" in data_cats:
        add("data.FINANCIAL")
    if "EXECUTE" in action_cats:
        add("action.EXECUTE")
    if "PHYSICAL_IOT" in resource_cats:
        add("resource.PHYSICAL_IOT")
    if "SHARE" in action_cats:
        add("action.SHARE")
    if not out:
        out = ["CONFIDENTIALITY"] if "EXTERNAL_CAPABLE" in egress_values else ["OPERATIONAL"]
    return out


def classify_impact(fields: dict[str, FieldResult], config: Config) -> FieldResult:
    """Classify potential_impact. level is left empty as a runtime slot."""
    contributors = config.taxonomy["impact"]["derivation"]["contributing_axes"]
    present = [fields[a] for a in contributors if a in fields and fields[a].value is not None]
    if not present:
        return FieldResult(axis="potential_impact", resolution="UNKNOWN",
                           note="cannot classify: every contributing axis is UNKNOWN")

    confidence = min(f.confidence for f in present)
    evidence = Evidence(
        source="NAME_HEURISTIC",
        tier=config.tier_of.get("NAME_HEURISTIC", 1),
        weight=min(confidence, config.max_weight.get("NAME_HEURISTIC", 0.4)),
        detail=f"derived from {[f.axis for f in present]}",
        rule_id="derive.impact_type",
        supports="|".join(impact_types(fields, config)),
    )
    return FieldResult(
        axis="potential_impact",
        value={"type": impact_types(fields, config), "level": None},
        confidence=min(confidence, config.confidence_cap),
        resolution="SINGLE_SOURCE",
        evidence=[evidence],
        note="level is determined only from the actual target and scope. Runtime slot (§21).",
    )
