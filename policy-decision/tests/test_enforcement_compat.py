"""PD DecisionResult ↔ EN(enforcement/ctrlai_enforcement.py) 호환 테스트.

decide_for_enforcement()가 돌려준 DecisionResult를 가공 없이 EN의 link_decision() /
build_allow_deny_result()에 넣는다 (Decision API 계약 5.0.1, 10.1). EN 코드는 고치지 않고
PD 출력이 EN 입력 검증을 통과하는지만 본다.
"""

from __future__ import annotations

import copy
import json
import shutil
import sys
from pathlib import Path

import pytest

from service import DecisionService, Settings

ROOT = Path(__file__).resolve().parent.parent
sys.path.append(str(ROOT.parent / "enforcement"))      # 폴더 이름 때문에 guard-app/paths.py와 같은 방식

from ctrlai_enforcement import (  # noqa: E402
    DecisionLinkError,
    PDDecisionError,
    UnsupportedEnforcementDecision,
    build_allow_deny_result,
    link_decision,
)

pytestmark = pytest.mark.skipif(shutil.which("opa") is None, reason="opa not installed")

FIXTURES = ROOT / "tests" / "fixtures" / "arsf"
EXAMPLE = json.loads((ROOT / "docs" / "contract" / "examples" / "d1_send_external.json").read_text())
ENTERPRISE = ROOT / "data" / "enterprise.sample.json"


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
            "schema_version": "1.0", "evaluation_id": f"eval-{scenario}-{index}", "session_id": "s-compat",
            "call_id": f"c-{index}", "trajectory_index": legacy["index"],
            "tool": {"mcp_server_id": server or legacy["server"], "tool_name": legacy["tool"]},
            "static_profile_ref": {"profile_id": "p", "profile_version": "1", "profile_digest": "sha256:x"},
            "evidence_view": view,
            "authorization": {"boundary_id": "b", "boundary_version": "1", "c_base": {}},
            "reach": {},
        },
        "integrity": {"evaluation_digest": "sha256:abc"},
    }


def original_call(body: dict) -> dict:
    """Adapter가 만든 원본 Call의 식별자 (EN 가정: request_id가 PD 응답과 같다)."""
    pei = body["policy_evaluation_input"]
    return {"request_id": body["request_id"], "session_id": pei["session_id"], "call_id": pei["call_id"]}


def decide(body: dict, **settings) -> dict:
    return DecisionService(Settings(**settings)).decide_for_enforcement(body)


# ---------- 정상 Decision ----------

def test_allow_becomes_continue():
    body = from_step("gmail_normal", 0)
    result = decide(body)
    assert result["decision"] == "ALLOW"
    assert result["reason_code"] == "NO_MATCHING_RULE"
    out = build_allow_deny_result(original_call=original_call(body), pd_response=result)
    assert out == {"tool_call": original_call(body), "decision": "ALLOW", "directive": "CONTINUE"}


def test_deny_becomes_block():
    body = from_step("gmail_normal", 0, server="shell_server")      # enterprise.sample 도구 금지 목록
    result = decide(body, enterprise_path=ENTERPRISE)
    assert result["decision"] == "DENY"
    out = build_allow_deny_result(original_call=original_call(body), pd_response=result)
    assert out["directive"] == "BLOCK"


def test_escalate_is_linked_but_outside_allow_deny():
    body = copy.deepcopy(EXAMPLE)
    result = decide(body)
    assert result["decision"] == "ESCALATE"
    linked = link_decision(original_call=original_call(body), pd_response=result)
    assert linked["kind"] == "decision"
    assert linked["pd_response"] == result                             # 평탄화·필드 추가 없음
    with pytest.raises(UnsupportedEnforcementDecision):
        build_allow_deny_result(original_call=original_call(body), pd_response=result)


# ---------- 평가 불가 ----------

def test_invalid_input_is_pd_error_not_deny():
    body = copy.deepcopy(EXAMPLE)
    body["ctx"] = {}                                                   # 호출자 ctx 금지 → INVALID_EVALUATION_INPUT
    result = decide(body)
    assert result["decision"] is None
    assert link_decision(original_call=original_call(body), pd_response=result)["kind"] == "pd_error"
    with pytest.raises(PDDecisionError):
        build_allow_deny_result(original_call=original_call(body), pd_response=result)


def test_not_ready_is_pd_error(tmp_path):
    body = copy.deepcopy(EXAMPLE)
    result = decide(body, enterprise_path=tmp_path / "missing.json")
    assert result["error"]["code"] == "DECISION_SERVICE_UNAVAILABLE"
    with pytest.raises(PDDecisionError):
        build_allow_deny_result(original_call=original_call(body), pd_response=result)


def test_missing_request_id_cannot_be_linked():
    # request_id가 없으면 PD는 null로 echo하고, EN은 어느 Call의 결과인지 몰라 연결을 거부한다
    body = copy.deepcopy(EXAMPLE)
    del body["request_id"]
    result = decide(body)
    assert result["decision"] is None and result["request_id"] is None
    call = original_call({**body, "request_id": "req-adapter"})
    with pytest.raises(DecisionLinkError):
        link_decision(original_call=call, pd_response=result)
