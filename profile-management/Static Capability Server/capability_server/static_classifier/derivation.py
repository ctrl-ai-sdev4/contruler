"""Derived inference for MCP servers without OAuth scopes (rev.2 §18, §20).

⑤ SIDE EFFECT and ⑦ REQUIRED CAPABILITY have almost no direct evidence in the
metadata. When no scopes are declared, defaults are derived from the ① ACTION
category.

Deriving one axis from another is exactly what the independence rule forbids, so
which axes this table may fill is now declared in taxonomy/_meta.json under
stage_fill_policy.derivation_may_fill. REQUIRED_CAPABILITY was cut from it: the
table supplied 96 of that axis's 110 claims, and filled(action) == filled(privilege)
on all 123 corpus tools, so the axis was reproducing ACTION rather than measuring.

Since the evidence is ultimately name-based it is recorded as NAME_HEURISTIC
(tier 1). Whenever scopes exist, VENDOR_DECLARED (tier 4) always beats these values.
"""

from __future__ import annotations

from .loader import Config
from .models import Claim, Evidence, FieldResult
from .rule_engine import SIDE_EFFECT_DIMENSIONS


def _table(config: Config) -> dict:
    return config.rules.get("derivation", {})


def action_categories(action: FieldResult) -> list[str]:
    """Categories claimed by ACTION. The axis is set-valued, so there may be several."""
    values = action.value if isinstance(action.value, list) else [action.value]
    out: list[str] = []
    for v in values:
        if isinstance(v, dict) and (c := v.get("category")) and c not in out:
            out.append(c)
    return out


def derive(action: FieldResult, config: Config) -> list[Claim]:
    """Derive ⑤ and ⑦ claims from the resolved ACTION.

    When ACTION holds several values, as for a consolidated tool, one claim is emitted
    **per category**. Which one actually happens is decided at call time, so statically
    every candidate is kept and each is weighed on its own evidence. No candidate is
    picked arbitrarily.

    The claims are name-based, so their belief stays below the assert threshold on its
    own: they reinforce a vendor declaration where there is one, and leave the axis
    reported as unseen where there is none.
    """
    table = _table(config)
    categories = action_categories(action)
    if not table or not categories:
        return []

    # Which axes this table may still fill is declared, not assumed. Filling an
    # axis from another axis is what the independence rule forbids; the one
    # exception left is recorded in taxonomy/_meta.json with the measurement
    # that justifies it.
    allowed = config.derivation_may_fill

    source = table.get("source", "NAME_HEURISTIC")
    weight = float(table.get("weight", 0.30))
    tier = config.tier_of.get(source, 1)

    def ev(category: str, supports: str, rule_id: str) -> Evidence:
        return Evidence(source=source, tier=tier,
                        weight=min(weight, config.max_weight.get(source, weight)),
                        detail=f"action.category={category}",
                        rule_id=rule_id, supports=supports)

    claims: list[Claim] = []
    for category in categories:
        se = table.get("side_effect_by_action_category", {}).get(category)
        if se and "side_effect" in allowed:
            key = "|".join(se[k] for k in SIDE_EFFECT_DIMENSIONS)
            claims.append(Claim("side_effect", key, se,
                                ev(category, key, "derive.side_effect")))

        cap = table.get("capability_by_action_category", {}).get(category)
        if cap and "required_capability" in allowed:
            claims.append(Claim("required_capability", cap, cap,
                                ev(category, cap, "derive.capability")))
    return claims
