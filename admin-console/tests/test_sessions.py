"""Sessions 목록·상세 (설계 6.5·10·16절 + 11-04 결정)."""

from __future__ import annotations

from factory import deny, row

from console import store


def session(*tools, sid="s"):
    return [row(session_id=sid, trajectory_index=i, tool_name=t) for i, t in enumerate(tools)]


def test_path_groups_consecutive_same_tool(rows):
    rows += session("search", "send", "send", "send", "search")
    path = store.list_sessions("today", flag="all")["items"][0]["path"]
    assert path == [("search", 1), ("send", 3), ("search", 1)]   # 떨어진 같은 도구는 묶지 않음


def test_timeline_step_has_short_reason(rows):
    rows += [row(session_id="s", trajectory_index=0), deny(session_id="s", trajectory_index=1)]
    steps = store.get_session("s")["steps"]
    assert [s["reason_name"] for s in steps][1] == "보내면 안 되는 곳으로 발송"
