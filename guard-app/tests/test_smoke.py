"""EV → PD → EN 같은 프로세스 함수 호출 연결 스모크 테스트.

실제 Evaluator 출력을 Orchestrator(GuardPipeline)가 PD와 EN stub에 넘긴다.
"""

from __future__ import annotations

import shutil

import pytest

import paths

from evaluation import load_metadata, load_scenario    # EV
from pipeline import GuardPipeline
from reach.authorization import Boundary               # EV
from service import DecisionService, Settings          # PD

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
    pipeline = GuardPipeline(tools, server=server, boundary=Boundary(capability=C_BASE, note="read-only agent"),
                             decision_service=DecisionService(Settings()))

    call = scenario["calls"][0]
    enforced = pipeline.before_call("session-smoke", "call-smoke-0", call["tool"], call["arguments"])
    assert "guard_failure" not in enforced, enforced
    assert pipeline.open_call("session-smoke") == "call-smoke-0"                 # 실행 전: 호출은 열린 채
    pipeline.after_call("session-smoke", "call-smoke-0", execution="NOT_EXECUTED")

    result = enforced["decision_result"]
    assert result.get("error") is None, result.get("error")
    assert result["decision"] in DECISIONS
    assert (result["session_id"], result["call_id"]) == ("session-smoke", "call-smoke-0")
    assert pipeline.open_call("session-smoke") is None
    assert pipeline.session("session-smoke").pending_call is None
    print(f"\n{call['tool']} -> {result['decision']} ({result['reason']})")
