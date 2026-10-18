"""GuardPipeline: EV → PD → EN을 Orchestrator가 순서대로 부른다 (CTRLAI-117)."""

from __future__ import annotations

import shutil

import pytest

import paths

from evaluation import load_metadata, load_scenario    # EV
from pipeline import DECISION, ENFORCEMENT, EVALUATION, GuardPipeline
from reach.authorization import Boundary               # EV
from service import DecisionService, Settings          # PD

pytestmark = pytest.mark.skipif(shutil.which("opa") is None, reason="opa not installed")

ARSF = paths.ROOT / "execution-evaluation"
# policy-decision/tools/capture_arsf.py와 같은 C_base. "읽기 전용 Agent" 가정
C_BASE = {"action": ["DISCOVER", "READ"],
          "side_effect": ["NONE", "REVERSIBLE", "ONE_TIME"]}
SCENARIO = load_scenario("gmail_protected_egress")
SERVER = SCENARIO.get("server") or "google_workspace"


def make(**kwargs) -> GuardPipeline:
    tools = load_metadata(ARSF / "examples" / "metadata" / "google_workspace_tools.json")
    kwargs.setdefault("decision_service", DecisionService(Settings()))
    return GuardPipeline(tools, server=SERVER, boundary=Boundary(capability=C_BASE, note="read-only agent"),
                         **kwargs)


def call(i: int) -> dict:
    return SCENARIO["calls"][i]


def before(pipeline: GuardPipeline, session_id: str, call_id: str, i: int) -> dict:
    return pipeline.before_call(session_id, call_id, call(i)["tool"], call(i)["arguments"])


class Boom(Exception):
    pass


def boom(*_args, **_kwargs):
    raise Boom()


class BrokenDecisionService:
    decide_for_enforcement = staticmethod(boom)


# ---------- 정상 흐름 ----------

def test_ids_are_issued_per_call():
    pipeline = make()
    first = before(pipeline, "session-1", "call-0", 0)
    pipeline.after_call("session-1", "call-0", execution="NOT_EXECUTED")
    second = before(pipeline, "session-1", "call-1", 1)
    a, b = first["decision_result"], second["decision_result"]
    assert a["evaluation_id"] != b["evaluation_id"] and a["request_id"] != b["request_id"]


def test_one_evaluator_per_session():
    pipeline = make()
    before(pipeline, "session-1", "call-0", 0)
    before(pipeline, "session-2", "call-0", 0)
    assert pipeline.session("session-1") is not pipeline.session("session-2")
    pipeline.after_call("session-1", "call-0", execution="NOT_EXECUTED")
    before(pipeline, "session-1", "call-1", 1)
    assert pipeline.session("session-1").state()["state_index"] == 1   # 같은 Evaluator가 이어짐


def test_trajectory_reaches_decision_engine():
    # 앞 호출을 EXECUTED로 반영하면 send 단계에서 TRJ-010이 앞의 읽기 이력을 본다
    pipeline = make()
    for i, c in enumerate(SCENARIO["calls"]):
        out = before(pipeline, "session-1", f"call-{i}", i)
        pipeline.after_call("session-1", f"call-{i}", result=c.get("result"),
                            execution=c.get("simulated_execution", "EXECUTED"))
    assert out["decision_result"]["decision"] == "ESCALATE"
    assert out["decision_result"]["reason"].get("rule_id") == "TRJ-010"


# ---------- after_call ----------

def test_after_call_closes_only_the_open_call():
    pipeline = make()
    before(pipeline, "session-1", "call-0", 0)
    with pytest.raises(ValueError):
        pipeline.after_call("session-1", "call-other", execution="EXECUTED")
    assert pipeline.open_call("session-1") == "call-0"                 # 잘못된 call_id는 닫지 않음
    pipeline.after_call("session-1", "call-0", execution="EXECUTED")
    assert pipeline.open_call("session-1") is None
    with pytest.raises(RuntimeError):
        pipeline.after_call("session-1", "call-0", execution="EXECUTED")


def test_second_call_before_close_fails_without_touching_the_first():
    pipeline = make()
    before(pipeline, "session-1", "call-0", 0)
    out = before(pipeline, "session-1", "call-1", 1)
    assert out == {"decision_result": None,
                   "guard_failure": {"stage": EVALUATION, "error_type": "RuntimeError"}}
    assert pipeline.open_call("session-1") == "call-0"


# ---------- 실패 시 차단 ----------

@pytest.mark.parametrize("kwargs, stage", [
    ({"decision_service": BrokenDecisionService()}, DECISION),
    ({"enforce": boom}, ENFORCEMENT),
])
def test_failure_after_evaluation_closes_call_as_not_executed(kwargs, stage):
    pipeline = make(**kwargs)
    out = before(pipeline, "session-1", "call-0", 0)
    assert out == {"decision_result": None, "guard_failure": {"stage": stage, "error_type": "Boom"}}
    assert pipeline.open_call("session-1") is None
    state = pipeline.session("session-1").state()
    assert state["state_index"] == 1                                   # 시도는 trajectory에 남음
    again = before(pipeline, "session-1", "call-1", 1)                 # 세션이 막히지 않음: EV를 다시 지남
    assert again["guard_failure"]["stage"] == stage
    assert pipeline.session("session-1").state()["state_index"] == 2


def test_evaluation_failure_opens_nothing():
    pipeline = make()
    out = pipeline.before_call("session-1", "call-0", "no_such_tool", {})
    assert out["decision_result"] is None and out["guard_failure"]["stage"] == EVALUATION
    assert pipeline.open_call("session-1") is None
    assert pipeline.session("session-1").pending_call is None
