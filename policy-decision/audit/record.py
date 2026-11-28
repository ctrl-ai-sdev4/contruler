"""Audit 판정 기록 1행 (Admin Console audit.decisions, 설계 문서 12.2절).

판정 결과(DecisionResult)와 요청(PEI)에서 Console 화면이 쓰는 칸만 뽑는다.
원문 인자(메일 본문·주소 외 값)는 넣지 않는다. 판정이 없는 결과(error)는 기록하지 않는다.
DB INSERT는 저장소 연결 후 (CTRLAI-106).
"""

from __future__ import annotations

from typing import Any

from audit.history import observed_values, provenance_values


def _categories(values: list) -> list[str]:
    cats = (v if isinstance(v, str) else v.get("category") for v in values)
    return sorted({c for c in cats if c})


def _static_categories(pei: dict[str, Any]) -> list[str]:
    static = (((pei.get("evidence_view") or {}).get("schema") or {}).get("static_action") or {}).get("value") or []
    return _categories(static)


def actions_of(pei: dict[str, Any]) -> list[str]:
    """이 호출의 행동 범주. 엔진(lib/request.rego actions_from)과 같은 기준:
    관측된 actual_action, 없으면 static_action이 정확히 1개일 때만. 후보가 여럿이면 확인 못 한 것이라 빈 목록."""
    observed = _categories(observed_values(pei, "actual_action"))
    if observed:
        return observed
    static = _static_categories(pei)
    return static if len(static) == 1 else []


def action_candidates(pei: dict[str, Any]) -> list[str]:
    """행동을 확정하지 못했을 때, 도구가 할 수 있다고 선언한 행동 후보(static_action 2개 이상). 확정되면 빈 목록."""
    static = _static_categories(pei)
    return static if not actions_of(pei) and len(static) > 1 else []


def build_row(pei: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    summary = result["detail"]["request_summary"]
    return {
        "decision_id": result["decision_id"],
        "decided_at": result["decided_at"],
        "session_id": pei.get("session_id"),
        "trajectory_index": pei.get("trajectory_index"),
        "evaluation_id": pei.get("evaluation_id"),
        "tool_name": pei["tool"]["tool_name"],
        "actions": actions_of(pei),
        "action_candidates": action_candidates(pei),
        "target_ids": [r.get("value") for r in observed_values(pei, "actual_resource_identity")],
        "target_count": summary["target_count"],
        "destination_domains": observed_values(pei, "destination"),
        "destination_classes": summary["destination_classes"],
        "carried_ids": provenance_values(pei, "CARRIES"),
        "held_level": summary["held_level"],
        "held_unknown": summary["held_unknown"],
        "decision": result["decision"],
        "reason_code": result["reason_code"],
        "rule_id": result["reason"].get("rule_id"),
        "fail_closed": result["detail"]["fail_closed"],
        "policy_version": result["policy_version"],
        "rule_results": result["detail"]["rule_results"],
        "message": result.get("message"),  # ESCALATE일 때 사용자에게 보인 문구 (ADR-054)
    }
