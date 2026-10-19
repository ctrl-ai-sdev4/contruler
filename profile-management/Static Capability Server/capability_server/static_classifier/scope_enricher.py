"""Build claims from vendor permission declarations (OAuth scopes) (rev.2 §65 B1).

This is practically the only way to populate ⑦ REQUIRED CAPABILITY, and it also
supplies VENDOR_DECLARED tier 4 evidence for ⑤ SIDE EFFECT and ⑥ EGRESS.

For MCP servers that expose no scopes it emits no claims at all (that is not an
error); derivation.py then fills those axes instead, at lower confidence.
"""

from __future__ import annotations

from typing import Any

from .context import MatchContext
from .loader import Config
from .models import Claim, Evidence
from .rule_engine import SIDE_EFFECT_DIMENSIONS

_SOURCE = "VENDOR_DECLARED"


def lookup_scope(config: Config, scope: str) -> dict[str, Any] | None:
    """Look a scope URL up across all vendors."""
    for vendor_scopes in config.taxonomy["oauth_scope_map"]["vendors"].values():
        if scope in vendor_scopes:
            return vendor_scopes[scope]
    return None


def _ev(config: Config, scope: str, supports: str, weight: float | None = None) -> Evidence:
    defaults = config.taxonomy["oauth_scope_map"].get("evidence_defaults", {})
    w = weight if weight is not None else float(defaults.get("weight", 0.90))
    return Evidence(
        source=_SOURCE,
        tier=config.tier_of.get(_SOURCE, 4),
        weight=min(w, config.max_weight.get(_SOURCE, w)),
        detail=scope.rsplit("/", 1)[-1],
        rule_id="scope.map",
        supports=supports,
    )


def enrich(ctx: MatchContext, config: Config) -> list[Claim]:
    """Turn every scope declared by the tool into claims."""
    claims: list[Claim] = []
    for scope in ctx.scopes:
        mapped = lookup_scope(config, scope)
        if mapped is None:
            continue

        # A scope that confers several operations spans several ACTION
        # categories, so `action` may be a list. Folding them into one category
        # produced values like UPDATE.REMOVE, which exist in no taxonomy.
        actions = mapped["action"]
        for a in (actions if isinstance(actions, list) else [actions]):
            for typ in ([a["type"]] if "type" in a else a.get("possible", [])) or [None]:
                emit = {"category": a["category"], **({"type": typ} if typ else {})}
                key = f"{a['category']}.{typ or '*'}"
                claims.append(Claim("action", key, emit, _ev(config, scope, key)))

        r = mapped["resource"]
        claims.append(Claim("resource", r["category"], r,
                            _ev(config, scope, r["category"])))

        d = mapped.get("data") or {}
        if d.get("categories"):
            emit = {"possible_type": d["categories"]}
            key = "|".join(sorted(d["categories"]))
            claims.append(Claim("data", key, emit, _ev(config, scope, key, 0.60)))

        se = mapped["side_effect"]
        se_key = "|".join(se[k] for k in SIDE_EFFECT_DIMENSIONS)
        claims.append(Claim("side_effect", se_key, se, _ev(config, scope, se_key)))

        # Only the static vocabulary value is emitted. eg["direction"] is vendor
        # knowledge about the scope, but direction is a RUNTIME concept (§19, §66):
        # asserting it statically would claim to know where the data actually went.
        eg_key = mapped["egress"]["static"]
        claims.append(Claim("potential_egress", eg_key, eg_key, _ev(config, scope, eg_key)))

        cap = mapped["capability"]
        claims.append(Claim("required_capability", cap, cap, _ev(config, scope, cap)))

    return claims


def unmapped_scopes(ctx: MatchContext, config: Config) -> list[str]:
    """Scopes with no mapping. A signal that the dictionary needs extending."""
    return [s for s in ctx.scopes if lookup_scope(config, s) is None]
