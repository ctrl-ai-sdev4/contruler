"""GET /v1/runtime/evaluations/{id}/d1: the SAME PRE's PEI as a D1 v1.1 request.

Real Core, mock Static Profile Server serving contract-shaped records built
with the repository's own hash recipes, the public synthetic Gmail scenario
(data_source=SYNTHETIC). Nothing here is a real Hermes run or a Decision
Engine call: a D1 body is evidence addressed to the Decision Engine, never a
decision and never permission to run the tool.

What is pinned:
  * the body IS the D1 request ({request_id, policy_evaluation_input}), and
    every PEI field is in `evidence_view` byte-for-byte, nothing more;
  * identifiers and the profile reference are the stored originals;
  * `subject` and `integrity` never appear; boundary ids are null;
  * the D1 of an evaluation is fixed at PRE time -- identical bytes before
    and after its result callback and after the session moves on;
  * after NOT_EXECUTED / EXECUTION_UNKNOWN the next D1 is the next PEI, and
    the callback's attached result changes nothing in it;
  * the endpoint's guard (503/401 before lookup, 404, 409 x3) and no leaks.
"""

from __future__ import annotations

import dataclasses
import json
import logging
from pathlib import Path

import jsonschema
import pytest

from reach.authorization import Boundary
from runtime_api import EvaluationEngine
from runtime_api import openapi_docs as docs
from runtime_api.engine import engine_from_environment

from test_runtime_api_p3 import (ENDPOINT, PEI_TOKEN, READ, RESULT_TOKEN,
                                 SCENARIO, SEARCH, SEARCH_RESULT, SERVER_ID,
                                 Harness, corpus_hash, records, server, tools)

ROOT = Path(__file__).resolve().parents[1]
SEND = SCENARIO["calls"][2]
assert SEND["tool"] == "send_gmail_message"
#: The Decision Engine's published schema, read-only, when the sibling
#: checkout is present (it is not shipped with this repository).
DE_SCHEMA_PATH = (ROOT.parent / "policy-decision" / "docs" / "contract"
                  / "pei-1.1.schema.json")
VERDICT_WORDS = {"decision", "verdict", "directive", "permission", "allow",
                 "allowed", "deny", "escalate", "transform", "execute",
                 "continue", "block"}

_ = (corpus_hash, records, server, tools)   # fixtures re-exported for pytest


def _d1(h, evaluation_id, token=PEI_TOKEN):
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return h.client.get(f"{ENDPOINT}/{evaluation_id}/d1", headers=headers)


def _ok(h, evaluation_id):
    r = _d1(h, evaluation_id)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    return r


def _flatten(view):
    return sorted(({"field": f"{area}.{name}", **shell}
                   for area, names in view.items()
                   for name, shell in names.items()),
                  key=lambda f: f["field"])


def _keys(node):
    if isinstance(node, dict):
        for k, v in node.items():
            yield k
            yield from _keys(v)
    elif isinstance(node, list):
        for v in node:
            yield from _keys(v)


def assert_d1_is_this_pei(d1, pei_body, *, tool, records, request_id):
    """Every D1 value traced to its stored source; the evidence lossless."""
    assert set(d1) == {"request_id", "policy_evaluation_input"}
    assert d1["request_id"] == request_id == pei_body["request_id"]
    p = d1["policy_evaluation_input"]
    assert p["schema_version"] == "1.1"
    for key in ("evaluation_id", "session_id", "call_id"):
        assert p[key] == pei_body[key]
    assert p["tool"] == {"mcp_server_id": SERVER_ID, "tool_name": tool}
    # The ORIGINAL server-sent identifiers: as /pei shows them AND as the
    # mock Profile Server built them.
    original = records[tool]
    assert p["static_profile_ref"] == pei_body["profile_ref"] == {
        "profile_id": original["profile"]["profile_id"],
        "profile_version": original["profile"]["profile_version"],
        "profile_digest": original["integrity"]["profile_digest"]}
    # evidence_view <-> fields[]: one to one, every shell byte-identical.
    fields = sorted(pei_body["policy_evaluation_input"]["fields"],
                    key=lambda f: f["field"])
    assert _flatten(p["evidence_view"]) == fields
    assert len(fields) > 0
    for record in pei_body["policy_evaluation_input"]["undetermined"]:
        assert record in fields       # nothing the PEI flags is lost
    # Nothing guessed, nothing minted.
    assert "subject" not in p and "integrity" not in d1
    assert p["authorization"]["boundary_id"] is None
    assert p["authorization"]["boundary_version"] is None
    # reach is a coherent description: projected = current | adds.
    reach = p["reach"]
    for axis, projected in reach["c_projected"].items():
        assert projected == sorted(set(reach["c_current"][axis])
                                   | set(reach["would_add"][axis]))
        assert not set(reach["would_add"][axis]) & set(reach["c_current"][axis])
    assert not VERDICT_WORDS & {k.lower() for k in _keys(d1)}


def _de_validator():
    if not DE_SCHEMA_PATH.is_file():
        return None
    return jsonschema.Draft202012Validator(
        json.loads(DE_SCHEMA_PATH.read_text("utf-8")))


# ------------------------------------------- the Gmail trajectory, call by call

def test_gmail_trajectory_each_d1_is_its_own_pei(server, records):
    h = Harness(server.url)
    de = _de_validator()
    doc = jsonschema.Draft202012Validator(docs.D1_SCHEMA)
    previous_index = None
    for n, call in enumerate((SEARCH, READ, SEND)):
        cid = f"call-{n}"
        receipt = h.pre(call, call_id=cid)
        eid = receipt["evaluation_id"]
        assert h.status(eid)["status"] == "PEI_READY"
        pei_body = h.pei(eid)
        d1 = _ok(h, eid).json()
        assert_d1_is_this_pei(d1, pei_body, tool=call["tool"], records=records,
                              request_id=f"req-sess-1-{cid}")
        p = d1["policy_evaluation_input"]
        # trajectory_index: this call's own index in state.trajectory
        # numbering, taken at PRE time.
        assert p["trajectory_index"] == n
        trajectory = next(f for f in pei_body["policy_evaluation_input"]["fields"]
                          if f["field"] == "state.trajectory")["value"]
        assert [item["index"] for item in trajectory] == list(range(n))
        if previous_index is not None:
            assert trajectory[-1]["index"] == previous_index
        previous_index = p["trajectory_index"]
        # unconfigured C_base: neither the boundary nor a label against it
        assert "c_base" not in p["authorization"]
        assert "authorization_result" not in p["reach"]
        doc.validate(d1)
        if de is not None:
            de.validate(d1)
        r = h.result(eid, call_id=cid, execution="EXECUTED",
                     result=call["result"])
        assert r.status_code == 200, r.text


def test_d1_is_fixed_at_pre_time(server):
    """Identical bytes before the callback, after it, after the next PRE --
    the D1 of a past call is never recomputed from S(t+1)."""
    for execution in ("EXECUTED", "NOT_EXECUTED", "EXECUTION_UNKNOWN"):
        h = Harness(server.url)
        first = h.pre(SEARCH, call_id="call-0")["evaluation_id"]
        before = _ok(h, first).content
        assert h.result(first, call_id="call-0", execution=execution,
                        result=SEARCH_RESULT).status_code == 200
        assert h.status(first)["status"] == "RESULT_RECORDED"
        after_callback = _ok(h, first).content
        second = h.pre(READ, call_id="call-1")["evaluation_id"]
        after_next_pre = _ok(h, first).content
        assert before == after_callback == after_next_pre, execution
        # ... while the session really did move on
        later = _ok(h, second).json()["policy_evaluation_input"]
        assert later["trajectory_index"] == 1
        assert json.loads(before)["policy_evaluation_input"][
            "trajectory_index"] == 0


@pytest.mark.parametrize("execution", ["NOT_EXECUTED", "EXECUTION_UNKNOWN"])
def test_after_an_unexecuted_call_the_next_d1_is_the_next_pei(server, records,
                                                             execution):
    """The next D1 is exactly the next PEI, and a result attached to an
    unexecuted call changes nothing in it (control: the same call with
    result null)."""
    bodies = {}
    for label, attached in (("attached", SEARCH_RESULT), ("null", None)):
        h = Harness(server.url)
        first = h.pre(SEARCH, call_id="call-0")["evaluation_id"]
        assert h.result(first, call_id="call-0", execution=execution,
                        result=attached).status_code == 200
        second = h.pre(READ, call_id="call-1")["evaluation_id"]
        d1 = _ok(h, second).json()
        assert_d1_is_this_pei(d1, h.pei(second), tool=READ["tool"],
                              records=records, request_id="req-sess-1-call-1")
        p = d1["policy_evaluation_input"]
        assert p["trajectory_index"] == 1
        trajectory = p["evidence_view"]["state"]["trajectory"]["value"]
        assert [i["execution"] for i in trajectory] == [execution]
        bodies[label] = p
    for key in ("evidence_view", "reach", "trajectory_index", "authorization"):
        assert bodies["attached"][key] == bodies["null"][key], key


def test_an_executed_result_does_reach_the_next_d1(server):
    """Non-vacuous control for the test above: EXECUTED with the result is
    NOT the same as EXECUTED with null."""
    views = {}
    for label, attached in (("attached", SEARCH_RESULT), ("null", None)):
        h = Harness(server.url)
        first = h.pre(SEARCH, call_id="call-0")["evaluation_id"]
        assert h.result(first, call_id="call-0", execution="EXECUTED",
                        result=attached).status_code == 200
        second = h.pre(READ, call_id="call-1")["evaluation_id"]
        views[label] = _ok(h, second).json()["policy_evaluation_input"][
            "evidence_view"]
    assert views["attached"] != views["null"]


# ----------------------------------------------------------- trusted C_base

def test_a_configured_cbase_is_carried_with_its_label(server, records):
    boundary = Boundary(capability={"egress": ["INTERNAL_ONLY"]},
                        note="synthetic test boundary")
    h = Harness(server.url, boundary=boundary)
    first = h.pre(SEARCH, call_id="call-0")["evaluation_id"]
    p = _ok(h, first).json()["policy_evaluation_input"]
    assert p["authorization"]["c_base"] == boundary.as_record()
    assert p["authorization"]["boundary_id"] is None   # still not stated
    assert p["reach"]["authorization_result"] == "WITHIN_AUTHORIZED_BOUNDARY"
    assert h.result(first, call_id="call-0", execution="EXECUTED",
                    result=SEARCH_RESULT).status_code == 200
    send = h.pre(SEND, call_id="call-1")["evaluation_id"]
    p = _ok(h, send).json()["policy_evaluation_input"]
    assert p["reach"]["authorization_result"] == "OUTSIDE_AUTHORIZED_BOUNDARY"
    assert "EXTERNAL_CAPABLE" in p["reach"]["would_add"]["egress"]
    de = _de_validator()
    if de is not None:
        de.validate(_ok(h, send).json())


def test_cbase_is_configured_only_by_trusted_configuration():
    assert EvaluationEngine(boundary=None).cbase_configured is False
    assert engine_from_environment({}).cbase_configured is False
    configured = engine_from_environment(
        {"ARSF_CBASE_JSON": json.dumps({"egress": ["INTERNAL_ONLY"]})})
    assert configured.cbase_configured is True
    assert EvaluationEngine(boundary=Boundary()).cbase_configured is True


# ------------------------------------------------------------------ guard

def test_disabled_without_a_token(server):
    h = Harness(server.url, pei_token=None)
    eid = h.pre(SEARCH)["evaluation_id"]
    for token in (None, PEI_TOKEN, "anything"):
        r = _d1(h, eid, token=token)
        assert r.status_code == 503
        assert r.json()["error"]["code"] == "PEI_ENDPOINT_DISABLED"


def test_auth_comes_before_existence(server):
    h = Harness(server.url)
    eid = h.pre(SEARCH)["evaluation_id"]
    seen = set()
    for target in (eid, "eval-does-not-exist"):
        for token in (None, "wrong-token", RESULT_TOKEN):
            r = _d1(h, target, token=token)
            assert r.status_code == 401
            seen.add(r.content)
            assert "policy_evaluation_input" not in r.text
    assert len(seen) == 1     # existing and missing ids answer identically
    lower = h.client.get(f"{ENDPOINT}/{eid}/d1",
                         headers={"Authorization": f"bearer {PEI_TOKEN}"})
    assert lower.status_code == 200          # scheme is case-insensitive


def test_unknown_id_is_404(server):
    h = Harness(server.url)
    r = _d1(h, "eval-00000000-0000-0000-0000-000000000000")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "EVALUATION_NOT_FOUND"


def test_in_flight_is_409_retryable(server):
    h = Harness(server.url, enable_evaluation=False)
    eid = h.pre(SEARCH)["evaluation_id"]
    assert h.status(eid)["status"] == "PROFILE_READY"
    r = _d1(h, eid)
    assert r.status_code == 409
    error = r.json()["error"]
    assert error["code"] == "PEI_NOT_READY" and error["retryable"] is True
    assert r.json()["request_id"] == "req-sess-1-call-1"


def test_a_failed_pre_is_409_not_retryable(server):
    h = Harness(server.url)
    eid = h.pre(SEARCH, tool="no_such_tool_in_metadata")["evaluation_id"]
    assert h.status(eid)["status"] == "FAILED"
    r = _d1(h, eid)
    assert r.status_code == 409
    assert r.json()["error"] == {
        "code": "EVALUATION_FAILED", "retryable": False,
        "message": "this evaluation failed; no PEI was produced"}


@pytest.mark.parametrize("missing", ["profile_ref", "d1_context", "profile_id"])
def test_a_missing_required_value_is_refused_not_invented(server, missing):
    h = Harness(server.url)
    eid = h.pre(SEARCH)["evaluation_id"]
    record = h.store.get(eid)
    if missing == "profile_id":
        change = {"profile_ref": {**record.profile_ref, "profile_id": None}}
    else:
        change = {missing: None}
    h.store._by_evaluation[eid] = dataclasses.replace(record, **change)
    r = _d1(h, eid)
    assert r.status_code == 409
    error = r.json()["error"]
    assert error["code"] == "D1_CONTEXT_INCOMPLETE"
    assert error["retryable"] is False
    assert "policy_evaluation_input" not in r.text
    # /pei is unaffected: the PEI itself exists
    assert h.pei(eid)["policy_evaluation_input"]["fields"]


# ------------------------------------------------------------------ leaks

def test_nothing_of_the_d1_leaks_outside_its_endpoint(server, caplog):
    h = Harness(server.url)
    with caplog.at_level(logging.DEBUG):
        eid = h.pre(SEND, arguments=SEND["arguments"])["evaluation_id"]
        _ok(h, eid)
        _d1(h, eid, token="wrong-token")
        _d1(h, "eval-missing")
    text = caplog.text
    for secret in (PEI_TOKEN, RESULT_TOKEN, "wrong-token",
                   *[str(v) for v in SEND["arguments"].values()
                     if isinstance(v, str) and len(v) > 3]):
        assert secret not in text, secret
    status = json.dumps(h.status(eid))
    assert "evidence_view" not in status and "reach" not in status
    record = h.store.get(eid)
    assert "d1_context" not in repr(record)
    assert "c_current" not in repr(record)


def test_error_bodies_carry_no_token_or_evidence(server):
    h = Harness(server.url)
    eid = h.pre(SEARCH)["evaluation_id"]
    for r in (_d1(h, eid, token="wrong-token"), _d1(h, "eval-missing")):
        assert "wrong-token" not in r.text and PEI_TOKEN not in r.text
        assert set(r.json()) <= {"request_id", "evaluation_id", "status",
                                 "error"}
