"""DecisionResult JSON Schema (docs/contract/decision-result.schema.json) 테스트.

스키마는 팀 Notion "Enforcement Engine에 넘길 인터페이스" 초안 기준이다. 실제 PD 출력
(decide_for_enforcement)과 초안 예시가 통과하는지, 초안 필수 조건을 어기면 걸리는지 본다.
"""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest

jsonschema = pytest.importorskip("jsonschema")

from service import DecisionService, Settings  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = json.loads((ROOT / "docs" / "contract" / "decision-result.schema.json").read_text())
EXAMPLE = json.loads((ROOT / "docs" / "contract" / "examples" / "d1_send_external.json").read_text())
FIXTURES = ROOT / "tests" / "fixtures" / "arsf"
ENTERPRISE = ROOT / "data" / "enterprise.sample.json"

needs_opa = pytest.mark.skipif(shutil.which("opa") is None, reason="opa not installed")
VALIDATOR = jsonschema.Draft202012Validator(SCHEMA)

ALLOW = {"request_id": "req-001", "decision_id": "dec-001", "decision": "ALLOW", "reason_code": "POLICY_CLEAR"}


def valid(doc) -> bool:
    return VALIDATOR.is_valid(doc)


def from_step(scenario: str, index: int, *, server: str | None = None) -> dict:
    """ARSF 고정 파일(legacy)을 D1 Request로 바꾼다 (test_engine.to_d1과 같은 뼈대)."""
    legacy = json.loads((FIXTURES / f"{scenario}.json").read_text())["steps"][index]
    view: dict = {}
    for f in legacy["policy_evaluation_input"]["fields"]:
        area, name = f["field"].split(".", 1)
        view.setdefault(area, {})[name] = {k: v for k, v in f.items() if k != "field"}
    return {
        "request_id": f"req-{scenario}-{index}",
        "policy_evaluation_input": {
            "schema_version": "1.0", "evaluation_id": f"eval-{scenario}-{index}", "session_id": "s-schema",
            "call_id": f"c-{index}", "trajectory_index": legacy["index"],
            "tool": {"mcp_server_id": server or legacy["server"], "tool_name": legacy["tool"]},
            "static_profile_ref": {"profile_id": "p", "profile_version": "1", "profile_digest": "sha256:x"},
            "evidence_view": view,
            "authorization": {"boundary_id": "b", "boundary_version": "1", "c_base": {}},
            "reach": {},
        },
        "integrity": {"evaluation_digest": "sha256:abc"},
    }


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
    (copy.deepcopy(EXAMPLE), {}, "ESCALATE"),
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

@pytest.mark.parametrize("field", ["request_id", "decision_id", "decision", "reason_code"])
def test_missing_required_field_is_invalid(field):
    doc = {k: v for k, v in ALLOW.items() if k != field}
    assert not valid(doc)


def test_unknown_decision_is_invalid():
    assert not valid({**ALLOW, "decision": "BLOCK"})


def test_transform_requires_transform_spec():
    doc = {**ALLOW, "decision": "TRANSFORM"}
    assert not valid(doc)
    assert not valid({**doc, "transform": {"target": "arguments.body"}})          # operation 누락
    assert valid({**doc, "transform": {"target": "arguments.body", "operation": "REDACT"}})


def test_extra_fields_are_allowed():
    # PD가 더 담는 필드(초안에 없음)는 소비자가 무시한다 (계약 5.1)
    assert valid({**ALLOW, "detail": {"anything": 1}, "unknown_future_field": True})


def test_decision_and_error_do_not_mix():
    assert not valid({**ALLOW, "error": {"code": "X", "message": "m", "retryable": False}})
    unavailable = {"request_id": None, "decision_id": "dec-x", "decision": None,
                   "error": {"code": "DECISION_TIMEOUT", "message": "slow", "retryable": True}}
    assert valid(unavailable)
    assert not valid({**unavailable, "reason_code": "X"})                         # 결정이 없으면 사유도 없다
    assert not valid({k: v for k, v in unavailable.items() if k != "error"})
