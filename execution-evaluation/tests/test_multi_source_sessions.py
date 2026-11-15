"""Multi-source sessions (overlay E1/E2, 2026-11-11).

One session, ONE S(t), several sources (MCP servers), each pinned to its own
catalogue. Driven directly through the store and the engine (P1 result handed in
as a supplied catalogue, as catalogue_supply does), so the session rules are
tested without an HTTP profile server.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from evaluation import load_metadata
from profiler.classifier import classify_tools
from profiler.context import corpus_suppression
from profiler.loader import default_config
from runtime.supplied import SPS_CATALOGUE_1_1, supplied_catalogue
from runtime_api import EvaluationEngine, EvaluationStore
from runtime_api.engine import multi_source_from_environment
from runtime_api.validation import parse_and_validate, parse_and_validate_result

ROOT = Path(__file__).resolve().parents[1]
A, B = "google_workspace", "mail_mirror"
SCENARIO = json.loads((ROOT / "examples" / "scenarios" /
                       "gmail_protected_egress_direct.json").read_text("utf-8"))
SEARCH, READ = SCENARIO["calls"][0], SCENARIO["calls"][1]
SEARCH_RESULT = SEARCH["result"]


@pytest.fixture(scope="module")
def tools():
    return load_metadata(ROOT / "examples" / "metadata" / "google_workspace_tools.json")


@pytest.fixture(scope="module")
def classified(tools):
    cfg = default_config()
    # B publishes the SAME tool names as A (a mirror): identity must separate them
    mirror = [t for t in tools if t["name"] in (SEARCH["tool"], READ["tool"])]
    return {A: (classify_tools(tools, cfg, server=A), tools),
            B: (classify_tools(mirror, cfg, server=B), mirror)}


def supplied(classified, server, catalogue_id):
    entries, tools = classified[server]
    refs = {e["tool"]: {"profile_id": f"cap-{server}-{e['tool']}", "profile_version": f"v-{catalogue_id}",
                        "catalogue_id": catalogue_id, "snapshot_id": f"snap-{catalogue_id}"}
            for e in entries}
    cat = supplied_catalogue(copy.deepcopy(entries), copy.deepcopy(tools), source=SPS_CATALOGUE_1_1,
                             server=server, refs=refs)
    summary = {"supply_mode": "catalogue-1.1", "catalogue_id": catalogue_id,
               "metadata_hash": f"sha256:{catalogue_id}", "snapshot_id": f"snap-{catalogue_id}"}
    return cat, summary, refs


class Run:
    def __init__(self, classified, multi_source=True):
        self.c = classified
        self.store = EvaluationStore()
        self.engine = EvaluationEngine(multi_source=multi_source)
        self.started = set()

    def pre(self, call, server, call_id, *, session="s1", catalogue_id=None, arguments=None):
        continuity = ({"state_epoch": self.engine.state_epoch} if session in self.started
                      else {"session_start": True})
        body = {"request_id": f"r-{call_id}", "session_id": session, "call_id": call_id,
                "tool": {"origin": "mcp", "mcp_server_id": server, "tool_name": call["tool"]},
                "arguments": call["arguments"] if arguments is None else arguments,
                "context": {"data_source": "SYNTHETIC", "continuity": continuity}}
        request = parse_and_validate(json.dumps(body).encode(), "application/json")
        record, _ = self.store.receive(request)
        assert self.store.begin_profile_supply(record.evaluation_id)
        cat, summary, refs = supplied(self.c, server, catalogue_id or f"cat-{server}-1")
        self.store.complete_profile_supply(record.evaluation_id, cat, summary, profile_refs=refs)
        self.engine.on_profile_ready(self.store, record.evaluation_id)
        self.started.add(session)
        return self.store.get(record.evaluation_id)

    def result(self, rec, *, execution="EXECUTED", result=None):
        cb = parse_and_validate_result(json.dumps(
            {"request_id": f"res-{rec.call_id}", "session_id": rec.session_id, "call_id": rec.call_id,
             "execution": execution, "result": result}).encode(), "application/json")
        return self.engine.apply_result(self.store, rec.evaluation_id, cb)

    def fields(self, rec):
        pei = rec.pei["policy_evaluation_input"] if "policy_evaluation_input" in (rec.pei or {}) else rec.pei
        return {f["field"]: f for f in pei["fields"]}


def failure(rec):
    return (rec.failure or {}).get("code") if isinstance(rec.failure, dict) else rec.failure


def test_option_parsing():
    assert multi_source_from_environment({}) is False
    assert multi_source_from_environment({"ARSF_MULTI_SOURCE_SESSIONS": "on"}) is True
    with pytest.raises(ValueError):
        multi_source_from_environment({"ARSF_MULTI_SOURCE_SESSIONS": "maybe"})


def test_off_keeps_the_one_server_rule(classified):
    r = Run(classified, multi_source=False)
    first = r.pre(SEARCH, A, "c1")
    assert first.status == "PEI_READY"
    r.result(first, result=SEARCH_RESULT)
    second = r.pre(READ, B, "c2", arguments={**READ["arguments"]})
    assert second.status == "FAILED" and failure(second) == "SESSION_CONTEXT_MISMATCH"


def test_a_second_source_shares_one_state(classified):
    r = Run(classified)
    first = r.pre(SEARCH, A, "c1")
    r.result(first, result=SEARCH_RESULT)
    second = r.pre(READ, B, "c2")
    assert second.status == "PEI_READY", failure(second)
    f = r.fields(second)
    # the state the second source's call is evaluated against is the SAME S(t)
    assert "message-A" in f["state.held_identities"]["value"]
    traj = f["state.trajectory"]["value"]
    assert [(e["server"], e["tool"], e["execution"]) for e in traj] == [(A, SEARCH["tool"], "EXECUTED")]
    # the identifier the first source returned is CARRIED into the other source's call
    assert f["provenance.CARRIES"]["value"] == ["message-A"]
    # the second call is identified and profiled on ITS source
    state = r.engine._get_session("s1")
    assert set(state.pins) == {A, B}
    assert (B, READ["tool"]) in state.evaluator.gateway.profiles
    assert (A, READ["tool"]) in state.evaluator.gateway.profiles
    post = r.result(second, result=None, execution="NOT_EXECUTED")
    assert (post["call_index"], post["next_state_index"]) == (1, 2)


def test_each_source_keeps_its_own_suppression(classified):
    r = Run(classified)
    first = r.pre(SEARCH, A, "c1")
    gw = r.engine._get_session("s1").evaluator.gateway
    before = gw.suppression_for(A)
    r.result(first, result=SEARCH_RESULT)
    r.pre(READ, B, "c2")
    assert gw.suppression_for(A) is before
    assert gw.suppression_for(B) == corpus_suppression(classified[B][1])


def test_a_pinned_source_whose_catalogue_moved_is_refused(classified):
    r = Run(classified)
    first = r.pre(SEARCH, A, "c1")
    r.result(first, result=SEARCH_RESULT)
    second = r.pre(READ, B, "c2", catalogue_id="cat-mail_mirror-1")
    r.result(second, result=None, execution="NOT_EXECUTED")
    third = r.pre(READ, B, "c3", catalogue_id="cat-mail_mirror-2")
    assert failure(third) == "SESSION_CATALOGUE_CHANGED"
    assert r.engine._get_session("s1").evaluator.session.index == 2


def test_no_source_is_added_while_a_call_is_pending(classified):
    r = Run(classified)
    first = r.pre(SEARCH, A, "c1")                 # pending, no result yet
    other = r.pre(READ, B, "c2")
    assert failure(other) == "SESSION_BUSY"
    assert set(r.engine._get_session("s1").pins) == {A}
    r.result(first, result=SEARCH_RESULT)
    again = r.pre(READ, B, "c3")
    assert again.status == "PEI_READY"


def test_not_executed_on_one_source_teaches_nothing_to_the_next(classified):
    r = Run(classified)
    first = r.pre(SEARCH, A, "c1")
    r.result(first, execution="NOT_EXECUTED", result=SEARCH_RESULT)
    second = r.pre(READ, B, "c2")
    f = r.fields(second)
    assert f["state.held_identities"]["value"] == []
    assert f["state.trajectory"]["value"][0]["execution"] == "NOT_EXECUTED"
    assert f["provenance.CARRIES"]["value"] in (None, [])


def test_gateway_refuses_a_source_twice_or_for_another_server(classified):
    r = Run(classified)
    first = r.pre(SEARCH, A, "c1")
    gw = r.engine._get_session("s1").evaluator.gateway
    cat_b, _, _ = supplied(classified, B, "cat-b")
    with pytest.raises(Exception):
        gw.add_source(cat_b, "someone_else")       # supplied for B, named otherwise
    cat_a, _, _ = supplied(classified, A, "cat-a2")
    with pytest.raises(ValueError):
        gw.add_source(cat_a, A)                    # already held
    assert gw.servers == [A]
    r.result(first, result=SEARCH_RESULT)
