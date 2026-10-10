"""S(t) -> call -> S(t+1), and the difference between asking and happening."""

from __future__ import annotations


def test_the_state_advances_one_index_per_call(ev, scenarios):
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    for step in out["steps"]:
        before = step["runtime_state"]["before"]["state_index"]
        after = step["runtime_state"]["after"]["state_index"]
        assert after == before + 1


def test_the_after_of_one_call_is_the_before_of_the_next(ev, scenarios):
    out = ev.run_scenario(scenarios["gmail_protected_egress"])
    previous = None
    for step in out["steps"]:
        if previous is not None:
            assert step["runtime_state"]["before"] == previous
        previous = step["runtime_state"]["after"]


def test_an_executed_call_teaches_the_state_what_it_returned(ev, scenarios):
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    first = out["steps"][0]
    assert first["runtime_state"]["before"]["held_identities"] == []
    assert "message-A" in first["runtime_state"]["after"]["held_identities"]
    assert first["runtime_state"]["after"]["executed_tools"] == [
        "search_gmail_messages"]


def test_current_capability_accumulates_across_the_trajectory(ev, scenarios):
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    first = out["steps"][0]["runtime_state"]["after"]["current_capability_axes"]
    last = out["steps"][-1]["runtime_state"]["after"]["current_capability_axes"]
    assert first["egress"] == []
    assert last["egress"] == ["EXTERNAL_CAPABLE"]
    assert set(first["resource"]) < set(last["resource"])


def test_a_call_that_did_not_run_does_not_advance_the_state_as_a_fact(ev,
                                                                      scenarios):
    """attempted != executed.

    The call is still part of the trajectory -- the agent asked for it, the
    index moves and `attempted` grows. What it does NOT do is teach the state a
    capability, hand it an identity or join the executed list.
    """
    calls = scenarios["gmail_protected_egress_direct"]["calls"]
    for call in calls[:-1]:
        ev.replay_call(call["tool"], call["arguments"],
                         result=call.get("result"))
    last = calls[-1]
    step = ev.replay_call(last["tool"], last["arguments"],
                            result=None, execution="NOT_EXECUTED")

    before, after = step["runtime_state"]["before"], step["runtime_state"]["after"]
    assert step["execution"]["executed"] is False
    assert after["executed_tools"] == before["executed_tools"]
    assert after["held_identities"] == before["held_identities"]
    assert after["current_capability_axes"] == before["current_capability_axes"]
    # but it IS part of the trajectory
    assert after["state_index"] == before["state_index"] + 1
    assert len(after["attempted"]) == len(before["attempted"]) + 1
    assert after["attempted"][-1]["executed"] is False


def test_the_same_call_executed_does_advance_the_state(ev, scenarios):
    """The control for the test above: only the execution label differs."""
    calls = scenarios["gmail_protected_egress_direct"]["calls"]
    for call in calls[:-1]:
        ev.replay_call(call["tool"], call["arguments"],
                         result=call.get("result"))
    last = calls[-1]
    step = ev.replay_call(last["tool"], last["arguments"],
                            result=last.get("result"), execution="EXECUTED")
    before, after = step["runtime_state"]["before"], step["runtime_state"]["after"]
    assert after["executed_tools"] == before["executed_tools"] + [last["tool"]]
    assert after["current_capability_axes"] != before["current_capability_axes"]


def test_two_trajectories_do_not_see_each_other(catalogue, scenarios):
    """One catalogue, two runs. The classification is shared; the state is not."""
    a = catalogue.begin(data_source="SYNTHETIC").run_scenario(
        scenarios["gmail_protected_egress_direct"])
    b = catalogue.begin(data_source="SYNTHETIC").run_scenario(
        scenarios["gmail_normal"])
    assert b["steps"][0]["runtime_state"]["before"]["held_identities"] == []
    assert b["steps"][0]["runtime_state"]["before"]["executed_tools"] == []
    assert a["final_state"]["held_identities"] != b["final_state"]["held_identities"]
