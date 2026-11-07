"""EV request 2 (PROPOSED): `provenance.carries_origin` -- for each CARRIES
identifier, in CARRIES order, the HeldIdentity `advance()` recorded for it:
the first EXECUTED call whose result returned it.

What is pinned here, and why each is a real risk:
  * the two fields share one condition: NO_EVIDENCE/null before any EXECUTED
    call, OBSERVED/[] when calls ran but nothing matched, never one without
    the other;
  * the origin is the recorded one -- the first EXECUTED result, never a
    NOT_EXECUTED / EXECUTION_UNKNOWN call's attached result, never a later
    re-return -- and `produced_at` points at a delivered trajectory entry of
    that tool and server;
  * only identifiers at argument entity positions count: an earlier ID that
    reappears in body text is not carried;
  * several identifiers from several calls keep CARRIES order and their own
    origin each;
  * /pei and /d1 carry the same field, and a D1 already produced does not
    change after a later callback;
  * the D1 validates against the attached PROPOSED schema (ARSF_PEI_SCHEMA).
Synthetic Gmail scenario only.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import os
from pathlib import Path

import jsonschema
import pytest

from evaluation import Evaluator
from profiler.classifier import classify_tools
from profiler.local_dev import local_catalogue
from profiler.loader import default_config
from runtime.state import CallRecord, RuntimeState

from test_runtime_api_p3 import (ENDPOINT, PEI_TOKEN, SCENARIO, SEARCH, READ,
                                 Harness, corpus_hash, records, server, tools)

_ = (corpus_hash, records, server)
SEND = SCENARIO["calls"][2]
SERVER_ID = "google_workspace"
EMAIL = {"user_google_email": "agent@example-corp.test"}


@pytest.fixture(scope="module")
def classified(tools):
    return classify_tools(tools, default_config(), server=SERVER_ID)


def _evaluator(tools, classified):
    ev = Evaluator(local_catalogue(classified, tools, server=SERVER_ID), server=SERVER_ID)
    ev.begin(data_source="SYNTHETIC")
    return ev


def _fields(evaluation):
    return {f["field"]: f for f in evaluation["policy_evaluation_input"]["fields"]}


def _read(message_id, result=None):
    return {"tool": "get_gmail_message_content",
            "arguments": {"message_id": message_id, **EMAIL},
            "result": result if result is not None else f"Message ID: {message_id}\n"}


def _batch(*message_ids):
    return {"tool": "get_gmail_messages_content_batch",
            "arguments": {"message_ids": list(message_ids), **EMAIL}}


def _run(ev, steps):
    """steps: (call, execution or None). Returns each PRE's fields."""
    out = []
    for call, execution in steps:
        out.append(_fields(ev.evaluate_call(call["tool"], call["arguments"],
                                            server=SERVER_ID)))
        if execution:
            ev.absorb_result(result=call.get("result"), execution=execution)
    return out


def _pair(fields):
    return fields["provenance.CARRIES"], fields["provenance.carries_origin"]


def _assert_origins_point_at_the_trajectory(fields):
    carries, origin = _pair(fields)
    assert [o["value"] for o in origin["value"]] == carries["value"]
    trajectory = fields["state.trajectory"]["value"]
    assert [e["index"] for e in trajectory] == list(range(len(trajectory)))
    for o in origin["value"]:
        entry = trajectory[o["produced_at"]]
        assert entry["index"] == o["produced_at"]
        assert (entry["tool"], entry["server"]) == (o["by_tool"], o["by_server"])
        assert entry["execution"] == "EXECUTED"


# ---------------------------------------------------- 1. first PRE

def test_first_pre_both_fields_are_no_evidence_null(tools, classified):
    [first] = _run(_evaluator(tools, classified), [(SEARCH, None)])
    for shell in _pair(first):
        assert shell["state"] == "NO_EVIDENCE" and shell["value"] is None
        assert shell["why"] and "read" not in shell
    assert first["provenance.carries_origin"]["why"] == first["provenance.CARRIES"]["why"]


# ---------------------------------------------------- 2. a real link

def test_a_carried_id_names_the_call_that_returned_it(tools, classified):
    ev = _evaluator(tools, classified)
    *_, send = _run(ev, [(SEARCH, "NOT_EXECUTED"), (READ, "EXECUTED"), (SEND, None)])
    carries, origin = _pair(send)
    assert carries["value"] == ["message-A"] and carries["state"] == "OBSERVED"
    assert origin["state"] == "OBSERVED" and origin["source"] == carries["source"]
    assert origin["value"] == [{"value": "message-A", "produced_at": 1,
                                "by_tool": "get_gmail_message_content",
                                "by_server": SERVER_ID}]
    assert origin["value"][0] == dataclasses.asdict(ev.session.state.held["message-A"])
    _assert_origins_point_at_the_trajectory(send)


# ---------------------------------------------------- 3. calls ran, no link

def test_no_matching_argument_gives_observed_empty_for_both(tools, classified):
    ev = _evaluator(tools, classified)
    _, other = _run(ev, [(SEARCH, "EXECUTED"), (_read("message-Z"), None)])
    assert other["state.held_identities"]["value"]          # something WAS held
    for shell in _pair(other):
        assert shell["state"] == "OBSERVED" and shell["value"] == []


# ---------------------------------------------------- 4. unexecuted results

@pytest.mark.parametrize("execution", ["NOT_EXECUTED", "EXECUTION_UNKNOWN"])
def test_an_unexecuted_result_is_never_an_origin(tools, classified, execution):
    fake = dict(SEARCH, result="Message ID: message-FAKE\nMessage ID: message-A\n")
    # alone, it does not even turn the fields OBSERVED
    _, after_fake = _run(_evaluator(tools, classified),
                         [(fake, execution), (_batch("message-FAKE"), None)])
    for shell in _pair(after_fake):
        assert shell["state"] == "NO_EVIDENCE" and shell["value"] is None
    # beside a real EXECUTED call, its IDs are still not held or attributed
    ev = _evaluator(tools, classified)
    *_, batch = _run(ev, [(fake, execution), (READ, "EXECUTED"),
                          (_batch("message-FAKE", "message-A"), None)])
    assert "message-FAKE" not in batch["state.held_identities"]["value"]
    assert batch["provenance.CARRIES"]["value"] == ["message-A"]
    assert batch["provenance.carries_origin"]["value"] == [
        {"value": "message-A", "produced_at": 1,
         "by_tool": "get_gmail_message_content", "by_server": SERVER_ID}]
    _assert_origins_point_at_the_trajectory(batch)



@pytest.mark.parametrize("execution", ["NOT_EXECUTED", "EXECUTION_UNKNOWN"])
def test_the_state_itself_learns_nothing_from_an_unexecuted_record(execution):
    """The Core path drops an unexecuted call's result before the record is
    built (Session.absorb); this pins the second line, the state, on its own."""
    state = RuntimeState(data_source="SYNTHETIC")
    state.advance(CallRecord(index=0, tool="lister", server="s", observation={},
                             execution=execution,
                             result={"returned_identity": [{"value": "id-1"}]}))
    state.advance(CallRecord(index=1, tool="reader", server="s", observation={},
                             execution="EXECUTED",
                             result={"returned_identity": [{"value": "id-2"}]}))
    assert set(state.held) == {"id-2"}
    observation = {"observed": {"actual_resource_identity": [
        {"value": "id-1"}, {"value": "id-2"}]}}
    provenance = state.provenance_namespace(observation)
    assert provenance["CARRIES"].value == ["id-2"]
    assert provenance["carries_origin"].value == [
        {"value": "id-2", "produced_at": 1, "by_tool": "reader", "by_server": "s"}]

# ---------------------------------------------------- 5. body text only

def test_an_id_only_in_body_text_is_not_carried(tools, classified):
    body_only = {"tool": "send_gmail_message", "arguments": {
        "to": "colleague@example-corp.test", "subject": "follow-up",
        "body": "Please look at message-B in thread-B.", **EMAIL}}
    _, send = _run(_evaluator(tools, classified), [(SEARCH, "EXECUTED"), (body_only, None)])
    assert {"message-B", "thread-B"} <= set(send["state.held_identities"]["value"])
    for shell in _pair(send):
        assert shell["state"] == "OBSERVED" and shell["value"] == []


# ---------------------------------------------------- 6. the same ID twice

def test_a_re_returned_id_keeps_its_first_executed_origin(tools, classified):
    ev = _evaluator(tools, classified)
    *_, send = _run(ev, [(SEARCH, "EXECUTED"), (READ, "EXECUTED"), (SEND, None)])
    trajectory = send["state.trajectory"]["value"]
    assert trajectory[1]["tool"] == "get_gmail_message_content"   # re-returned it
    assert send["provenance.carries_origin"]["value"] == [
        {"value": "message-A", "produced_at": 0,
         "by_tool": "search_gmail_messages", "by_server": SERVER_ID}]
    _assert_origins_point_at_the_trajectory(send)


# ---------------------------------------------------- 7. several IDs

def test_several_ids_from_several_calls_keep_carries_order(tools, classified):
    ev = _evaluator(tools, classified)
    *_, batch = _run(ev, [(_read("message-Z"), "EXECUTED"),
                          (_read("message-B"), "EXECUTED"),
                          (_batch("message-Z", "message-B", "message-NEW"), None)])
    assert batch["provenance.CARRIES"]["value"] == ["message-B", "message-Z"]
    assert [(o["value"], o["produced_at"]) for o in
            batch["provenance.carries_origin"]["value"]] == [("message-B", 1),
                                                             ("message-Z", 0)]
    _assert_origins_point_at_the_trajectory(batch)


def test_only_carried_ids_are_listed_and_a_missing_server_stays_null():
    state = RuntimeState(data_source="SYNTHETIC")
    state.advance(CallRecord(index=0, tool="lister", observation={},
                             execution="EXECUTED",
                             result={"returned_identity": [{"value": "id-1"},
                                                           {"value": "id-2"}]}))
    observation = {"observed": {"actual_resource_identity": [
        {"entity": "message", "parameter": "message_id", "value": "id-2"}]}}
    origin = state.provenance_namespace(observation)["carries_origin"]
    assert origin.value == [{"value": "id-2", "produced_at": 0, "by_tool": "lister",
                             "by_server": None}]
    assert state.held["id-1"]                                # held, not carried


# ---------------------------------------------------- 8. /pei and /d1

def _get(h, eid, what):
    r = h.client.get(f"{ENDPOINT}/{eid}/{what}",
                     headers={"Authorization": f"Bearer {PEI_TOKEN}"})
    assert r.status_code == 200, r.text
    return r


def _d1_provenance(h, eid):
    return _get(h, eid, "d1").json()["policy_evaluation_input"]["evidence_view"][
        "provenance"]


def test_pei_and_d1_carry_the_same_origin_and_d1_stays_fixed(server):
    h = Harness(server.url)
    first = h.pre(READ, call_id="call-0")["evaluation_id"]
    first_d1 = _get(h, first, "d1").content
    assert _d1_provenance(h, first)["carries_origin"]["value"] is None
    assert h.result(first, call_id="call-0", execution="EXECUTED",
                    result=READ["result"]).status_code == 200
    second = h.pre(SEND, call_id="call-1")["evaluation_id"]
    second_d1 = _get(h, second, "d1").content
    pei = {f["field"]: f for f in
           _get(h, second, "pei").json()["policy_evaluation_input"]["fields"]}
    d1 = _d1_provenance(h, second)
    shell = {k: v for k, v in pei["provenance.carries_origin"].items() if k != "field"}
    assert d1["carries_origin"] == shell
    assert shell["value"] == [{"value": "message-A", "produced_at": 0,
                               "by_tool": "get_gmail_message_content",
                               "by_server": SERVER_ID}]
    _assert_origins_point_at_the_trajectory(pei)
    assert h.result(second, call_id="call-1", execution="EXECUTED",
                    result=SEND["result"]).status_code == 200
    assert _get(h, first, "d1").content == first_d1       # neither is rewritten
    assert _get(h, second, "d1").content == second_d1


# ---------------------------------------------------- 9. attached schema

def _attached_schema():
    path = os.environ.get("ARSF_PEI_SCHEMA")
    if not path:
        pytest.skip("ARSF_PEI_SCHEMA is not set: point it at the PD's attached "
                    "pei-1.1.schema.json that defines provenance.carries_origin")
    schema = json.loads(Path(path).read_text("utf-8"))
    provenance = schema["$defs"]["evidence_view"]["properties"]["provenance"]
    if "carries_origin" not in provenance.get("properties", {}):
        pytest.skip("this schema does not define provenance.carries_origin")
    return schema


def test_d1_validates_against_the_attached_schema(server):
    validator = jsonschema.Draft202012Validator(_attached_schema())
    h = Harness(server.url)
    steps = [(SEARCH, "NOT_EXECUTED"), (READ, "EXECUTED"), (_read("message-Z"), "EXECUTED"),
             (SEND, None)]
    seen = []
    for n, (call, execution) in enumerate(steps):
        eid = h.pre(call, call_id=f"call-{n}")["evaluation_id"]
        d1 = _get(h, eid, "d1").json()
        errors = sorted(validator.iter_errors(d1), key=lambda e: list(e.path))
        assert not errors, [f"{list(e.path)}: {e.message[:120]}" for e in errors[:5]]
        origin = d1["policy_evaluation_input"]["evidence_view"]["provenance"][
            "carries_origin"]
        seen.append((origin["state"], origin["value"] and len(origin["value"])))
        if execution:
            assert h.result(eid, call_id=f"call-{n}", execution=execution,
                            result=call["result"]).status_code == 200
    # null, null (only an unexecuted call before), [] and a non-empty list
    assert seen == [("NO_EVIDENCE", None), ("NO_EVIDENCE", None),
                    ("OBSERVED", []), ("OBSERVED", 1)]


def test_a_null_server_origin_is_valid_against_the_attached_schema():
    schema = _attached_schema()
    validator = jsonschema.Draft202012Validator({
        "$defs": schema["$defs"],
        "$ref": "#/$defs/evidence_view/properties/provenance/properties/carries_origin"})
    state = RuntimeState(data_source="SYNTHETIC")
    state.advance(CallRecord(index=0, tool="lister", observation={}, execution="EXECUTED",
                             result={"returned_identity": [{"value": "id-1"}]}))
    observation = {"observed": {"actual_resource_identity": [{"value": "id-1"}]}}
    record = state.provenance_namespace(observation)["carries_origin"].as_record("_")
    record.pop("field")
    assert record["value"][0]["by_server"] is None
    validator.validate(record)
