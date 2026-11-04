"""Audit 판정 기록 1행 (Admin Console audit.decisions, 설계 문서 12.2절).

판정 결과(DecisionResult)와 요청(PEI)에서 Console 화면이 쓰는 칸만 뽑는다.
원문 인자(메일 본문·주소 외 값)는 넣지 않는다. 판정이 없는 결과(error)는 기록하지 않는다.
DB INSERT는 저장소 연결 후 (CTRLAI-106).
"""

from __future__ import annotations

from typing import Any

from audit.history import observed_values, provenance_values


def build_row(pei: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    summary = result["detail"]["request_summary"]
    return {
        "decision_id": result["decision_id"],
        "decided_at": result["decided_at"],
        "session_id": pei.get("session_id"),
        "trajectory_index": pei.get("trajectory_index"),
        "evaluation_id": pei.get("evaluation_id"),
        "tool_name": pei["tool"]["tool_name"],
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
