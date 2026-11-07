"""EV request 1 (PROPOSED): each `state.trajectory` entry carries that call's
own PRE evidence -- `observation` (the 7 `observed.*` fields), `static_action`
(`schema.static_action`) and `side_effect_candidates` (4 dimensions of
`side_effect.*_candidates`).

What is pinned here, and why each is a real risk:
  * the entry is the shell the call's OWN PRE evaluation produced, byte for
    byte -- not a re-classification at absorb time or at the next PRE
    (checked by mutating the caller's arguments in between);
  * an unexecuted / unknown call keeps its PRE evidence but learns nothing
    from its result; an unknown stays NO_EVIDENCE/null and a candidate keeps
    its ASSERTED state (never OBSERVED, never "it happened");
  * several earlier calls never bleed into each other;
  * /pei and /d1 carry the same entries, and a D1 already produced does not
    change after its callback;
  * the D1 validates against the attached PROPOSED schema (ARSF_PEI_SCHEMA).
Synthetic Gmail scenario only.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

import jsonschema
import pytest

from evaluation import Evaluator, load_metadata
from profiler.classifier import classify_tools
from profiler.local_dev import local_catalogue
from profiler.loader import default_config
from evidence.field import (ASSERTED, NO_EVIDENCE, OBSERVED, SRC_ASSERTED, SRC_SYNTHETIC,
                            EvidenceView, Field)
from runtime.state import (CallRecord, RuntimeState, TRAJECTORY_OBSERVATION_SLOTS,
                           TRAJECTORY_SIDE_EFFECT_CANDIDATES, pre_call_evidence)

from test_runtime_api_p3 import (ENDPOINT, PEI_TOKEN, SCENARIO, SEARCH, READ,
                                 Harness, corpus_hash, records, server, tools)

_ = (corpus_hash, records, server)
ROOT = Path(__file__).resolve().parents[1]
SEND = SCENARIO["calls"][2]
SERVER_ID = "google_workspace"
NEW_KEYS = {"observation", "static_action", "side_effect_candidates"}
OLD_KEYS = {"index", "server", "tool", "execution", "returned_cardinality",
            "returned_cardinality_why", "returned_cardinality_read",
            "returned_sensitivity", "returned_sensitivity_why"}


@pytest.fixture(scope="module")
def classified(tools):
    return classify_tools(tools, default_config(), server=SERVER_ID)


def _evaluator(tools, classified):
    ev = Evaluator(local_catalogue(classified, tools, server=SERVER_ID), server=SERVER_ID)
    ev.begin(data_source="SYNTHETIC")
    return ev


def _fields(evaluation):
    return {f["field"]: f for f in evaluation["policy_evaluation_input"]["fields"]}


def _shell(record):
    return {k: v for k, v in record.items() if k != "field"}


def _expected_entry_evidence(fields):
    """What request 1 says the entry must carry, read off that call's own PEI."""
    return {
        "observation": {s: _shell(fields[f"observed.{s}"])
                        for s in TRAJECTORY_OBSERVATION_SLOTS},
        "static_action": _shell(fields["schema.static_action"]),
        "side_effect_candidates": {k: _shell(fields[p]) for k, p
                                   in TRAJECTORY_SIDE_EFFECT_CANDIDATES.items()},
    }


def _trajectory(evaluation):
    return _fields(evaluation)["state.trajectory"]["value"]


def _all_shells(entry):
    yield from entry["observation"].values()
    yield entry["static_action"]
    yield from entry["side_effect_candidates"].values()


# ----------------------------------------------------------- the basics

def test_the_first_pre_has_no_trajectory_entry_not_even_itself(tools, classified):
    ev = _evaluator(tools, classified)
    first = ev.evaluate_call(SEARCH["tool"], SEARCH["arguments"], server=SERVER_ID)
    assert _trajectory(first) == []


def test_an_executed_call_carries_exactly_its_own_pre_evidence(tools, classified):
    ev = _evaluator(tools, classified)
    first = ev.evaluate_call(READ["tool"], READ["arguments"], server=SERVER_ID)
    expected = _expected_entry_evidence(_fields(first))
    ev.absorb_result(result=READ["result"], execution="EXECUTED")
    second = ev.evaluate_call(SEND["tool"], SEND["arguments"], server=SERVER_ID)
    [entry] = _trajectory(second)
    assert set(entry) == OLD_KEYS | NEW_KEYS
    assert {k: entry[k] for k in NEW_KEYS} == expected
    assert set(entry["observation"]) == set(TRAJECTORY_OBSERVATION_SLOTS)
    assert len(entry["observation"]) == 7
    assert set(entry["side_effect_candidates"]) == {
        "access_change", "state_change", "reversibility", "automation_effect"}
    # non-vacuous: the read call's own identity reached the entry
    identity = entry["observation"]["actual_resource_identity"]
    assert identity["state"] == "OBSERVED"
    assert identity["value"][0]["value"] == READ["arguments"]["message_id"]
    # and the existing reading of the executed result is still there
    assert entry["execution"] == "EXECUTED"
    assert entry["returned_cardinality"] and entry["returned_sensitivity"]


@pytest.mark.parametrize("execution", ["NOT_EXECUTED", "EXECUTION_UNKNOWN"])
def test_an_unexecuted_call_keeps_pre_evidence_and_learns_nothing(tools, classified,
                                                                  execution):
    entries = {}
    for label, attached in (("attached", SEARCH["result"]), ("null", None)):
        ev = _evaluator(tools, classified)
        first = ev.evaluate_call(SEARCH["tool"], SEARCH["arguments"], server=SERVER_ID)
        expected = _expected_entry_evidence(_fields(first))
        ev.absorb_result(result=attached, execution=execution)
        second = ev.evaluate_call(READ["tool"], READ["arguments"], server=SERVER_ID)
        fields = _fields(second)
        [entry] = fields["state.trajectory"]["value"]
        assert entry["execution"] == execution                # not promoted
        assert {k: entry[k] for k in NEW_KEYS} == expected    # PRE evidence kept
        assert entry["returned_sensitivity"] is None
        assert entry["returned_cardinality"] is None
        assert fields["state.held_identities"]["value"] == []
        assert all(v == [] for v in fields["state.capability"]["value"].values())
        entries[label] = entry
    assert entries["attached"] == entries["null"]   # an attached result is unread


def test_unknown_stays_unknown_and_candidates_stay_candidates(tools, classified):
    ev = _evaluator(tools, classified)
    for call in (SEARCH, READ, SEND):
        ev.evaluate_call(call["tool"], call["arguments"], server=SERVER_ID)
        ev.absorb_result(result=call["result"], execution="EXECUTED")
    last = ev.evaluate_call(SEARCH["tool"], SEARCH["arguments"], server=SERVER_ID)
    seen_no_evidence = 0
    for entry in _trajectory(last):
        for shell in _all_shells(entry):
            assert set(shell) <= {"value", "state", "source", "read", "why"}
            if shell["state"] == "NO_EVIDENCE":
                seen_no_evidence += 1
                assert shell["value"] is None and shell.get("why")   # never []
        for shell in [entry["static_action"], *entry["side_effect_candidates"].values()]:
            # a static capability is never reported as something observed
            assert shell["state"] != "OBSERVED"
            assert shell["source"] in ("ASSERTED", "DEFAULT")
    assert seen_no_evidence > 0                          # the case was exercised


def test_several_earlier_calls_do_not_mix(tools, classified):
    ev = _evaluator(tools, classified)
    expected = []
    executions = ["EXECUTED", "NOT_EXECUTED", "EXECUTED"]
    for call, execution in zip((SEARCH, READ, SEND), executions):
        pre = ev.evaluate_call(call["tool"], call["arguments"], server=SERVER_ID)
        expected.append((call["tool"], _expected_entry_evidence(_fields(pre))))
        ev.absorb_result(result=call["result"], execution=execution)
    last = ev.evaluate_call(SEARCH["tool"], SEARCH["arguments"], server=SERVER_ID)
    trajectory = _trajectory(last)
    assert [e["index"] for e in trajectory] == [0, 1, 2]
    assert [e["execution"] for e in trajectory] == executions
    for entry, (tool, evidence) in zip(trajectory, expected):
        assert entry["tool"] == tool and entry["server"] == SERVER_ID
        assert {k: entry[k] for k in NEW_KEYS} == evidence
    assert trajectory[0]["static_action"] != trajectory[2]["static_action"]


def test_evidence_is_captured_at_pre_not_recomputed(tools, classified):
    """Mutate the caller's arguments and the returned PEI after the PRE: a
    re-observation at absorb or at the next PRE would show the change."""
    ev = _evaluator(tools, classified)
    arguments = copy.deepcopy(READ["arguments"])
    first = ev.evaluate_call(READ["tool"], arguments, server=SERVER_ID)
    expected = copy.deepcopy(_expected_entry_evidence(_fields(first)))
    arguments["message_id"] = "message-MUTATED-AFTER-PRE"
    for record in first["policy_evaluation_input"]["fields"]:
        if record["field"] == "observed.actual_resource_identity":
            record["value"][0]["value"] = "message-MUTATED-IN-PEI"
    ev.absorb_result(result=READ["result"], execution="EXECUTED")
    second = ev.evaluate_call(SEND["tool"], SEND["arguments"], server=SERVER_ID)
    [entry] = _trajectory(second)
    assert {k: entry[k] for k in NEW_KEYS} == expected
    assert "MUTATED" not in json.dumps(entry)


def test_capturing_pre_evidence_records_no_read_and_copies_unfilled_as_absent():
    """Capturing the snapshot is not a policy read: `not_considered` is built
    from the view's recorded reads, so a snapshot taken through `get()` would
    list fields no rule asked about. A path the stages did not fill comes out
    NO_EVIDENCE/null with a reason, never omitted or defaulted."""
    view = EvidenceView({
        "observed": {"actual_resource_identity": Field(
            value={"kind": "MESSAGE", "count": 1}, state=OBSERVED, source=SRC_SYNTHETIC,
            read="synthetic identity")},
        "schema": {"static_action": Field(value=["READ"], state=ASSERTED,
                                          source=SRC_ASSERTED)},
        "side_effect": {},
    }, data_source="SYNTHETIC")
    captured = pre_call_evidence(view)
    assert view.reads == {}
    assert captured["observation"]["actual_resource_identity"]["state"] == OBSERVED
    assert captured["static_action"]["value"] == ["READ"]
    for shell in (captured["observation"]["destination"],
                  *captured["side_effect_candidates"].values()):
        assert shell["state"] == NO_EVIDENCE and shell["value"] is None and shell["why"]
    assert set(captured["observation"]) == set(TRAJECTORY_OBSERVATION_SLOTS)
    assert set(captured["side_effect_candidates"]) == set(TRAJECTORY_SIDE_EFFECT_CANDIDATES)


def test_a_record_without_pre_evidence_says_so(tools):
    state = RuntimeState(data_source="SYNTHETIC")
    state.advance(CallRecord(index=0, tool="t", server="s", observation={},
                             execution="NOT_EXECUTED"))
    [entry] = state.trajectory()
    for shell in _all_shells(entry):
        assert shell["state"] == "NO_EVIDENCE" and shell["value"] is None
        assert "not reconstructed" in shell["why"]



def test_a_read_trajectory_cannot_reach_back_into_the_record():
    """The recorded PRE evidence is the call's, once: whatever a reader of
    `trajectory()` does to the dicts it got must not change the next read."""
    pre = {"observation": {s: {"value": None, "state": "NO_EVIDENCE", "source": "DEFAULT",
                               "why": "synthetic"} for s in TRAJECTORY_OBSERVATION_SLOTS},
           "static_action": {"value": ["READ"], "state": "ASSERTED", "source": "ASSERTED"},
           "side_effect_candidates": {k: {"value": ["NONE"], "state": "ASSERTED",
                                          "source": "ASSERTED"}
                                      for k in TRAJECTORY_SIDE_EFFECT_CANDIDATES}}
    state = RuntimeState(data_source="SYNTHETIC")
    state.advance(CallRecord(index=0, tool="t", server="s", observation={},
                             execution="EXECUTED", pre_evidence=copy.deepcopy(pre)))
    [first] = state.trajectory()
    first["static_action"]["value"].append("WRITE")
    first["side_effect_candidates"]["state_change"]["state"] = "OBSERVED"
    [again] = state.trajectory()
    assert {k: again[k] for k in NEW_KEYS} == pre

# ------------------------------------------------------- /pei and /d1

def _get(h, eid, what):
    r = h.client.get(f"{ENDPOINT}/{eid}/{what}",
                     headers={"Authorization": f"Bearer {PEI_TOKEN}"})
    assert r.status_code == 200, r.text
    return r


def test_pei_and_d1_carry_the_same_entries_and_d1_stays_fixed(server):
    h = Harness(server.url)
    first = h.pre(READ, call_id="call-0")["evaluation_id"]
    first_d1 = _get(h, first, "d1").content
    first_fields = {f["field"]: f for f in
                    _get(h, first, "pei").json()["policy_evaluation_input"]["fields"]}
    expected = _expected_entry_evidence(first_fields)
    assert h.result(first, call_id="call-0", execution="EXECUTED",
                    result=READ["result"]).status_code == 200
    second = h.pre(SEND, call_id="call-1")["evaluation_id"]
    assert _get(h, first, "d1").content == first_d1          # unchanged by callback
    pei_traj = {f["field"]: f for f in
                _get(h, second, "pei").json()["policy_evaluation_input"]["fields"]
                }["state.trajectory"]["value"]
    d1 = _get(h, second, "d1").json()
    d1_traj = d1["policy_evaluation_input"]["evidence_view"]["state"]["trajectory"]["value"]
    assert pei_traj == d1_traj
    assert {k: d1_traj[0][k] for k in NEW_KEYS} == expected


# --------------------------------------------- the attached PROPOSED schema

def _attached_schema():
    path = os.environ.get("ARSF_PEI_SCHEMA")
    if not path:
        pytest.skip("ARSF_PEI_SCHEMA is not set: point it at the PD's attached "
                    "pei-1.1.schema.json that defines trajectory[].observation")
    schema = json.loads(Path(path).read_text("utf-8"))
    if "observation" not in schema["$defs"]["trajectory_item"].get("properties", {}):
        pytest.skip("this schema does not define trajectory_item.observation")
    return jsonschema.Draft202012Validator(schema)


def test_d1_validates_against_the_attached_schema(server):
    validator = _attached_schema()
    h = Harness(server.url)
    executions = ["EXECUTED", "NOT_EXECUTED", "EXECUTION_UNKNOWN"]
    ids = []
    for n, (call, execution) in enumerate(zip((SEARCH, READ, SEND), executions)):
        eid = h.pre(call, call_id=f"call-{n}")["evaluation_id"]
        ids.append(eid)
        assert h.result(eid, call_id=f"call-{n}", execution=execution,
                        result=call["result"]).status_code == 200
    ids.append(h.pre(SEARCH, call_id="call-3")["evaluation_id"])
    for eid in ids:
        d1 = _get(h, eid, "d1").json()
        errors = sorted(validator.iter_errors(d1), key=lambda e: list(e.path))
        assert not errors, [f"{list(e.path)}: {e.message[:120]}" for e in errors[:5]]
    last = _get(h, ids[-1], "d1").json()
    assert len(last["policy_evaluation_input"]["evidence_view"]["state"][
        "trajectory"]["value"]) == 3
