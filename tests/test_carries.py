"""Did something an earlier call returned come back as an argument of this one?

CARRIES is IDENTITY-level. It says an identifier moved. It does not say the
CONTENT behind that identifier moved, because no stage retains a payload value
and therefore no stage can witness one in transit.
"""

from __future__ import annotations


def test_the_first_call_carries_nothing(ev, scenarios):
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    assert out["steps"][0]["provenance"]["carries"] == []


def test_an_identity_returned_by_call_0_is_carried_into_call_1(ev, scenarios):
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    first, second = out["steps"][0], out["steps"][1]
    assert "message-A" in first["provenance"]["returned_identities"]
    assert second["provenance"]["carries"] == ["message-A"]
    assert "message-A" in second["provenance"]["input_identities"]


def test_every_carried_identity_was_returned_earlier_and_is_an_argument_now(
        ev, scenarios):
    out = ev.run_scenario(scenarios["gmail_protected_egress"])
    returned_so_far = set()
    for step in out["steps"]:
        for ident in step["provenance"]["carries"]:
            assert ident in returned_so_far, (
                f"call {step['call_index']} carries {ident!r}, which no earlier "
                f"call returned")
            assert ident in step["provenance"]["input_identities"], (
                f"{ident!r} is reported as carried but is not an argument")
        returned_so_far |= set(step["provenance"]["returned_identities"])


def test_carries_is_identity_level_and_says_so(ev, scenarios):
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    for step in out["steps"]:
        assert step["provenance"]["level"] == "IDENTITY"


def test_payload_level_flow_is_never_claimed(ev, scenarios):
    """`traced_data_flow` stays UNKNOWN and never borrows the identity answer."""
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    for step in out["steps"]:
        for finding in step["security_invariant"]["findings"]:
            assert finding["traced_data_flow"] == "UNKNOWN"


def test_carries_and_recurrence_are_different_records(ev, scenarios):
    """CARRIES != RECURRENCE. One is an identity handed on; the other is a
    token seen again. They are reported in separate fields."""
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    for step in out["steps"]:
        prov = step["provenance"]
        assert "carries" in prov and "recurrences" in prov
        assert prov["carries"] is not prov["recurrences"]


def test_an_identity_only_held_is_not_carried(ev, scenarios):
    """Holding `thread-B` is not the same as handing it to a call."""
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    send = out["steps"][-1]
    assert "thread-B" in send["runtime_state"]["before"]["held_identities"]
    assert "thread-B" not in send["provenance"]["carries"]
