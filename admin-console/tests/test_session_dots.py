"""세션 목록 판정 점 (11-26 목업): 세션마다 호출 순서대로 판정 색 점 한 줄. 판정 없는 호출은 회색 점."""

import re
from datetime import timedelta

from factory import deny, escalate, row
from test_app import client, login  # noqa: F401  (client는 fixture)

from console import store


def item(client):
    page = client.get("/sessions?flag=all").text
    return re.search(r'<a class="ss-item[\s\S]*?</a>', page).group(0)


def test_dots_follow_call_order(client, rows):
    login(client)
    for i, c in enumerate([row(), escalate(), deny(), row()]):
        rows.append({**c, "session_id": "s-a", "trajectory_index": i})
    dots = re.search(r'<span class="ss-dots"[^>]*>([\s\S]*?)</span>', item(client)).group(1)
    assert re.findall(r'<i class="d-(\w+)"></i>', dots) == ["ALLOW", "ESCALATE", "DENY", "ALLOW"]


def test_undecided_call_is_gray_dot_in_time_order(monkeypatch):
    rows = [{**row(), "session_id": "s-a", "trajectory_index": 0}, {**deny(), "session_id": "s-a", "trajectory_index": 1}]
    s = store._session(store._clean(rows))
    gap = {"received_at": rows[0]["decided_at"] + timedelta(milliseconds=1), "session_id": "s-a", "session_ref": "s-a", "tool_name": "x"}
    store._add_undecided(s, [gap])
    assert s["dots"] == ["ALLOW", None, "DENY"]
    assert store._undecided_session([gap])["dots"] == [None]


def test_long_session_shows_30_dots_and_rest_count(client, rows):
    login(client)
    rows.extend({**row(), "session_id": "s-a", "trajectory_index": i} for i in range(45))
    it = item(client)
    assert len(re.findall(r'<i class="d-', it)) == 30 and "+15" in it
