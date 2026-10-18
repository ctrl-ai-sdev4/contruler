"""GuardPipeline.before_call(): EV → PD → EN을 Orchestrator가 순서대로 부른다 (CTRLAI-117)."""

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
SCENARIO = load_scenario("gmail_protected_egress")
SERVER = SCENARIO.get("server") or "google_workspace"


def make() -> GuardPipeline:
    tools = load_metadata(ARSF / "examples" / "metadata" / "google_workspace_tools.json")
    return GuardPipeline(tools, server=SERVER, boundary=Boundary(capability=C_BASE, note="read-only agent"),
                         decision_service=DecisionService(Settings()))


def call(i: int) -> dict:
    return SCENARIO["calls"][i]


def test_ids_are_issued_per_call():
    pipeline = make()
    first = pipeline.before_call("session-1", "call-0", call(0)["tool"], call(0)["arguments"])
    pipeline.session("session-1").absorb_result(execution="NOT_EXECUTED")
    second = pipeline.before_call("session-1", "call-1", call(1)["tool"], call(1)["arguments"])
    a, b = first["decision_result"], second["decision_result"]
    assert a["evaluation_id"] != b["evaluation_id"] and a["request_id"] != b["request_id"]


def test_one_evaluator_per_session():
    pipeline = make()
    pipeline.before_call("session-1", "call-0", call(0)["tool"], call(0)["arguments"])
    pipeline.before_call("session-2", "call-0", call(0)["tool"], call(0)["arguments"])
    assert pipeline.session("session-1") is not pipeline.session("session-2")
    pipeline.session("session-1").absorb_result(execution="NOT_EXECUTED")
    pipeline.before_call("session-1", "call-1", call(1)["tool"], call(1)["arguments"])
    assert pipeline.session("session-1").state()["state_index"] == 1   # 같은 Evaluator가 이어짐


def test_trajectory_reaches_decision_engine():
    # 앞 호출을 EXECUTED로 반영하면 send 단계에서 TRJ-010이 앞의 읽기 이력을 본다
    pipeline = make()
    for i, c in enumerate(SCENARIO["calls"]):
        out = pipeline.before_call("session-1", f"call-{i}", c["tool"], c["arguments"])
        pipeline.session("session-1").absorb_result(result=c.get("result"),
                                                    execution=c.get("simulated_execution", "EXECUTED"))
    assert out["decision_result"]["decision"] == "ESCALATE"
    assert out["decision_result"]["reason"].get("rule_id") == "TRJ-010"
