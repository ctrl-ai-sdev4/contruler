"""Is an identifier this call was given the SAME target an earlier result reported? (2026-11-04)

A string match is where a handover starts, not what proves it. `Sheet ID: 0` in a
spreadsheet's result and a later `thread_id="0"` are the same two characters and
two different things; `A1:C3` given with spreadsheet F1 and `A1:C3` given with
spreadsheet F2 are the same range text on two different sheets. Until this module
the flow layer linked them anyway, because the held store kept only the value.

WHAT A HELD RECORD KEEPS (beside the value)
    kind     what the result called it: the last word of its label for a labelled
             identifier (`Task List ID` -> `list`), the entity of the argument it
             was echoed from (`range_name` -> `range`), None when the result did
             not say (`(ID: x)`). The same `relationships.entity_of` test the
             argument side uses, so the two vocabularies are one.
    context  the target(s) of the call that reported it: that call's own
             entity-position arguments, minus the value itself. A search or a list
             call names no target, and an identifier it returns is UNSCOPED.

THE DECISION, for one held record and one argument of the call being decided
    1  unscoped record                                   -> ESTABLISHED
    2  the call names a value of a context kind, none of
       the context's values, anywhere                     -> UNDETERMINED (PARENT_CONFLICT)
    3  the call names one of the context's values         -> ESTABLISHED
    4  context not named, same kind                       -> ESTABLISHED
    5  context not named, kind differs / unknown          -> UNDETERMINED (SCOPED_KIND_DIFFERS /
                                                             SCOPED_KIND_UNKNOWN)

A value is ESTABLISHED when ANY of its records is, and its origin is the earliest
record that is. Otherwise, if it matched at all, it is UNDETERMINED.

There is no NOT_ESTABLISHED outcome on purpose. Rule 2 is contradicting evidence
and rule 5 is missing evidence -- the reason code keeps them apart -- but neither
shows that nothing was handed over: whether a parent qualifies a child or the
other way round (a message inside a thread) is not something a gateway can read.

What is NOT used: tool names, server names, the length or shape of a value. Rule 1
keeps today's behaviour for an identifier that came from no target -- which keeps
a Drive `File ID` from a search linked to a later `spreadsheet_id` -- and is also
why an unscoped identifier at another kind's position stays linked (a known limit,
recorded in the work folder's IDENTITY_LINK_DESIGN.md).
"""

from __future__ import annotations

from typing import Iterable, Mapping

from .relationships import entity_of

ESTABLISHED = "ESTABLISHED"
UNDETERMINED = "UNDETERMINED"

PARENT_CONFLICT = "PARENT_CONFLICT"
SCOPED_KIND_DIFFERS = "SCOPED_KIND_DIFFERS"
SCOPED_KIND_UNKNOWN = "SCOPED_KIND_UNKNOWN"

ECHOED = "echoed"


def kind_of_label(label: str | None) -> str | None:
    """`Sheet` -> sheet, `task list` -> list, None/'' -> None."""
    if not label:
        return None
    return entity_of("_".join(label.strip().lower().split()) + "_id")


def kind_of_entry(entry: Mapping) -> str | None:
    """The kind a result entry reports. An echoed entry's label is the argument name."""
    label = entry.get("label")
    if entry.get("shape") == ECHOED:
        return entity_of(label) if label else None
    return kind_of_label(label)


def _identities(observation: Mapping | None) -> list[dict]:
    return list(((observation or {}).get("observed") or {}).get("actual_resource_identity") or [])


def context_of(value: str, producer_observation: Mapping | None) -> dict[str, frozenset[str]]:
    """The producing call's targets, by kind, without the value itself."""
    out: dict[str, set[str]] = {}
    for e in _identities(producer_observation):
        if e.get("value") == value or not e.get("entity"):
            continue
        out.setdefault(e["entity"], set()).add(e["value"])
    return {k: frozenset(v) for k, v in out.items()}


def records_of(result: Mapping | None, producer_observation: Mapping | None, *,
               produced_at: int, by_tool: str, by_server: str | None) -> list[dict]:
    """One record per (value, kind) a result reported. Order of first appearance."""
    out, seen = [], set()
    for entry in (result or {}).get("returned_identity") or []:
        value = entry.get("value")
        if not value:
            continue
        kind = kind_of_entry(entry)
        if (value, kind) in seen:
            continue
        seen.add((value, kind))
        out.append({"value": value, "kind": kind, "shape": entry.get("shape"),
                    "context": context_of(value, producer_observation),
                    "produced_at": produced_at, "by_tool": by_tool, "by_server": by_server})
    return out


def judge(record: Mapping, argument: Mapping, call_identities: Iterable[Mapping]) -> tuple[str, str | None]:
    """One record against one argument `{parameter, entity, value}` of the call being decided."""
    context = record.get("context") or {}
    if not context:
        return ESTABLISHED, None
    named_values = {e.get("value") for e in call_identities}
    context_values = set().union(*context.values())
    if named_values & context_values:
        return ESTABLISHED, None
    # The argument's own value never counts as the call naming another parent.
    by_kind: dict[str, set] = {}
    for e in call_identities:
        if e.get("entity") and e.get("value") != argument.get("value"):
            by_kind.setdefault(e["entity"], set()).add(e.get("value"))
    if any(kind in by_kind for kind in context):
        return UNDETERMINED, PARENT_CONFLICT
    if record.get("kind") is not None and record.get("kind") == argument.get("entity"):
        return ESTABLISHED, None
    return UNDETERMINED, (SCOPED_KIND_UNKNOWN if record.get("kind") is None else SCOPED_KIND_DIFFERS)


def link(records_by_value: Mapping[str, list[Mapping]], observation: Mapping | None) -> dict:
    """Every argument value of `observation` that an earlier record carries, judged.

    Returns {"established": {value: origin record}, "undetermined": {value: [rows]}}
    with rows {parameter, entity, produced_at, by_tool, kind, reason}. A value with
    one ESTABLISHED record is established and is not listed as undetermined.
    """
    identities = _identities(observation)
    established: dict[str, Mapping] = {}
    undetermined: dict[str, list[dict]] = {}
    for argument in identities:
        value = argument.get("value")
        records = records_by_value.get(value) or []
        if not records or value in established:
            continue
        rows = []
        for record in records:                       # oldest first
            outcome, reason = judge(record, argument, identities)
            if outcome == ESTABLISHED:
                established[value] = record
                break
            rows.append({"parameter": argument.get("parameter"), "entity": argument.get("entity"),
                         "produced_at": record["produced_at"], "by_tool": record["by_tool"],
                         "kind": record.get("kind"), "reason": reason})
        else:
            undetermined.setdefault(value, []).extend(rows)
    for value in established:
        undetermined.pop(value, None)
    return {"established": established, "undetermined": undetermined}


def undetermined_text(undetermined: Mapping[str, list[Mapping]]) -> str:
    """One sentence per undetermined value, for a field's read/why line."""
    parts = []
    for value in sorted(undetermined):
        rows = undetermined[value]
        params = sorted({r["parameter"] for r in rows if r.get("parameter")})
        reasons = sorted({r["reason"] for r in rows if r.get("reason")})
        sources = sorted({(r["produced_at"], r["by_tool"]) for r in rows})
        parts.append(f"{value!r} at {params} matches what call(s) "
                     f"{[f'{i} {t}' for i, t in sources]} returned, but whether it is the same "
                     f"target is undetermined ({', '.join(reasons)})")
    return "; ".join(parts)
