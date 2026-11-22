"""판정 행 모양: EV의 확인된 행동 읽기."""

from __future__ import annotations

from types import SimpleNamespace

from console.projection import action_names, normalize

# ---------- 1. 확인된 행동 ----------


def test_action_names_take_category_from_ev_objects():
    assert action_names([{"category": "DELETE", "types": ["TRASH"]}]) == ["DELETE"]
    assert action_names([{"category": "UPDATE", "types": ["TAG"]}, {"category": "UPDATE", "types": ["MOVE"]},
                         {"category": "DELETE"}]) == ["UPDATE", "DELETE"]   # 같은 행동은 한 번
    assert action_names(["DELETE"]) == ["DELETE"]     # 예전 형태 (문자열 목록)
    assert action_names("DELETE") == ["DELETE"]
    assert action_names(None) == []
    assert action_names([{"types": ["TRASH"]}, {"category": 3}, 7]) == []   # 행동 이름 없음 = 모름


def test_projection_keeps_observed_action():
    f = lambda name, value, state="OBSERVED": {"field": name, "value": value, "state": state}  # noqa: E731
    record = SimpleNamespace(
        evaluation_id="e", session_id="s", call_id="c", tool_name="t", tool_origin="o", mcp_server_id=None,
        profile_ref=None, d1_context={}, request={},
        pei={"fields": [f("observed.actual_action", [{"category": "DELETE", "types": ["TRASH"]}]),
                        f("schema.static_action", [{"category": "DELETE"}, {"category": "UPDATE"}], "ASSERTED")]})
    result = {"decision": "ALLOW", "decision_id": "d", "decided_at": "2026-11-22T00:00:00Z", "policy_version": "p",
              "evaluation_id": "e", "session_id": "s", "call_id": "c"}
    summary = normalize(record, result, {"company_id": "c", "user_id": "u", "device_id": "d"})["summary"]
    assert summary["actions"] == ["DELETE"]
    assert summary["action_candidates"] == ["DELETE", "UPDATE"]
