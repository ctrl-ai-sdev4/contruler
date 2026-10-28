"""DecisionResult JSON Schema (docs/contract/decision-result.schema.json) 테스트.

스키마는 팀 Notion "Enforcement Engine에 넘길 인터페이스" 초안 기준이다. 실제 PD 출력
(decide_for_enforcement)과 초안 예시가 통과하는지, 초안 필수 조건을 어기면 걸리는지 본다.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

jsonschema = pytest.importorskip("jsonschema")

from pei_util import step  # noqa: E402
from service import DecisionService, Settings  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = json.loads((ROOT / "docs" / "contract" / "decision-result.schema.json").read_text())
EXAMPLE = json.loads((ROOT / "docs" / "contract" / "examples" / "d1_send_external.json").read_text())
ENTERPRISE = ROOT / "data" / "enterprise.sample.json"
STANDARD = ROOT / "tests" / "fixtures" / "profiles" / "standard.json"
BULK_RELABEL = json.loads((ROOT / "tests" / "fixtures" / "arsf" / "extra_calls.json").read_text())["bulk_relabel_150"]

needs_opa = pytest.mark.opa
VALIDATOR = jsonschema.Draft202012Validator(SCHEMA)

ALLOW = {
    "request_id": "req-001", "decision_id": "dec-001",
    "session_id": "session-001", "call_id": "call-001", "evaluation_id": "eval-001",
    "decision": "ALLOW", "reason_code": "NO_MATCHING_RULE",
    "reason": {"code": "NO_MATCHING_RULE"},
    "policy": {"policy_version": "core-0.1.0", "matched_rule_ids": []},
    "decided_at": "2026-10-28T00:00:00Z",
    "detail": {"fail_closed": False, "escalations": [], "reasons": [], "problems": [], "rule_results": {}},
}
REQUIRED = ["request_id", "decision_id", "session_id", "call_id", "evaluation_id", "decision",
            "reason_code", "reason", "policy", "decided_at", "detail"]


def valid(doc) -> bool:
    return VALIDATOR.is_valid(doc)


def from_step(scenario: str, index: int, *, server: str | None = None) -> dict:
    """ARSF 고정 파일의 D1 Request. server를 주면 mcp_server_id만 바꾼다."""
    body = step(scenario, index)
    if server:
        body["policy_evaluation_input"]["tool"]["mcp_server_id"] = server
    return body


def test_schema_is_valid_draft_2020_12():
    jsonschema.Draft202012Validator.check_schema(SCHEMA)


def test_schema_examples_are_valid():
    for example in SCHEMA["examples"]:
        VALIDATOR.validate(example)


# ---------- 실제 PD 출력 ----------

@needs_opa
@pytest.mark.parametrize("body, settings, expected", [
    (from_step("gmail_normal", 0), {}, "ALLOW"),
    (from_step("gmail_normal", 0, server="shell_server"), {"enterprise_path": ENTERPRISE}, "DENY"),
    # PD가 아직 message를 내지 않는다 (ADR-054 resolver 변경 전). 구현되면 strict xfail이 실패해 알려 준다
    pytest.param(copy.deepcopy(EXAMPLE), {}, "ESCALATE",
                 marks=pytest.mark.xfail(strict=True, reason="PD message 미구현 (ADR-054)")),
    # 메일 150개 라벨 변경, standard 건당 한도 50(조정) 초과 → AUTH-HB-040 TRANSFORM.
    # 지금은 TRANSFORM_ENABLED=False라 ESCALATE + TRANSFORM_REQUIRED로 나간다
    pytest.param(copy.deepcopy(BULK_RELABEL), {"enterprise_path": STANDARD}, "TRANSFORM",
                 marks=pytest.mark.xfail(strict=True, reason="PD TRANSFORM 출력 미구현 (ADR-054)")),
])
def test_pd_decision_results_match_schema(body, settings, expected):
    result = DecisionService(Settings(**settings)).decide_for_enforcement(body)
    assert result["decision"] == expected
    VALIDATOR.validate(result)


@needs_opa
def test_pd_invalid_input_matches_unavailable_branch():
    body = copy.deepcopy(EXAMPLE)
    body["ctx"] = {}                                  # 호출자 ctx 금지 → INVALID_EVALUATION_INPUT
    result = DecisionService(Settings()).decide_for_enforcement(body)
    assert result["decision"] is None
    VALIDATOR.validate(result)


def test_pd_not_ready_matches_unavailable_branch(tmp_path):
    result = DecisionService(Settings(enterprise_path=tmp_path / "missing.json")).decide_for_enforcement(
        copy.deepcopy(EXAMPLE))
    assert result["error"]["code"] == "DECISION_SERVICE_UNAVAILABLE"
    VALIDATOR.validate(result)


# ---------- 초안 조건 위반은 걸린다 ----------

@pytest.mark.parametrize("field", REQUIRED)
def test_missing_required_field_is_invalid(field):
    doc = {k: v for k, v in ALLOW.items() if k != field}
    assert not valid(doc)


@pytest.mark.parametrize("field", ["fail_closed", "escalations"])
def test_missing_detail_field_is_invalid(field):
    assert not valid({**ALLOW, "detail": {k: v for k, v in ALLOW["detail"].items() if k != field}})


def test_unknown_decision_is_invalid():
    assert not valid({**ALLOW, "decision": "BLOCK"})


def test_transform_requires_transform():
    doc = {**ALLOW, "decision": "TRANSFORM"}
    spec = {"operation": "TARGETS_REDUCE", "target": None, "max": 50, "instruction": "50개 이하로 줄여 주세요."}
    assert not valid(doc)
    assert valid({**doc, "transform": spec})
    assert not valid({**doc, "transform": {**spec, "operation": "REDACT"}})       # 2종 밖
    assert not valid({**doc, "transform": {k: v for k, v in spec.items() if k != "instruction"}})
    esc = [{"rule_id": "AUTH-HB-080", "reason_code": "APPROVAL_REQUIRED", "missing_inputs": []}]
    assert not valid({**doc, "transform": spec, "detail": {**ALLOW["detail"], "escalations": esc}})


def test_message_and_transform_only_with_their_decision():
    msg = {"title": "t", "risks": ["r"], "unchecked": []}
    spec = {"operation": "TARGETS_REDUCE", "target": None, "max": 50, "instruction": "i"}
    assert not valid({**ALLOW, "message": msg})
    assert not valid({**ALLOW, "transform": spec})
    assert not valid({**ALLOW, "decision": "ESCALATE", "message": msg, "transform": spec})


def test_escalate_requires_message():
    doc = {**ALLOW, "decision": "ESCALATE"}
    msg = {"title": "확인이 필요해요.", "risks": ["r"], "unchecked": []}
    assert not valid(doc)
    assert valid({**doc, "message": msg})
    assert valid({**doc, "message": {**msg, "risks": [], "unchecked": ["u"]}})
    assert not valid({**doc, "message": {**msg, "risks": []}})                    # 사유가 하나도 없음
    assert not valid({**doc, "message": {k: v for k, v in msg.items() if k != "title"}})


def test_extra_fields_are_allowed():
    # PD가 더 담는 필드(초안에 없음)는 소비자가 무시한다 (계약 5.1)
    assert valid({**ALLOW, "detail": {**ALLOW["detail"], "anything": 1}, "unknown_future_field": True})


def test_decision_and_error_do_not_mix():
    assert not valid({**ALLOW, "error": {"code": "X", "message": "m", "retryable": False}})
    unavailable = {"request_id": None, "decision_id": "dec-x", "decision": None,
                   "session_id": None, "call_id": None, "evaluation_id": None,
                   "error": {"code": "DECISION_TIMEOUT", "message": "slow", "retryable": True}}
    assert valid(unavailable)
    assert not valid({**unavailable, "reason_code": "X"})                         # 결정이 없으면 사유도 없다
    assert not valid({k: v for k, v in unavailable.items() if k != "error"})
