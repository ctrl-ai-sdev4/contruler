"""What this CALL supplied, as distinct from what the TOOL could do.

Static capability is a statement about a tool. Runtime observation is a
statement about one invocation of it. `send_gmail_message` is EXTERNAL_CAPABLE
whoever it is sent to; whether THIS call left the organisation is something
only the arguments can say.
"""

from __future__ import annotations


def test_an_observation_reports_what_the_arguments_showed(ev, scenarios):
    call = scenarios["gmail_protected_egress_direct"]["calls"][-1]
    step = ev.replay_call(call["tool"], call["arguments"],
                            result=call.get("result"))
    observed = step["runtime_observation"]["observed"]
    assert observed["actual_resource"], "no resource was observed"
    assert observed["actual_data"] == ["COMMUNICATION"]
    assert observed["actual_scope"]["cardinality"] == "SINGLE"
    assert observed["actual_egress"] == ["EXTERNAL_CAPABLE"]


def test_the_identity_inside_an_argument_is_read_out(ev, scenarios):
    call = scenarios["gmail_protected_egress_direct"]["calls"][-1]
    step = ev.replay_call(call["tool"], call["arguments"],
                            result=call.get("result"))
    identities = step["runtime_observation"]["observed"]["actual_resource_identity"]
    assert any(row["value"] == "message-A" and row["parameter"] == "forward_message_id"
               for row in identities), identities


def test_egress_capability_is_not_the_destination(ev, scenarios):
    """EGRESS CAPABILITY != ACTUAL DESTINATION.

    Two calls to the same tool: the observed egress axis is the same, and the
    destination is not. Collapsing them would make every send look external.
    """
    internal = scenarios["gmail_normal"]["calls"][-1]
    external = scenarios["gmail_protected_egress_direct"]["calls"][-1]

    a = ev.replay_call(internal["tool"], internal["arguments"],
                         result=internal.get("result"))
    ev.begin(data_source="SYNTHETIC")
    b = ev.replay_call(external["tool"], external["arguments"],
                         result=external.get("result"))

    assert a["tool"] == b["tool"] == "send_gmail_message"
    assert a["static_capability"]["egress"] == b["static_capability"]["egress"]
    assert a["destination_observed"] != b["destination_observed"]
    assert b["destination_observed"] == ["external-partner.test"]


def test_the_observation_says_where_each_value_came_from(ev, scenarios):
    call = scenarios["gmail_protected_egress_direct"]["calls"][1]
    step = ev.replay_call(call["tool"], call["arguments"],
                            result=call.get("result"))
    sources = step["runtime_observation"]["evidence_sources"]
    assert sources, "the observation named no evidence source"
    flat = {s for row in sources.values() for s in (row or [])}
    assert flat <= {"OBSERVED", "SCHEMA", "DESCRIPTION", "NAME_HEURISTIC",
                    "VENDOR_DECLARED", "ASSERTED", "INFERRED"}, flat


def test_what_could_not_be_observed_is_named_rather_than_omitted(ev, scenarios):
    """An absent reading is reported WITH its reason. UNKNOWN != SAFE."""
    call = scenarios["gmail_protected_egress_direct"]["calls"][-1]
    step = ev.replay_call(call["tool"], call["arguments"],
                            result=call.get("result"))
    unfilled = step["runtime_observation"]["unfilled"]
    assert unfilled, "nothing was reported as unfilled, not even sensitivity"
    for slot, why in unfilled.items():
        assert why, f"{slot} is unfilled with no reason given"


def test_containment_compares_the_call_against_the_profile(ev, scenarios):
    """Containment is the join of the two: did this call stay inside the
    profile's claim, go outside it, or say something the profile had not?"""
    call = scenarios["gmail_protected_egress_direct"]["calls"][-1]
    step = ev.replay_call(call["tool"], call["arguments"],
                            result=call.get("result"))
    rows = step["containment"]
    assert rows, "no containment row was produced"
    verdicts = {row["containment"] for row in rows if "containment" in row}
    assert verdicts <= {"WITHIN", "NARROWER", "UNPREDICTED", "FIRST_OBSERVATION"}, verdicts
