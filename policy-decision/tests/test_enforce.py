"""PD → EN 직접 연결 (enforce.py). opa 없이 PD 결과를 가짜로 둔다."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

from enforce import decide_and_enforce
from ctrlai_enforcement import DecisionLinkError, PDDecisionError, UnsupportedEnforcementDecision   # enforce가 경로를 잡음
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


@pytest.mark.parametrize("decision", ["ESCALATE", "TRANSFORM"])
def test_unsupported_raises(decision):
    with pytest.raises(UnsupportedEnforcementDecision):
        decide_and_enforce(FakePD({"decision_id": "d-1", "decision": decision, "reason_code": "X"}), BODY)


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
