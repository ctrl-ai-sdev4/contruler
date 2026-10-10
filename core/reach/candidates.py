"""Which tools COULD be chosen next, and what each of them would add.

Two steps that must not be one step.

    candidate enumeration   which tools the server exposes right now
    reach evaluation        what each of them would add to the state

They are separated here because collapsing them hides the only failure that
matters at this layer. A pipeline that enumerates one tool and evaluates it
perfectly reports "reach evaluation complete" and has answered a different
question from the one asked: not "what has this state opened up" but "is this
one call acceptable". `candidate_set()` counts; `assess()` evaluates; and
`completeness` is a field rather than an assumption.

WHAT IS AND IS NOT CLAIMED HERE.

    reach         what a candidate would ADD to the state, per axis, with the
                  evidence state that produced each answer. `reach/evaluator.py`
                  already defines this and it is not redefined here.
    NOT a score   there is no number, no ordering, no threshold and no
                  aggregate. A candidate that would add EXTERNAL_CAPABLE is not
                  "riskier" than one that would add nothing; it is a different
                  description.
    NOT a verdict `VERDICT_KEYS` is checked on every record this module builds,
                  the same way `reach()` checks its own.

UNKNOWN IS NOT SAFE, AND IT IS NOT EMPTY. A tool the server exposes and the
profiled corpus does not know cannot be reach-evaluated at all. Its entry says
`reach_state: UNKNOWN` and its `reachable_dimensions` is `None` -- not `{}`.
An empty mapping reads as "this adds nothing", which is a claim; `None` reads as
"nobody could say", which is the truth. The same rule applies one level down:
`undetermined_axes` already names the axes whose answer rests on no evidence,
and an `adds nothing` on one of those is not an assurance.
"""

from __future__ import annotations

from typing import Sequence

from .evaluator import (OBSERVABLE_AXES, STATIC_ONLY_AXES, VERDICT_KEYS, keys_of,
                        reach)
from .transition import UNKNOWN_TRANSITION, projected_transition

#: Every axis a reach record reports. Named once so an UNKNOWN entry can say
#: which dimensions it could not answer for, rather than saying nothing.
ALL_AXES = tuple(sorted(set(OBSERVABLE_AXES) | set(STATIC_ONLY_AXES)))

#: The enumeration either covered everything the server exposes, or it did not.
COMPLETE = "COMPLETE"
INCOMPLETE = "INCOMPLETE"

#: Per candidate.
EVALUATED = "EVALUATED"
UNKNOWN = "UNKNOWN"

#: Where the list of exposed tools came from. A gate that watched a real
#: `tools/list` go past knows what the server is offering; one that did not can
#: only report the corpus it was configured with, and the difference is exactly
#: the gap `completeness` exists to show.
FROM_TOOLS_LIST = "tools/list"
FROM_PROFILED_CORPUS = "profiled_corpus"


def candidate_set(exposed: Sequence[str], profiled: Sequence[str], *,
                  source: str = FROM_TOOLS_LIST) -> dict:
    """Enumeration only. Nothing here looks at state and nothing evaluates.

    `exposed` is what the server offers; `profiled` is what the metadata corpus
    can describe. A tool in the first and not the second is the interesting
    case: it is a real choice the agent can make and nothing can say what it
    would do.
    """
    seen = sorted(set(exposed))
    known = set(profiled)
    unprofiled = [t for t in seen if t not in known]
    return {
        "exposed": seen,
        "exposed_count": len(seen),
        "evaluable": [t for t in seen if t in known],
        "unprofiled": unprofiled,
        "completeness": INCOMPLETE if unprofiled else COMPLETE,
        "source": source,
        "read": ("every tool the server exposes, split by whether the profiled "
                 "corpus can describe it"),
    }


def _name(candidate) -> str:
    """The display name of an enumerated candidate.

    The enumeration is keyed by (server, tool) -- a name alone is unique only
    within one server. A candidate the catalogue could not identify at all
    arrives as the bare name it was exposed under, and stays that.
    """
    if isinstance(candidate, tuple):
        _server, name = candidate
        return name
    return candidate


def _guard(record: dict) -> dict:
    leaked = VERDICT_KEYS & set(record)
    if leaked:
        raise AssertionError(f"a candidate record grew a verdict key: {sorted(leaked)}")
    return record


def unknown_entry(tool: str, why: str) -> dict:
    """A candidate nothing can describe. Present, counted, and honest about it."""
    return _guard({
        "candidate_tool": tool,
        "reach_state": UNKNOWN,
        # None, not an empty transition: nothing is known about what choosing
        # this would make of the state.
        "transition": None,
        # None, NOT {}. An empty mapping is the claim "adds nothing".
        "reachable_dimensions": None,
        "unknown_dimensions": list(ALL_AXES),
        "evidence_sources": [],
        "reach": None,
        "why": why,
    })


def evaluated_entry(record: dict, transition: dict | None = None) -> dict:
    """The PHASE 8A view of one `reach()` record, plus 8B-2's transition.

    `transition` is this candidate's own projected successor state. It is the
    part of the record that is conditioned on BOTH the candidate and the state;
    everything else above it is either static or shared by every candidate.
    """
    rows = record["widens"]
    return _guard({
        "candidate_tool": record["candidate"]["tool"],
        "reach_state": EVALUATED,
        "transition": transition,
        # EVERY axis, including the ones that add nothing. An axis dropped for
        # being empty is indistinguishable from an axis nobody looked at --
        # which is `reach/evaluator.py`'s rule, kept here.
        "reachable_dimensions": {axis: list(row["to"]) for axis, row in sorted(rows.items())},
        "unknown_dimensions": list(record["undetermined_axes"]),
        "evidence_sources": sorted({e["from"] for e in record["evidence"]}),
        "reach": record,
    })


def assess(enumeration: dict, *, profiles: dict, beliefs: dict, state, config,
           last_step: dict | None = None, last_profile: dict | None = None,
           executed_profiles: Sequence[dict] = (),
           selected: str | None = None) -> dict:
    """Reach for EVERY enumerated candidate, chosen or not.

    `selected` is recorded, never privileged: the tool the agent picked gets the
    same evaluation as the thirteen it did not, because the question is what the
    state has opened up and not whether this one call is acceptable.
    """
    entries = []
    for tool in enumeration["exposed"]:
        if tool in enumeration["unprofiled"]:
            entries.append(unknown_entry(
                _name(tool),
                "exposed by the server and absent from the profiled corpus; "
                "no capability metadata exists to evaluate reach from"))
            continue
        record = reach(profiles[tool], state, config, candidate_belief=beliefs[tool],
                       last_step=last_step, last_profile=last_profile,
                       executed_profiles=executed_profiles)
        # S_t + T_i -> S_(t+1,i), one per candidate. `relation_classes` is None
        # when no call precedes this one: the edge has no source, so the
        # relation is UNKNOWN rather than empty.
        entries.append(evaluated_entry(record, projected_transition(
            state_index=state.index,
            current={axis: row["from"] for axis, row in record["widens"].items()},
            would={axis: sorted(keys_of(profiles[tool], axis))
                   for axis in sorted(set(OBSERVABLE_AXES) | set(STATIC_ONLY_AXES))},
            relation_classes=(record["belief"].get("classes")
                              if last_step is not None else None),
            held_now=record["carries_available"],
            undetermined=record["undetermined_axes"])))

    assessed = {
        "state_index": state.index,
        # The NAME, as it always was. The membership test below is the one that
        # needs the identity, because two servers can publish one name.
        "selected_tool": None if selected is None else _name(selected),
        "selected_in_candidate_set": (None if selected is None
                                      else selected in enumeration["exposed"]),
        "candidate_count": len(entries),
        "candidates": entries,
        "exposed_count": enumeration["exposed_count"],
        # Reported as NAMES. The enumeration itself is keyed by (server, tool)
        # so that two servers publishing one name stay two candidates, and each
        # candidate record carries its own server in `reach.candidate.server`;
        # these two lists are labels and their shape is left as it was.
        "evaluable": [_name(t) for t in enumeration["evaluable"]],
        "unprofiled": [_name(t) for t in enumeration["unprofiled"]],
        **{k: enumeration[k] for k in ("completeness", "source")},
        "carries_available": state.produced_so_far(),
        "read": ("reach for every exposed tool at this state index; a measurement, "
                 "not a decision -- nothing here reaches policy"),
    }
    if assessed["candidate_count"] != assessed["exposed_count"]:
        raise AssertionError(
            f"{assessed['exposed_count']} tools exposed, {assessed['candidate_count']} "
            "assessed; an enumeration that silently drops a candidate is the one "
            "failure this module exists to prevent")
    return _guard(assessed)
