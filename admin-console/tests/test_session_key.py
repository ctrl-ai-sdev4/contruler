"""세션 구분 = store._session_key (11-13, main과 같은 방식). 실제 Runtime 기록은 직원이 달라도 세션 ID가 같을 수 있어
회사·직원·기기·세션을 묶은 session_ref로 구분한다. 화면에 보이는 이름은 session_id 그대로.
파일 모드(session_ref 없음)는 구분 키 = session_id라 주소·동작이 그대로다."""

import re

from console import review, store
from factory import row
from test_app import client, login  # noqa: F401  (client는 fixture)


def two_people_same_session_id():
    """같은 세션 ID 's-1'을 직원 둘이 각자 씀 → 다른 세션."""
    a = [row("ESCALATE", session_id="s-1", session_ref="sr-a", user_id="emp-001", tool_name="t") for _ in range(2)]
    b = [row("DENY", session_id="s-1", session_ref="sr-b", user_id="emp-002", tool_name="t")]
    return a, b


def test_key_is_session_ref_or_session_id():
    got = store._clean([{"session_id": "s-1", "session_ref": "sr-a"}, {"session_id": "s-2"}])
    assert [store._session_key(r) for r in got] == ["sr-a", "s-2"]
    assert [r["session_id"] for r in got] == ["s-1", "s-2"]          # 보이는 이름은 그대로


def test_same_session_id_different_people_are_two_sessions(rows):
    a, b = two_people_same_session_id()
    rows.extend(a + b)
    sessions = store.list_sessions("today", flag="all")["items"]
    assert sorted(s["session_ref"] for s in sessions) == ["sr-a", "sr-b"]
    assert {s["session_id"] for s in sessions} == {"s-1"}
    assert len(store.get_session("sr-a")["rows"]) == 2 and len(store.get_session("sr-b")["rows"]) == 1


def test_decision_session_filter_uses_key(rows):
    a, b = two_people_same_session_id()
    rows.extend(a + b)
    got = store.list_decisions("today", decision=None, session_id="sr-b", n=50)
    assert [r["decision_id"] for r in got["items"]] == [b[0]["decision_id"]]
    assert got["session_name"] == "s-1"                             # 조건 칩에 보일 이름


def test_repeats_do_not_merge_across_people(rows):
    a, b = two_people_same_session_id()
    b = [{**b[0], "decision": "ESCALATE"}]                           # 도구·사유·세션 ID까지 같게
    rows.extend(a + b)
    grouped = review.group_repeats(store.list_decisions("today", decision=None, n=50)["items"])
    assert sorted(g["repeat"] for g in grouped) == [1, 2]


def test_pages_link_by_key_and_show_name(client, rows):
    login(client)
    a, b = two_people_same_session_id()
    rows.extend(a + b)
    page = client.get("/sessions?flag=all&selected=sr-b").text
    assert 'href="/sessions/sr-b.json"' in page
    assert re.search(r'<h2 class="ss-hid">s-1</h2>', page)          # 머리에는 해시가 아니라 세션 ID
    dec = client.get("/decisions?decision=&session_id=sr-b").text
    assert re.search(r'세션 <b>s-1</b>', dec) and "selected=sr-b" in dec
