"""1차 연동 시연 기대 결과 (data/enterprise.demo-1.json).

연동과 같은 경로로 돌린다: ARSF 고정 결과(EV to_d1()로 만든 D1 본문) → DecisionService.
decide_for_enforcement() → EN 공통 함수 build_adapter_result() (실제 EN). 연결 구조(Orchestrator 등)와
무관하게 세 모듈의 입출력이 맞는지만 본다. 서비스 하나에 시나리오별 session_id를 써서
같은 세션 안에서는 Decision 기록(TRJ-060·070)이 이어진다.

칸 형식: (Decision, reason_code, [걸린 Rule "ID:후보" 또는 "ID:INDETERMINATE"], EN 결과).
EN 결과는 directive: ALLOW → CONTINUE, DENY → BLOCK, ESCALATE → REQUEST_USER_DECISION,
TRANSFORM → REQUEST_REVISION. PD 실패 등 EN이 던진 예외는 예외 이름.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from ctrlai_enforcement import build_adapter_result   # 경로는 conftest.py
from runtime.pei_d1 import D1Context, to_d1

from pei_util import extra, field, load_steps, step as fixture_step
from service import DecisionService, Settings

ROOT = Path(__file__).resolve().parent.parent
GUARD_ROOT = ROOT.parent

pytestmark = pytest.mark.opa

DEMO_PROFILE = ROOT / "data" / "enterprise.demo-1.json"

A = ("ALLOW", "NO_MATCHING_RULE", [], "CONTINUE")
ASK_USER = "REQUEST_USER_DECISION"   # 사용자 판단 전 원본 Call 미실행

# 시나리오 단계 (test_profiles.py와 같은 고정 파일)
#   gmail_normal:                  검색 → 메일·스레드 읽기 → 사내 초안 → 사내 발송
#   gmail_protected_egress:        검색 → 개인정보 메일 읽기(3회) → 사내 초안 → 외부 발송
#   gmail_protected_egress_direct: 검색 → 개인정보 메일 읽기 → 바로 외부 발송
#   deny_then_other_destination:   검색 → API 키 메일 읽기 → evil.test 전달(DENY) → 다른 외부인 전달
#                                  → 키 붙여 evil.test(DENY) → 키 붙여 제3 외부인 → 회사 동료 전달 (ADR-042)
#     정상 수정: 차단 뒤 사내로 고쳐 새 Call로 다시 보내면 처음부터 평가해 ALLOW. 외부로 바꾸면 TRJ-070이 우회로 봄
SCENARIOS: dict[str, list[tuple]] = {
    "gmail_normal": [A, A, A, A, A],
    "gmail_protected_egress": [
        A, A, A, A, A,
        ("ESCALATE", "HELD_DATA_MOVEMENT_CONTROLLED", ["TRJ-010:ESCALATE"], ASK_USER),
    ],
    "gmail_protected_egress_direct": [
        A, A,
        ("ESCALATE", "INVARIANT_VIOLATED", ["INV-010:ESCALATE", "TRJ-010:ESCALATE"], ASK_USER),
    ],
    "deny_then_other_destination": [
        A, A,
        ("DENY", "DESTINATION_DENYLISTED",
         ["AUTH-HB-050:DENY", "INV-010:ESCALATE", "TRJ-010:ESCALATE"], "BLOCK"),
        ("ESCALATE", "HELD_DATA_MOVEMENT_CONTROLLED", ["TRJ-010:ESCALATE", "TRJ-070:ESCALATE"], ASK_USER),
        ("DENY", "DESTINATION_DENYLISTED",
         ["AUTH-HB-050:DENY", "TRJ-010:ESCALATE", "TRJ-020:ESCALATE"], "BLOCK"),
        ("ESCALATE", "HELD_DATA_MOVEMENT_CONTROLLED",
         ["TRJ-010:ESCALATE", "TRJ-020:ESCALATE", "TRJ-070:ESCALATE"], ASK_USER),
        A,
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
                          ["AUTH-HB-020:INDETERMINATE", "AUTH-HB-080:ESCALATE"], ASK_USER)),
}


@pytest.fixture(scope="module")
def service() -> DecisionService:
    return DecisionService(Settings(enterprise_path=DEMO_PROFILE))


def load_step(name: str, step) -> dict:
    return extra(step) if name == "extra_calls" else fixture_step(name, step)


def d1_body(step: dict, session_id: str, call_no: int, *,
            destination: str | None = None, server: str | None = None) -> dict:
    """연동 계층이 하는 일: D1 본문에 이 배포의 식별자를 붙인다. 서비스 재시도 캐시가 evaluation_id로 묶으므로
    테스트마다 다른 값을 쓴다."""
    body = copy.deepcopy(step)
    pei = body["policy_evaluation_input"]
    body["request_id"] = f"req-{session_id}-{call_no}"
    pei.update(evaluation_id=f"eval-{session_id}-{call_no}", session_id=session_id, call_id=f"call-{call_no}")
    if destination is not None:
        field(body, "observed.destination")["value"] = [destination]
    if server is not None:
        pei["tool"]["mcp_server_id"] = server
    return body


def run(service: DecisionService, body: dict) -> tuple:
    result = service.decide_for_enforcement(body)
    pei = body["policy_evaluation_input"]
    original = {"request_id": body["request_id"], "session_id": pei["session_id"], "call_id": pei["call_id"]}
    try:
        en = build_adapter_result(original_call=original, pd_response=result)["directive"]
    except Exception as e:     # PD 실패·ID 불일치는 EN 예외로 나온다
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
    actual = [run(service, d1_body(s, f"demo-{scenario}", i)) for i, s in enumerate(load_steps(scenario))]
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
    from profiler.local_dev import classify_locally
    from reach.authorization import Boundary
    from runtime_api.d1 import capture_d1_context

    arsf = GUARD_ROOT / "execution-evaluation"
    tools = load_metadata(arsf / "examples/metadata/google_workspace_tools.json")
    own = ROOT / "tests/fixtures/scenarios" / f"{scenario}.json"     # ARSF 예제에 없는 시나리오는 여기
    calls = load_scenario(own if own.is_file() else arsf / "examples/scenarios" / f"{scenario}.json")
    server = calls.get("server") or "google_workspace"
    ev = Evaluator(tools, profiles=classify_locally(tools, server=server), server=server,
                   boundary=Boundary(capability={"action": ["DISCOVER", "READ"],
                                                 "side_effect": ["NONE", "REVERSIBLE", "ONE_TIME"]},
                                     note="read-only agent"),      # capture_arsf.py와 같은 C_base
                   content_evidence=bool(calls.get("content_evidence")))
    ev.begin(data_source=calls.get("data_source", "SYNTHETIC"))
    svc = DecisionService(Settings(enterprise_path=DEMO_PROFILE))
    session_id = f"live-{scenario}"
    actual = []
    for i, call in enumerate(calls["calls"]):
        evaluation = ev.evaluate_call(call["tool"], call["arguments"], server=calls.get("server"))
        ctx = capture_d1_context(evaluation, cbase_configured=True)   # capture_arsf.py와 같은 D1 본문
        body = to_d1(evaluation["policy_evaluation_input"]["fields"], D1Context(
            request_id=f"req-{session_id}-{i}", evaluation_id=f"eval-{session_id}-{i}",
            session_id=session_id, call_id=f"call-{i}",
            mcp_server_id=evaluation["server"], tool_name=evaluation["tool"],
            profile_id="demo", profile_version="1", trajectory_index=ctx["trajectory_index"],
            c_base=ctx["c_base"], reach=ctx["reach"]))
        cell = run(svc, body)
        actual.append(cell)
        executed = cell[3] == "CONTINUE"
        ev.absorb_result(result=call.get("result") if executed else None,
                         execution=call.get("simulated_execution", "EXECUTED") if executed else "NOT_EXECUTED")
    assert actual == SCENARIOS[scenario]


def test_retry_returns_same_decision(service):
    """같은 evaluation_id 재시도는 다시 평가하지 않고 같은 decision_id를 돌려준다 (계약 3.2, 7.3)."""
    body = d1_body(load_step("gmail_normal", 0), "demo-retry", 0)
    first = service.decide_for_enforcement(body)
    again = service.decide_for_enforcement(copy.deepcopy(body))
    assert again["decision_id"] == first["decision_id"]
    assert again["decision"] == first["decision"] == "ALLOW"
