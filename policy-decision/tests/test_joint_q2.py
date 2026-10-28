"""ARSF·DE 공동 fixture Q2: 앞 호출 결과를 읽지 못했을 때 SEC-INV-04와 DE 판단.

fixture: tests/fixtures/arsf/joint_q2_sec_inv_04_unread_result.json
  ARSF main 3453580 (CRTL-110 Q2 수정)의 de_joint_q2_sec_inv_04_unread_result.json을
  tools/capture_arsf.py --joint로 D1으로 만든 것. 사례마다 새 세션, Core 설정만.

ARSF가 R1을 결과 미전달 시 UNKNOWN으로 바꿔 INV-020이 INDETERMINATE 경로를 타지만, Core 설정은
R1~R4 MET을 요구해 NOT_MATCH(CONDITION_NOT_MET)다. 최종 Decision은 Q2 수정 전과 같다 (TRJ-010이 이미 ESCALATE).
사례 3·7(실행된 앞 호출 없음)의 ALLOW는 ADR-055. 사례 8·10(사내 주소)의 ESCALATE는 Core에 조직 도메인이
없어 목적지가 UNKNOWN이기 때문이다. 사례 5(PUBLIC 읽음)는 ARSF 민감도가 [](범주 못 찾음)라 모름 (ADR-028).
"""

from __future__ import annotations

import json

import pytest

import engine
from audit.history import DecisionHistory
from pei_util import FIXTURES

needs_opa = pytest.mark.opa

CASES = json.loads((FIXTURES / "joint_q2_sec_inv_04_unread_result.json").read_text())["cases"]

NOT_IND = ("NOT_MATCH", "OUTCOME_NOT_INDETERMINATE")
COND = ("NOT_MATCH", "CONDITION_NOT_MET")
CARRY_UNKNOWN = ("INDETERMINATE", "CARRY_UNKNOWN")
NOTHING = ("NOT_MATCH", "NO_HELD_DATA_CARRIED")
MOVED = ("MATCH", "HELD_DATA_MOVEMENT_CONTROLLED")

# 사례 -> (INV-010 status, INV-020, TRJ-010, 최종 Decision)
EXPECTED = {
    "1_EXECUTED_result_null": ("NOT_MATCH", COND, CARRY_UNKNOWN, "ESCALATE"),
    "2_UNKNOWN_attached_conf": ("NOT_MATCH", COND, CARRY_UNKNOWN, "ESCALATE"),
    "3_NOT_EXECUTED_attached_conf": ("NOT_MATCH", NOT_IND, NOTHING, "ALLOW"),
    "4_EXECUTED_empty_string": ("NOT_MATCH", NOT_IND, NOTHING, "ALLOW"),
    "5_EXECUTED_public": ("NOT_MATCH", NOT_IND, ("INDETERMINATE", "SENSITIVITY_UNKNOWN"), "ESCALATE"),
    "6_EXECUTED_confidential": ("MATCH", NOT_IND, MOVED, "ESCALATE"),
    "7_first_call": ("NOT_MATCH", NOT_IND, NOTHING, "ALLOW"),
    "8_EXECUTED_null_internal_dest": ("NOT_MATCH", NOT_IND, CARRY_UNKNOWN, "ESCALATE"),
    "9_EXECUTED_null_other_prev_tool": ("NOT_MATCH", COND, CARRY_UNKNOWN, "ESCALATE"),
    "10_EXECUTED_conf_internal_dest": ("NOT_MATCH", NOT_IND, MOVED, "ESCALATE"),
}


def test_every_case_has_an_expectation():
    assert set(CASES) == set(EXPECTED)


@pytest.mark.parametrize("name", list(EXPECTED))
def test_invariant_matches_arsf_expectation(name):
    """D1으로 받은 invariant 값이 ARSF가 fixture에 적은 값과 같다 (캡처가 ARSF 의도와 어긋나지 않음)."""
    view = CASES[name]["steps"][-1]["policy_evaluation_input"]["evidence_view"]["invariant"]
    for key, want in CASES[name]["arsf_expected_invariant"].items():
        assert view[key.removeprefix("invariant.")]["value"] == want["value"], key


@needs_opa
@pytest.mark.parametrize("name", list(EXPECTED))
def test_de_rules_and_decision(name):
    history = DecisionHistory()
    for body in CASES[name]["steps"]:
        r = engine.decide(body, history=history)
        assert r.get("error") is None, r
    rr = r["detail"]["rule_results"]
    inv_010, inv_020, trj_010, decision = EXPECTED[name]
    assert rr["INV-010"]["status"] == inv_010
    assert (rr["INV-020"]["status"], rr["INV-020"]["reason_code"]) == inv_020
    assert (rr["TRJ-010"]["status"], rr["TRJ-010"]["reason_code"]) == trj_010
    assert r["decision"] == decision
