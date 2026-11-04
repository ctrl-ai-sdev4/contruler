"""세션별 Decision 기록 (TRJ-070 입력 ctx.decision_history).

프로토타입: 메모리 저장. 운영에서는 Decision Audit 저장소로 바꾼다 (입력 명세 6.1).
기록하는 것은 비교 키(Tool, 자원 ID, 목적지, 싣고 간 ID·재등장 출처 index), trajectory 위치, Decision뿐이다.
TRJ-060 누적량은 ARSF state.trajectory[].observation에서 센다 (ADR-044).
원문 인자는 남기지 않는다. 실행 여부는 기록하지 않는다: 다음 요청의 state.trajectory[].execution을
trajectory_index로 연결해 Rule이 판단한다 (Decision ALLOW가 실행을 뜻하지 않음).
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Any


def _observed_list(f: dict[str, Any]) -> list:
    return list(f.get("value") or []) if f.get("state") == "OBSERVED" else []


def observed_values(pei: dict[str, Any], name: str) -> list:
    """evidence_view.observed.<name>의 값. OBSERVED가 아니면 빈 목록 (추정값은 기록하지 않는다)."""
    return _observed_list(((pei.get("evidence_view") or {}).get("observed") or {}).get(name) or {})


def provenance_values(pei: dict[str, Any], name: str) -> list:
    return _observed_list(((pei.get("evidence_view") or {}).get("provenance") or {}).get(name) or {})


class DecisionHistory:
    # shortcut: 프로세스 메모리 저장이라 재시작·다른 worker에서는 기록이 비어 "AVAILABLE + []"로 보이고,
    # 상한을 넘으면 오래된 세션부터 버린다. 그때 TRJ-070이 이전 차단을 못 본다. OQ-25 저장소 결정 후 교체.
    def __init__(self, max_sessions: int = 10_000, max_records_per_session: int = 1_000) -> None:
        self._by_session: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
        self.max_sessions = max_sessions
        # 계약 8절. 없으면 긴 세션의 기록 전체가 매 호출 OPA 입력에 실려 결국 DECISION_TIMEOUT이 된다
        self.max_records_per_session = max_records_per_session
        self.available = True   # 테스트에서 조회 실패를 흉내 낼 때 False

    def lookup(self, session_id: str | None) -> dict[str, Any]:
        if not self.available:
            return {"status": "LOOKUP_FAILED", "records": []}
        records = list(self._by_session.get(session_id, [])) if session_id else []
        return {"status": "AVAILABLE", "records": records}

    def record(self, session_id: str | None, pei: dict[str, Any], response: dict[str, Any]) -> None:
        if not session_id or response.get("decision") is None:
            return
        records = self._by_session.setdefault(session_id, [])
        self._by_session.move_to_end(session_id)
        while len(self._by_session) > self.max_sessions:
            self._by_session.popitem(last=False)
        records.append({
            "tool": {"mcp_server_id": pei["tool"]["mcp_server_id"],
                     "tool_name": pei["tool"]["tool_name"]},
            "trajectory_index": pei.get("trajectory_index"),
            "resource_ids": [r.get("value") for r in observed_values(pei, "actual_resource_identity")],
            "destinations": observed_values(pei, "destination"),
            # TRJ-070 "같은 데이터를 다른 목적지로" 비교용 (ADR-042): 싣고 간 보유 ID, 재등장 값의 출처 호출 index
            "carried_ids": provenance_values(pei, "CARRIES"),
            "recurrence_sources": sorted({r["from_index"] for r in provenance_values(pei, "recurrences")
                                          if isinstance(r, dict) and isinstance(r.get("from_index"), int)}),
            "decision": response["decision"],
            "policy_version": (response.get("policy") or {}).get("policy_version"),
        })
        del records[:-self.max_records_per_session]   # 오래된 기록부터 버림 (TRJ-070은 최근 차단만 본다)
