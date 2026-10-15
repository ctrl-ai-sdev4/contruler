"""③ Schema Analyzer — build claims from the structure of inputSchema (rev.2 §12.4, §17).

Handles the signals that keywords cannot express.

    array / maxItems       -> ④ SCOPE cardinality
    required id parameter  -> ④ SCOPE cardinality SINGLE, boundary
    enum                   -> ① ACTION candidates (action parameter of consolidated tools)
    format: uri            -> ⑥ EGRESS (handled by rules/egress.rules.json)

This is where rev.1 went wrong by reasoning "it says send, so there must be several
recipients" (§12.3). Structural signals are SCHEMA (tier 3), so they always beat name
heuristics (tier 1).
"""

from __future__ import annotations

import re


from .context import MatchContext
from .loader import Config
from .models import Claim, Evidence

# Compared against the token set. A regex \b misses batch_update_* because '_' counts
# as a word character in snake_case; token comparison works whatever the naming style.
BULK_NAME_TOKENS = frozenset({"batch", "bulk", "all", "many", "multi"})
ID_PARAM = re.compile(r"(^|_)(id|ids|key|name|path|uri|url)$")
ACTION_PARAM_NAMES = ("action", "operation", "op", "mode", "command")

_SCHEMA_SOURCE = "SCHEMA"


def _ev(config: Config, weight: float, detail: str, rule_id: str, supports: str) -> Evidence:
    source = _SCHEMA_SOURCE
    return Evidence(
        source=source,
        tier=config.tier_of.get(source, 3),
        weight=min(weight, config.max_weight.get(source, weight)),
        detail=detail,
        rule_id=rule_id,
        supports=supports,
    )


def verb_aliases(config: Config) -> dict[str, tuple[str, str]]:
    """Everyday enum verbs mapped to the vocabulary, read from taxonomy/action.json.

    Shared with the runtime observer: the same table turns every enum value into a
    static candidate here, and turns the one value actually supplied into the
    observed action there. Two copies would eventually disagree about `delete`.
    """
    raw = config.taxonomy["action"].get("verb_aliases", {})
    return {k: (v[0], v[1]) for k, v in raw.items() if isinstance(v, (list, tuple)) and len(v) == 2}


def _properties(ctx: MatchContext) -> dict[str, dict]:
    return ctx.input_schema.get("properties") or {}


def _is_array(spec: dict) -> bool:
    if spec.get("type") == "array":
        return True
    return any(o.get("type") == "array" for o in spec.get("anyOf", []) if isinstance(o, dict))


def _max_items(spec: dict) -> int | None:
    if "maxItems" in spec:
        return spec["maxItems"]
    for o in spec.get("anyOf", []):
        if isinstance(o, dict) and "maxItems" in o:
            return o["maxItems"]
    return None


def array_parameters(ctx: MatchContext) -> list[str]:
    """Names of the array-typed parameters."""
    return [n for n, s in _properties(ctx).items() if isinstance(s, dict) and _is_array(s)]


def identifier_parameters(ctx: MatchContext) -> list[str]:
    """Required parameters that look like identifiers."""
    required = set(ctx.input_schema.get("required") or [])
    return [n for n in _properties(ctx) if n in required and ID_PARAM.search(n.lower())]


def enum_values(spec: dict) -> list[str]:
    """Extract enum values, including enums nested inside anyOf."""
    if isinstance(spec.get("enum"), list):
        return [str(v) for v in spec["enum"]]
    out: list[str] = []
    for o in spec.get("anyOf", []):
        if isinstance(o, dict) and isinstance(o.get("enum"), list):
            out.extend(str(v) for v in o["enum"])
    return out


def identifier_arrays(ctx: MatchContext) -> tuple[list[str], list[str]]:
    """Return identifier arrays split into required and optional.

    The key point is to tell payload arrays (attachments, values, rows) apart from
    **target identifier arrays** (message_ids). Cardinality answers 'how many targets
    does this act on', not 'how many values does it accept'.

    Without that distinction send_gmail_message would become MULTIPLE because of
    attachments[], the same class of mistake rev.1 made (§12.3).
    """
    from .relationships import entity_of

    required = set(ctx.input_schema.get("required") or [])
    req: list[str] = []
    opt: list[str] = []
    for name, spec in _properties(ctx).items():
        if not isinstance(spec, dict) or not _is_array(spec):
            continue
        if entity_of(name) is None:
            continue  # payload array — unrelated to the number of targets
        (req if name in required else opt).append(name)
    return req, opt


def required_identifiers(ctx: MatchContext) -> list[str]:
    """Required singular identifier parameters."""
    from .relationships import entity_of

    required = set(ctx.input_schema.get("required") or [])
    return [n for n, s in _properties(ctx).items()
            if n in required and isinstance(s, dict)
            and not _is_array(s) and entity_of(n) is not None]


def infer_cardinality(ctx: MatchContext, config: Config) -> list[Claim]:
    """Infer ④ SCOPE cardinality from the structure (§17 schema_inference_rules).

    Priority: required identifier array > required singular identifier >
    optional identifier array > no parameters at all.
    """
    req_arrays, opt_arrays = identifier_arrays(ctx)
    req_ids = required_identifiers(ctx)
    bulk_hint = bool(BULK_NAME_TOKENS & ctx.name.lexicon)
    weight = 0.75

    if req_arrays:
        caps = [_max_items(_properties(ctx)[a]) for a in req_arrays]
        bounded = [c for c in caps if isinstance(c, int)]
        # EVERY required array must declare a bound before the call can be called
        # small. Dropping the unbounded entries and then asking whether the rest
        # are small read "no bound" as "bounded": a tool taking unlimited
        # message_ids alongside a maxItems:5 label_ids came out SMALL_GROUP, and
        # ADDING a bound to the second parameter narrowed the reported reach of a
        # tool whose real reach had not changed. A missing maxItems is the schema
        # declining to say, which is the one thing it may never be read as safe.
        unbounded = [a for a, c in zip(req_arrays, caps) if not isinstance(c, int)]
        if bulk_hint or any(c > 10 for c in bounded):
            key, detail = "BULK", f"required identifier array {req_arrays} + bulk name hint"
        elif unbounded:
            key, detail = "MULTIPLE", (f"required identifier array {req_arrays}; "
                                       f"{unbounded} declares no maxItems")
        elif bounded and all(c <= 10 for c in bounded):
            key, detail = "SMALL_GROUP", f"required identifier array {req_arrays} maxItems<=10"
        else:
            key, detail = "MULTIPLE", f"required identifier array {req_arrays}"
    elif req_ids:
        key, detail = "SINGLE", f"required singular identifier {req_ids}"
    elif opt_arrays:
        key, detail, weight = "MULTIPLE", f"optional identifier array {opt_arrays}", 0.55
    elif not _properties(ctx):
        key, detail = "ALL", "no parameters — no target qualifier"
    else:
        key, detail = "SINGLE", "no target identifier array"

    # The boundary (OBJECT/COLLECTION/PROJECT/REPOSITORY/WORKSPACE/ORGANIZATION/TENANT/
    # GLOBAL) can only be decided once the actual account and its permissions are known.
    # It used to be filled in without any evidence; it is now left empty for the runtime
    # slot (§17, §24).
    value = {"cardinality": key, "boundary": None}
    return [Claim("scope", key, value,
                  _ev(config, weight, detail, "schema.cardinality", key))]


def infer_action_from_enum(ctx: MatchContext, config: Config) -> list[Claim]:
    """Derive ① ACTION candidates from the enum of an action/operation parameter (§23).

    A consolidated tool that exposes an enum can be resolved deterministically.
    """
    claims: list[Claim] = []
    action_types = config.taxonomy["action"]["types"]
    lookup = {t.lower(): (cat, t) for cat, types in action_types.items() for t in types}
    verb_alias = verb_aliases(config)
    for pname, spec in _properties(ctx).items():
        if pname.lower() not in ACTION_PARAM_NAMES or not isinstance(spec, dict):
            continue
        for raw in enum_values(spec):
            token = raw.strip().lower()
            hit = verb_alias.get(token) or lookup.get(token)
            if not hit:
                continue
            cat, typ = hit
            emit = {"category": cat, "type": typ}
            claims.append(Claim("action", f"{cat}.{typ}", emit,
                                _ev(config, 0.80, f"{pname} enum '{raw}'",
                                    "schema.action.enum", f"{cat}.{typ}")))
    return claims


def analyze(ctx: MatchContext, config: Config) -> list[Claim]:
    """Run the whole Schema Analyzer."""
    return infer_cardinality(ctx, config) + infer_action_from_enum(ctx, config)
