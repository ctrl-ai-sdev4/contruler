"""EV → PD → EN 같은 프로세스 함수 호출 연결 스모크 테스트.

실제 Evaluator 출력(legacy fields[])을 to_d1로 PEI v1.1로 바꿔 PD에 넣고, 결과를 EN stub에 넘긴다.
"""

from __future__ import annotations

import shutil

import pytest

import paths

from enforcer import enforce                                         # EN
from evaluation import Evaluator, load_metadata, load_scenario       # EV
from reach.authorization import Boundary                             # EV
from runtime.pei_d1 import D1Context, to_d1                          # EV
from service import DecisionService, Settings                        # PD

pytestmark = pytest.mark.skipif(shutil.which("opa") is None, reason="opa not installed")

ARSF = paths.ROOT / "execution-evaluation"
# policy-decision/tools/capture_arsf.py와 같은 C_base. "읽기 전용 Agent" 가정
C_BASE = {"action": ["DISCOVER", "READ"],
          "side_effect": ["NONE", "REVERSIBLE", "ONE_TIME"]}
DECISIONS = {"ALLOW", "DENY", "ESCALATE", "TRANSFORM"}


def test_one_call_flows_from_evaluation_to_enforcement():
    scenario = load_scenario("gmail_protected_egress")
    server = scenario.get("server") or "google_workspace"
    tools = load_metadata(ARSF / "examples" / "metadata" / "google_workspace_tools.json")
    evaluator = Evaluator(tools, server=server, boundary=Boundary(capability=C_BASE, note="read-only agent"))
    evaluator.begin(data_source=scenario.get("data_source", "SYNTHETIC"))

    call = scenario["calls"][0]
    evaluation = evaluator.evaluate_call(call["tool"], call["arguments"], server=server)
    try:
        fields = evaluation["policy_evaluation_input"]["fields"]
        context = D1Context(
            request_id="req-smoke-0", evaluation_id="eval-smoke-0", session_id="session-smoke",
            call_id="call-smoke-0", mcp_server_id=evaluation["server"], tool_name=evaluation["tool"],
            profile_id="smoke-profile", profile_version="0",               # 임시값 (Profile 연동 전)
        )
        body = to_d1(fields, context)

        result = DecisionService(Settings()).decide_for_enforcement(body)
        enforced = enforce(result)
    finally:
        evaluator.absorb_result(execution="NOT_EXECUTED")

    assert result.get("error") is None, result.get("error")
    assert result["decision"] in DECISIONS
    assert (result["session_id"], result["call_id"]) == ("session-smoke", "call-smoke-0")
    assert enforced["decision_result"] == result
    assert evaluator.pending_call is None
    print(f"\n{evaluation['tool']} -> {result['decision']} ({result['reason']})")
