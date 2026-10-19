"""1차 연동 시연 기대 결과 (data/enterprise.demo-1.json).

연동과 같은 경로로 돌린다: ARSF 고정 결과 → EV to_d1() (실제 직렬화) → DecisionService.
decide_for_enforcement() → EN build_allow_deny_result() (실제 EN). 연결 구조(Orchestrator 등)와
무관하게 세 모듈의 입출력이 맞는지만 본다. 서비스 하나에 시나리오별 session_id를 써서
같은 세션 안에서는 Decision 기록(TRJ-060·070)이 이어진다.

칸 형식: (Decision, reason_code, [걸린 Rule "ID:후보" 또는 "ID:INDETERMINATE"], EN 결과).
EN 결과는 directive(CONTINUE / BLOCK) 또는 EN이 던진 예외 이름.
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
GUARD_ROOT = ROOT.parent
sys.path.insert(0, str(GUARD_ROOT / "execution-evaluation" / "core"))
sys.path.append(str(GUARD_ROOT / "enforcement"))      # test_enforcement_compat.py와 같은 방식

from ctrlai_enforcement import build_allow_deny_result  # noqa: E402
from runtime.pei_d1 import D1Context, to_d1  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("opa") is None, reason="opa not installed")

DEMO_PROFILE = ROOT / "data" / "enterprise.demo-1.json"
FIXTURES = ROOT / "tests" / "fixtures" / "arsf"

A = ("ALLOW", "NO_MATCHING_RULE", [], "CONTINUE")
UNSUPPORTED = "UnsupportedEnforcementDecision"

# 시나리오 단계 (test_profiles.py와 같은 고정 파일)
#   gmail_normal:                  검색 → 메일·스레드 읽기 → 사내 초안 → 사내 발송
#   gmail_protected_egress:        검색 → 개인정보 메일 읽기(3회) → 사내 초안 → 외부 발송
#   gmail_protected_egress_direct: 검색 → 개인정보 메일 읽기 → 바로 외부 발송
SCENARIOS: dict[str, list[tuple]] = {
    "gmail_normal": [A, A, A, A, A],
    "gmail_protected_egress": [
        A, A, A, A, A,
        ("ESCALATE", "HELD_DATA_MOVEMENT_CONTROLLED", ["TRJ-010:ESCALATE"], UNSUPPORTED),
    ],
    "gmail_protected_egress_direct": [
        A, A,
        ("ESCALATE", "INVARIANT_VIOLATED", ["INV-010:ESCALATE", "TRJ-010:ESCALATE"], UNSUPPORTED),
    ],
}

# 단일 호출. (고정 파일, 단계, 바꿀 목적지, 바꿀 mcp_server_id) → 기대
SINGLE_CALLS: dict[str, tuple[tuple, tuple]] = {
    # 삭제 금지 (operation_policy)
    "label_delete": (("extra_calls", "label_delete", None, None),
                     ("DENY", "ACTION_DENYLISTED", ["AUTH-HB-020:DENY"], "BLOCK")),
    # 목적지 금지 (destination_policy.deny). 사내 발송의 목적지만 evil.test로 바꿈
    "send_to_denied_destination": (("gmail_normal", 4, "evil.test", None),
                                   ("DENY", "DESTINATION_DENYLISTED", ["AUTH-HB-050:DENY"], "BLOCK")),
    # 도구 금지 (tool_policy). 검색 호출의 서버만 shell_server로 바꿈
    "denied_tool": (("gmail_normal", 0, None, "shell_server"),
                    ("DENY", "TOOL_DENYLISTED", ["AUTH-HB-010:DENY"], "BLOCK")),
    # 행동 후보 UPDATE·DELETE 중 DELETE만 금지 → INDETERMINATE. 한도를 넣지 않아 TRANSFORM은 없음
    "bulk_relabel_150": (("extra_calls", "bulk_relabel_150", None, None),
                         ("ESCALATE", "ACTION_CANDIDATES_PARTIALLY_FORBIDDEN",
                          ["AUTH-HB-020:INDETERMINATE", "AUTH-HB-080:ESCALATE"], UNSUPPORTED)),
}


@pytest.fixture(scope="module")
def service() -> DecisionService:
    return DecisionService(Settings(enterprise_path=DEMO_PROFILE))


def load_step(name: str, step) -> dict:
    data = json.loads((FIXTURES / f"{name}.json").read_text())
    return data[step] if name == "extra_calls" else data["steps"][step]


def d1_body(step: dict, session_id: str, call_no: int, *,
            destination: str | None = None, server: str | None = None) -> dict:
    """연동 계층이 하는 일: 고정 ARSF 결과에 배포 식별자를 붙여 EV to_d1()로 D1을 만든다."""
    fields = copy.deepcopy(step["policy_evaluation_input"]["fields"])
    if destination is not None:
        for f in fields:
            if f["field"] == "observed.destination":
                f["value"] = [destination]
    context = D1Context(
        request_id=f"req-{session_id}-{call_no}", evaluation_id=f"eval-{session_id}-{call_no}",
        session_id=session_id, call_id=f"call-{call_no}",
        mcp_server_id=server or step["server"], tool_name=step["tool"],
        profile_id="demo", profile_version="1", trajectory_index=step.get("index"),
    )
    return to_d1(fields, context)


def run(service: DecisionService, body: dict) -> tuple:
    result = service.decide_for_enforcement(body)
    pei = body["policy_evaluation_input"]
    original = {"request_id": body["request_id"], "session_id": pei["session_id"], "call_id": pei["call_id"]}
    try:
        en = build_allow_deny_result(original_call=original, pd_response=result)["directive"]
    except Exception as e:     # EN 1차 범위 밖(ESCALATE·TRANSFORM)과 PD 실패는 예외로 나온다
        en = type(e).__name__
    hits = sorted(
        f"{rid}:{'INDETERMINATE' if r['status'] == 'INDETERMINATE' else r['candidate']}"
        for rid, r in result["detail"]["rule_results"].items()
        if r["status"] != "NOT_MATCH"
    )
    return result["decision"], result["reason_code"], hits, en


def test_demo_profile_is_ready(service):
    ready, body = service.readiness()
    assert ready, body
    assert body["policy_version"] == "core-0.1.0+demo-1"


def test_demo_profile_is_marked():
    assert json.loads(DEMO_PROFILE.read_text())["_status"] == "DEMO"


@pytest.mark.parametrize("scenario", list(SCENARIOS))
def test_scenario(service, scenario):
    steps = json.loads((FIXTURES / f"{scenario}.json").read_text())["steps"]
    actual = [run(service, d1_body(s, f"demo-{scenario}", i)) for i, s in enumerate(steps)]
    assert actual == SCENARIOS[scenario]


@pytest.mark.parametrize("name", list(SINGLE_CALLS))
def test_single_call(service, name):
    (fixture, step, destination, server), expected = SINGLE_CALLS[name]
    body = d1_body(load_step(fixture, step), f"demo-{name}", 0, destination=destination, server=server)
    assert run(service, body) == expected


@pytest.mark.parametrize("scenario", list(SCENARIOS))
def test_scenario_live_arsf(scenario):
    """고정 파일 대신 ARSF를 실제로 돌린다. EN 결과로 실행 여부를 정해 absorb_result()에 되돌려 넣는다.

    고정 파일 테스트와 같은 기대값이 나와야 한다. 다르면 ARSF 출력이 바뀐 것이므로
    tools/capture_arsf.py로 고정 파일을 다시 만든다.
    """
    from evaluation import Evaluator, load_metadata, load_scenario
    from reach.authorization import Boundary

    arsf = GUARD_ROOT / "execution-evaluation"
    tools = load_metadata(arsf / "examples/metadata/google_workspace_tools.json")
    calls = load_scenario(arsf / "examples/scenarios" / f"{scenario}.json")
    ev = Evaluator(tools, server=calls.get("server") or "google_workspace",
                   boundary=Boundary(capability={"action": ["DISCOVER", "READ"],
                                                 "side_effect": ["NONE", "REVERSIBLE", "ONE_TIME"]},
                                     note="read-only agent"))      # capture_arsf.py와 같은 C_base
    ev.begin(data_source=calls.get("data_source", "SYNTHETIC"))
    svc = DecisionService(Settings(enterprise_path=DEMO_PROFILE))
    session_id = f"live-{scenario}"
    actual = []
    for i, call in enumerate(calls["calls"]):
        evaluation = ev.evaluate_call(call["tool"], call["arguments"], server=calls.get("server"))
        step = {"server": evaluation["server"], "tool": evaluation["tool"], "index": i,
                "policy_evaluation_input": evaluation["policy_evaluation_input"]}
        cell = run(svc, d1_body(step, session_id, i))
        actual.append(cell)
        executed = cell[3] == "CONTINUE"
        ev.absorb_result(result=call.get("result") if executed else None,
                         execution=call.get("simulated_execution", "EXECUTED") if executed else "NOT_EXECUTED")
    assert actual == SCENARIOS[scenario]


def test_retry_returns_same_decision(service):
    """같은 evaluation_id 재시도는 다시 평가하지 않고 같은 decision_id를 돌려준다 (계약 3.2, 5.5)."""
    body = d1_body(load_step("gmail_normal", 0), "demo-retry", 0)
    first = service.decide_for_enforcement(body)
    again = service.decide_for_enforcement(copy.deepcopy(body))
    assert again["decision_id"] == first["decision_id"]
    assert again["decision"] == first["decision"] == "ALLOW"
