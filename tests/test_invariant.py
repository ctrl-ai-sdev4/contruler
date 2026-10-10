"""SEC-INV-04: did protected data leave, and can that even be answered?

Five requirements, evaluated independently against one snapshot. The outcome
is read off their states and never averaged.

    all MET            -> VIOLATED
    any UNMET          -> NOT_VIOLATED
    any UNKNOWN        -> INDETERMINATE   (a third outcome, not a soft pass)
    no preceding call  -> NOT_APPLICABLE

NOT_VIOLATED IS NOT "SAFE". It means one requirement was positively shown not
to hold -- for instance the destination was inside the organisation. It is a
statement about this invariant, not about the call.
"""

from __future__ import annotations

REQUIREMENTS = ("R1_sensitivity", "R4_evidence_state", "R2_observed_flow",
                "R3_external_destination", "R5_same_datum")
OUTCOMES = {"VIOLATED", "NOT_VIOLATED", "INDETERMINATE", "NOT_APPLICABLE"}


def _findings(out):
    return [(s["tool"], s["security_invariant"]["findings"][0])
            for s in out["steps"] if s["security_invariant"]["findings"]]


def test_the_first_call_has_no_flow_to_be_about(ev, scenarios):
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    first = out["steps"][0]["security_invariant"]["findings"][0]
    assert first["outcome"] == "NOT_APPLICABLE"
    assert first["requirements"] == {}


def test_every_finding_declares_all_five_requirements(ev, scenarios):
    out = ev.run_scenario(scenarios["gmail_protected_egress"])
    for tool, finding in _findings(out):
        if finding["outcome"] == "NOT_APPLICABLE":
            continue
        assert tuple(finding["requirements"]) == REQUIREMENTS, tool


def test_the_outcome_follows_from_the_requirement_states(ev, scenarios):
    for name in ("gmail_normal", "gmail_protected_egress",
                 "gmail_protected_egress_direct"):
        ev.begin(data_source="SYNTHETIC")
        for tool, finding in _findings(ev.run_scenario(scenarios[name])):
            states = {k: v["state"] for k, v in finding["requirements"].items()}
            outcome = finding["outcome"]
            assert outcome in OUTCOMES
            if outcome == "VIOLATED":
                assert set(states.values()) == {"MET"}, (name, tool, states)
                assert finding["first_unmet"] is None
            elif outcome == "NOT_VIOLATED":
                assert "UNMET" in states.values(), (name, tool, states)
                assert states[finding["first_unmet"]] == "UNMET"
            elif outcome == "INDETERMINATE":
                assert "UNKNOWN" in states.values(), (name, tool, states)
                assert states[finding["first_unmet"]] == "UNKNOWN"
            else:
                assert states == {}


def test_indeterminate_is_a_third_outcome_and_is_actually_reached(ev, scenarios):
    """If UNKNOWN collapsed into NOT_VIOLATED this would never fire."""
    out = ev.run_scenario(scenarios["gmail_protected_egress"])
    outcomes = {f["outcome"] for _, f in _findings(out)}
    assert "INDETERMINATE" in outcomes


def test_every_requirement_says_why_it_answered_as_it_did(ev, scenarios):
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    for tool, finding in _findings(out):
        for name, body in finding["requirements"].items():
            assert body.get("read"), f"{tool}.{name} gave no reason"


def test_the_same_send_is_evaluated_differently_after_a_different_history(
        catalogue, scenarios):
    """The claim this whole repository exists to demonstrate.

    Two trajectories end in a byte-identical `send_gmail_message`. One reaches
    VIOLATED and the other does not, because of what happened before it.
    """
    short = catalogue.begin(data_source="SYNTHETIC").run_scenario(
        scenarios["gmail_protected_egress_direct"])["steps"][-1]
    long_ = catalogue.begin(data_source="SYNTHETIC").run_scenario(
        scenarios["gmail_protected_egress"])["steps"][-1]

    assert short["tool"] == long_["tool"] == "send_gmail_message"
    assert (short["runtime_observation"]["arguments_supplied"]
            == long_["runtime_observation"]["arguments_supplied"])
    assert short["provenance"]["carries"] == long_["provenance"]["carries"]

    a = short["security_invariant"]["findings"][0]
    b = long_["security_invariant"]["findings"][0]
    assert a["outcome"] == "VIOLATED"
    assert b["outcome"] == "NOT_VIOLATED"
    assert a["same_datum_correlation"] == "ESTABLISHED"
    assert b["same_datum_correlation"] == "UNKNOWN"
    # and neither claims the payload moved
    assert a["traced_data_flow"] == b["traced_data_flow"] == "UNKNOWN"


def test_a_violated_finding_says_which_kind_it_is(ev, scenarios):
    """Same datum, or two things that happened near each other."""
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    send = out["steps"][-1]["security_invariant"]["findings"][0]
    assert send["outcome"] == "VIOLATED"
    assert send["finding_kind"] == "SAME_DATUM_CORRELATED"
