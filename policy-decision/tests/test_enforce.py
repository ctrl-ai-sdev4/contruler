"""PD → EN 직접 연결 (enforce.py). opa 없이 PD 결과를 가짜로 둔다."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

import engine
from enforce import DecisionUnavailable, decide_and_enforce
from ctrlai_enforcement import DecisionLinkError, PDDecisionError   # enforce가 경로를 잡음
from pei_util import load_steps
from service import DecisionService, Settings

BODY = {"request_id": "req-1", "policy_evaluation_input": {"session_id": "s-1", "call_id": "c-1"}}
IDS = {"request_id": "req-1", "session_id": "s-1", "call_id": "c-1"}
TRACE = {"decision_id": "d-1", "evaluation_id": "e-1"}


class FakePD:
    def __init__(self, result):
        self.result = result

    def decide_for_enforcement(self, body):
        return {**IDS, **self.result}


@pytest.mark.parametrize("decision, directive", [("ALLOW", "CONTINUE"), ("DENY", "BLOCK")])
def test_allow_deny(decision, directive):
    out = decide_and_enforce(FakePD({**TRACE, "decision": decision, "reason_code": "X"}), BODY)["en_result"]
    assert out == {"tool_call": IDS, **TRACE, "decision": decision, "directive": directive}


MESSAGE = {"title": "확인이 필요해요", "risks": ["위험"], "unchecked": []}
TRANSFORM = {"operation": "TARGETS_REDUCE", "target": "ids", "max": 100, "current": 150, "instruction": "줄이세요"}



def test_escalate_goes_to_adapter_builder():
    out = decide_and_enforce(FakePD({**TRACE, "decision": "ESCALATE", "reason_code": "X", "message": MESSAGE}), BODY)["en_result"]
    assert out == {"tool_call": IDS, **TRACE, "decision": "ESCALATE",
                   "directive": "REQUEST_USER_DECISION", "message": MESSAGE}


def test_transform_goes_to_adapter_builder():
    out = decide_and_enforce(FakePD({**TRACE, "decision": "TRANSFORM", "reason_code": "X",
                                     "transform": TRANSFORM}), BODY)["en_result"]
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


def test_pd_error_keeps_code_and_retryable():
    """원래 code·retryable·ID를 보존한다. 기존 except PDDecisionError로도 잡힌다."""
    pd = FakePD({**TRACE, "decision": None,
                 "error": {"code": "DECISION_TIMEOUT", "message": "/tmp/x 내부", "retryable": True}})
    with pytest.raises(DecisionUnavailable) as e:
        decide_and_enforce(pd, BODY)
    err = e.value
    assert isinstance(err, PDDecisionError)
    assert (err.code, err.retryable) == ("DECISION_TIMEOUT", True)
    assert (err.request_id, err.evaluation_id, err.decision_id) == ("req-1", "e-1", "d-1")
    assert "/tmp/x" not in str(err)          # 내부 message는 예외 문자열에 넣지 않는다


def test_pd_error_missing_retryable_is_none():
    """retryable이 없으면 False로 만들지 않는다 (미제공)."""
    with pytest.raises(DecisionUnavailable) as e:
        decide_and_enforce(FakePD({"decision_id": "d-1", "decision": None, "error": {"code": "X"}}), BODY)
    assert e.value.retryable is None


def test_detail_returns_pd_and_en_result():
    pd = FakePD({**TRACE, "decision": "ESCALATE", "reason_code": "X", "message": copy.deepcopy(MESSAGE)})
    out = decide_and_enforce(pd, BODY)
    assert out["pd_result"] == {**IDS, **TRACE, "decision": "ESCALATE", "reason_code": "X", "message": MESSAGE}
    assert out["en_result"] == decide_and_enforce(pd, BODY)["en_result"]
    out["pd_result"]["message"]["title"] = "바꿈"      # 두 결과는 서로 독립
    assert out["en_result"]["message"] == MESSAGE


@pytest.mark.parametrize("body", [{}, None, {"request_id": "req-1"}, {"request_id": "req-1", "policy_evaluation_input": None}])
def test_malformed_body_keeps_pd_error(body):
    """ID가 없는 본문의 PD 실패는 EN ID 검사 전에 판정해 원래 code를 남긴다. 없는 ID는 만들지 않는다."""
    class Failing:
        def decide_for_enforcement(self, body):
            return {"request_id": None, "evaluation_id": None, "decision_id": "d-1", "decision": None,
                    "error": {"code": "INVALID_EVALUATION_INPUT", "retryable": False}}
    with pytest.raises(DecisionUnavailable) as e:
        decide_and_enforce(Failing(), body)
    assert (e.value.code, e.value.retryable, e.value.request_id) == ("INVALID_EVALUATION_INPUT", False, None)


@pytest.mark.parametrize("body", [{}, None])
def test_malformed_body_with_decision_raises_link_error(body):
    """정상 Decision인데 본문에 ID가 없으면 EN이 연결을 거부한다 (KeyError/TypeError 아님)."""
    with pytest.raises(DecisionLinkError):
        decide_and_enforce(FakePD({"decision_id": "d-1", "decision": "ALLOW", "reason_code": "X"}), body)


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

    allow = decide_and_enforce(svc, body(load_steps("gmail_normal")[0], 0))["en_result"]
    assert (allow["decision"], allow["directive"]) == ("ALLOW", "CONTINUE")
    assert allow["tool_call"] == {"request_id": "req-enf-0", "session_id": "enf-0", "call_id": "call-0"}
    deny = decide_and_enforce(svc, body(extra("label_delete"), 1))["en_result"]
    assert (deny["decision"], deny["directive"]) == ("DENY", "BLOCK")


@pytest.mark.opa
def test_service_method_matches_function():
    """DecisionService.decide_and_enforce()는 enforce.decide_and_enforce()와 같은 EN 결과를 낸다."""
    svc = DecisionService(Settings(enterprise_path=Path(__file__).resolve().parent.parent / "data" / "enterprise.demo-1.json"))
    b = copy.deepcopy(load_steps("gmail_normal")[0])
    b["request_id"] = "req-m-0"
    b["policy_evaluation_input"].update(evaluation_id="eval-m-0", session_id="m-0", call_id="call-0")
    full = svc.decide_and_enforce(b)
    assert full["en_result"] == {"tool_call": {"request_id": "req-m-0", "session_id": "m-0", "call_id": "call-0"},
                                 "decision_id": full["pd_result"]["decision_id"], "evaluation_id": "eval-m-0",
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
    out = decide_and_enforce(DecisionService(Settings(enterprise_path=ent)), b)["en_result"]
    assert (out["decision"], out["directive"]) == ("TRANSFORM", "REQUEST_REVISION")
    assert (out["transform"]["max"], out["transform"]["current"]) == (100, 150)


def _real_body(rid, session="d-0", call="call-0"):
    b = copy.deepcopy(load_steps("gmail_normal")[0])
    b["request_id"] = rid
    b["policy_evaluation_input"].update(evaluation_id=f"eval-{rid}", session_id=session, call_id=call)
    return b


@pytest.mark.opa
def test_real_detail_single_evaluation_and_retry(monkeypatch):
    """PD 평가 1회. 같은 평가 재시도는 같은 결과(같은 decision_id)이고 다시 평가하지 않는다."""
    svc = DecisionService(Settings(enterprise_path=Path(__file__).resolve().parent.parent / "data" / "enterprise.demo-1.json"))
    calls = []
    real = engine.decide
    monkeypatch.setattr(engine, "decide", lambda *a, **k: calls.append(1) or real(*a, **k))

    first = svc.decide_and_enforce(_real_body("req-d-0"))
    assert len(calls) == 1
    pd = first["pd_result"]
    assert (pd["decision"], pd["request_id"], pd["evaluation_id"]) == ("ALLOW", "req-d-0", "eval-req-d-0")
    assert pd["decision_id"].startswith("dec-") and "reason" in pd and "policy" in pd and "decided_at" in pd
    assert first["en_result"]["directive"] == "CONTINUE"

    again = svc.decide_and_enforce(_real_body("req-d-0"))
    assert len(calls) == 1
    assert again == first

    first["pd_result"]["decision"] = "DENY"             # 호출자가 고쳐도 PD 기록은 그대로
    assert svc.result_for("d-0", "call-0")["decision"] == "ALLOW"
    assert svc.decide_and_enforce(_real_body("req-d-0"))["pd_result"]["decision"] == "ALLOW"


@pytest.mark.opa
def test_real_failure_does_not_reuse_previous_allow():
    """같은 session/call의 이전 ALLOW가 있어도 이번 실패는 이번 오류로 나간다."""
    svc = DecisionService(Settings(enterprise_path=Path(__file__).resolve().parent.parent / "data" / "enterprise.demo-1.json"))
    assert svc.decide_and_enforce(_real_body("req-f-0"))["en_result"]["decision"] == "ALLOW"
    changed = _real_body("req-f-0")
    changed["policy_evaluation_input"]["tool"]["name"] = "changed"    # 같은 evaluation_id, 다른 본문
    with pytest.raises(DecisionUnavailable) as e:
        svc.decide_and_enforce(changed)
    err = e.value
    assert (err.code, err.retryable) == ("EVALUATION_DIGEST_MISMATCH", False)
    assert err.pd_result["decision"] is None and err.decision_id != svc.result_for("d-0", "call-0")["decision_id"]


@pytest.mark.opa
def test_real_opa_failure_is_retryable():
    svc = DecisionService(Settings(enterprise_path=Path(__file__).resolve().parent.parent / "data" / "enterprise.demo-1.json"))
    svc.settings.opa_bin = "/nonexistent/opa"           # 시작 뒤 OPA가 사라진 상황
    with pytest.raises(DecisionUnavailable) as e:
        svc.decide_and_enforce(_real_body("req-o-0"))
    assert (e.value.code, e.value.retryable) == ("DECISION_SERVICE_UNAVAILABLE", True)
    assert e.value.evaluation_id == "eval-req-o-0"


def test_other_en_copy_is_rejected(monkeypatch, tmp_path):
    """다른 위치의 ctrlai_enforcement가 이미 로드돼 있으면 조용히 쓰지 않는다."""
    import types
    import enforce
    other = types.ModuleType("ctrlai_enforcement")
    other.__file__ = str(tmp_path / "ctrlai_enforcement.py")
    monkeypatch.setitem(__import__("sys").modules, "ctrlai_enforcement", other)
    with pytest.raises(ImportError):
        enforce._load_en()


@pytest.mark.opa
def test_close_removes_only_own_policy_file():
    a, b = DecisionService(Settings()), DecisionService(Settings())
    path_a, path_b = a._policy_path, b._policy_path
    a.close()
    a.close()                                           # 두 번 불러도 됨
    assert not path_a.exists() and path_b.exists()
    assert a.evaluate(_real_body("req-c-0")).body["error"]["code"] == "DECISION_SERVICE_UNAVAILABLE"
    b.close()
    assert not path_b.exists()



@pytest.mark.opa
def test_close_during_evaluation_does_not_fall_back_to_core(monkeypatch):
    """준비 확인 뒤 close()가 끼어들어도 Core만으로 평가하지 않는다 (Enterprise 통제가 빠지지 않게)."""
    svc = DecisionService(Settings(enterprise_path=Path(__file__).resolve().parent.parent / "data" / "enterprise.demo-1.json"))
    real = svc._decide
    monkeypatch.setattr(svc, "_decide", lambda body, ids: svc.close() or real(body, ids))
    out = svc.evaluate(_real_body("req-cr-0"))
    assert out.result is None and out.body["error"]["code"] == "DECISION_SERVICE_UNAVAILABLE"


@pytest.mark.opa
def test_real_missing_request_id_keeps_pd_code():
    svc = DecisionService(Settings())
    b = _real_body("req-x")
    del b["request_id"]
    with pytest.raises(DecisionUnavailable) as e:
        decide_and_enforce(svc, b)
    assert (e.value.code, e.value.retryable) == ("INVALID_EVALUATION_INPUT", False)
    assert (e.value.request_id, e.value.evaluation_id) == (None, "eval-req-x")


@pytest.mark.opa
def test_real_four_decisions_keep_trace_ids(tmp_path):
    """4종 모두 en_result의 decision_id는 이번 PD 결과, evaluation_id는 D1 본문 값 그대로다."""
    import enforce
    from pei_util import extra
    demo = Path(__file__).resolve().parent.parent / "data" / "enterprise.demo-1.json"
    ent = tmp_path / "ent.json"
    ent.write_text(json.dumps({"policy": {"enterprise_version": "t", "limits": {
        "status": "AVAILABLE", "source": "enterprise", "version": "t",
        "value": {"per_request": [{"actions": ["*"], "max_targets": 100, "kind": "ADJUSTABLE",
                                   "on_unknown_count": "NOT_APPLICABLE"}]}}}}))
    cases = [("ALLOW", "CONTINUE", demo, load_steps("gmail_normal")[0]),
             ("DENY", "BLOCK", demo, extra("label_delete")),
             ("ESCALATE", "REQUEST_USER_DECISION", None, extra("bulk_relabel_150")),
             ("TRANSFORM", "REQUEST_REVISION", ent, extra("bulk_relabel_150"))]
    for decision, directive, enterprise, step in cases:
        b = copy.deepcopy(step)
        b["request_id"] = f"req-{decision}"
        b["policy_evaluation_input"].update(evaluation_id=f"eval-{decision}", session_id=f"s-{decision}", call_id="c-0")
        out = decide_and_enforce(DecisionService(Settings(enterprise_path=enterprise)), b)
        en, pd = out["en_result"], out["pd_result"]
        assert (en["decision"], en["directive"]) == (decision, directive)
        assert en["tool_call"] == {"request_id": f"req-{decision}", "session_id": f"s-{decision}", "call_id": "c-0"}
        assert (en["decision_id"], en["evaluation_id"]) == (pd["decision_id"], f"eval-{decision}")
        payload = {"ESCALATE": "message", "TRANSFORM": "transform"}.get(decision)
        assert set(en) == {"tool_call", "decision_id", "evaluation_id", "decision", "directive"} | ({payload} - {None})
        if payload:
            assert en[payload] == pd[payload]          # 다시 쓰지 않고 그대로
        # 실제 PD 결과라도 원본 Call과 연결이 어긋나면 EN이 거부한다
        for field in ("request_id", "session_id", "call_id"):
            wrong = {**en["tool_call"], field: "other"}
            with pytest.raises(DecisionLinkError):
                enforce._en.build_adapter_result(original_call=wrong, pd_response=pd)
