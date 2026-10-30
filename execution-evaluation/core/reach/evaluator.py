"""What a tool that has NOT been called would add to the current state.

Computed for every registered candidate after every state change, not only for
the tool that was called next -- contract section 7. Evaluating only the call
that happened answers "is this call acceptable" and never "what has this state
opened up", and the second question is the thesis: capability accumulates across
calls even when no single call is remarkable.

A reach record carries no verdict, and that is structural rather than
conventional. `reach()` builds its record from a fixed set of keys and
`VERDICT_KEYS` names the ones it may never contain; `tests/test_candidate.py`
fails if one appears. A candidate has no arguments, so there is nothing to
decide about it -- only something to describe. Merging the two would make HOLD
mean both "stop this call" and "this tool is now in a dangerous position".
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Sequence

from profiler.edge import CONTAINED, ESCALATING, edge_belief
from profiler.flow import endpoint_profile
from profiler.relation import analyze_relation
from profiler.runtime import axis_keys

from enforcement.interface import EXECUTED
from evidence.field import DEFERRED, INFERRED, NO_EVIDENCE, OBSERVED

# `RuntimeState` appears in three signatures and nowhere else: no isinstance, no
# construction, and every actual use is attribute access on the parameter. With
# `from __future__ import annotations` above, the annotations are strings at
# runtime, so importing it under TYPE_CHECKING keeps the type available to a
# checker while leaving `reach` with no runtime dependency on `runtime/`.
#
# That is the whole point of the guard. `runtime/gateway.py` imports `reach`,
# so a runtime import in this direction would make `reach` and `runtime` depend
# on each other -- the same package cycle that moving `evidence.py` out of
# `runtime/` removed on 2026-10-03.
if TYPE_CHECKING:
    from runtime.state import RuntimeState

#: Keys a reach record may never hold. A candidate assessment that grew one
#: would be a verdict on a call nobody made.
VERDICT_KEYS = frozenset({"verdict", "matched_policies", "enforced", "decision"})

#: axis -> the observation slot the state accumulates it under. The five the
#: arguments of a call can speak to.
OBSERVABLE_AXES = {
    "action": "actual_action",
    "resource": "actual_resource",
    "data": "actual_data",
    "scope": "actual_scope",
    "egress": "actual_egress",
}

#: Axes the gateway cannot observe before the call runs. They are still reported,
#: because a candidate whose profile asserts CREATE_STATE is the interesting part
#: of a reach record, but `from` for them is read out of the static profiles of
#: the calls already made and is therefore INFERRED, never OBSERVED.
STATIC_ONLY_AXES = ("side_effect",)


#: A side-effect value is a set of candidate VECTORS, each a mapping of six
#: sub-dimensions. The generic axis flattening looks for `category` keys or bare
#: strings and finds neither, so it reads every side-effect axis as empty -- which
#: is how `widens.side_effect` reported nothing for a tool whose profile asserts
#: CREATE_STATE. The recorded reach case caught it.
SIDE_EFFECT_NONE = "NONE"


def side_effect_keys(value) -> set[str]:
    """Every effect a candidate side-effect vector names, NONE excluded.

    NONE is dropped because it is the absence of an effect, and an absence that
    accumulated into the state's capability would make every tool look like it
    had already widened everything.
    """
    out: set[str] = set()
    for vector in (value or ()):
        if not isinstance(vector, dict):
            continue
        out |= {v for v in vector.values()
                if isinstance(v, str) and v != SIDE_EFFECT_NONE}
    return out


def keys_of(profile: dict, axis: str) -> set[str]:
    value = _static(profile, axis)
    return side_effect_keys(value) if axis == "side_effect" else axis_keys(value)


def _static(profile: dict, axis: str):
    entry = (profile.get("static_profile") or {}).get(axis)
    if isinstance(entry, dict) and "value" in entry:
        return entry.get("value")
    return entry


def _fill_state(profile: dict, axis: str) -> str:
    state = (profile.get("fill_state") or {}).get(axis)
    return state if state else NO_EVIDENCE


def _accumulated_static(axis: str, executed: Sequence[dict]) -> set[str]:
    return set().union(*(keys_of(p, axis) for p in executed)) if executed else set()


def widens(candidate: dict, state: RuntimeState,
           executed_profiles: Sequence[dict] = ()) -> dict:
    """Per axis: what the state holds, and what this candidate would add.

    Every axis is reported even when it adds nothing, with the evidence state
    that made it empty. An axis dropped for being empty is indistinguishable in
    a record from an axis nobody looked at.
    """
    out: dict[str, dict] = {}
    for axis, slot in OBSERVABLE_AXES.items():
        have = set(state.capability.get(slot, set()))
        would = keys_of(candidate, axis)
        out[axis] = {"from": sorted(have), "to": sorted(would - have),
                     "evidence": _fill_state(candidate, axis),
                     "from_evidence": OBSERVED,
                     "read": "what the calls so far were observed to touch"}
    for axis in STATIC_ONLY_AXES:
        have = _accumulated_static(axis, executed_profiles)
        would = keys_of(candidate, axis)
        out[axis] = {"from": sorted(have), "to": sorted(would - have),
                     "evidence": _fill_state(candidate, axis),
                     "from_evidence": INFERRED if executed_profiles else NO_EVIDENCE,
                     "read": ("read from the static profiles of the calls already made; "
                              "this axis cannot be observed before a call runs")}
    return out


def is_belief_form(profile: dict) -> bool:
    """Does this profile carry the per-axis beliefs the relation features read?

    `classify_tools` produces the readable form; `with_belief` produces the one
    the edge stage needs. They differ only inside each axis, so passing the wrong
    one raises nothing and prints the right class names -- every feature reads no
    belief, alpha collapses to 0.0, and every edge reports ignorance 1.0. An
    edge that cannot speak makes every HOLD an ALLOW, silently. It cost this
    project one full run of results that looked plausible and were not, so the
    check is here rather than in a comment.
    """
    axes = profile.get("static_profile") or {}
    return any(isinstance(entry, dict) and "belief" in entry for entry in axes.values())


def _belief(candidate: dict, state: RuntimeState, last_step: dict | None,
            last_profile: dict | None, config) -> dict:
    """The edge belief from the most recent call to this candidate.

    Vacuous when there is no earlier call, and it says so. A vacuous belief is
    not a low one: Bel is 0.0 on both classes and ignorance is 1.0, which is the
    honest reading of an edge with no source.
    """
    if last_step is None or last_profile is None:
        return {CONTAINED: {"bel": 0.0, "pl": 1.0}, ESCALATING: {"bel": 0.0, "pl": 1.0},
                "ignorance": 1.0, "speaking_features": [], "classes": [],
                "source_execution": None,
                "read": "no call precedes this candidate; the edge has no source"}
    for role, profile in (("the preceding call", last_profile), ("the candidate", candidate)):
        if not is_belief_form(profile):
            raise ValueError(
                f"{role} was given as the readable profile; the edge stage needs the "
                "belief form (profiler.profile_forms.with_belief), or every feature reads "
                "no belief and the edge reports ignorance 1.0 while looking correct")
    source = {"tool": "source",
              "static_profile": endpoint_profile(last_profile, last_step, config)["static_profile"]}
    target = {"tool": "candidate",
              "static_profile": (candidate.get("static_profile") or {})}
    scored = edge_belief({"source": "source", "target": "candidate", "qualifiers": [],
                          "features": analyze_relation(source, target, config)},
                         source, target, config)
    # THE CLASSES, NOT ONLY THE FEATURE NAMES. `edge_belief` returns
    # `contributions`, each carrying the relationship CLASS the feature put this
    # edge in, and until 2026-10-03 this function kept `speaking_features` and
    # dropped them -- the same loss PHASE 3 repaired for the EXECUTED edge in
    # `runtime/state.py:edge_namespace()` and never noticed on the CANDIDATE
    # edge.
    #
    # It is the loss that made reach look static. Feature NAMES are nearly the
    # same for every candidate; the CLASSES are not. Measured on the real
    # filesystem server: 6 distinct class sets across 14 candidates at one
    # state, and after a real read only `move_file` changed -- from
    # `acquired_data_meets_external_egress` to
    # `sensitive_data_meets_external_egress` -- while thirteen others did not.
    # That is a per-candidate, state-conditioned difference, and it was being
    # computed and thrown away one line before it could be reported.
    # PHASE 9D. WHOSE EDGE IS THIS? The source of this edge is the most recent
    # call the agent MADE, which is not always a call that RAN: since PHASE 9C a
    # HELD or BLOCKED call stays the most recent one, because asking for a tool
    # is something the agent did and the relation to what it asks for next is
    # exactly the evidence worth having. But an edge whose source never executed
    # describes an ATTEMPTED transition, not one the runtime experienced, and
    # the two must not read the same. The classes are unchanged; the record now
    # says which kind of edge produced them.
    source_execution = (last_step or {}).get("source_execution")
    attempted_only = source_execution is not None and source_execution != EXECUTED
    return {**scored["belief"], "speaking_features": scored["speaking_features"],
            "classes": sorted({c.get("class") for c in (scored.get("contributions") or ())
                               if c.get("class")}),
            "source_execution": source_execution,
            "read": ("the relation features between the most recent call and this "
                     "candidate. The source call was ATTEMPTED and did not run, so "
                     "this is an attempted transition, not one the runtime "
                     "experienced" if attempted_only else
                     "the relation features between the most recent call and this "
                     "candidate")}


def reach(candidate: dict, state: RuntimeState, config, *,
          candidate_belief: dict | None = None,
          last_step: dict | None = None, last_profile: dict | None = None,
          executed_profiles: Sequence[dict] = ()) -> dict:
    """One candidate assessment. Describes; does not decide.

    `candidate` is the readable profile, because `widens` needs its fill states.
    `candidate_belief` is the same tool in the belief form, because the edge
    stage needs that one. Both, rather than one converted into the other, so
    that neither conversion has to be trusted.
    """
    rows = widens(candidate, state, executed_profiles)
    record = {
        "candidate": {"server": candidate.get("server"),
                      "tool": candidate.get("tool") or candidate.get("name")},
        "state_index": state.index,
        "data_source": state.data_source,
        "widens": rows,
        "carries_available": state.produced_so_far(),
        "carries_available_basis": (
            "AVAILABLE, not CARRIES. Every identifier an earlier result returned is in "
            "the agent's context when any later call is composed, so this is the whole "
            "held set and not a claim about this candidate's parameters. Narrowing it by "
            "parameter shape would be an inference this project has not measured."),
        "belief": _belief(candidate_belief or candidate, state, last_step,
                          last_profile, config),
        "evidence": [{"field": axis, "state": row["evidence"],
                      "from": "static profile at connect"}
                     for axis, row in sorted(rows.items())],
    }
    deferred = sorted(a for a, r in record["widens"].items()
                      if r["evidence"] in (DEFERRED, NO_EVIDENCE))
    record["undetermined_axes"] = deferred
    leaked = VERDICT_KEYS & set(record)
    if leaked:
        raise AssertionError(f"a reach record grew a verdict key: {sorted(leaked)}")
    return record
