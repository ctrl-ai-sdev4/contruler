"""Malformed inputs never reach OPA or reuse a cached normal Decision."""

import copy
import datetime
import json

import pytest

import engine
from adapter.pei import EVIDENCE_STATES
from pei_util import step
from service import DecisionService, Settings


def invalid_inputs():
    for key in ("request_id", "evaluation_id", "session_id", "call_id"):
        for value in (None, "", "  ", 42, [], {}):
            body = step("gmail_normal", 0)
            target = body if key == "request_id" else body["policy_evaluation_input"]
            target[key] = value
            yield pytest.param(body, id=f"{key}-{value!r}")
    for value in (None, [], [1], "invalid", 42):
        body = step("gmail_normal", 0)
        body["policy_evaluation_input"] = value
        yield pytest.param(body, id=f"pei-{value!r}")
    for value in ("TYPO", None, [], {}):
        body = step("gmail_normal", 0)
        body["policy_evaluation_input"]["evidence_view"]["observed"]["actual_action"] = {
            "state": value, "value": ["READ"]}
        yield pytest.param(body, id=f"state-{value!r}")
    for value in (None, [], "invalid", {"evaluation_digest": []}):
        body = step("gmail_normal", 0)
        body["integrity"] = value
        yield pytest.param(body, id=f"integrity-{value!r}")


@pytest.mark.parametrize("body", list(invalid_inputs()))
def test_malformed_input_never_reaches_evaluation(body, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("malformed input reached OPA")

    monkeypatch.setattr(engine, "run_opa", unexpected)
    result = engine.decide(body)
    assert result["decision"] is None
    assert result["http_status"] == 400
    assert result["error"]["code"] == "INVALID_EVALUATION_INPUT"


def test_evidence_states_match_contract():
    schema = json.loads((engine.ROOT / "docs/contract/pei-1.1.schema.json").read_text())
    assert set(EVIDENCE_STATES) == set(schema["$defs"]["state"]["enum"])


@pytest.mark.parametrize("value", [datetime.datetime(2026, 1, 1), float("nan"), float("inf"), float("-inf")])
def test_non_json_pei_is_invalid_input_not_exception(value):
    """parse_request를 통과한 비JSON 값도 예외 대신 DecisionResult error로 돌아온다.
    NaN·Infinity는 OPA 비교를 깨서 한도 DENY(예: 개수 NaN)를 ESCALATE로 약하게 만든다."""
    body = step("gmail_normal", 0)
    body["policy_evaluation_input"]["reach"]["x"] = value
    result = DecisionService(Settings()).decide_for_enforcement(body)
    assert result["decision"] is None
    assert result["error"]["code"] == "INVALID_EVALUATION_INPUT"


def test_not_ready_service_still_rejects_invalid_input_as_400():
    svc = DecisionService(Settings())
    svc.checks = {**svc.checks, "opa": "UNAVAILABLE"}
    body = step("gmail_normal", 0)
    body["request_id"] = None
    outcome = svc.evaluate(body)
    assert outcome.status == 400
    assert outcome.body["error"]["code"] == "INVALID_EVALUATION_INPUT"
    assert svc.evaluate(step("gmail_normal", 0)).body["error"]["code"] == "DECISION_SERVICE_UNAVAILABLE"


@pytest.mark.opa
def test_cached_allow_does_not_bypass_envelope_validation(monkeypatch):
    svc = DecisionService(Settings())
    body = step("gmail_normal", 0)
    first = svc.decide_for_enforcement(body)
    assert first["decision"] == "ALLOW"

    def unexpected(*args, **kwargs):
        pytest.fail("invalid retry reached OPA")

    monkeypatch.setattr(engine, "run_opa", unexpected)
    for key, value in (("request_id", None), ("integrity", [1])):
        retry = copy.deepcopy(body)
        retry[key] = value
        result = svc.decide_for_enforcement(retry)
        assert result["decision"] is None
        assert result["error"]["code"] == "INVALID_EVALUATION_INPUT"
    assert len(svc.history.lookup(body["policy_evaluation_input"]["session_id"])["records"]) == 1


@pytest.mark.opa
def test_invalid_ids_cannot_create_service_decision_or_history():
    svc = DecisionService(Settings())
    body = step("gmail_normal", 0)
    session_id = body["policy_evaluation_input"]["session_id"]
    body["policy_evaluation_input"]["evaluation_id"] = None
    result = svc.decide_for_enforcement(body)
    assert result["decision"] is None
    assert result["error"]["code"] == "INVALID_EVALUATION_INPUT"
    assert svc.history.lookup(session_id)["records"] == []
