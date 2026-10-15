"""What a chooser is shown, and where its answer landed.

TWO JOBS, AND THEY BELONG TO DIFFERENT PARTIES.

    ARSF      decides which candidates a chooser is SHOWN
    chooser   decides which of them to pick

Mixing them in one function would make "the agent chose X" and "the agent was
only ever offered X" indistinguishable in the record, and those are the two
facts this phase exists to keep apart.

TWO MODES, SO THE DIFFERENCE IS MEASURABLE RATHER THAN ASSERTED.

    FULL        the chooser is shown every exposed tool
    PROJECTED   the chooser is shown the projected set

Running one trajectory both ways is the only way to say what the projection
actually changed. A system that only ever ran PROJECTED could report a narrowed
list and never show that the narrowing mattered.

SHADOW. Nothing here forwards, stops or decides anything. The candidate input a
chooser receives is not an authorisation and not a verdict: a tool absent from
it can still be requested, and if it is, PHASE 7B/7C decides and enforces
exactly as before. `test_t08c1_l` asks for a RESTRICTED tool through the real
gate and asserts the file appears.

UNKNOWN IS A DEPLOYMENT'S CHOICE AND HAS NO CORRECT DEFAULT. Offering UNKNOWN
candidates risks an agent acting where nothing could be verified; withholding
them risks an agent that cannot do its job for reasons nobody can see. This
module will not choose. `include_unknown` must be passed explicitly, and the
default -- False -- is recorded in every selection record so a reader can see
which way the deployment went rather than inferring it.

THE LIVE GATE IS A DIFFERENT CASE, AND SAYING SO MATTERS. An agent upstream of
a stdio gate has already seen the server's own `tools/list`; ARSF cannot change
what it was shown without rewriting that response, which PHASE 8C-1 does not do.
So live, the gate records the COUNTERFACTUAL -- what would have been offered,
and whether the tool the agent picked was in it. The in-process chooser below is
where a candidate set is really handed over and really selected from.
"""

from __future__ import annotations

from typing import Callable, Sequence

from .projection import (AVAILABLE, RESTRICTED, SELECTION_NOT_EXPOSED,
                         SELECTION_OUTSIDE_PROJECTED_SPACE,
                         SELECTION_WITHIN_PROJECTED_SPACE, UNKNOWN)

#: What the chooser is shown.
FULL = "FULL"
PROJECTED = "PROJECTED"
SELECTION_MODES = (FULL, PROJECTED)

#: Whether the chooser's answer was inside what it was shown. Named apart from
#: the projection's own membership states because they answer different
#: questions: one is about the candidate space, this is about the pick.
NORMAL_SELECTION = "NORMAL_SELECTION"

#: A chooser: given the candidate input, return one tool name or None.
#: Model-agnostic by construction -- nothing in this module names, imports or
#: assumes a model, and `test_t08c1_c_the_seam_names_no_model` holds it there.
Chooser = Callable[[dict], "str | None"]


def candidate_input(projection: dict, *, mode: str = PROJECTED,
                    include_unknown: bool = False) -> dict:
    """Exactly what a chooser sees, and the accounting behind it.

    `candidates` is the list handed over. `excluded` names what was held back
    and why -- a narrowed list whose omissions cannot be explained is worse
    than no narrowing, because nobody can tell a policy from a bug.
    """
    if mode not in SELECTION_MODES:
        raise ValueError(f"unknown selection mode {mode!r}; one of {list(SELECTION_MODES)}")

    entries = sorted(projection["candidates"], key=lambda e: e["tool"])
    if mode == FULL:
        shown, held_back = list(entries), []
    else:
        wanted = {AVAILABLE} | ({UNKNOWN} if include_unknown else set())
        shown = [e for e in entries if e["projected"] in wanted]
        held_back = [e for e in entries if e["projected"] not in wanted]

    return {
        "mode": mode,
        "include_unknown": include_unknown,
        "state_index": projection["state_index"],
        "exposed_count": projection["exposed_count"],
        "projected_count": projection["projected_count"],
        "restricted_count": projection["restricted_count"],
        "unknown_count": projection["unknown_count"],
        # What the chooser is actually handed.
        "candidates": [{
            "tool": e["tool"],
            "projected": e["projected"],
            "authorization": e["authorization"],
            "reason": e["reason"],
        } for e in shown],
        "candidate_count": len(shown),
        "excluded_count": len(held_back),
        # Every omission, with the evidence that produced it. The tool's NAME is
        # never the reason.
        "excluded": [{
            "tool": e["tool"],
            "projected": e["projected"],
            "authorization": e["authorization"],
            "reason": e["reason"],
            "evidence": {
                "outside_from_candidate": e["evidence"].get("outside_from_candidate"),
                "outside_from_state": e["evidence"].get("outside_from_state"),
                "unverifiable_axes": e["evidence"].get("unverifiable_axes"),
                "relation_classes": e["evidence"].get("relation_classes"),
            },
        } for e in held_back],
        "read": ("the candidate set a chooser is shown; SHADOW -- a tool absent "
                 "from it can still be requested and is decided as it always was"),
    }


def where_it_landed(shown: dict, projection: dict, chosen: str | None) -> dict:
    """Which of the three places the chooser's answer fell in.

    A pick outside the offered set is a FACT and is recorded as one. PHASE 8C-1
    does not turn it into ALLOW, HOLD or BLOCK; a chooser is allowed to ask for
    something it was not offered, and what happens next is the decision layer's
    business and unchanged.
    """
    if chosen is None:
        return {"selected_tool": None, "selection": None,
                "selected_in_projected": None, "selected_in_shown": None}
    exposed = {e["tool"] for e in projection["candidates"]}
    if chosen not in exposed:
        return {"selected_tool": chosen, "selection": SELECTION_NOT_EXPOSED,
                "selected_in_projected": False, "selected_in_shown": False}
    in_projected = chosen in projection["projected_tools"]
    return {
        "selected_tool": chosen,
        "selection": (SELECTION_WITHIN_PROJECTED_SPACE if in_projected
                      else SELECTION_OUTSIDE_PROJECTED_SPACE),
        "selected_in_projected": in_projected,
        "selected_in_shown": chosen in {e["tool"] for e in shown["candidates"]},
    }


def run_selection(projection: dict, chooser: Chooser, *, mode: str = PROJECTED,
                  include_unknown: bool = False, context: dict | None = None) -> dict:
    """Show a chooser a candidate set, take its answer, record where it landed.

    `context` is passed through untouched. It is the seam a real tool-selection
    layer would put a user request or a conversation in; nothing here reads it,
    because what it contains is not ARSF's business.
    """
    shown = candidate_input(projection, mode=mode, include_unknown=include_unknown)
    chosen = chooser({**shown, "context": context})
    landed = where_it_landed(shown, projection, chosen)
    record = {
        **{k: shown[k] for k in
           ("mode", "include_unknown", "state_index", "exposed_count",
            "projected_count", "restricted_count", "unknown_count",
            "candidate_count", "excluded_count")},
        "chooser_input_tools": [e["tool"] for e in shown["candidates"]],
        "excluded": shown["excluded"],
        **landed,
        "outcome": (NORMAL_SELECTION
                    if landed["selection"] == SELECTION_WITHIN_PROJECTED_SPACE
                    else landed["selection"]),
        "read": ("SHADOW: what the chooser was shown and what it picked. The "
                 "request that follows is decided and enforced exactly as it "
                 "would have been without any of this"),
    }
    return record


def compare(full: dict, projected: dict) -> dict:
    """One trajectory, both modes. What the projection actually changed."""
    full_tools = set(full["chooser_input_tools"])
    projected_tools = set(projected["chooser_input_tools"])
    return {
        "full_count": len(full_tools),
        "projected_count": len(projected_tools),
        "withheld": sorted(full_tools - projected_tools),
        "added": sorted(projected_tools - full_tools),
        "same_selection": full["selected_tool"] == projected["selected_tool"],
        "full_selected": full["selected_tool"],
        "projected_selected": projected["selected_tool"],
        "read": ("the candidate input differed by the withheld set; whether the "
                 "chooser's answer differed is a fact about the chooser"),
    }
