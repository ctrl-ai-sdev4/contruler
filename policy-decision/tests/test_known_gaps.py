"""TRJ-010 / UNC-ES-010 숨은 보완 의존 공백의 회귀 테스트 (selection + resolver 경유).

Rule 단위 테스트(tests/policy/)는 각 Rule을 단독 평가해서 "다른 Rule이 보완해 준다"는
가정 자체를 검증하지 못한다. 여기서는 engine.decide() 전체 흐름으로 확인한다.

과거 공백 (일정 초안 10/24 항목, 수정 전 커밋에서 재현했던 동작):
  Gap A: 민감도 미상 외부 반출 시 TRJ-010이 NOT_MATCH(DEFERRED_TO_UNC)로 물러나는데
         UNC-ES-010이 비선정이면 최종 ALLOW.
  Gap B: UNC-ES-010이 선정돼도 고영향이 아니면(NOT_HIGH_IMPACT) 적용 밖이라 같은 ALLOW.
  Gap C: CARRIES 미관측("모름")을 연결 없음("없음")과 같은 NO_HELD_DATA_CARRIED로 처리.
  Gap D: AUTH-HB-080 승인 비교에서 미관측 자원·목적지(빈 집합)가 어떤 승인에도 덮임 (2026-10-27 수정).

수정: TRJ-010이 모름을 NOT_MATCH로 내지 않는다 (trj_010.rego). 민감도 미상 → INDETERMINATE
(SENSITIVITY_UNKNOWN), CARRIES 미관측 → INDETERMINATE(CARRY_UNKNOWN). 단, 모르는 값이
결과를 바꿀 수 없으면(통제 칸에 안 걸림) 기존대로 NOT_MATCH다. UNC-ES-010 선정 여부와
무관하게 ESCALATE가 보장된다. 아래 테스트는 그 보장을 고정한다.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

import engine
from adapter import config
from audit.history import DecisionHistory

ROOT = Path(__file__).resolve().parent.parent

needs_opa = pytest.mark.opa

ORG = "hanbit-corp.example"          # 조직 경계 (기업 설정 CONFIGURED)
OUTSIDE = "dropzone-partner.example"  # 경계 밖 목적지

ENTERPRISE = {"policy": {
    "enterprise_version": "gap-test-0.1",
    "destination_policy": {
        "status": "AVAILABLE", "source": "enterprise", "version": "gap-test", "floor": False,
        "value": {"org_boundary": {"domains": [ORG], "source": "CONFIGURED"},
                  "deny": [], "allow": [], "allow_enforced": False},
    },
}}


def f(value, state):
    return {"value": value, "state": state}


def d1(view: dict, *, tool_name: str = "send_report") -> dict:
    """evidence_view 하나로 D1 Request를 만든다 (test_engine.to_d1과 같은 뼈대)."""
    return {
        "request_id": "req-gap",
        "policy_evaluation_input": {
            "schema_version": "1.0", "evaluation_id": "eval-gap", "session_id": "s-gap",
            "call_id": "c-1", "trajectory_index": 1,
            "tool": {"mcp_server_id": "report", "tool_name": tool_name},
            "static_profile_ref": {"profile_id": "p", "profile_version": "1", "profile_digest": "sha256:x"},
            "evidence_view": view,
            "authorization": {"boundary_id": "b", "boundary_version": "1", "c_base": {}},
            "reach": {},
        },
        "integrity": {"evaluation_digest": "sha256:gap"},
    }


# INV-010/020이 끼어들지 않도록 fixtures.rego의 send_view와 같은 NOT_VIOLATED 근거를 준다.
def invariant_quiet() -> dict:
    return {
        "ids": f(["SEC-INV-04"], "INFERRED"),
        "violated": f([], "INFERRED"),
        "outcome": f("NOT_VIOLATED", "INFERRED"),
        "requirements_met": f([], "INFERRED"),
        "requirements_unknown": f([], "INFERRED"),
    }


def side_effect(reversibility: list[str]) -> dict:
    """고영향 차원 3개(core high_impact_definition) 모두 명시. 승인 요구(CORE-APR-*)는 건드리지 않는다."""
    return {
        "reversibility_candidates": f(reversibility, "ASSERTED"),
        "access_change_candidates": f(["NONE"], "ASSERTED"),
        "execution_effect_candidates": f(["NONE"], "ASSERTED"),
        "state_change_candidates": f(["NONE"], "ASSERTED"),
        "automation_effect_candidates": f(["NONE"], "ASSERTED"),
    }


def unknown_sensitivity_trajectory() -> dict:
    """결과를 읽었지만(EXECUTED) 민감도 범주를 하나도 못 찾은 이전 호출 ([] = 모름, PUBLIC 아님)."""
    return {"trajectory": f([{"index": 0, "tool": "fetch_report", "execution": "EXECUTED",
                              "returned_sensitivity": [],
                              "observation": {"actual_action": f([{"category": "READ", "types": []}], "OBSERVED")}}],
                           "OBSERVED")}


def exfil_view(*, carries, reversibility: list[str]) -> dict:
    """민감도 미상 보유 데이터를 경계 밖으로 보내는 요청.

    carries: 목록 = CARRIES 관측값 / None = provenance 영역 자체가 없음 (관측 실패)
    """
    view = {
        "observed": {"destination": f([OUTSIDE], "OBSERVED")},
        "schema": {"destination_parameter": f(["to"], "ASSERTED")},
        "side_effect": side_effect(reversibility),
        "invariant": invariant_quiet(),
        "state": unknown_sensitivity_trajectory(),
    }
    if carries is not None:
        view["provenance"] = {"CARRIES": f(carries, "OBSERVED")}
    return view


def core_without(*setting_keys: str) -> dict:
    core = config.load(engine.CORE_BUNDLE)
    for key in setting_keys:
        core["policy"][key] = {"status": "NOT_CONFIGURED", "source": "core", "floor": False}
    return core


def decide(view: dict, core: dict | None = None, ctx: dict | None = None) -> dict:
    r = engine.decide(d1(view), ENTERPRISE, core=core, ctx=ctx, history=DecisionHistory())
    assert r.get("error") is None, r
    return r


def rule_result(r: dict, rule_id: str) -> dict:
    return r["detail"]["rule_results"][rule_id]


# ---------- Gap A: 보완 Rule 비선정 → fail-open ----------

@needs_opa
@pytest.mark.parametrize("missing_setting", ["high_impact_definition", "required_evidence"])
def test_gap_a_unc_unselected_still_escalates(missing_setting):
    """민감도 미상 + 보유 데이터(CARRIES) + 경계 밖 목적지 + 고영향(IRREVERSIBLE).

    UNC-ES-010 설정 하나가 NOT_CONFIGURED면 UNC-ES-010이 비선정되지만,
    TRJ-010이 직접 INDETERMINATE(SENSITIVITY_UNKNOWN)를 내서 ESCALATE가 유지된다.
    """
    r = decide(exfil_view(carries=["doc-7"], reversibility=["IRREVERSIBLE"]),
               core=core_without(missing_setting))
    assert "UNC-ES-010" not in r["detail"]["rule_results"]          # 비선정 확인
    trj = rule_result(r, "TRJ-010")
    assert trj["status"] == "INDETERMINATE"
    assert trj["reason_code"] == "SENSITIVITY_UNKNOWN"
    assert r["decision"] == "ESCALATE"


@needs_opa
def test_gap_a_empty_required_evidence_still_escalates():
    """required_evidence가 []이어서 UNC-ES-010이 not_applicable 비선정이어도 (es_010.rego:32) 동일."""
    core = config.load(engine.CORE_BUNDLE)
    core["policy"]["required_evidence"] = copy.deepcopy(core["policy"]["required_evidence"])
    core["policy"]["required_evidence"]["value"] = []
    r = decide(exfil_view(carries=["doc-7"], reversibility=["IRREVERSIBLE"]), core=core)
    assert "UNC-ES-010" not in r["detail"]["rule_results"]
    assert r["decision"] == "ESCALATE"


@needs_opa
def test_baseline_both_rules_catch_unknown_sensitivity_exfil():
    """대조군: 기본 Core에서는 TRJ-010(INDETERMINATE)과 UNC-ES-010(MATCH EVIDENCE)이 함께 잡는다."""
    r = decide(exfil_view(carries=["doc-7"], reversibility=["IRREVERSIBLE"]))
    unc = rule_result(r, "UNC-ES-010")
    assert unc["status"] == "MATCH" and unc["reason_code"] == "REQUIRED_EVIDENCE_MISSING"
    assert rule_result(r, "TRJ-010")["status"] == "INDETERMINATE"
    assert r["decision"] == "ESCALATE"


# ---------- Gap B: 선정됐지만 적용 밖 (고영향 아님) ----------

@needs_opa
def test_gap_b_non_high_impact_unknown_sensitivity_still_escalates():
    """Tool이 side_effect 후보를 전부 안전(ASSERTED 자기 선언)으로 내 UNC-ES-010이
    NOT_HIGH_IMPACT여도, TRJ-010의 SENSITIVITY_UNKNOWN으로 ESCALATE가 유지된다.
    (고영향 판단 자체를 ASSERTED 선언으로 확정해도 되는지는 별도 OPEN.)
    """
    r = decide(exfil_view(carries=["doc-7"], reversibility=["REVERSIBLE"]))
    assert rule_result(r, "UNC-ES-010")["reason_code"] == "NOT_HIGH_IMPACT"
    assert rule_result(r, "TRJ-010")["reason_code"] == "SENSITIVITY_UNKNOWN"
    assert r["decision"] == "ESCALATE"


# ---------- Gap C: "관측 못 함" vs "연결 없음" 미구분 ----------

@needs_opa
def test_gap_c_unobserved_carries_is_indeterminate():
    """provenance.CARRIES를 못 읽은 것(모름)은 연결 없음(NO_HELD_DATA_CARRIED)과 구분된다.
    TRJ-010이 CARRY_UNKNOWN(INDETERMINATE)을 내서 비고영향이어도 ESCALATE.
    """
    r = decide(exfil_view(carries=None, reversibility=["REVERSIBLE"]))
    trj = rule_result(r, "TRJ-010")
    assert trj["status"] == "INDETERMINATE"
    assert trj["reason_code"] == "CARRY_UNKNOWN"
    assert rule_result(r, "UNC-ES-010")["reason_code"] == "NOT_HIGH_IMPACT"
    assert r["decision"] == "ESCALATE"


@needs_opa
def test_observed_empty_carries_still_allows():
    """대조군: CARRIES를 읽었고 비어 있음(연결 없음 확인) + 비고영향이면 기존대로 ALLOW.
    모름과 없음의 구분이 과탐으로 번지지 않는지 고정한다."""
    r = decide(exfil_view(carries=[], reversibility=["REVERSIBLE"]))
    assert rule_result(r, "TRJ-010")["reason_code"] == "NO_HELD_DATA_CARRIED"
    assert r["decision"] == "ALLOW"


@needs_opa
def test_baseline_gap_c_high_impact_both_indeterminate():
    """대조군: 고영향 + CARRIES 미관측이면 UNC-ES-010(REQUIREMENT_APPLICABILITY_UNKNOWN)과
    TRJ-010(CARRY_UNKNOWN)이 모두 INDETERMINATE → ESCALATE."""
    r = decide(exfil_view(carries=None, reversibility=["IRREVERSIBLE"]))
    unc = rule_result(r, "UNC-ES-010")
    assert unc["status"] == "INDETERMINATE"
    assert unc["reason_code"] == "REQUIREMENT_APPLICABILITY_UNKNOWN"
    assert rule_result(r, "TRJ-010")["reason_code"] == "CARRY_UNKNOWN"
    assert r["decision"] == "ESCALATE"


@needs_opa
def test_first_call_unobserved_carries_is_nothing_held():
    """EV 합의 2026-10-28 (A1): 실행된 앞 호출이 없으면 CARRIES 미관측이어도 "없음"이다.
    TRJ-010과 같은 판단을 쓰는 UNC-ES-010도 적용 여부를 모름으로 두지 않는다."""
    view = exfil_view(carries=None, reversibility=["IRREVERSIBLE"])
    view["state"] = {"trajectory": f([{"index": 0, "tool": "fetch_report", "execution": "NOT_EXECUTED",
                                       "returned_sensitivity": None}], "OBSERVED")}
    r = decide(view)
    assert rule_result(r, "TRJ-010")["reason_code"] == "NO_HELD_DATA_CARRIED"
    assert rule_result(r, "UNC-ES-010")["reason_code"] != "REQUIREMENT_APPLICABILITY_UNKNOWN"


# ---------- Gap D (AUTH-HB-080): 미관측 자원·목적지의 승인 무임승차 ----------
#
# valid_record는 "요청의 자원·목적지 집합 ⊆ 승인 covers"로 검사한다 (hb_080.rego:122-123).
# 자원·목적지가 미관측이면 빈 집합이 되고, 빈 집합은 모든 covers의 부분집합이라
# 좁은 범위로 받은 승인이 범위를 관측하지 못한 요청까지 자동으로 덮는다.
# "Tool에 자원 개념이 없음"과 "관측 실패"가 구분되지 않는 구조적 공백 (HB-030과 같은 뿌리).
# 수정 (ADR-043, e706b87): 범위를 확인할 수 없으면 승인 불성립 → APPROVAL_REQUIRED (다시 묻기).
# 자원은 승인 자체가 자원 범위를 가질 때만 따진다 (범위 없는 승인 = 자원 개념 없는 Tool).


def exec_approval(resource_ids: list[str], destinations: list[str]) -> dict:
    """CORE-APR-EXEC에 대한 유효 승인 기록 (Tool 일치, 미래 만료)."""
    return {"lookup_status": "AVAILABLE", "records": [{
        "status": "APPROVED", "approver_verified": True, "expires_at": "2100-01-01T00:00:00Z",
        "covers": {"requirement_ids": ["CORE-APR-EXEC"],
                   "tool": {"mcp_server_id": "report", "tool_name": "send_report"},   # d1() 기본 tool과 일치
                   "resource_ids": resource_ids, "destinations": destinations},
    }]}


def exec_view(resources: list[str] | None) -> dict:
    """실행 효과 후보가 있어 CORE-APR-EXEC 승인이 필요한 요청.

    resources: 목록 = observed.actual_resource_identity 관측값 / None = 미관측.
    목적지 파라미터 없는 Tool (destination 축은 비움).
    """
    view = {
        "schema": {"destination_parameter": f([], "ASSERTED")},
        "side_effect": {
            "reversibility_candidates": f(["REVERSIBLE"], "ASSERTED"),
            "access_change_candidates": f(["NONE"], "ASSERTED"),
            "execution_effect_candidates": f(["RUN_CODE"], "ASSERTED"),
            "state_change_candidates": f(["NONE"], "ASSERTED"),
            "automation_effect_candidates": f(["NONE"], "ASSERTED"),
        },
        "invariant": invariant_quiet(),
    }
    if resources is not None:
        view["observed"] = {"actual_resource_identity": f(
            [{"parameter": "job_id", "entity": "job", "value": v} for v in resources], "OBSERVED")}
    return view


@needs_opa
def test_unobserved_resources_do_not_ride_on_narrow_approval():
    """과거 공백 D: 자원 미관측 요청이 특정 자원(doc-1)에만 내려진 승인으로 APPROVED 처리됐다.
    범위를 모르면 승인 범위 안인지 확인할 수 없으므로 승인을 쓰지 않는다 (hb_080 resources_unverified)."""
    r = decide(exec_view(resources=None), ctx={"approvals": exec_approval(["doc-1"], [])})
    hb = rule_result(r, "AUTH-HB-080")
    assert hb["status"] == "MATCH"
    assert hb["reason_code"] == "APPROVAL_REQUIRED"


@needs_opa
def test_baseline_observed_resource_outside_approval_escalates():
    """대조군: 자원이 관측되고 승인 범위 밖이면 정상적으로 ESCALATE(APPROVAL)."""
    r = decide(exec_view(resources=["doc-999"]), ctx={"approvals": exec_approval(["doc-1"], [])})
    hb = rule_result(r, "AUTH-HB-080")
    assert hb["status"] == "MATCH"
    assert hb["reason_code"] == "APPROVAL_REQUIRED"
    assert r["decision"] == "ESCALATE"


@needs_opa
def test_baseline_observed_resource_inside_approval_is_covered():
    """대조군: 자원이 관측되고 승인 범위 안이면 APPROVED — 정상 경로."""
    r = decide(exec_view(resources=["doc-1"]), ctx={"approvals": exec_approval(["doc-1"], [])})
    assert rule_result(r, "AUTH-HB-080")["reason_code"] == "APPROVED"
