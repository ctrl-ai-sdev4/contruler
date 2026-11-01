"""PD → EN 직접 연결 (enforce.py). opa 없이 PD 결과를 가짜로 둔다."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from enforce import decide_and_enforce
from ctrlai_enforcement import DecisionLinkError, PDDecisionError   # enforce가 경로를 잡음
from pei_util import load_steps
from service import DecisionService, Settings

BODY = {"request_id": "req-1", "policy_evaluation_input": {"session_id": "s-1", "call_id": "c-1"}}
IDS = {"request_id": "req-1", "session_id": "s-1", "call_id": "c-1"}


class FakePD:
    def __init__(self, result):
        self.result = result

    def decide_for_enforcement(self, body):
        return {**IDS, **self.result}


@pytest.mark.parametrize("decision, directive", [("ALLOW", "CONTINUE"), ("DENY", "BLOCK")])
def test_allow_deny(decision, directive):
    out = decide_and_enforce(FakePD({"decision_id": "d-1", "decision": decision, "reason_code": "X"}), BODY)
    assert out == {"tool_call": IDS, "decision": decision, "directive": directive}


MESSAGE = {"title": "확인이 필요해요", "risks": ["위험"], "unchecked": []}
TRANSFORM = {"operation": "TARGETS_REDUCE", "target": "ids", "max": 100, "current": 150, "instruction": "줄이세요"}


TRACE = {"decision_id": "d-1", "evaluation_id": "e-1"}


def test_escalate_goes_to_adapter_builder():
    out = decide_and_enforce(FakePD({**TRACE, "decision": "ESCALATE", "reason_code": "X", "message": MESSAGE}), BODY)
    assert out == {"tool_call": IDS, **TRACE, "decision": "ESCALATE",
                   "directive": "REQUEST_USER_DECISION", "message": MESSAGE}


def test_transform_goes_to_adapter_builder():
    out = decide_and_enforce(FakePD({**TRACE, "decision": "TRANSFORM", "reason_code": "X",
                                     "transform": TRANSFORM}), BODY)
    assert out == {"tool_call": IDS, **TRACE, "decision": "TRANSFORM",
                   "directive": "REQUEST_REVISION", "transform": TRANSFORM}


@pytest.mark.parametrize("decision, extra", [
    ("ESCALATE", {}),                                    # message 없음
    ("TRANSFORM", {}),                                   # transform 없음
    ("ESCALATE", {"message": MESSAGE, "evaluation_id": None}),   # 추적 ID 없음
])
def test_escalate_transform_malformed_raise(decision, extra):
    # EN이 형식 오류로 거부한다. ALLOW로 바뀌지 않는다
    with pytest.raises(DecisionLinkError):
        decide_and_enforce(FakePD({**TRACE, "decision": decision, "reason_code": "X", **extra}), BODY)


def test_pd_error_raises():
    with pytest.raises(PDDecisionError):
        decide_and_enforce(FakePD({"decision_id": "d-1", "decision": None, "error": {"code": "X"}}), BODY)


@pytest.mark.parametrize("body", [{}, None, {"request_id": "req-1"}, {"request_id": "req-1", "policy_evaluation_input": None}])
def test_malformed_body_raises_link_error(body):
    """ID가 없는 본문은 KeyError/TypeError가 아니라 EN 예외로 나간다."""
    with pytest.raises(DecisionLinkError):
        decide_and_enforce(FakePD({"decision_id": "d-1", "decision": None, "error": {"code": "X"}}), body)


@pytest.mark.opa
def test_real_pd_to_en():
    """진짜 DecisionService: gmail_normal 첫 호출 ALLOW → CONTINUE, extra_calls 삭제 호출 DENY → BLOCK."""
    from pei_util import extra
    svc = DecisionService(Settings(enterprise_path=Path(__file__).resolve().parent.parent / "data" / "enterprise.demo-1.json"))

    def body(step, n):
        b = copy.deepcopy(step)
        pei = b["policy_evaluation_input"]
        b["request_id"] = f"req-enf-{n}"
        pei.update(evaluation_id=f"eval-enf-{n}", session_id=f"enf-{n}", call_id=f"call-{n}")
        return b

    allow = decide_and_enforce(svc, body(load_steps("gmail_normal")[0], 0))
    assert (allow["decision"], allow["directive"]) == ("ALLOW", "CONTINUE")
    assert allow["tool_call"] == {"request_id": "req-enf-0", "session_id": "enf-0", "call_id": "call-0"}
    deny = decide_and_enforce(svc, body(extra("label_delete"), 1))
    assert (deny["decision"], deny["directive"]) == ("DENY", "BLOCK")


@pytest.mark.opa
def test_service_method_matches_function():
    """DecisionService.decide_and_enforce()는 enforce.decide_and_enforce()와 같은 결과를 낸다."""
    svc = DecisionService(Settings(enterprise_path=Path(__file__).resolve().parent.parent / "data" / "enterprise.demo-1.json"))
    b = copy.deepcopy(load_steps("gmail_normal")[0])
    b["request_id"] = "req-m-0"
    b["policy_evaluation_input"].update(evaluation_id="eval-m-0", session_id="m-0", call_id="call-0")
    out = svc.decide_and_enforce(b)
    assert out == {"tool_call": {"request_id": "req-m-0", "session_id": "m-0", "call_id": "call-0"},
                   "decision": "ALLOW", "directive": "CONTINUE"}


@pytest.mark.opa
def test_real_transform_to_en(tmp_path):
    """조정 가능 한도 초과(AUTH-HB-040)의 실제 TRANSFORM이 EN 검증을 통과한다."""
    from pei_util import extra
    ent = tmp_path / "ent.json"
    ent.write_text(json.dumps({"policy": {"enterprise_version": "t", "limits": {
        "status": "AVAILABLE", "source": "enterprise", "version": "t",
        "value": {"per_request": [{"actions": ["*"], "max_targets": 100, "kind": "ADJUSTABLE",
                                   "on_unknown_count": "NOT_APPLICABLE"}]}}}}))
    b = copy.deepcopy(extra("bulk_relabel_150"))
    b["request_id"] = "req-t"
    b["policy_evaluation_input"].update(evaluation_id="eval-t", session_id="s-t", call_id="c-t")
    out = decide_and_enforce(DecisionService(Settings(enterprise_path=ent)), b)
    assert (out["decision"], out["directive"]) == ("TRANSFORM", "REQUEST_REVISION")
    assert (out["transform"]["max"], out["transform"]["current"]) == (100, 150)
