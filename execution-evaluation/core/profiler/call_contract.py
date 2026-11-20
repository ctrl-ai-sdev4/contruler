"""Call contracts -- what ONE call does, read from its arguments under a verified tool contract.

    (source, tool, schema guard)  +  this call's arguments  ->  action, side-effect candidates

WHY THIS EXISTS

The static profile answers "what could this tool do", from prose and a schema. For a
consolidated tool the answer is a set (CREATE, UPDATE, DELETE), and for a tool whose prose
is thin it is nothing at all (BELOW_THRESHOLD). `observed_action` already narrows the first
kind when the tool exposes its choice as a selector argument (`action="delete"`). It cannot
narrow a tool whose choice is made by WHICH optional arguments are supplied:

    send_message(message_name=None)      sends a new message
    send_message(message_name="spaces/X/messages/Y")  edits one in place
    modify_sheet_values(clear_values=True)            clears the range instead of writing

Nothing in a generic reading of the schema says so. The server's own code does, and that
is a fact about one server at one version. A call contract records exactly that fact, with
where it was verified, and applies ONLY when the tool this evaluation holds is the tool the
contract was written for.

WHEN A CONTRACT APPLIES (all of these, or it says nothing)

  1. source     the call's server id equals `applies_to.source` (the SPS source id). A tool
                of the same name on another server is never matched.
  2. tool       the tool name equals `applies_to.tool`.
  3. schema     the tool definition this evaluation holds passes the guard:
                  * `schema_hashes` (optional): the SPS `tool_schema_hash` of the definition
                    is one of the listed values -- exact;
                  * `parameters`: every listed parameter exists with the listed JSON type(s),
                    required flag, and default when one is listed -- structural. A parameter
                    the rules read that changed type, became required or changed its default
                    fails the guard;
                  * `closed` (+ `other_parameters`): the tool's parameter set is EXACTLY the
                    verified one. A parameter that appeared since (a new mode) fails the guard.
                Several entries may exist for one tool, one per verified schema generation;
                the first whose guard passes speaks.
  4. arguments  every supplied argument the rules read has the JSON type its guard lists.
                A string where a boolean is declared is not coerced: the server may or may
                not coerce it, and this layer does not guess which.
  5. a rule     the first rule whose `when` holds. No rule holding is an answer too: nothing
                is derived (an input the server would reject, or a combination nobody verified).

WHAT A CONTRACT MAY SAY

  action        the ACTION categories/types of THIS call (taxonomy/action.json vocabulary).
  side_effect   per dimension, the candidate values of THIS call. Only dimensions the rule
                names are narrowed; every other dimension keeps the static profile's reading.

WHAT IT NEVER SAYS

  * that the call ran. This is a PRE-execution reading of the request, like `action="delete"`;
  * anything about a tool whose definition drifted from the verified one (the guard fails and
    the static reading stands);
  * that an effect is absent because nobody listed it. A dimension is narrowed only by a rule
    that names it.

Nothing here knows a vendor: the contracts are data (taxonomy/call_contracts.json).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .loader import Config

KIND_CONTRACT = "CALL_CONTRACT"
KIND_SELECTOR = "SELECTOR"

SIDE_EFFECT_DIMENSIONS = ("state_change", "access_change", "config_change",
                          "execution_effect", "automation_effect", "reversibility")

_JSON_TYPES = {
    "string": lambda v: isinstance(v, str),
    "boolean": lambda v: isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
    "string_array": lambda v: isinstance(v, list) and all(isinstance(x, str) for x in v),
}


def schema_hash(tool: dict) -> str:
    """The SPS `tool_schema_hash` recipe (profile-management API contract, "hash definition"):
    sha256 over the canonical JSON of {"inputSchema", "outputSchema"}."""
    value = {"inputSchema": tool.get("inputSchema", tool.get("input_schema")),
             "outputSchema": tool.get("outputSchema", tool.get("output_schema"))}
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def contracts(config: Config) -> list[dict]:
    doc = config.taxonomy.get("call_contracts") or {}
    found = doc.get("contracts")
    return [c for c in found if isinstance(c, dict)] if isinstance(found, list) else []


def _declared_types(spec: dict) -> set[str]:
    types: set[str] = set()
    for one in [spec, *(spec.get("anyOf") or []), *(spec.get("oneOf") or [])]:
        if isinstance(one, dict):
            declared = one.get("type")
            types |= set(declared if isinstance(declared, list) else [declared] if declared else [])
    return types - {"null"}


def _guard(contract: dict, tool: dict) -> tuple[str | None, str]:
    """(guard kind that matched, why). None when the tool is not the verified one."""
    applies = contract.get("applies_to") or {}
    schema = tool.get("inputSchema") or tool.get("input_schema")
    if not isinstance(schema, dict):
        return None, "the tool definition carries no inputSchema object"
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    required = set(schema.get("required") or []) if isinstance(schema.get("required"), list) else set()
    kind = None
    hashes = applies.get("schema_hashes")
    if hashes:
        if schema_hash(tool) not in hashes:
            return None, "the tool's schema hash is not one this contract was verified against"
        kind = "HASH"
    params = applies.get("parameters")
    if not isinstance(params, dict) or not params:
        return (kind, "schema hash") if kind else (None, "the contract declares no schema guard")
    if applies.get("closed"):
        # A CLOSED guard: the tool's parameter set must be exactly the one the contract was
        # verified against. A parameter nobody read (a new mode, a new target selector) can
        # change what the call does, so its mere appearance sends the reading back to static.
        known = set(params) | set(applies.get("other_parameters") or [])
        unknown, missing = sorted(set(props) - known), sorted(known - set(props))
        if unknown:
            return None, f"the tool declares parameter(s) {unknown} the contract was not verified with"
        if missing:
            return None, f"the tool no longer declares parameter(s) {missing}"
    for name, want in params.items():
        spec = props.get(name)
        if not isinstance(spec, dict):
            return None, f"parameter {name!r} is not in the tool's schema"
        types = set(want.get("types") or [])
        if types and _declared_types(spec) != types:
            return None, f"parameter {name!r} declares {sorted(_declared_types(spec))}, not {sorted(types)}"
        if "required" in want and (name in required) is not bool(want["required"]):
            return None, f"parameter {name!r} required flag differs from the verified schema"
        if "default" in want and spec.get("default", _MISSING) != want["default"]:
            return None, f"parameter {name!r} default differs from the verified schema"
    return kind or "STRUCTURAL", "every guarded parameter matches the verified schema"


_MISSING = object()


def _is_none(args: dict, name: str) -> bool:
    return args.get(name) is None


def _holds(when: dict, args: dict) -> bool:
    """Every clause of `when` must hold. An unknown clause never holds (a contract written for
    a newer reader says nothing to this one)."""
    for clause, spec in (when or {}).items():
        if clause == "is_none":            # missing or null -- the server's `is None`
            if not all(_is_none(args, n) for n in spec):
                return False
        elif clause == "not_none":
            if any(_is_none(args, n) for n in spec):
                return False
        elif clause == "truthy":           # the server's `if value:`
            if not all(bool(args.get(n)) for n in spec):
                return False
        elif clause == "falsy":
            if any(bool(args.get(n)) for n in spec):
                return False
        elif clause == "equals_ci":        # the server lower()/strip()s the value
            for n, want in spec.items():
                got = args.get(n)
                if not isinstance(got, str) or got.strip().lower() != str(want).lower():
                    return False
        elif clause == "not_in_ci":        # a string that is none of these (after strip+lower)
            for n, unwanted in spec.items():
                got = args.get(n)
                if not isinstance(got, str) or got.strip().lower() in {str(u).lower() for u in unwanted}:
                    return False
        elif clause == "contains_any_ci":  # a string array holding one of these
            for n, wanted in spec.items():
                got = args.get(n) or []
                have = {x.strip().lower() for x in got if isinstance(x, str)}
                if not have & {str(w).lower() for w in wanted}:
                    return False
        elif clause == "contains_none_ci":
            for n, wanted in spec.items():
                got = args.get(n) or []
                have = {x.strip().lower() for x in got if isinstance(x, str)}
                if have & {str(w).lower() for w in wanted}:
                    return False
        else:
            return False
    return True


def _argument_types_ok(contract: dict, args: dict) -> tuple[bool, str]:
    for name, kinds in (contract.get("argument_types") or {}).items():
        value = args.get(name)
        if value is None:
            continue
        checks = [_JSON_TYPES.get(k) for k in kinds]
        if not any(c is not None and c(value) for c in checks):
            return False, (f"argument {name!r} is a {type(value).__name__}, not {'/'.join(kinds)}; "
                           "the verified contract does not cover a coerced value")
    return True, ""


def _valid_action(value: Any, config: Config) -> bool:
    types = config.taxonomy["action"]["types"]
    if not isinstance(value, list) or not value:
        return False
    for item in value:
        if not isinstance(item, dict) or item.get("category") not in types:
            return False
        if any(t not in types[item["category"]] for t in item.get("types") or []):
            return False
    return True


def _valid_side_effect(value: Any, config: Config) -> bool:
    vocabulary = config.taxonomy.get("side_effect") or {}
    if not isinstance(value, dict) or not value:
        return False
    for dimension, candidates in value.items():
        if dimension not in SIDE_EFFECT_DIMENSIONS or not isinstance(candidates, list) or not candidates:
            return False
        known = vocabulary.get(dimension)
        if isinstance(known, dict) and any(c not in known for c in candidates):
            return False
    return True


def _verified(contract: dict) -> list[dict]:
    """The server versions whose code was read for this entry, without the code notes."""
    listed = contract.get("verified_against")
    listed = [listed] if isinstance(listed, dict) else listed if isinstance(listed, list) else []
    return [{k: v[k] for k in ("package", "version", "source") if k in v}
            for v in listed if isinstance(v, dict)]


def read_call(tool: dict, arguments: dict, config: Config, *, server: str | None) -> dict:
    """What the verified contract (if any) says about this call.

    Returns {"contract": id | None, "action": [...] | None, "action_why": str,
             "side_effect": {dimension: [values]} | None, "side_effect_why": str,
             "basis": {...} | None}.
    Never raises on a malformed contract or argument: a contract that cannot be read says
    nothing, and the static reading stands.
    """
    nothing = {"contract": None, "action": None, "action_why": "", "side_effect": None,
               "side_effect_why": "", "basis": None}
    name = tool.get("name")
    if not isinstance(server, str) or not server or not isinstance(name, str):
        nothing["action_why"] = nothing["side_effect_why"] = (
            "no call contract was consulted: the call's source is not known to this reading")
        return nothing
    args = arguments if isinstance(arguments, dict) else {}
    refused: list[str] = []
    for contract in contracts(config):
        applies = contract.get("applies_to") or {}
        if applies.get("source") != server or applies.get("tool") != name:
            continue
        cid = contract.get("id")
        guard, guard_why = _guard(contract, tool)
        if guard is None:
            # Several entries may exist for one (source, tool): one per verified schema
            # generation. The first whose guard passes speaks; if none does, nothing is read.
            refused.append(f"{cid!r} v{contract.get('version')}: {guard_why}")
            continue
        ok, type_why = _argument_types_ok(contract, args)
        if not ok:
            why = f"call contract {cid!r} not applied: {type_why}"
            return {**nothing, "action_why": why, "side_effect_why": why}
        basis = {"kind": KIND_CONTRACT, "contract": cid, "contract_version": contract.get("version"),
                 "schema_guard": guard, "tool_schema_hash": schema_hash(tool),
                 "verified_against": _verified(contract)}
        # NOTE: a schema guard binds the DEFINITION, not the implementation. `verified_against`
        # names the server versions whose code was read; a server that keeps the schema and
        # changes the behaviour is outside what any guard here can see.
        out = {**nothing, "contract": cid, "basis": basis}
        out["action_why"] = out["side_effect_why"] = (
            f"call contract {cid!r} holds no rule for this combination of arguments")
        for index, rule in enumerate(contract.get("action") or []):
            if isinstance(rule, dict) and _holds(rule.get("when") or {}, args):
                if _valid_action(rule.get("action"), config):
                    out["action"] = json.loads(json.dumps(rule["action"]))
                    out["action_why"] = (f"call contract {cid} rule {rule.get('label') or index}: "
                                         f"{rule.get('why') or ''}".strip())
                    basis["action_rule"] = rule.get("label") or index
                else:
                    out["action_why"] = f"call contract {cid!r} rule {index} names an action outside the vocabulary"
                break
        for index, rule in enumerate(contract.get("side_effect") or []):
            if isinstance(rule, dict) and _holds(rule.get("when") or {}, args):
                if _valid_side_effect(rule.get("set"), config):
                    out["side_effect"] = json.loads(json.dumps(rule["set"]))
                    out["side_effect_why"] = (f"call contract {cid} rule {rule.get('label') or index}: "
                                              f"{rule.get('why') or ''}".strip())
                    basis["side_effect_rule"] = rule.get("label") or index
                else:
                    out["side_effect_why"] = (f"call contract {cid!r} rule {index} names a side effect "
                                              "outside the vocabulary")
                break
        return out
    nothing["action_why"] = nothing["side_effect_why"] = (
        "call contract not applied: " + "; ".join(refused) if refused else
        f"no call contract is registered for {server}/{name}")
    return nothing
