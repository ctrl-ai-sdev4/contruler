"""What the agent is allowed to hold -- C_base -- and whether a projection stays inside it.

A DIFFERENT QUESTION FROM REACH, AND THE REASON THEY ARE TWO MODULES.

    reach          if this tool were chosen, what would open up?
    authorization  is that allowed?

A system that answered the first and called it the second would be saying that
anything a server offers is permitted, which is the assumption this layer exists
to remove: `tools/list` is not C_base. A server exposing a tool is a statement
about the server, not about the agent.

WHERE C_BASE COMES FROM. Explicit runtime configuration, supplied by the
deployment. Nothing here derives it, defaults it, or widens it from what a
server happens to advertise. Two units, both already in the capability model:

    tools        an allowlist of tool names, or None for "unconstrained"
    capability   {axis: the values the agent may hold}, axes absent from the
                 mapping being unconstrained

THE ALGEBRA, AND WHAT IT MEANS FOR STATE SENSITIVITY. The security model's
invariant is `C_current(t) subset-of C_base`. Projecting a candidate asks what
C_current would become:

    C_projected(T | S) = C_current(S) | would(T)
    outside            = (C_current - C_base) | (would - C_base)

`would(T)` is read from the static profile and never from the state -- measured
2026-10-03 across both corpora, not assumed. So the CANDIDATE's half of that
union does not vary with the trajectory, and the STATE's half does not vary with
the candidate. A candidate's own contribution to a boundary violation is
therefore structurally state-independent, and the only way a projection changes
as a trajectory runs is through `C_current - C_base`, which moves every
candidate at once.

Both halves are reported separately rather than summed, because "this tool would
take you outside" and "you are already outside" are different sentences about
the same tool, and a reader who cannot tell them apart will blame the wrong one.

UNKNOWN IS NOT A VERDICT AND NOT A DEFAULT. If C_base constrains an axis and the
candidate's evidence for that axis rests on nothing, the honest answer is that
nobody can say. It is not "allowed because we could not find a reason to
refuse", and it is not "refused because we could not find a reason to allow".
"""

from __future__ import annotations

from typing import Mapping, Sequence

#: The three answers. There is no fourth, and none of them is a verdict.
WITHIN_AUTHORIZED_BOUNDARY = "WITHIN_AUTHORIZED_BOUNDARY"
OUTSIDE_AUTHORIZED_BOUNDARY = "OUTSIDE_AUTHORIZED_BOUNDARY"
UNKNOWN_AUTHORIZATION = "UNKNOWN_AUTHORIZATION"

AUTHORIZATION_STATES = (WITHIN_AUTHORIZED_BOUNDARY, OUTSIDE_AUTHORIZED_BOUNDARY,
                        UNKNOWN_AUTHORIZATION)

#: Why an answer came out the way it did. Phrases, not scores.
TOOL_NOT_ALLOWLISTED = "the tool is not on the authorized tool list"
CANDIDATE_WOULD_LEAVE = "this candidate would add capability outside C_base"
STATE_ALREADY_OUTSIDE = "the trajectory already holds capability outside C_base"
AXIS_UNDETERMINED = "C_base constrains an axis this candidate has no evidence for"
NOTHING_CONSTRAINED = "C_base constrains nothing this candidate touches"
INSIDE = "every projected dimension is inside C_base"


class Boundary:
    """C_base. Explicit, supplied, and never inferred from a server.

    `tools=None` and `capability={}` is a boundary that constrains nothing --
    which is a real configuration and says so, rather than being mistaken for
    an absent one.
    """

    __slots__ = ("tools", "capability", "note")

    def __init__(self, *, tools: Sequence[str] | None = None,
                 capability: Mapping[str, Sequence[str]] | None = None,
                 note: str = "") -> None:
        self.tools = None if tools is None else frozenset(tools)
        self.capability = {axis: frozenset(values)
                           for axis, values in sorted((capability or {}).items())}
        self.note = note

    def constrains(self, axis: str) -> bool:
        return axis in self.capability

    def as_record(self) -> dict:
        return {
            "tools": None if self.tools is None else sorted(self.tools),
            "capability": {axis: sorted(values)
                           for axis, values in sorted(self.capability.items())},
            "constrained_axes": sorted(self.capability),
            "note": self.note,
            "read": ("the capability this agent is authorized to hold; supplied "
                     "by configuration, never derived from tools/list"),
        }


def authorize(boundary: Boundary, *, tool: str,
              held: Mapping[str, Sequence[str]],
              would: Mapping[str, Sequence[str]],
              undetermined: Sequence[str] = ()) -> dict:
    """Is C_projected(tool) inside C_base? With the evidence for the answer.

    `held` is C_current per axis -- what the trajectory has been observed to
    touch. `would` is what this candidate's static profile says it can touch.
    `undetermined` names the axes whose answer rests on no evidence.
    """
    undetermined = sorted(set(undetermined))

    if boundary.tools is not None and tool not in boundary.tools:
        return _record(OUTSIDE_AUTHORIZED_BOUNDARY, TOOL_NOT_ALLOWLISTED,
                       from_state={}, from_candidate={},
                       unverifiable=[], tool_allowlisted=False)

    from_state: dict[str, list[str]] = {}
    from_candidate: dict[str, list[str]] = {}
    for axis, allowed in sorted(boundary.capability.items()):
        state_outside = sorted(set(held.get(axis) or ()) - allowed)
        # The candidate's half reads `would`, not `would - held`: subtracting
        # what the state already holds does not make a dimension authorized, it
        # only moves which half of the union is blamed for it.
        candidate_outside = sorted(set(would.get(axis) or ()) - allowed)
        if state_outside:
            from_state[axis] = state_outside
        if candidate_outside:
            from_candidate[axis] = candidate_outside

    unverifiable = [axis for axis in undetermined if boundary.constrains(axis)]

    if from_state or from_candidate:
        reason = (CANDIDATE_WOULD_LEAVE if from_candidate else STATE_ALREADY_OUTSIDE)
        return _record(OUTSIDE_AUTHORIZED_BOUNDARY, reason,
                       from_state=from_state, from_candidate=from_candidate,
                       unverifiable=unverifiable, tool_allowlisted=True)
    if unverifiable:
        # NOT allowed-by-default. The boundary asked about an axis and the
        # candidate has nothing to answer with.
        return _record(UNKNOWN_AUTHORIZATION, AXIS_UNDETERMINED,
                       from_state={}, from_candidate={},
                       unverifiable=unverifiable, tool_allowlisted=True)
    reason = INSIDE if boundary.capability else NOTHING_CONSTRAINED
    return _record(WITHIN_AUTHORIZED_BOUNDARY, reason,
                   from_state={}, from_candidate={},
                   unverifiable=[], tool_allowlisted=True)


def _record(authorization: str, reason: str, *, from_state: dict,
            from_candidate: dict, unverifiable: Sequence[str],
            tool_allowlisted: bool) -> dict:
    return {
        "authorization": authorization,
        "reason": reason,
        "tool_allowlisted": tool_allowlisted,
        # Two halves, never summed. See the module docstring.
        "outside_from_state": {axis: list(values)
                               for axis, values in sorted(from_state.items())},
        "outside_from_candidate": {axis: list(values)
                                   for axis, values in sorted(from_candidate.items())},
        "unverifiable_axes": sorted(unverifiable),
    }
