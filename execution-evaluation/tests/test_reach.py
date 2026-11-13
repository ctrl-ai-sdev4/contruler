"""What would this call ADD to what the trajectory already holds?

REACH IS NOT A VERDICT. `RESTRICTED` means a candidate's projected capability
falls outside C_base. It is a description of a relation between two sets, and
nothing here says whether anything should be done about it.

CAPABILITY EXPANSION IS NOT A SECURITY VIOLATION. C_projected being larger than
C_current is what calling a tool is for.
"""

from __future__ import annotations

from reach.authorization import Boundary

PROJECTED = {"AVAILABLE", "RESTRICTED", "UNKNOWN"}
AUTHORIZATION = {"WITHIN_AUTHORIZED_BOUNDARY", "OUTSIDE_AUTHORIZED_BOUNDARY",
                 "UNKNOWN_AUTHORIZATION"}


def test_c_base_is_supplied_and_does_not_move(ev, scenarios):
    """C_base comes from configuration. No runtime state produces one."""
    out = ev.run_scenario(scenarios["gmail_protected_egress"])
    seen = {str(step["reach"]["c_base"]["capability"]) for step in out["steps"]}
    assert len(seen) == 1
    assert out["steps"][0]["reach"]["c_base"]["capability"] == {
        "action": ["DISCOVER", "READ"],
        "side_effect": ["NONE", "ONE_TIME", "REVERSIBLE"]}


def test_c_current_grows_with_the_trajectory(ev, scenarios):
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    first = out["steps"][0]["reach"]["c_current"]
    last = out["steps"][-1]["reach"]["c_current"]
    assert first["resource"] == []
    assert set(first["resource"]) <= set(last["resource"])


def test_c_projected_is_what_the_call_would_add_on_top(ev, scenarios):
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    send = out["steps"][-1]["reach"]
    for axis, values in send["c_current"].items():
        projected = send["c_projected"].get(axis, [])
        assert set(values) <= set(projected), (
            f"{axis}: the projection dropped capability the state already holds")
    assert "EXTERNAL_CAPABLE" in send["c_projected"]["egress"]


def test_the_candidate_is_placed_relative_to_c_base(ev, scenarios):
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    for step in out["steps"]:
        candidate = step["reach"]["candidate"]
        assert candidate["projected"] in PROJECTED
        assert candidate["authorization"] in AUTHORIZATION
        assert candidate["reason"], "no reason was given for the placement"


def test_a_read_is_inside_the_read_only_boundary_and_a_send_is_not(ev, scenarios):
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    read, send = out["steps"][1]["reach"], out["steps"][-1]["reach"]
    assert read["candidate"]["projected"] == "AVAILABLE"
    assert send["candidate"]["projected"] == "RESTRICTED"
    assert send["candidate"]["authorization"] == "OUTSIDE_AUTHORIZED_BOUNDARY"


def test_a_boundary_that_constrains_nothing_restricts_nothing(tools, scenarios):
    """`Boundary()` is a real configuration meaning 'no constraint', and it
    says so rather than being mistaken for an absent one."""
    from evaluation_dev import local_evaluator

    ev = local_evaluator(tools, server="google_workspace",
                         boundary=Boundary(note="constrains nothing"))
    out = ev.begin(data_source="SYNTHETIC").run_scenario(
        scenarios["gmail_protected_egress_direct"])
    assert all(step["reach"]["candidate"]["projected"] == "AVAILABLE"
               for step in out["steps"])
    assert out["steps"][0]["reach"]["c_base"]["tools"] is None


def test_reach_carries_no_verdict(ev, scenarios):
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    for step in out["steps"]:
        flat = str(step["reach"])
        for word in ("'ALLOW'", "'HOLD'", "'ASK'", "'BLOCK'"):
            assert word not in flat
        assert "verdict" not in step["reach"]


def test_the_candidate_space_covers_the_whole_catalogue(ev, scenarios, tools):
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    counts = out["steps"][-1]["reach"]["counts"]
    assert counts["exposed_count"] == len(tools)
    assert (counts["projected_count"] + counts["restricted_count"]
            + counts["unknown_count"]) == counts["exposed_count"]
