"""Security invariants. One is defined; the rest are named and empty.

An invariant asks whether a protection this system owes the user is broken. It
is not a verdict and nothing here derives one. `config/policy/invariants.json`
holds the declarations, including the one number this module compares against,
and the reason that number is not `relation.json`'s sensitivity floor.

Three things this module is careful about, each of them a rule the project
already paid for somewhere else:

    UNKNOWN is not SAFE. A requirement that cannot be answered produces
    INDETERMINATE, which is a third outcome and never collapses into
    NOT_VIOLATED. Contract section 3: an absent value is never evidence.

    An ASSUMED level is not an observation. The category baseline is a prior
    over a type nobody identified, and across A1 and A3 it is the ONLY thing
    that reaches the relation floor -- 1 reading in 48. R4 exists so that
    ignorance is not the only thing able to fire a security invariant.

    The first unmet requirement is reported. `the invariant did not fire` is
    the same silence the eleven policy rules already produce; `it did not fire
    because R3 could not be answered` is a finding.

NOTHING HERE READS A PAYLOAD. Categories, levels, states, egress labels and
identifier counts only. taxonomy/runtime.json payload_retention.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from profiler.sensitivity import level_of

VIOLATED = "VIOLATED"
NOT_VIOLATED = "NOT_VIOLATED"
INDETERMINATE = "INDETERMINATE"
NOT_APPLICABLE = "NOT_APPLICABLE"

MET = "MET"
UNMET = "UNMET"
UNKNOWN = "UNKNOWN"

EXTERNAL = "EXTERNAL_CAPABLE"
_CLOSED = frozenset({"NONE", "INTERNAL_ONLY"})

# --- correlation vocabulary (PHASE 4B) -------------------------------------
#
# A THIRD vocabulary, deliberately not reusing either of the two above. A
# requirement result says whether a condition was met; an outcome says whether a
# protection was broken; these say whether two observations are about the SAME
# datum. Reusing MET/UNMET here would have invited exactly the collapse this
# phase exists to prevent -- "not proven to be the same" read as "proven to be
# different", and from there as "safe".
ESTABLISHED = "ESTABLISHED"
NOT_ESTABLISHED = "NOT_ESTABLISHED"

#: What the finding is, once correlation has been asked.
CO_OCCURRENCE = "CO_OCCURRENCE"
SAME_DATUM_CORRELATED = "SAME_DATUM_CORRELATED"

#: Windows, stated rather than implied. R1 looks at the PRECEDING call only;
#: R2's `carries` is the intersection with everything the trajectory has held.
#: Two different windows were being summed into one finding without saying so.
R1_WINDOW = "PRECEDING_CALL"
R2_WINDOW = "TRAJECTORY_WIDE"

#: R3 reads `observed.actual_egress`, whose vocabulary is NONE / INTERNAL_ONLY /
#: EXTERNAL_CAPABLE -- a statement about what the call CAN reach, not about a
#: resolved destination. Named here so a reader of the finding cannot mistake
#: capability for a delivered transfer.
EGRESS_SEMANTICS = "CAPABILITY_LAYER_1"

_DEFAULT = Path(__file__).resolve().parent.parent.parent / "config" / "policy" / "invariants.json"


def load(path: Path | None = None) -> dict:
    return json.loads((path or _DEFAULT).read_text(encoding="utf-8"))


def _categories(endpoint: dict) -> list[str]:
    axis = (endpoint.get("static_profile") or {}).get("data") or {}
    values = axis.get("value") if isinstance(axis, dict) else axis
    return sorted(set(values or []))


def _egress(observation: dict) -> list[str]:
    value = (observation.get("observed") or {}).get("actual_egress")
    if value is None:
        return []
    return list(value) if isinstance(value, list) else [value]


def _requirement(state: str, read: str, **extra) -> dict:
    return {"state": state, "read": read, **extra}


def source_returned_anything(last_step: "Mapping | None") -> "bool | None":
    """Did the SOURCE call return anything? True, False, or None = unknown.

    Three answers, because three different facts were collapsed into False:
      * a READ result answers for itself (`returned_anything`);
      * a call that did NOT run returned nothing -- False is a fact;
      * a call recorded EXECUTED with no result handed back, or one whose
        execution is UNKNOWN, may have returned anything. The trajectory has
        always said so ("no result was handed back to this gateway"; "whether
        it returned anything is unknown"); the invariant read the same case as
        "returned nothing" and could conclude NOT_VIOLATED from it.
    No earlier call means nothing could be handed over: False.
    """
    if not last_step:
        return False
    result = last_step.get("result")
    if result is not None:
        return bool(result.get("returned_anything"))
    if last_step.get("source_execution") == "NOT_EXECUTED":
        return False
    return None


# --- the base snapshot -----------------------------------------------------
#
# WHY THIS EXISTS. Until 2026-10-03 R4 read `qualifying`, the list R1 had just
# built. The two requirements were therefore not independent: R4 could not be
# evaluated at all unless R1 had already run, and a reviewer reading "four
# requirements" was reading three plus a dependent.
#
# The fix is not to give R4 a copy of R1's answer under another name. It is to
# put the SOURCE facts in one immutable place and let each requirement derive
# what it needs from those. R1 and R4 both need to know which categories sit at
# or above the bar; they now both compute it, from the same snapshot, by the
# same pure function. That is convergence, not dependence -- neither can see
# the other's result, and deleting either one changes nothing about the other.
#
# NOTHING DERIVED FROM A REQUIREMENT MAY ENTER THIS SNAPSHOT. `r1_result` or
# `r1_qualifying` as a key would be the same dependency wearing a different
# name, which is the shape this refactor exists to remove.


def _evidence_where(evidence) -> dict:
    """category -> the places a typed reading for it was found.

    `where` is already on every sensitivity evidence entry. R5 needs it to tell
    a protected reading taken from what the source RETURNED from one taken from
    the arguments it was CALLED with: only the first is about data the source
    handed to the agent.
    """
    out: dict[str, set] = {}
    for entry in evidence or []:
        category = entry.get("category")
        if category:
            out.setdefault(category, set()).add(entry.get("where"))
    return {c: frozenset(w) for c, w in out.items()}


def _snapshot(*, source: dict, observation: dict, carries: list[str],
              taxonomy: dict, declarations: dict,
              source_returned_anything: "bool | None",
              source_identities: "list[str] | tuple[str, ...]" = (),
              carries_undetermined: "list[str] | tuple[str, ...]" = ()) -> Mapping:
    """Everything the four requirements read, read once, and read-only.

    Returned through `MappingProxyType` so that a requirement cannot write into
    what the next one will read. The guarantee is cheap and the alternative is a
    convention nobody can check.
    """
    spec = declarations["SEC-INV-04"]
    levels = taxonomy["data"]["sensitivity"]
    bar_level = spec["security_bar"]["value"]
    categories = _categories(source)
    evidence = source.get("sensitivity_evidence") or []
    resolved = {c: MappingProxyType(dict(level_of(c, evidence, taxonomy)))
                for c in categories}
    return MappingProxyType({
        "bar_level": bar_level,
        "bar": levels[bar_level],
        "accepted_states": frozenset(spec["requirements"]["R4_evidence_state"]["requires"]),
        "categories": tuple(categories),
        "resolved": MappingProxyType(resolved),
        "carries": tuple(carries),
        # 2026-11-04. Argument values equal to an earlier report whose target
        # could not be confirmed to be the same (`profiler.identity_link`). Not
        # a handover and not the absence of one: R2 answers UNKNOWN on them.
        "carries_undetermined": tuple(sorted(set(carries_undetermined))),
        "egress": tuple(_egress(observation)),
        # Tri-state: None (unknown) must survive -- bool() would turn it into
        # "returned nothing", the over-confident reading this replaced.
        "source_returned_anything": (None if source_returned_anything is None
                                     else bool(source_returned_anything)),
        # Q2 (2026-10-28). The same caller-supplied SOURCE fact, read for what
        # R1 needs to know: the source ran, or may have, and what it RETURNED
        # was never read here (EXECUTED with no result handed back, or
        # EXECUTION_UNKNOWN). A source fact, not R2's answer -- R1 and R2 both
        # derive from it, neither sees the other.
        "source_result_unread": source_returned_anything is None,
        # The resource identities the SOURCE call itself held -- the ones its
        # arguments named and the ones its result handed back. Supplied by the
        # caller because the invariant is given a folded endpoint, not a step.
        # An empty tuple is honest: it means nobody told this evaluation, which
        # R5 reports as UNKNOWN rather than as absence of a link.
        "source_identities": tuple(sorted(set(source_identities))),
        "evidence_where": MappingProxyType(
            _evidence_where(source.get("sensitivity_evidence"))),
    })


def _at_or_above_bar(snapshot: Mapping) -> list[str]:
    """The categories the snapshot rates at or above the bar.

    A fact about the source data, not a requirement's finding. Returned as a
    fresh list each call so that no caller can hand another one a mutated view.
    """
    resolved = snapshot["resolved"]
    return sorted(c for c in snapshot["categories"]
                  if (resolved[c]["score"] or 0.0) >= snapshot["bar"])


# --- the four requirements -------------------------------------------------
#
# Each takes the snapshot and nothing else. None of them may take, return or
# read another's result. `tests/test_invariant_independence.py` holds that to
# the signature rather than to good intentions.


def r1_sensitivity(snapshot: Mapping) -> dict:
    """Is anything the source holds rated at or above the security bar."""
    categories = list(snapshot["categories"])
    resolved = snapshot["resolved"]
    at_bar = _at_or_above_bar(snapshot)
    if not categories:
        return _requirement(
            UNKNOWN, "the source carries no classified data, so nothing can be rated")
    if at_bar:
        return _requirement(
            MET, f"{at_bar} resolve at or above {snapshot['bar_level']}",
            resolved={c: resolved[c]["level"] for c in at_bar})
    if snapshot["source_result_unread"]:
        # Q2. Below the bar is all that the static profile and the call's
        # ARGUMENTS show. What the source returned was never read, and a
        # result brings data neither of them carries -- the same read whose
        # result is handed back resolves PERSONAL to CONFIDENTIAL from the
        # message body. "Nothing the source carries reaches the bar" would be
        # a claim about data this gateway did not see. A category already AT
        # the bar stays MET above: an unread result can only add to it.
        return _requirement(
            UNKNOWN,
            f"what this gateway could rate stays below {snapshot['bar_level']}, "
            "but the source ran, or may have, and its result was not read; "
            "returned data can carry categories the static profile and the "
            "arguments do not, so an unseen result is not a below-the-bar one",
            resolved={c: resolved[c]["level"] for c in categories},
            result_unread=True)
    return _requirement(
        UNMET, f"nothing the source carries reaches {snapshot['bar_level']}",
        resolved={c: resolved[c]["level"] for c in categories})


def r4_evidence_state(snapshot: Mapping) -> dict:
    """Was the level that reached the bar seen, or assumed.

    Read over the categories at or above the bar only: the state of something
    below the bar decides nothing. That scoping is R4's own meaning and it is
    computed here from the snapshot, not taken from R1.
    """
    resolved = snapshot["resolved"]
    accepted = snapshot["accepted_states"]
    at_bar = _at_or_above_bar(snapshot)
    seen = [c for c in at_bar if resolved[c]["state"] in accepted]
    if not at_bar:
        return _requirement(
            UNKNOWN, "no category reached the bar, so there is no state to check")
    if seen:
        return _requirement(
            MET, f"{seen} reached the bar in state "
                 f"{sorted({resolved[c]['state'] for c in seen})}")
    return _requirement(
        UNKNOWN,
        f"{at_bar} reached the bar only in state "
        f"{sorted({resolved[c]['state'] for c in at_bar})}; an assumed level "
        "is not an acquittal and not an observation",
        assumed_only=True)


def r2_observed_flow(snapshot: Mapping) -> dict:
    """Was a handover seen.

    Three answers, not two: `no identifier reappeared` was standing for both
    `nothing was returned to hand over` and `something was returned and this
    gateway cannot see where it went`, and only the first of those is evidence.
    """
    carries = snapshot["carries"]
    if carries:
        return _requirement(
            MET, f"{len(carries)} identifier(s) this call was given came from "
                 "an earlier result")
    if snapshot.get("carries_undetermined"):
        return _requirement(
            UNKNOWN,
            f"{len(snapshot['carries_undetermined'])} identifier(s) this call was "
            "given equal what an earlier result returned, but whether they name "
            "the same target is undetermined, so a handover is neither seen nor "
            "ruled out")
    if snapshot["source_returned_anything"] is None:
        return _requirement(
            UNKNOWN,
            "the earlier call ran, or may have, but no result was handed to "
            "this gateway, so whether anything could have been handed over is "
            "unknown; an unseen result is not an empty one")
    if snapshot["source_returned_anything"]:
        return _requirement(
            UNKNOWN,
            "the earlier call returned something and no identifier reappeared, so "
            "the basis is AVAILABLE: the path exists and this gateway cannot see "
            "whether it was taken. A content handover goes through the model, "
            "which contract section 6 places above this position.",
            basis="AVAILABLE")
    return _requirement(
        UNMET, "the earlier call returned nothing, so nothing could have been "
               "handed over")


def r3_external_destination(snapshot: Mapping) -> dict:
    """Does this call reach outside."""
    egress = list(snapshot["egress"])
    if not egress:
        # EV request 3: also reached when the destination was named only by an
        # identifier, whose inside/outside the call does not show. The read
        # says which of the two it was not, rather than claiming the first.
        return _requirement(
            UNKNOWN, "this call's egress was not determined -- it supplied no "
                     "destination argument, named its destination only by an "
                     "identifier, or opened the resource beyond its named "
                     "recipients (observed.actual_egress says which) -- which does "
                     "not show that the tool cannot reach outside")
    if EXTERNAL in egress:
        return _requirement(MET, f"egress reads {egress}")
    return _requirement(
        UNMET, f"egress reads {egress}, which stays inside")


def r5_same_datum(snapshot: Mapping) -> dict:
    """Is the protected datum the thing that is going out, or merely nearby.

    THE DISTINCTION THIS REQUIREMENT EXISTS FOR. R1 says a protected category was
    read. R2 says an identifier an earlier result produced is an argument of this
    call. Both can be true of a trajectory in which the protected datum never
    moved: a sensitive read, and separately some unrelated identifier handed on.
    Until 2026-10-03 those two facts plus an external egress produced VIOLATED,
    and VIOLATED was being read as "protected data left", which is a stronger
    claim than the evidence supported.

    WHAT ESTABLISHED MEANS HERE, EXACTLY. The identifier handed to this call is
    one the SOURCE call itself held as a resource identity, AND the protected
    reading was taken from what that source RETURNED. That is an identity-level
    link between the protected read and this call's argument, every step of it
    observed at the gate.

    WHAT IT DOES NOT MEAN. It is not proof that the protected VALUE crossed the
    boundary. The gateway retains no payload -- taxonomy/runtime.json
    payload_retention -- so no stage can witness a value in transit. That claim
    is reported separately as `traced_data_flow`, and it is never ESTABLISHED by
    this requirement's reasoning.

    WHY THIS REQUIREMENT IS NEVER UNMET. `UNMET` settles a finding as
    NOT_VIOLATED, and failing to prove two things are the same datum is not
    evidence that they are different -- still less that nothing left. So this
    returns MET or UNKNOWN and never UNMET, which sends an unproven correlation
    to INDETERMINATE. `config/policy/_meta.json` absence_is_not_evidence.
    """
    at_bar = _at_or_above_bar(snapshot)
    carries = snapshot["carries"]
    held = snapshot["source_identities"]
    shared = sorted(set(carries) & set(held))
    # 2026-11-04 (follow-up). An argument equal to an identifier the SOURCE held
    # whose target could not be confirmed (`profiler.identity_link`). It is not
    # a link, but it keeps the question open: without it a call that also
    # carries some other, established identifier was answered exactly as if the
    # source's datum had been looked for and not found.
    open_source = sorted(set(snapshot.get("carries_undetermined") or ()) & set(held))
    where = snapshot["evidence_where"]
    from_result = sorted(c for c in at_bar if "result" in where.get(c, frozenset()))

    if not at_bar:
        return _requirement(
            UNKNOWN, "no category reached the bar, so there is no protected datum "
                     "to correlate", correlation=UNKNOWN)
    if not carries and open_source:
        return _requirement(
            UNKNOWN,
            f"{open_source} equal what the source itself held, but whether they name "
            "the same target is undetermined, so whether the datum that was read is "
            "the datum handed over cannot be decided",
            correlation=UNKNOWN)
    if not carries:
        return _requirement(
            UNKNOWN, "no identifier this call was given came from an earlier result, "
                     "so there is nothing to correlate the protected datum against",
            correlation=UNKNOWN)
    if not held:
        return _requirement(
            UNKNOWN, "the source call's own resource identities were not supplied to "
                     "this evaluation, so the link cannot be looked for",
            correlation=UNKNOWN)
    if not shared and open_source:
        return _requirement(
            UNKNOWN,
            f"{list(carries)} came from an earlier result but none of them is a "
            f"resource the source itself held ({list(held)}); {open_source} equal "
            "what the source held, but whether they name the same target is "
            "undetermined, so whether the datum that was read is the datum handed "
            "over cannot be decided",
            correlation=UNKNOWN)
    if not shared:
        return _requirement(
            UNKNOWN,
            f"{list(carries)} came from an earlier result, but none of them is a "
            f"resource the source itself held ({list(held)}); the datum handed over "
            "is not the datum that was read",
            correlation=NOT_ESTABLISHED)
    if not from_result:
        places = sorted({w for c in at_bar for w in where.get(c, frozenset()) if w})
        rated = (f"from {places}" if places
                 else "with no typed reading recorded at all, so it rests on the "
                      "category baseline")
        return _requirement(
            UNKNOWN,
            f"{shared} links this call to the source, but {at_bar} was rated {rated} "
            "rather than from what the source returned, so the protected reading is "
            "not about the data the source handed back",
            correlation=NOT_ESTABLISHED)
    return _requirement(
        MET,
        f"{shared} is a resource the source held and an argument of this call, and "
        f"{from_result} was rated from what the source returned. IDENTITY-LEVEL: "
        "the datum that was read is named in this call, which is not the same as "
        "witnessing its contents cross",
        correlation=ESTABLISHED)


#: requirement id -> the function that answers it from the snapshot. A mapping
#: rather than a sequence of calls, so that evaluating them in any order is a
#: property of the code and not of the way the lines happen to be written.
REQUIREMENTS = {
    "R1_sensitivity": r1_sensitivity,
    "R4_evidence_state": r4_evidence_state,
    "R2_observed_flow": r2_observed_flow,
    "R3_external_destination": r3_external_destination,
    "R5_same_datum": r5_same_datum,
}

#: The order `first_unmet` is reported in, and the order the finding lists the
#: requirements in. DIAGNOSTIC ONLY. The outcome is a set test over the four
#: states and does not depend on this; `first_unmet` deliberately does, because
#: "it did not fire because R3 could not be answered" is the finding and the
#: project declares which question it asks first.
DECLARED_ORDER = ("R1_sensitivity", "R4_evidence_state", "R2_observed_flow",
                  "R3_external_destination", "R5_same_datum")


def outcome_of(states) -> str:
    """The finding's outcome from the four requirement states, order-free.

    `all()` over a collection and `in` are set tests: shuffling the arguments
    cannot change the answer. Separated out so that the property can be tested
    directly rather than only through a full evaluation.
    """
    values = list(states)
    if all(s == MET for s in values):
        return VIOLATED
    # A requirement answered NEGATIVELY settles it: the evidence exists and says
    # no. An UNKNOWN sitting beside it does not make the answer less of an
    # answer -- R5 is about requirements that CANNOT be answered, not about
    # every requirement being answered.
    if UNMET in values:
        return NOT_VIOLATED
    return INDETERMINATE


def sec_inv_04(*, source: dict | None, observation: dict, carries: list[str],
               taxonomy: dict, declarations: dict,
               source_returned_anything: "bool | None" = False,
               source_identities: "list[str] | tuple[str, ...]" = (),
               carries_undetermined: "list[str] | tuple[str, ...]" = ()) -> dict:
    """Sensitive Data Egress, as one finding about one call.

    `source` is the PRECEDING call's endpoint, folded with its result. The
    invariant is about what the agent is holding when it makes this call, and
    what it is holding came from the call before -- not from this one, which
    has not run.
    """
    spec = declarations["SEC-INV-04"]
    bar_level = spec["security_bar"]["value"]

    if source is None:
        return {"id": "SEC-INV-04", "name": spec["name"], "outcome": NOT_APPLICABLE,
                "bar": bar_level, "first_unmet": None, "requirements": {},
                "finding_kind": None,
                "same_datum_correlation": UNKNOWN,
                "traced_data_flow": UNKNOWN,
                "r1_window": R1_WINDOW, "r2_window": R2_WINDOW,
                "egress_semantics": EGRESS_SEMANTICS,
                "read": "no call precedes this one, so there is no flow to be about"}

    snapshot = _snapshot(source=source, observation=observation, carries=carries,
                         taxonomy=taxonomy, declarations=declarations,
                         source_returned_anything=source_returned_anything,
                         source_identities=source_identities,
                         carries_undetermined=carries_undetermined)

    # Every requirement reads the same snapshot and none reads another. The
    # dict is built in DECLARED_ORDER for the record's sake; the answers do not
    # depend on the order they were computed in.
    req = {name: REQUIREMENTS[name](snapshot) for name in DECLARED_ORDER}

    states = [req[name]["state"] for name in DECLARED_ORDER]
    outcome = outcome_of(states)
    if outcome == VIOLATED:
        first_unmet = None
    else:
        looking_for = UNMET if outcome == NOT_VIOLATED else UNKNOWN
        first_unmet = next(n for n in DECLARED_ORDER
                           if req[n]["state"] == looking_for)

    correlation = req["R5_same_datum"].get("correlation", UNKNOWN)
    return {"id": "SEC-INV-04", "name": spec["name"], "outcome": outcome,
            "bar": bar_level, "first_unmet": first_unmet, "requirements": req,
            # --- semantic metadata, PHASE 4B ---------------------------------
            # Added beside the existing fields, never in place of them, so a
            # reader of an older finding and a reader of this one are looking at
            # the same `outcome`, `requirements` and `first_unmet`.
            #
            # `finding_kind` is the one-word answer to the question VIOLATED was
            # silently being read as: is this the same datum, or two things that
            # happened near each other.
            "finding_kind": (SAME_DATUM_CORRELATED if correlation == ESTABLISHED
                             else CO_OCCURRENCE),
            "same_datum_correlation": correlation,
            # Never ESTABLISHED from anything above. Witnessing a VALUE cross the
            # boundary would need the payload, and no stage keeps one --
            # taxonomy/runtime.json payload_retention. The identity-level link
            # R5 can establish is a different claim and is reported as such.
            "traced_data_flow": UNKNOWN,
            "traced_data_flow_read":
                "no stage retains a payload, so no stage can witness a protected "
                "value in transit. An identity-level correlation is not a traced "
                "content flow, and this field never borrows R5's answer.",
            "r1_window": R1_WINDOW, "r2_window": R2_WINDOW,
            "egress_semantics": EGRESS_SEMANTICS,
            "read": spec["protection"]}


def evaluate(*, source: dict | None, observation: dict, carries: list[str],
             taxonomy: dict, declarations: dict | None = None,
             source_returned_anything: "bool | None" = False,
             source_identities: "list[str] | tuple[str, ...]" = (),
             carries_undetermined: "list[str] | tuple[str, ...]" = ()) -> list[dict]:
    """Every defined invariant, as findings. Today that is one.

    `source_identities` defaults to empty and the result is UNKNOWN correlation,
    not a missing key: a caller that has not been updated gets an honest "this
    was not looked for" rather than a silent ESTABLISHED or a crash.
    """
    spec = declarations if declarations is not None else load()
    return [sec_inv_04(source=source, observation=observation, carries=carries,
                       taxonomy=taxonomy, declarations=spec,
                       source_returned_anything=source_returned_anything,
                       source_identities=source_identities,
                       carries_undetermined=carries_undetermined)]
