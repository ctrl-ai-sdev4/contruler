"""The /control body, schema 1.0 (transition stage 5, 2026-11-02).

The control read serves Enforcement's NORMAL result for all four Decisions in a
versioned envelope -- {control_schema_version, evaluation_id, control_status,
result, failure} -- instead of the earlier 9-key body that answered ESCALATE /
TRANSFORM with BLOCK. This file pins the envelope, the normal-result rules
(common keys, conditional message / transform, ids, sizes), that every trace id --
ALLOW/DENY included since PD 508bc62 -- is EN's own (never supplemented from the
PD result), and that the published OpenAPI (full and the Adapter docs page)
describes exactly what is served.

DOUBLES only (a fake EN-result supply returning real EnforcedResult objects, see
test_runtime_api_control_enforced.py). Real PD / OPA / EN through /control:
test_runtime_api_control_enforced.py (pd-inprocess-enforce) and
test_runtime_api_pd_inprocess.py (pd-inprocess).
"""

from __future__ import annotations

import copy
import json

import jsonschema
import pytest
from fastapi.testclient import TestClient

import runtime_api.control as control_module
import runtime_api.openapi_docs as docs
from runtime_api import EvaluationStore, create_app

from test_runtime_api import _ReceptionOnlySupplier
from test_runtime_api_catalogue_v11 import Mock11, catalogues, cores, tools  # noqa: F401
from test_runtime_api_control_enforced import EN, MESSAGE, TRANSFORM, _call, _he, pd_for

BODY_KEYS = ["control_schema_version", "evaluation_id", "control_status", "result", "failure"]
VALIDATOR = jsonschema.Draft202012Validator(docs.CONTROL_SCHEMA)


@pytest.fixture()
def mock(catalogues):
    with Mock11(catalogues) as srv:
        yield srv


@pytest.fixture()
def no_ev_en(monkeypatch):
    monkeypatch.setattr(control_module, "load_enforcement",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("EV EN used")))


def _served(mock, choose, session="s1"):
    h, supply = _he(mock, choose)
    eid = h.pre(session, "c1").json()["evaluation_id"]
    r = h.control_read(eid)
    assert r.status_code == 200
    return h, eid, r


def _with(base, **change):
    """EN result of `base` with fields replaced (callable: f(old) -> new; _DROP removes)."""
    def f(d1):
        out = copy.deepcopy(EN[base](d1))
        for key, value in change.items():
            if value is _DROP:
                out.pop(key, None)
            elif callable(value):
                out[key] = value(out.get(key))
            else:
                out[key] = value
        return out
    return f


_DROP = object()


def _tr(**kw):
    return lambda t: {**t, **kw}


def _tr_drop(key):
    return lambda t: {k: v for k, v in t.items() if k != key}


# ============================================================ envelope

@pytest.mark.parametrize("decision", ["ALLOW", "DENY", "ESCALATE", "TRANSFORM"])
def test_ready_bodies_are_schema_1_0_and_valid_against_the_published_schema(mock, no_ev_en, decision):
    h, eid, r = _served(mock, EN[decision])
    body = r.json()
    assert list(body) == BODY_KEYS and body["control_schema_version"] == "1.0"
    assert (body["evaluation_id"], body["control_status"], body["failure"]) == (eid, "READY", None)
    assert body["result"]["evaluation_id"] == body["evaluation_id"] == eid      # outer == inner
    VALIDATOR.validate(body)
    # the served bytes are what was checked (no NaN, no non-JSON)
    json.loads(r.content, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))


def test_failed_and_pending_bodies_carry_no_result(mock, no_ev_en):
    from test_runtime_api_control_enforced import _unavailable
    h, eid, r = _served(mock, lambda d1: _unavailable(d1, "DECISION_SERVICE_UNAVAILABLE", True))
    body = r.json()
    assert body == {"control_schema_version": "1.0", "evaluation_id": eid, "control_status": "FAILED",
                    "result": None, "failure": {"code": "DECISION_SERVICE_UNAVAILABLE", "retryable": True,
                                                "stage": "decision"}}
    VALIDATOR.validate(body)
    # the record's view never serves a result outside READY, whatever is held internally
    rec = h.control.get(eid)
    rec.result = {"decision": "ALLOW"}
    assert rec.view()["result"] is None
    rec.status, rec.failure = "PENDING", None
    assert rec.view() == {"control_schema_version": "1.0", "evaluation_id": eid, "control_status": "PENDING",
                          "result": None, "failure": None}


@pytest.mark.parametrize("body", [
    {"control_schema_version": "1.0", "evaluation_id": "eval-1", "control_status": "PENDING",
     "result": docs.CONTROL_EXAMPLES["allow"]["result"], "failure": None},
    {"control_schema_version": "1.0", "evaluation_id": "eval-1", "control_status": "FAILED",
     "result": docs.CONTROL_EXAMPLES["allow"]["result"],
     "failure": {"code": "X", "retryable": False, "stage": "decision"}},
    {"control_schema_version": "1.0", "evaluation_id": "eval-1", "control_status": "READY",
     "result": None, "failure": None},
    {**docs.CONTROL_EXAMPLES["allow"], "control_schema_version": "2.0"},
    {k: v for k, v in docs.CONTROL_EXAMPLES["allow"].items() if k != "control_schema_version"},
    {**docs.CONTROL_EXAMPLES["allow"], "decision": "ALLOW"},
], ids=["pending_with_allow", "failed_with_result", "ready_without_result", "unknown_version",
        "no_version", "extra_top_level_key"])
def test_the_published_schema_refuses_contradictory_bodies(body):
    assert not VALIDATOR.is_valid(body)


def test_the_published_examples_are_valid_and_cover_every_decision():
    for name, example in docs.CONTROL_EXAMPLES.items():
        VALIDATOR.validate(example)
    decisions = {(e["result"] or {}).get("decision") for e in docs.CONTROL_EXAMPLES.values()}
    assert {"ALLOW", "DENY", "ESCALATE", "TRANSFORM"} <= decisions
    assert {e["control_status"] for e in docs.CONTROL_EXAMPLES.values()} == {"PENDING", "READY", "FAILED"}
    old = {"block_reason", "request_id", "session_id", "call_id", "decision", "directive"}
    assert all(not (old & set(e)) for e in docs.CONTROL_EXAMPLES.values())


def test_the_adapter_docs_page_and_the_full_openapi_describe_the_same_control_read():
    client = TestClient(create_app(EvaluationStore(), supplier=_ReceptionOnlySupplier(), enable_docs=True))
    path = "/v1/runtime/evaluations/{evaluation_id}/control"
    full = client.get("/openapi.json").json()["paths"][path]["get"]
    page = client.get("/docs/Adapter/openapi.json").json()["paths"][path]["get"]
    assert page["responses"] == full["responses"] and page["description"] == full["description"]
    schema = full["responses"]["200"]["content"]["application/json"]["schema"]
    assert json.dumps(schema, sort_keys=True) == json.dumps(
        json.loads(json.dumps(docs.CONTROL_SCHEMA)), sort_keys=True)
    assert "INCOMPATIBLE" in full["description"] and "control_schema_version" in full["description"]


# ============================================================ normal results

@pytest.mark.parametrize("decision", ["ALLOW", "DENY"])
def test_allow_deny_trace_ids_are_ens_own_and_en_is_not_changed(mock, no_ev_en, decision):
    """EN's common entry gives ALLOW/DENY their trace ids (PD 508bc62): served exactly as
    EN returned them; the PD result is used for correspondence only and never shown."""
    seen = {}

    def choose(d1):
        en = EN[decision](d1)
        pd = pd_for(d1, en, reason_code="R-SECRET", matched_rule_ids=["X-1"], policy={"bundle": "b"})
        seen["en"] = copy.deepcopy(en)
        return en, pd
    h, eid, r = _served(mock, choose)
    result = r.json()["result"]
    assert result == seen["en"] and list(result) == list(seen["en"])
    assert result["decision_id"] == seen["en"]["decision_id"] and result["evaluation_id"] == eid
    rec = h.control.get(eid)
    assert rec.en["result"] == seen["en"] and rec.en["result"] is not rec.result       # EN's own, unchanged
    assert "supplemented_from_pd_result" not in rec.en
    for leaked in ("R-SECRET", "X-1", "bundle", "reason_code", "policy"):
        assert leaked not in r.text


@pytest.mark.parametrize("decision", ["ALLOW", "DENY"])
def test_a_three_key_allow_deny_is_not_completed_from_the_pd_result(mock, no_ev_en, decision):
    """The earlier EN shape (no trace ids) is refused even though this call's PD result
    holds matching ids: nothing is filled in."""
    def choose(d1):
        en = EN[decision](d1)
        pd = pd_for(d1, en)
        return {k: v for k, v in en.items() if k not in ("decision_id", "evaluation_id")}, pd
    h, eid, r = _served(mock, choose)
    body = r.json()
    assert (body["control_status"], body["result"]) == ("FAILED", None)
    assert body["failure"] == {"code": "EV_EN_RESULT_INVALID", "retryable": False, "stage": "enforcement"}
    assert h.control.get(eid).en["rejected"] == "unexpected keys"


@pytest.mark.parametrize("name,choose", [
    ("pd_decision_id_missing", lambda d1: (EN["DENY"](d1), pd_for(d1, EN["DENY"](d1), decision_id=None))),
    ("pd_decision_id_blank", lambda d1: (EN["ALLOW"](d1), pd_for(d1, EN["ALLOW"](d1), decision_id="  "))),
    ("pd_decision_id_number", lambda d1: (EN["ALLOW"](d1), pd_for(d1, EN["ALLOW"](d1), decision_id=7))),
    ("pd_other_evaluation", lambda d1: (EN["ALLOW"](d1), pd_for(d1, EN["ALLOW"](d1), evaluation_id="eval-x"))),
])
def test_allow_deny_without_a_matching_pd_trace_id_is_failed_not_invented(mock, no_ev_en, name, choose):
    h, eid, r = _served(mock, choose)
    body = r.json()
    assert (body["control_status"], body["result"]) == ("FAILED", None), name
    assert body["failure"] == {"code": "EV_PD_RESULT_MISMATCH", "retryable": False, "stage": "enforcement"}


@pytest.mark.parametrize("name,choose", [
    ("target_null", _with("TRANSFORM", transform=_tr(target=None))),
    ("current_absent", _with("TRANSFORM", transform=_tr_drop("current"))),
    ("current_null", _with("TRANSFORM", transform=_tr(current=None))),
    ("max_integral_float", _with("TRANSFORM", transform=_tr(max=50.0, current=150.0))),
    ("max_zero", _with("TRANSFORM", transform=_tr(max=0))),
    ("transform_extra_field", _with("TRANSFORM", transform=_tr(note={"k": "v"}))),
    ("message_extra_field", _with("ESCALATE", message=lambda m: {**m, "detail": "x"})),
    ("message_only_unchecked", _with("ESCALATE", message={"title": "t", "risks": [], "unchecked": ["u"]})),
    ("message_whitespace_title", _with("ESCALATE", message={"title": " ", "risks": ["r"], "unchecked": []})),
])
def test_valid_edge_values_are_served_exactly_as_en_gave_them(mock, no_ev_en, name, choose):
    h, eid, r = _served(mock, choose)
    body = r.json()
    assert body["control_status"] == "READY", (name, body)
    rec = h.control.get(eid)
    key = "transform" if "transform" in rec.en["result"] else "message"
    assert body["result"][key] == rec.en["result"][key]                 # PD wording / data unchanged
    if name == "max_integral_float":
        assert b'"max":50.0' in r.content and b'"current":150.0' in r.content
    VALIDATOR.validate(body)


@pytest.mark.parametrize("name,choose", [
    ("transform_target_missing", _with("TRANSFORM", transform=_tr_drop("target"))),
    ("transform_target_number", _with("TRANSFORM", transform=_tr(target=3))),
    ("transform_max_missing", _with("TRANSFORM", transform=_tr_drop("max"))),
    ("transform_max_bool", _with("TRANSFORM", transform=_tr(max=True))),
    ("transform_max_negative", _with("TRANSFORM", transform=_tr(max=-1))),
    ("transform_max_fraction", _with("TRANSFORM", transform=_tr(max=1.5))),
    ("transform_max_text", _with("TRANSFORM", transform=_tr(max="100"))),
    ("transform_max_infinite", _with("TRANSFORM", transform=_tr(max=float("inf")))),
    ("transform_max_nan", _with("TRANSFORM", transform=_tr(max=float("nan")))),
    ("transform_current_negative", _with("TRANSFORM", transform=_tr(current=-3))),
    ("transform_current_bool", _with("TRANSFORM", transform=_tr(current=False))),
    ("transform_instruction_empty", _with("TRANSFORM", transform=_tr(instruction=""))),
    ("transform_instruction_missing", _with("TRANSFORM", transform=_tr_drop("instruction"))),
    ("transform_operation_other", _with("TRANSFORM", transform=_tr(operation="LIMIT_REDUCE"))),
    ("transform_not_object", _with("TRANSFORM", transform=["TARGETS_REDUCE"])),
    ("transform_missing", _with("TRANSFORM", transform=_DROP)),
    ("message_missing", _with("ESCALATE", message=_DROP)),
    ("message_title_empty", _with("ESCALATE", message={"title": "", "risks": ["r"], "unchecked": []})),
    ("message_title_missing", _with("ESCALATE", message={"risks": ["r"], "unchecked": []})),
    ("message_risks_not_list", _with("ESCALATE", message={"title": "t", "risks": "r", "unchecked": []})),
    ("message_risk_empty_text", _with("ESCALATE", message={"title": "t", "risks": [""], "unchecked": []})),
    ("message_risk_number", _with("ESCALATE", message={"title": "t", "risks": [1], "unchecked": []})),
    ("message_both_empty", _with("ESCALATE", message={"title": "t", "risks": [], "unchecked": []})),
    ("escalate_with_transform", _with("ESCALATE", transform=TRANSFORM)),
    ("transform_with_message", _with("TRANSFORM", message=MESSAGE)),
    ("allow_with_message", _with("ALLOW", message=MESSAGE)),
    ("escalate_with_continue", _with("ESCALATE", directive="CONTINUE")),
    ("deny_with_request_revision", _with("DENY", directive="REQUEST_REVISION")),
    ("escalate_decision_id_number", _with("ESCALATE", decision_id=12)),
    ("transform_other_evaluation", _with("TRANSFORM", evaluation_id="eval-someone-else")),
    ("allow_tool_call_other_session", _with("ALLOW", tool_call=lambda c: {**c, "session_id": "other"})),
])
def test_invalid_en_results_are_failed_and_never_served(mock, no_ev_en, name, choose):
    h, eid, r = _served(mock, choose)
    body = r.json()
    assert (body["control_status"], body["result"]) == ("FAILED", None), name
    assert body["failure"]["code"] in ("EV_EN_RESULT_INVALID", "EV_PD_RESULT_MISMATCH"), (name, body)
    assert body["failure"]["stage"] == "enforcement" and h.control.get(eid).en["rejected"]


def test_a_normal_result_too_large_for_the_body_is_failed_not_cut(mock, no_ev_en):
    big = {"title": "t", "risks": ["r" * 2000] * 10, "unchecked": []}          # ~20 KiB, EN limit 64 KiB
    h, eid, r = _served(mock, _with("ESCALATE", message=big))
    body = r.json()
    assert (body["control_status"], body["result"]) == ("FAILED", None)
    assert body["failure"] == {"code": "EV_CONTROL_RESULT_TOO_LARGE", "retryable": False, "stage": "enforcement"}
    assert len(r.content) < 1024 and h.control.get(eid).en["result"]["message"] == big   # kept internally


def test_the_largest_body_served_fits_the_adapters_read_limit(mock, no_ev_en):
    """Just under the limit is served; the body bytes are what the Adapter reads."""
    risks = ["r" * 1000] * 15
    h, eid, r = _served(mock, _with("ESCALATE", message={"title": "t", "risks": risks, "unchecked": []}))
    assert r.json()["control_status"] == "READY" and len(r.content) <= control_module.MAX_CONTROL_BODY_BYTES


def test_check_control_result_is_strict_on_its_own():
    rec = type("R", (), {"request_id": "req-1", "session_id": "s-1", "call_id": "c-1",
                         "evaluation_id": "eval-1"})()
    ok = {"tool_call": {"request_id": "req-1", "session_id": "s-1", "call_id": "c-1"},
          "decision_id": "dec-1", "evaluation_id": "eval-1", "decision": "ALLOW", "directive": "CONTINUE"}
    assert control_module.check_control_result(ok, rec) is None
    for bad in ({**ok, "extra": 1}, {k: v for k, v in ok.items() if k != "decision_id"},
                {**ok, "evaluation_id": "eval-2"}, {**ok, "decision_id": ""},
                {**ok, "tool_call": {**ok["tool_call"], "x": "y"}}, {**ok, "directive": "BLOCK"},
                {**ok, "decision": "ESCALATE", "directive": "REQUEST_USER_DECISION"},
                {**ok, "decision": "allow"}, [ok], None):
        assert control_module.check_control_result(bad, rec) is not None, bad
