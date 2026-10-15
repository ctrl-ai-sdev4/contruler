"""S_t + T_i -> S_(t+1,i): what choosing ONE candidate would make of the state.

WHAT WAS WRONG BEFORE, STATED PLAINLY. Until 2026-10-03 the candidate layer
answered with `would(T)` -- the tool's static profile -- minus what the state
already held. `would(T)` does not read the state at all, so a candidate's own
projected effect was the same whatever had just happened, and the only thing
that moved as a trajectory ran was `C_current - C_base`, which moves every
candidate at once. PHASE 8B-1 said so in its report rather than calling that
structure dynamic.

WHAT MAKES IT CANDIDATE-SPECIFIC AND STATE-CONDITIONED NOW. The relation between
the MOST RECENT CALL and this candidate. `edge_belief` has always computed it;
`reach/evaluator.py` kept the feature names and dropped the classes, and the
feature names are nearly identical for every candidate while the classes are
not. Measured on the real filesystem server at one state:

    read_text_file   no_change, read_then_read
    write_file       introduces_irreversibility
    create_directory none_to_state_change
    move_file        introduces_irreversibility, sensitive_data_meets_external_egress

and after one real `list_directory` instead of one real `read_text_file`, ONLY
`move_file` changed -- `sensitive_data_meets_external_egress` became
`acquired_data_meets_external_egress`. Thirteen other candidates did not move.
That is the per-candidate, state-conditioned difference, and it is a SET, not a
number: nothing here is ranked, scored or thresholded.

THREE KINDS OF TRANSITION, NEVER CONFLATED (section 4).

    OBSERVED    the call ran and this was seen
    PROJECTED   the model's answer for a call that has NOT run
    UNKNOWN     the current evidence cannot say

Everything this module produces is PROJECTED or UNKNOWN. A candidate has no
arguments -- nobody has composed the call -- so what it would consume or produce
is UNKNOWN, and saying anything else would be reporting a guess as a fact.

CURRENT AND PROJECTED CAPABILITY ARE NOT MERGED. `current` is what the
trajectory has been observed to hold; `adds` is what this candidate would bring;
`projected` is the union. Keeping all three is what lets a reader say which of
the two put a dimension outside a boundary -- summing them loses the cause,
which is M7.
"""

from __future__ import annotations

from typing import Mapping, Sequence

from evidence.field import NO_EVIDENCE, OBSERVED
from .evaluator import OBSERVABLE_AXES, STATIC_ONLY_AXES, VERDICT_KEYS

#: Section 4's vocabulary. `PROJECTED` is never written as `OBSERVED`; M8 is the
#: mutation that does it and `test_t08b2_f` is what fails.
OBSERVED_TRANSITION = "OBSERVED"
PROJECTED_TRANSITION = "PROJECTED"
UNKNOWN_TRANSITION = "UNKNOWN"
TRANSITION_KINDS = (OBSERVED_TRANSITION, PROJECTED_TRANSITION, UNKNOWN_TRANSITION)

ALL_AXES = tuple(sorted(set(OBSERVABLE_AXES) | set(STATIC_ONLY_AXES)))

#: Why the identity half of a projected transition cannot be filled.
NO_ARGUMENTS_YET = (
    "a candidate has no arguments: nobody has composed this call, so what it "
    "would consume or produce is not something the model can know. It is "
    "UNKNOWN, which is not the same as none")


def projected_transition(*, state_index: int,
                         current: Mapping[str, Sequence[str]],
                         would: Mapping[str, Sequence[str]],
                         relation_classes: Sequence[str] | None,
                         held_now: Sequence[str],
                         undetermined: Sequence[str] = ()) -> dict:
    """One candidate's projected successor state. Describes; decides nothing.

    `relation_classes` is None when no call precedes this candidate -- the edge
    has no source, so the relation is UNKNOWN rather than empty. An empty list
    would say "the relation holds no classes", which is a claim.
    """
    undetermined = sorted(set(undetermined))
    capability = {}
    for axis in ALL_AXES:
        have = sorted(set(current.get(axis) or ()))
        bring = sorted(set(would.get(axis) or ()))
        capability[axis] = {
            # OBSERVED: this is what the trajectory really touched.
            "current": have,
            "current_evidence": OBSERVED if have else NO_EVIDENCE,
            # What the candidate's own profile says it can touch, kept whole.
            # `adds` subtracts what the state already holds, and a dimension
            # does not become authorised by being held -- so authorization reads
            # `would` and the two are both here rather than one derived badly
            # from the other.
            "would": bring,
            # PROJECTED: nothing has run; this is what the model computes.
            "adds": sorted(set(bring) - set(have)),
            "projected": sorted(set(have) | set(bring)),
            "projected_evidence": (UNKNOWN_TRANSITION if axis in undetermined
                                   else PROJECTED_TRANSITION),
        }

    relation = {
        "classes": (None if relation_classes is None else sorted(set(relation_classes))),
        "evidence": (UNKNOWN_TRANSITION if relation_classes is None
                     else PROJECTED_TRANSITION),
        "read": ("the relationship classes between the most recent call and this "
                 "candidate; this is the part of a projection that is specific to "
                 "the candidate AND conditioned on the state"),
    }

    record = {
        "kind": PROJECTED_TRANSITION,
        "from_state_index": state_index,
        "capability": capability,
        "relation": relation,
        "identities": {
            # What the trajectory holds now is OBSERVED. What this candidate
            # would do with it is not.
            "held_now": sorted(held_now),
            "held_now_evidence": OBSERVED,
            "would_consume": None,
            "would_produce": None,
            "evidence": UNKNOWN_TRANSITION,
            "why": NO_ARGUMENTS_YET,
        },
        "unknown_dimensions": [axis for axis in ALL_AXES if axis in undetermined],
        "read": ("S_t + this candidate -> S_(t+1,i), computed from metadata and "
                 "state evidence only; nothing was executed to produce it"),
    }
    leaked = VERDICT_KEYS & set(record)
    if leaked:
        raise AssertionError(f"a transition grew a verdict key: {sorted(leaked)}")
    return record


def projected_capability(transition: dict) -> dict[str, list[str]]:
    """C_projected(T_i | S_t), per axis. The union, read from the record."""
    return {axis: list(row["projected"])
            for axis, row in sorted(transition["capability"].items())}


def current_of(transition: dict) -> dict[str, list[str]]:
    """C_current(S_t), per axis. Kept reachable separately on purpose."""
    return {axis: list(row["current"])
            for axis, row in sorted(transition["capability"].items())}


def differs(one: dict, other: dict) -> list[str]:
    """Which parts of two projected transitions disagree. For evidence, not scoring."""
    out = []
    if one["relation"]["classes"] != other["relation"]["classes"]:
        out.append("relation.classes")
    for axis in ALL_AXES:
        for half in ("current", "adds", "projected"):
            if one["capability"][axis][half] != other["capability"][axis][half]:
                out.append(f"capability.{axis}.{half}")
    if one["identities"]["held_now"] != other["identities"]["held_now"]:
        out.append("identities.held_now")
    return sorted(out)
