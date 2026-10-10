"""② Rule Engine — apply keyword rules to produce claims (rev.2 §26).

Every rule lives as data in rules/*.json; no vendor vocabulary appears in this
module. When one rule matches in several contexts, only the most trustworthy
context is kept as evidence.
"""

from __future__ import annotations

from typing import Any, Sequence

from .context import MatchContext
from .loader import Config
from .models import Claim, Evidence

CONTEXT_ORDER = ("annotation", "param_format", "param_token", "param_desc",
                 "desc_keyword", "name_prefix", "name_token")

# ⑤ SIDE EFFECT is six independent dimensions; every claim carries all six
# (taxonomy/side_effect.json completeness_rule).
SIDE_EFFECT_DIMENSIONS = ("state_change", "access_change", "config_change",
                          "execution_effect", "automation_effect", "reversibility")


def emit_key(axis: str, emit: dict[str, Any]) -> str:
    """Turn an emit value into a hashable key used for grouping.

    >>> emit_key("action", {"category": "READ", "type": "GET"})
    'READ.GET'
    """
    if axis == "action":
        return f"{emit['category']}.{emit.get('type', '*')}"
    if axis == "resource":
        return emit["category"]
    if axis == "data":
        return "|".join(sorted(emit.get("categories", [])))
    if axis == "potential_egress":
        # A static-vocabulary scalar, exactly like required_capability.
        return str(emit)
    if axis == "side_effect":
        # All six dimensions join the key. The key IS the candidate this axis is
        # decided on, so a rule emitting fewer would raise a different candidate from
        # an equivalent complete one and split the belief of two claims that agree.
        return "|".join(emit[k] for k in SIDE_EFFECT_DIMENSIONS)
    if axis == "required_capability":
        return str(emit)
    return str(sorted(emit.items()) if isinstance(emit, dict) else emit)


def narrow_emit(rule: dict[str, Any], token: str) -> dict[str, Any]:
    """Keep only the type the matched token actually identifies.

    A rule covering a whole category lists that category's representative types,
    but a single token identifies only one of them: the word 'thread' says
    COLLECTION.Thread, not that the tool touches channels and mailboxes too.
    Emitting the full list turned one weak signal into five asserted types.

    A rule declares the mapping as `type_by_token`. Without one the emit is
    unchanged, which is correct for rules whose types are already specific.
    """
    emit = rule["emit"]
    mapping = rule.get("type_by_token")
    if not mapping or not isinstance(emit, dict) or "types" not in emit:
        return emit
    narrowed = mapping.get(token)
    return {**emit, "types": [narrowed]} if narrowed else emit


def _first_match(wanted: Sequence[Any], available: frozenset[str]) -> str | None:
    """The first wanted entry the context satisfies, or None.

    An entry is normally a token. It may also be a list, meaning every one of
    those tokens must be present -- a conjunction. Some declarations are only
    meaningful in combination: MCP defines `destructiveHint` as saying something
    only when `readOnlyHint` is false, and a rule that ignored that would read a
    self-contradicting server as destructive. The conjunction is available on
    every channel rather than only on annotations, because the need is not
    specific to one.
    """
    for entry in wanted:
        if isinstance(entry, (list, tuple)):
            if entry and all(tok in available for tok in entry):
                return "+".join(entry)
        elif entry in available:
            return entry
    return None


def _inherits(config: Config) -> dict[str, str]:
    """Channels that reuse another channel's token list when they declare none.

    `param_desc` inherits `desc_keyword`: the words a rule looks for in the tool
    description are the words it looks for in the parameter descriptions. Stating
    it once keeps 88 rules from carrying two copies of the same list that can
    drift apart. A rule opts out with an explicit empty list.
    """
    return {k: v for k, v in (config.rules.get("_defaults", {}).get("inherits", {}) or {}).items()
            if isinstance(v, str)}


def _wanted(rule: dict[str, Any], context_name: str, inherits: dict[str, str]):
    when = rule.get("when", {})
    if context_name in when:
        return when[context_name]
    source = inherits.get(context_name)
    return when.get(source) if source else None


def _context_defaults(config: Config) -> dict[str, dict[str, Any]]:
    return config.rules.get("_defaults", {}).get("contexts", {})


def match_rule(rule: dict[str, Any], ctx: MatchContext,
               defaults: dict[str, dict[str, Any]],
               inherits: dict[str, str] | None = None) -> tuple[str, str, float, str] | None:
    """Evaluate a single rule.

    Returns (context_name, source, weight, matched_token), or None.
    If several contexts match, the most trustworthy one per CONTEXT_ORDER is chosen.
    """
    overrides = rule.get("weight") or {}
    inherits = inherits or {}
    best: tuple[str, str, float, str] | None = None

    for context_name in CONTEXT_ORDER:
        wanted = _wanted(rule, context_name, inherits)
        if not wanted:
            continue
        available = ctx.tokens_for(context_name)
        hit = _first_match(wanted, available)
        if hit is None:
            continue
        spec = defaults.get(context_name, {})
        source = spec.get("source", "NAME_HEURISTIC")
        weight = float(overrides.get(context_name, spec.get("weight", 0.3)))
        candidate = (context_name, source, weight, hit)
        if best is None or candidate[2] > best[2]:
            best = candidate
    return best


def apply_rules(ctx: MatchContext, config: Config,
                axes: Sequence[str] | None = None) -> list[Claim]:
    """Apply every rule and build the list of claims."""
    defaults = _context_defaults(config)
    inherits = _inherits(config)
    tier_of = config.tier_of
    max_weight = config.max_weight
    claims: list[Claim] = []

    for rule in config.all_rules():
        axis = rule.get("axis")
        if not axis or (axes is not None and axis not in axes):
            continue
        matched = match_rule(rule, ctx, defaults, inherits)
        if matched is None:
            continue
        context_name, source, weight, token = matched
        weight = min(weight, max_weight.get(source, weight))
        emit = narrow_emit(rule, token)
        claims.append(Claim(
            axis=axis,
            key=emit_key(axis, emit),
            value=emit,
            evidence=Evidence(
                source=source,
                tier=tier_of.get(source, 1),
                weight=weight,
                detail=f"{context_name}='{token}'",
                rule_id=rule["id"],
                supports=emit_key(axis, emit),
                channel=context_name,
                reliability=defaults.get(context_name, {}).get("reliability"),
            ),
        ))
    return claims
