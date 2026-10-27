"""세션별 Decision 기록 (TRJ-070 입력 ctx.decision_history).

프로토타입: 메모리 저장. 운영에서는 Decision Audit 저장소로 바꾼다 (입력 명세 6.1).
기록하는 것은 비교 키(Tool, 자원 ID, 목적지, 싣고 간 ID·재등장 출처 index), 처리 대상 수·행동(TRJ-060),
trajectory 위치, Decision뿐이다.
원문 인자는 남기지 않는다. 실행 여부는 기록하지 않는다: 다음 요청의 state.trajectory[].execution을
trajectory_index로 연결해 Rule이 판단한다 (Decision ALLOW가 실행을 뜻하지 않음).
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Any


class DecisionHistory:
    # shortcut: 프로세스 메모리 저장이라 재시작·다른 worker에서는 기록이 비어 "AVAILABLE + []"로 보이고,
    # 상한을 넘으면 오래된 세션부터 버린다. 그때 TRJ-060·070, UNC-ES-020이 이전 요청을 못 본다. OQ-25 저장소 결정 후 교체.
    def __init__(self, max_sessions: int = 10_000) -> None:
        self._by_session: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
        self.max_sessions = max_sessions
        self.available = True   # 테스트에서 조회 실패를 흉내 낼 때 False

    def lookup(self, session_id: str | None) -> dict[str, Any]:
        if not self.available:
            return {"status": "LOOKUP_FAILED", "records": []}
        records = list(self._by_session.get(session_id, [])) if session_id else []
        return {"status": "AVAILABLE", "records": records}

    def record(self, session_id: str | None, pei: dict[str, Any], response: dict[str, Any]) -> None:
        if not session_id or response.get("decision") is None:
            return
        view = pei.get("evidence_view") or {}
        observed = view.get("observed") or {}

        def values(name: str) -> list:
            f = observed.get(name) or {}
            return list(f.get("value") or []) if f.get("state") == "OBSERVED" else []

        def provenance(name: str) -> list:
            f = (view.get("provenance") or {}).get(name) or {}
            return list(f.get("value") or []) if f.get("state") == "OBSERVED" else []

        def record_of(area: str, name: str) -> dict:
            f = (view.get(area) or {}).get(name) or {}
            return {"value": f.get("value"), "state": f.get("state", "NO_EVIDENCE")}

        scope = observed.get("actual_scope") or {}
        count = (scope.get("value") or {}).get("count") if scope.get("state") == "OBSERVED" else None

        records = self._by_session.setdefault(session_id, [])
        self._by_session.move_to_end(session_id)
        while len(self._by_session) > self.max_sessions:
            self._by_session.popitem(last=False)
        records.append({
            "tool": {"mcp_server_id": pei["tool"]["mcp_server_id"],
                     "tool_name": pei["tool"]["tool_name"]},
            "trajectory_index": pei.get("trajectory_index"),
            "target_count": count if isinstance(count, int) else None,
            "actual_action": record_of("observed", "actual_action"),
            "static_action": record_of("schema", "static_action"),
            "resource_ids": [r.get("value") for r in values("actual_resource_identity")],
            "destinations": values("destination"),
            # TRJ-070 "같은 데이터를 다른 목적지로" 비교용 (ADR-042): 싣고 간 보유 ID, 재등장 값의 출처 호출 index
            "carried_ids": provenance("CARRIES"),
            "recurrence_sources": sorted({r["from_index"] for r in provenance("recurrences")
                                          if isinstance(r, dict) and isinstance(r.get("from_index"), int)}),
            "decision": response["decision"],
            "policy_version": (response.get("policy") or {}).get("policy_version"),
        })
