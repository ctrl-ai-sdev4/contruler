"""세션별 Decision 기록 (TRJ-070 입력 ctx.decision_history).

프로토타입: 메모리 저장. 운영에서는 Decision Audit 저장소로 바꾼다 (입력 명세 6.1).
기록하는 것은 비교 키(Tool, 자원 ID, 목적지)와 Decision뿐이다. 원문 인자는 남기지 않는다.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any


class DecisionHistory:
    def __init__(self) -> None:
        self._by_session: dict[str, list[dict[str, Any]]] = defaultdict(list)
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

        self._by_session[session_id].append({
            "tool": {"mcp_server_id": pei["tool"]["mcp_server_id"],
                     "tool_name": pei["tool"]["tool_name"]},
            "resource_ids": [r.get("value") for r in values("actual_resource_identity")],
            "destinations": values("destination"),
            "decision": response["decision"],
            "policy_version": (response.get("policy") or {}).get("policy_version"),
        })
