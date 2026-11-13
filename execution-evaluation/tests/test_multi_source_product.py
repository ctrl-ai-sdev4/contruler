"""Multi-source sessions in the product (2026-11-12): the cases the deployment depends on, beyond the E1/E2 unit
tests in test_multi_source_sessions.py. Driven through the same store + engine path (no HTTP), with two sources that
publish the SAME tool names (a mirror), so every check of "which source's profile" is meaningful.

  - one MCP, consecutive calls: identical PEI with the option off and on (single-source behaviour preserved)
  - two MCPs in one session: each call evaluated against ITS source's catalogue / snapshot / profile
  - same tool name on two servers: the profile of the named server, never the other one
  - the first call's settlement is in the next call's S(t) (history, held identities)
  - two sessions stay apart (sources, trajectory, held identities)
  - a tool missing from its source's catalogue: the evaluation FAILS (fail-closed), nothing is added to S(t)
  - a duplicate result callback and a replayed PRE do not add history twice
"""
from __future__ import annotations

import copy
import json

import pytest

from tests.test_multi_source_sessions import (A, B, READ, SCENARIO, SEARCH, SEARCH_RESULT, Run, classified,  # noqa: F401
                                              failure, supplied, tools)
from runtime_api.validation import parse_and_validate, parse_and_validate_result

IDS = ("request_id", "evaluation_id", "session_id", "call_id", "decided_at", "observed_at", "created_at")


def strip(x):
    if isinstance(x, dict):
        return {k: strip(v) for k, v in x.items() if k not in IDS}
    if isinstance(x, list):
        return [strip(v) for v in x]
    return x


def two_calls(r, session="s1"):
    first = r.pre(SEARCH, A, "c1", session=session)
    r.result(first, result=SEARCH_RESULT)
    second = r.pre(READ, A, "c2", session=session)
    return first, second


def test_single_source_consecutive_calls_are_the_same_with_the_option_on(classified):
    off, on = Run(classified, multi_source=False), Run(classified, multi_source=True)
    p_off, p_on = two_calls(off), two_calls(on)
    for a, b in zip(p_off, p_on):
        assert a.status == b.status == "PEI_READY"
        assert strip(a.pei) == strip(b.pei)
        assert a.profile_ref == b.profile_ref
    assert set(on.engine._get_session("s1").pins) == {A}


def test_each_call_is_evaluated_on_its_own_source_catalogue(classified):
    r = Run(classified)
    first = r.pre(SEARCH, A, "c1", catalogue_id="cat-A-7")
    r.result(first, result=SEARCH_RESULT)
    second = r.pre(READ, B, "c2", catalogue_id="cat-B-3")
    assert second.status == "PEI_READY", failure(second)
    assert first.profile_ref["catalogue_id"] == "cat-A-7" and first.profile_ref["snapshot_id"] == "snap-cat-A-7"
    assert second.profile_ref["catalogue_id"] == "cat-B-3" and second.profile_ref["snapshot_id"] == "snap-cat-B-3"
    pins = r.engine._get_session("s1").pins
    assert pins[A][3] == "cat-A-7" and pins[B][3] == "cat-B-3"


def test_same_tool_name_takes_the_named_servers_profile(classified):
    r = Run(classified)
    first = r.pre(SEARCH, A, "c1")
    r.result(first, result=SEARCH_RESULT)
    on_b = r.pre(READ, B, "c2")
    r.result(on_b, result=None, execution="NOT_EXECUTED")
    on_a = r.pre(READ, A, "c3")
    assert on_b.profile_ref["profile_id"] == f"cap-{B}-{READ['tool']}"
    assert on_a.profile_ref["profile_id"] == f"cap-{A}-{READ['tool']}"
    traj = r.fields(on_a)["state.trajectory"]["value"]
    assert [(e["server"], e["tool"]) for e in traj] == [(A, SEARCH["tool"]), (B, READ["tool"])]


def test_the_settled_first_call_is_in_the_next_state(classified):
    r = Run(classified)
    first = r.pre(SEARCH, A, "c1")
    post = r.result(first, result=SEARCH_RESULT)
    assert (post["call_index"], post["next_state_index"]) == (0, 1)
    second = r.pre(READ, B, "c2")
    f = r.fields(second)
    assert f["state.trajectory"]["value"][0]["execution"] == "EXECUTED"
    assert "message-A" in f["state.held_identities"]["value"]


def test_two_sessions_stay_apart(classified):
    r = Run(classified)
    a1 = r.pre(SEARCH, A, "c1", session="user-1")
    r.result(a1, result=SEARCH_RESULT)
    b1 = r.pre(READ, B, "c1", session="user-2")         # same call id, another session and source
    assert b1.status == "PEI_READY", failure(b1)
    f = r.fields(b1)
    assert f["state.trajectory"]["value"] == []
    assert f["state.held_identities"]["value"] == []
    assert set(r.engine._get_session("user-1").pins) == {A}
    assert set(r.engine._get_session("user-2").pins) == {B}


def test_a_tool_missing_from_its_source_fails_closed(classified):
    r = Run(classified)
    first = r.pre(SEARCH, A, "c1")
    r.result(first, result=SEARCH_RESULT)
    only_on_a = next(e["tool"] for e in classified[A][0] if e["tool"] not in {e2["tool"] for e2 in classified[B][0]})
    call = {"tool": only_on_a, "arguments": {}}
    missing = r.pre(call, B, "c2")
    assert missing.status == "FAILED"
    state = r.engine._get_session("s1")
    assert state.evaluator.session.index == 1             # nothing was added to S(t)
    assert state.pending_call is None
    print("missing profile ->", failure(missing))


def test_duplicate_callback_and_replayed_pre_add_no_history(classified):
    r = Run(classified)
    first = r.pre(SEARCH, A, "c1")
    r.result(first, result=SEARCH_RESULT)
    second = r.pre(READ, B, "c2")
    once = r.result(second, result=None, execution="NOT_EXECUTED")
    again = r.result(second, result=None, execution="NOT_EXECUTED")   # the Adapter retried the callback
    assert again == once
    # the same (session, call_id) again: the store answers with the ORIGINAL record, nothing is re-evaluated
    body = {"request_id": "r-c2", "session_id": "s1", "call_id": "c2",
            "tool": {"origin": "mcp", "mcp_server_id": B, "tool_name": READ["tool"]}, "arguments": READ["arguments"],
            "context": {"data_source": "SYNTHETIC", "continuity": {"state_epoch": r.engine.state_epoch}}}
    replay, _ = r.store.receive(parse_and_validate(json.dumps(body).encode(), "application/json"))
    assert replay.evaluation_id == second.evaluation_id
    assert r.store.begin_profile_supply(replay.evaluation_id) is False
    third = r.pre(SEARCH, A, "c3")
    traj = r.fields(third)["state.trajectory"]["value"]
    assert [e["index"] for e in traj] == [0, 1]
