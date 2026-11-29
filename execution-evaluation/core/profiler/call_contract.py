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
  scope         which arguments name what THIS call acts on (targets) and which are what it
                changes them to (values), and therefore how many targets the request lists.
                Read by `read_scope`, separately from `read_call`. See "SCOPE" below.

WHAT IT NEVER SAYS

  * that the call ran. This is a PRE-execution reading of the request, like `action="delete"`;
  * anything about a tool whose definition drifted from the verified one (the guard fails and
    the static reading stands);
  * that an effect is absent because nobody listed it. A dimension is narrowed only by a rule
    that names it.

SCOPE (2026-11-25)

The generic count (`profiler.runtime.observed_scope`) cannot tell a target from a value when
both are identifier arrays: `batch_modify_gmail_message_labels(message_ids, add_label_ids)`
names messages to change and labels to put on them, and whether `message_ids` is REQUIRED is a
fact about one schema generation, not about its role. A `scope` section states the role:

    "scope": {"unit": "message",
              "targets": {"message_ids": "string_array", "thread_ids": "string_array"},
              "values":  ["add_label_ids", "remove_label_ids"],
              "rules":   [{"label": "messages", "when": {...}, "count": ["message_ids"], "why": ...},
                          {"label": "threads",  "when": {...}, "count": null,            "why": ...}]}

  * `count` lists the target parameters whose entries are added (a "string" target is one);
    `null` says the rule recognises the call and CANNOT count it before it runs (a thread
    reaches every message in it). Values are never counted.
  * The count is the identifiers the request LISTS. They are not de-duplicated and not looked
    up: that is the unit the server itself reports and the unit a policy limit is written in.
  * Once a tool has a scope section, the generic count is not used for it on that source. A
    definition no entry was verified against, a malformed target (not a string / not a list of
    non-blank strings), an argument the verified definition does not declare, or no rule
    holding all give NO number -- with the reason -- rather than a guess.
  * A tool with no scope section, another server, or an unknown source: the generic reading
    stands exactly as before. It is a heuristic and says so in its basis.

SELECTOR TOOLS ON A HOSTED SERVER (2026-11-29)

`notion-update-page(command=...)` names its operation in an explicit selector, but with the
server's own word (`update_content`), which is not in the action vocabulary and must not become
a global alias: the same word on another tool is another fact. Its contract maps the verified
values of THAT tool. Three additions serve it, all optional and all narrowing:

  guard `enum`          a guarded parameter's declared enum must be exactly the verified one
                        (a new command is a new mode: the entry stops speaking);
  `arguments_closed`    a call that supplies an argument the entry does not list is not read
                        (the definition may grow -- the server is hosted and unversioned -- but a
                        call that USES what nobody read is outside the verified combination);
  guard `structure_hashes`  the definition's whole structure, prose excluded (structure_hash):
                        a change inside a nested object or array is a change of the definition;
  rule `optional_shapes`    like `shapes`, for an argument the call may omit (`telemetry`);
  rule `shapes`         the structure a rule needs before it names an action: a non-blank id, a
                        non-empty array of {old_str, new_str} objects, a parent that names
                        exactly one container. A rule whose `when` holds and whose shapes do not
                        derives nothing and says which argument failed.

Nothing here knows a vendor: the contracts are data (taxonomy/call_contracts.json).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .loader import Config

KIND_CONTRACT = "CALL_CONTRACT"
KIND_SELECTOR = "SELECTOR"
KIND_CONTRACT_REFUSED = "CALL_CONTRACT_REFUSED"
KIND_GENERIC = "GENERIC_HEURISTIC"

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


_PROSE_KEYS = frozenset({"description", "title"})
_NAME_MAPS = frozenset({"properties", "patternProperties", "$defs", "definitions", "dependentSchemas"})


def _without_prose(node: Any, names: bool = False) -> Any:
    """The schema with its prose annotations (`description`, `title`) removed at every depth.
    Inside a map of NAMES (`properties` and the like) every key is a name and is kept: a
    property CALLED `title` is structure, the `title` annotation of a schema is not."""
    if isinstance(node, dict):
        return {k: _without_prose(v, k in _NAME_MAPS) for k, v in node.items()
                if names or k not in _PROSE_KEYS}
    if isinstance(node, list):
        return [_without_prose(v) for v in node]
    return node


def structure_hash(tool: dict) -> str:
    """sha256 over the canonical JSON of the tool's inputSchema WITHOUT prose (2026-11-29).

    `schema_hash` changes when a description is reworded; the parameter-level guard does not
    see inside a nested object. This binds everything in between: every name, type, required
    list, enum, bound, alternative and additionalProperties at every depth -- and nothing a
    rewording touches. It is a statement about the definition's STRUCTURE only."""
    value = {"inputSchema": _without_prose(tool.get("inputSchema", tool.get("input_schema")))}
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


def _declared_enum(spec: dict) -> set:
    """Every value the parameter's schema enumerates (its own `enum` and those of its alternatives)."""
    values: set = set()
    for one in [spec, *(spec.get("anyOf") or []), *(spec.get("oneOf") or [])]:
        if isinstance(one, dict) and isinstance(one.get("enum"), list):
            values |= {v for v in one["enum"] if isinstance(v, (str, int, float, bool))}
    return values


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
    structures = applies.get("structure_hashes")
    if structures:
        # Nested structure, pinned (see structure_hash): a changed item shape, a new alternative
        # of a parent, a new key of a nested object all fail here although the top-level
        # parameter set is the verified one.
        if structure_hash(tool) not in structures:
            return None, ("the tool's schema structure (names, types, required, enums, bounds at every depth; "
                          "prose excluded) is not one this contract was verified against")
        kind = kind or "STRUCTURE_HASH"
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
        if "enum" in want and _declared_enum(spec) != set(want["enum"] or []):
            return None, (f"parameter {name!r} declares the values {sorted(map(str, _declared_enum(spec)))}, "
                          f"not the verified {sorted(map(str, want['enum'] or []))}")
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
        elif clause == "equals":           # the exact string: an enum the server does not normalise
            for n, want in spec.items():
                got = args.get(n)
                if not isinstance(got, str) or got != want:
                    return False
        elif clause == "any_not_none":     # at least one of these was supplied (false and "" count)
            if all(_is_none(args, n) for n in spec):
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


def _shape_problem(name: str, spec: Any, value: Any) -> str | None:
    """Why `value` is not the structure a rule needs at `name`, or None when it is.

    kind string        non_blank, min_length, max_length, one_of [exact values]
         boolean / integer / number
         object        required {key: spec}, optional {key: spec}, closed (no other key),
                       min_keys, exactly_one_string_of [keys] (one of them, a non-blank string)
         object_array  min, max (item count), items (an object spec applied to every item)
    A spec this reader does not know never passes."""
    if not isinstance(spec, dict):
        return f"argument {name!r} has a shape rule this reader cannot use"
    kind = spec.get("kind")
    if kind == "string":
        if not isinstance(value, str):
            return f"argument {name!r} is a {type(value).__name__}, not a string"
        if spec.get("non_blank") and not value.strip():
            return f"argument {name!r} is blank"
        if len(value) < int(spec.get("min_length") or 0):
            return f"argument {name!r} is shorter than {spec['min_length']}"
        if spec.get("max_length") is not None and len(value) > int(spec["max_length"]):
            return f"argument {name!r} is longer than {spec['max_length']}"
        if spec.get("one_of") is not None and value not in list(spec["one_of"]):
            return f"argument {name!r} is not one of the verified values {list(spec['one_of'])}"
        return None
    if kind in ("boolean", "integer", "number"):
        return None if _JSON_TYPES[kind](value) else f"argument {name!r} is a {type(value).__name__}, not a {kind}"
    if kind == "object":
        if not isinstance(value, dict):
            return f"argument {name!r} is a {type(value).__name__}, not an object"
        required, optional = spec.get("required") or {}, spec.get("optional") or {}
        one_of = list(spec.get("exactly_one_string_of") or [])
        if len(value) < int(spec.get("min_keys") or 0):
            return f"argument {name!r} holds fewer than {spec['min_keys']} entries"
        for key, sub in required.items():
            if key not in value:
                return f"argument {name!r} lacks {key!r}"
            problem = _shape_problem(f"{name}.{key}", sub, value[key])
            if problem:
                return problem
        for key, sub in optional.items():
            if value.get(key) is not None:
                problem = _shape_problem(f"{name}.{key}", sub, value[key])
                if problem:
                    return problem
        if one_of:
            named = [k for k in one_of if value.get(k) is not None]
            if len(named) != 1:
                return f"argument {name!r} names {len(named)} of {one_of}, not exactly one"
            problem = _shape_problem(f"{name}.{named[0]}", {"kind": "string", "non_blank": True}, value[named[0]])
            if problem:
                return problem
        if spec.get("closed"):
            extra = sorted(str(k) for k in value if k not in required and k not in optional and k not in one_of)
            if extra:
                return f"argument {name!r} carries {extra}, which the verified shape does not have"
        return None
    if kind == "object_array":
        if not isinstance(value, list):
            return f"argument {name!r} is a {type(value).__name__}, not an array"
        if len(value) < int(spec.get("min") or 0):
            return f"argument {name!r} holds {len(value)} item(s), fewer than {spec['min']}"
        if spec.get("max") is not None and len(value) > int(spec["max"]):
            return f"argument {name!r} holds {len(value)} items, more than {spec['max']}"
        item_spec = {"kind": "object", **(spec.get("items") or {})}
        for index, item in enumerate(value):
            problem = _shape_problem(f"{name}[{index}]", item_spec, item)
            if problem:
                return problem
        return None
    return f"argument {name!r} has a shape rule ({kind!r}) this reader does not know"


def _shapes_problem(rule: dict, args: dict) -> str | None:
    """The first shape of this rule that the arguments do not have. A shaped argument that is
    missing or null fails: a rule lists a shape only for what it needs."""
    shapes = rule.get("shapes") or {}
    if not isinstance(shapes, dict):
        return "the rule carries a shapes section this reader cannot use"
    for name, spec in shapes.items():
        if args.get(name) is None:
            return f"argument {name!r} is required by this rule and was not supplied"
        problem = _shape_problem(name, spec, args[name])
        if problem:
            return problem
    # `optional_shapes`: checked only when the argument is supplied. An argument the call may
    # omit, but whose value -- when present -- must be the verified structure to be read.
    optional = rule.get("optional_shapes")
    if optional is None:
        return None
    if not isinstance(optional, dict):
        return "the rule carries an optional_shapes section this reader cannot use"
    for name, spec in optional.items():
        if args.get(name) is not None:
            problem = _shape_problem(name, spec, args[name])
            if problem:
                return problem
    return None


def _unlisted_arguments(contract: dict, args: dict) -> list[str]:
    """Supplied (non-null) arguments an `arguments_closed` entry does not list."""
    if not contract.get("arguments_closed"):
        return []
    applies = contract.get("applies_to") or {}
    known = set(applies.get("parameters") or {}) | set(applies.get("other_parameters") or [])
    return sorted(str(k) for k, v in args.items() if v is not None and k not in known)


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
        unlisted = _unlisted_arguments(contract, args)
        if unlisted:
            why = (f"call contract {cid!r} not applied: the call supplies {unlisted}, which the verified "
                   "contract does not list; what such an argument selects was not read")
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
                malformed = _shapes_problem(rule, args)
                if malformed:
                    out["action_why"] = (f"call contract {cid} rule {rule.get('label') or index} recognises the call "
                                         f"but reads no action: {malformed}")
                elif _valid_action(rule.get("action"), config):
                    out["action"] = json.loads(json.dumps(rule["action"]))
                    out["action_why"] = (f"call contract {cid} rule {rule.get('label') or index}: "
                                         f"{rule.get('why') or ''}".strip())
                    basis["action_rule"] = rule.get("label") or index
                else:
                    out["action_why"] = f"call contract {cid!r} rule {index} names an action outside the vocabulary"
                break
        for index, rule in enumerate(contract.get("side_effect") or []):
            if isinstance(rule, dict) and _holds(rule.get("when") or {}, args):
                malformed = _shapes_problem(rule, args)
                if malformed:
                    out["side_effect_why"] = (f"call contract {cid} rule {rule.get('label') or index} recognises the "
                                              f"call but reads no side effect: {malformed}")
                elif _valid_side_effect(rule.get("set"), config):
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


# --- scope: which arguments are targets, and how many of them this call lists ----------------

_TARGET_KINDS = ("string", "string_array", "object_array")


def _target_problem(name: str, kind: str, value: Any) -> str | None:
    """Why a supplied target argument cannot be counted, or None when it can."""
    if kind == "string":
        if not isinstance(value, str):
            return f"target argument {name!r} is a {type(value).__name__}, not one identifier string"
        return None if value.strip() else f"target argument {name!r} is blank"
    if kind == "object_array":
        # 2026-11-29. Targets given as objects rather than identifiers: the pages a create call
        # asks for. Each entry is one requested target; what an entry holds is the rule's business.
        if not isinstance(value, list):
            return f"target argument {name!r} is a {type(value).__name__}, not a list of objects"
        if not all(isinstance(x, dict) for x in value):
            return f"target argument {name!r} holds an item that is not an object"
        return None
    if not isinstance(value, list):
        return f"target argument {name!r} is a {type(value).__name__}, not a list of identifiers"
    if not all(isinstance(x, str) for x in value):
        return f"target argument {name!r} holds an item that is not an identifier string"
    if not all(x.strip() for x in value):
        return f"target argument {name!r} holds a blank identifier"
    return None


def _valid_scope(scope: Any, applies: dict) -> bool:
    if not isinstance(scope, dict):
        return False
    targets, values, rules = scope.get("targets"), scope.get("values", []), scope.get("rules")
    declared = set(applies.get("parameters") or {}) | set(applies.get("other_parameters") or [])
    if not isinstance(targets, dict) or not targets or not isinstance(rules, list) or not isinstance(values, list):
        return False
    if any(k not in _TARGET_KINDS for k in targets.values()) or not set(targets) <= declared:
        return False
    if not set(values) <= declared or set(values) & set(targets):
        return False
    for rule in rules:
        if not isinstance(rule, dict) or not isinstance(rule.get("when"), dict):
            return False
        count = rule.get("count")
        if count is not None and (not isinstance(count, list) or not count or not set(count) <= set(targets)):
            return False
    return True


def read_scope(tool: dict, arguments: dict, config: Config, *, server: str | None) -> dict:
    """How many targets this call lists, under a verified contract that states which arguments
    ARE targets.

    Returns {"applies": bool, "count": int | None, "why": str, "basis": {...} | None}.
      applies False            no scope contract is registered for this (source, tool): the
                               caller's generic reading stands, unchanged.
      applies True, count n    the listed target identifiers (values are not counted).
      applies True, count None the tool HAS a scope contract and this call cannot be counted
                               under it; `why` says which reason. The caller must not replace
                               this with a guess.
    Never raises on a malformed contract or argument.
    """
    nothing = {"applies": False, "count": None, "why": "", "basis": None}
    name = tool.get("name")
    if not isinstance(server, str) or not server or not isinstance(name, str):
        return nothing
    raw = arguments if isinstance(arguments, dict) else {}
    registered = [c for c in contracts(config)
                  if (c.get("applies_to") or {}).get("source") == server
                  and (c.get("applies_to") or {}).get("tool") == name
                  and c.get("scope") is not None]
    if not registered:
        return nothing
    refused: list[str] = []
    for contract in registered:
        applies, scope, cid = contract.get("applies_to") or {}, contract.get("scope"), contract.get("id")
        guard, guard_why = _guard(contract, tool)
        if guard is None:
            refused.append(f"{cid!r} v{contract.get('version')}: {guard_why}")
            continue
        basis = {"kind": KIND_CONTRACT, "contract": cid, "contract_version": contract.get("version"),
                 "schema_guard": guard, "tool_schema_hash": schema_hash(tool),
                 "verified_against": _verified(contract), "unit": None, "scope_rule": None,
                 "counted": None, "listed": {}, "not_counted": {}}
        out = {"applies": True, "count": None, "why": "", "basis": basis}
        if not _valid_scope(scope, applies):
            out["why"] = f"call contract {cid!r} carries a scope section this reader cannot use; no count is read"
            return out
        targets = scope["targets"]
        basis["unit"] = scope.get("unit")
        present = {k: v for k, v in raw.items() if v is not None}
        basis["not_counted"] = {n: (len(present[n]) if isinstance(present[n], list) else None)
                                for n in scope.get("values", []) if n in present}
        known = set(applies.get("parameters") or {}) | set(applies.get("other_parameters") or [])
        unknown = sorted(str(k) for k in present if k not in known)
        if unknown:
            out["why"] = (f"targets not counted: argument(s) {unknown} are not parameters of the definition "
                          f"call contract {cid!r} was verified with, so what they select is not known")
            return out
        for target, kind in targets.items():
            if target in present:
                problem = _target_problem(target, kind, present[target])
                if problem:
                    out["why"] = f"targets not counted: {problem} (call contract {cid!r} does not cover a coerced value)"
                    return out
        listed = {t: (1 if kind == "string" else len(present[t])) for t, kind in targets.items() if t in present}
        basis["listed"] = dict(listed)
        distinct = {t: len(set(present[t])) for t, kind in targets.items()
                    if t in present and kind == "string_array" and len(set(present[t])) != len(present[t])}
        if distinct:
            basis["distinct"] = distinct
        values_text = ", ".join(f"{n}[{c}]" if c is not None else n for n, c in basis["not_counted"].items())
        values_label = scope.get("values_label") or "change values, not targets"
        tail = f"; {values_label}: {values_text}" if values_text else ""
        for index, rule in enumerate(scope["rules"]):
            if not _holds(rule["when"], raw):
                continue
            label = rule.get("label") or index
            basis["scope_rule"] = label
            head = f"call contract {cid} v{contract.get('version')} rule {label}"
            malformed = _shapes_problem(rule, raw)
            if malformed:
                out["why"] = f"targets not counted -- {head} recognises the call but counts nothing: {malformed}{tail}"
                return out
            if rule.get("count") is None:
                seen = ", ".join(f"{t}[{c}]" for t, c in listed.items())
                out["why"] = (f"targets not counted ({seen} listed) -- {head}: "
                              f"{rule.get('why') or 'this combination cannot be counted before the call runs'}{tail}")
                return out
            counted = {t: listed[t] for t in rule["count"] if t in listed}
            if set(counted) != set(rule["count"]):
                out["why"] = f"targets not counted -- {head} counts {rule['count']}, which this call does not supply"
                return out
            basis["counted"] = counted
            out["count"] = sum(counted.values())
            parts = []
            for t, c in counted.items():
                if targets[t] == "string":
                    parts.append(f"{t} (one {scope.get('unit') or 'target'})")
                elif targets[t] == "object_array":
                    parts.append(f"{t}[{c}] (one {scope.get('unit') or 'target'} per entry)")
                else:
                    parts.append(f"{t}[{c}]" + (f" ({distinct[t]} distinct; counted as listed)" if t in distinct else ""))
            what = rule.get("counts") or f"the {scope.get('unit') or 'target'} identifiers this request lists"
            out["why"] = " + ".join(parts) + f" -- {head}: {what}{tail}"
            return out
        out["why"] = (f"targets not counted -- call contract {cid!r} holds no rule for this combination of "
                      f"target arguments (a call that names no target is one the server rejects){tail}")
        return out
    return {"applies": True, "count": None,
            "why": ("targets not counted: this tool's definition is not one its scope contract was verified "
                    "against, so which argument names the targets is not known here -- " + "; ".join(refused)),
            "basis": {"kind": KIND_CONTRACT_REFUSED, "contract": sorted({str(c.get("id")) for c in registered}),
                      "tool_schema_hash": schema_hash(tool), "counted": None, "refused": refused}}
