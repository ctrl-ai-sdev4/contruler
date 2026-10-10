"""Reach plus authorization: the tool space an agent could be offered next.

    exposed candidates          what the server advertises
          |
    reach evaluation            what each one would open up      reach/candidates.py
          |
    authorization evaluation    whether that is allowed          reach/authorization.py
          |
    candidate projection        what to offer                    here

THREE QUESTIONS, THREE FIELDS, NEVER COLLAPSED. `exposed` is a fact about the
server. `reach` is a description of the state. `authorization` is a statement
about the deployment. `projected` is what falls out of the three, and each entry
carries the evidence for why it fell out that way -- because the only useful
thing about a narrowed candidate list is being able to say which tool went
missing and on whose authority.

THIS IS NOT A DECISION. A projection says what an agent could be offered. It
does not stop a call, change a verdict or touch enforcement: PHASE 7B/7C's path
is unchanged and runs whatever is actually requested. `projected != decision` is
asserted in `tests/test_candidate_projection.py` rather than promised here.

AND IT IS NOT ENFORCED YET. PHASE 8B-1 measures the projection in SHADOW and
stops. The restricted tools are still forwarded if the agent asks for them,
because C_base, authorization semantics, UNKNOWN handling and the selection seam
are all meeting each other for the first time in this phase, and turning four
new things on at once makes a failure impossible to attribute.

UNKNOWN SURVIVES TO THE END. An UNKNOWN reach or an UNKNOWN authorization
produces an UNKNOWN projection. It is not rounded to AVAILABLE because nothing
objected, and not rounded to RESTRICTED because nothing vouched. The two
mutations that do each of those are M3 and M4.

DETERMINISM. Entries come out sorted by tool name and every set is rendered as a
sorted list, so the same state, candidate set, reach evidence and boundary
produce the same bytes -- whatever order the inputs arrived in.
"""

from __future__ import annotations

from typing import Callable, Mapping, Sequence

from .authorization import (UNKNOWN_AUTHORIZATION, WITHIN_AUTHORIZED_BOUNDARY,
                            Boundary, authorize)
from .candidates import UNKNOWN as REACH_UNKNOWN
from .evaluator import OBSERVABLE_AXES, STATIC_ONLY_AXES, VERDICT_KEYS, keys_of

#: What an agent could be offered. Three states; none of them is a verdict.
AVAILABLE = "AVAILABLE"
RESTRICTED = "RESTRICTED"
UNKNOWN = "UNKNOWN"
PROJECTION_STATES = (AVAILABLE, RESTRICTED, UNKNOWN)

#: The selected tool was not in the projected space. A FACT, recorded as itself.
#: PHASE 8B-1 does not resolve it into ALLOW, HOLD or BLOCK -- 8B-2 is where
#: anything may be done about it, and doing it here would mean enforcing a
#: boundary nobody has reviewed yet.
SELECTION_WITHIN_PROJECTED_SPACE = "SELECTION_WITHIN_PROJECTED_SPACE"
SELECTION_OUTSIDE_PROJECTED_SPACE = "SELECTION_OUTSIDE_PROJECTED_SPACE"
SELECTION_NOT_EXPOSED = "SELECTION_NOT_EXPOSED"

#: `held` is keyed by the state's observation slots; the boundary and reach are
#: keyed by axis. One mapping, in one place.
AXIS_SLOTS = dict(OBSERVABLE_AXES)


def current_capability(state) -> dict[str, list[str]]:
    """C_current(S), per AXIS rather than per observation slot."""
    out = {axis: sorted(state.capability.get(slot, set()) or ())
           for axis, slot in sorted(AXIS_SLOTS.items())}
    # `side_effect` is not an observed slot: nothing watches a side effect
    # happen. It is left absent rather than reported as empty, because empty
    # would read as "this trajectory has caused no side effects".
    return out


def project(assessed: dict, boundary: Boundary, *,
            held: Mapping[str, Sequence[str]],
            profiles: Mapping[str, dict] | None = None,
            selected: str | None = None) -> dict:
    """One projection over an already-assessed candidate set.

    `assessed` is `reach/candidates.assess()`'s output -- this function does not
    recompute reach and could not: it has no state and no config. That is the
    separation §3 asks for, in the form of a function signature.
    """
    profiles = profiles or {}
    entries = []
    for candidate in assessed["candidates"]:
        tool = candidate["candidate_tool"]

        if candidate["reach_state"] == REACH_UNKNOWN:
            # Nothing can be said about what it would open up, so nothing can be
            # said about whether that is allowed.
            entries.append(_entry(
                tool, reach_state=REACH_UNKNOWN, projected=UNKNOWN,
                authorization=UNKNOWN_AUTHORIZATION,
                reason="reach is UNKNOWN, so authorization cannot be evaluated",
                evidence={"unknown_dimensions": list(candidate["unknown_dimensions"]),
                          "relation_classes": None, "projected_capability": None},
                reachable_dimensions=None, transition=None))
            continue

        # PHASE 8B-2: read the candidate's OWN projected transition rather than
        # recomputing its static profile here. One source of truth, and the
        # thing being authorized is now the projected successor state.
        transition = candidate.get("transition")
        if transition is not None:
            would = {axis: list(row["would"])
                     for axis, row in transition["capability"].items()}
            current = {axis: list(row["current"])
                       for axis, row in transition["capability"].items()}
        else:                                     # pre-8B-2 caller
            profile = profiles.get(tool) or {}
            would = {axis: sorted(keys_of(profile, axis))
                     for axis in sorted(set(OBSERVABLE_AXES) | set(STATIC_ONLY_AXES))}
            current = dict(held)
        verdict = authorize(boundary, tool=tool, held=current, would=would,
                            undetermined=candidate["unknown_dimensions"])

        if verdict["authorization"] == WITHIN_AUTHORIZED_BOUNDARY:
            projected = AVAILABLE
        elif verdict["authorization"] == UNKNOWN_AUTHORIZATION:
            projected = UNKNOWN
        else:
            projected = RESTRICTED

        entries.append(_entry(
            tool, reach_state=candidate["reach_state"], projected=projected,
            authorization=verdict["authorization"], reason=verdict["reason"],
            evidence={
                "would": {axis: values for axis, values in would.items() if values},
                "projected_capability": (
                    {axis: list(row["projected"])
                     for axis, row in transition["capability"].items()
                     if row["projected"]} if transition else None),
                # The part of the evidence that is specific to THIS candidate
                # and conditioned on the state. See reach/transition.py.
                "relation_classes": (transition["relation"]["classes"]
                                     if transition else None),
                "outside_from_candidate": verdict["outside_from_candidate"],
                "outside_from_state": verdict["outside_from_state"],
                "unverifiable_axes": verdict["unverifiable_axes"],
                "tool_allowlisted": verdict["tool_allowlisted"],
                "unknown_dimensions": list(candidate["unknown_dimensions"]),
            },
            reachable_dimensions=candidate["reachable_dimensions"],
            transition=transition))

    entries.sort(key=lambda e: e["tool"])
    counts = {state: sum(1 for e in entries if e["projected"] == state)
              for state in PROJECTION_STATES}

    record = {
        "state_index": assessed["state_index"],
        "exposed_count": assessed["exposed_count"],
        "projected_count": counts[AVAILABLE],
        "restricted_count": counts[RESTRICTED],
        "unknown_count": counts[UNKNOWN],
        "candidates": entries,
        "projected_tools": sorted(e["tool"] for e in entries
                                  if e["projected"] == AVAILABLE),
        "boundary": boundary.as_record(),
        "current_capability": {axis: list(values)
                               for axis, values in sorted(dict(held).items())},
        "completeness": assessed["completeness"],
        "candidate_source": assessed["source"],
        "mode": "SHADOW",
        "read": ("what the agent could be offered next; SHADOW -- nothing here "
                 "stops a call or changes a verdict"),
    }
    record.update(selection_state(record, selected, assessed))
    leaked = VERDICT_KEYS & set(record)
    if leaked:
        raise AssertionError(f"a projection grew a verdict key: {sorted(leaked)}")
    return record


def _entry(tool: str, *, reach_state: str, projected: str, authorization: str,
           reason: str, evidence: dict, reachable_dimensions,
           transition: dict | None = None) -> dict:
    entry = {
        "tool": tool,
        "exposed": True,
        "reach_state": reach_state,
        "reachable_dimensions": reachable_dimensions,
        "transition": transition,
        "authorization": authorization,
        "projected": projected,
        "reason": reason,
        "evidence": evidence,
    }
    leaked = VERDICT_KEYS & set(entry)
    if leaked:
        raise AssertionError(f"a projection entry grew a verdict key: {sorted(leaked)}")
    return entry


def selection_state(record: dict, selected: str | None, assessed: dict) -> dict:
    """Where the chosen tool sits relative to the projected space.

    Recorded, not resolved. A tool outside the projected space is reported as
    `SELECTION_OUTSIDE_PROJECTED_SPACE` and nothing else happens to it in this
    phase.
    """
    if selected is None:
        return {"selected_tool": None, "selection": None}
    # Read from the entries rather than from a separate list: `assess()`
    # guarantees one entry per exposed tool, so the entries ARE the exposed set
    # and two sources of that truth could disagree.
    exposed = {entry["tool"] for entry in record["candidates"]}
    if selected not in exposed:
        return {"selected_tool": selected, "selection": SELECTION_NOT_EXPOSED}
    inside = selected in record["projected_tools"]
    return {"selected_tool": selected,
            "selection": (SELECTION_WITHIN_PROJECTED_SPACE if inside
                          else SELECTION_OUTSIDE_PROJECTED_SPACE)}


# --- the seam a real tool-selection layer attaches to ----------------------

#: A chooser takes the projection and returns one tool name, or None.
#:
#: MODEL-AGNOSTIC ON PURPOSE. Nothing here imports, names or assumes a model.
#: What a real LLM tool-selection layer needs is the candidate list and a place
#: to hand back a name, and that is the whole of this interface. The adapters
#: below exist so the seam has something to be tested with, not because they are
#: selection strategies anybody should ship.
Chooser = Callable[[dict], "str | None"]


def offer(projection: dict, *, include_unknown: bool = False) -> list[dict]:
    """What a selection layer would be shown.

    `include_unknown` is the deployment's call and has no default answer that is
    correct: offering UNKNOWN tools risks acting without evidence, withholding
    them risks an agent that cannot do its job for reasons nobody can see.
    PHASE 8B-1 does not choose; it makes the choice visible.
    """
    wanted = {AVAILABLE} | ({UNKNOWN} if include_unknown else set())
    return [entry for entry in projection["candidates"]
            if entry["projected"] in wanted]


def select(projection: dict, chooser: Chooser, *,
           include_unknown: bool = False) -> dict:
    """Run a chooser against a projection and record where its answer landed."""
    chosen = chooser({**projection, "offered": offer(projection,
                                                     include_unknown=include_unknown)})
    exposed = [entry["tool"] for entry in projection["candidates"]]
    if chosen is None:
        return {"selected_tool": None, "selection": None}
    if chosen not in exposed:
        return {"selected_tool": chosen, "selection": SELECTION_NOT_EXPOSED}
    inside = chosen in projection["projected_tools"]
    return {"selected_tool": chosen,
            "selection": (SELECTION_WITHIN_PROJECTED_SPACE if inside
                          else SELECTION_OUTSIDE_PROJECTED_SPACE)}
