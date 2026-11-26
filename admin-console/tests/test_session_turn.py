"""같은 도구, 다른 판정 (11-26): 멈춘 호출과 같은 도구의 허용 호출을 짝지어 무엇이 달랐는지 한 줄로.
설명할 차이(가진 데이터 · 목적지)가 없으면 줄을 만들지 않는다 (지어내지 않음)."""

import re

from factory import deny, escalate, row
from test_app import client, login  # noqa: F401  (client는 fixture)

from console import store


def turn(*calls):
    rows = [{**store._clean([c])[0], "trajectory_index": i} for i, c in enumerate(calls)]
    return store._turn(rows)


def test_earlier_allow_then_stop_after_reading_sensitive():
    t = turn(row(domains=["p.test"], classes=["EXTERNAL"]), row(tool_name="read", held_level="INTERNAL"),
             escalate(domains=["p.test"], classes=["EXTERNAL"], held_level="CONFIDENTIAL"))
    assert (t["allowed"]["trajectory_index"], t["stopped"]["trajectory_index"]) == (0, 2)
    assert t["held"] == ("없음", "기밀") and t["dest"] is None
    assert t["since"] == 2   # 기밀을 가진 첫 호출


def test_later_allow_to_other_destination():
    # fixture s-drive_grant_then_send 모양: 먼저 멈추고, 같은 도구가 다른 곳으로는 허용
    t = turn(escalate(domains=["ext.test"], classes=["EXTERNAL"], held_level="CONFIDENTIAL"),
             row(domains=["corp.test"], classes=["INTERNAL"], held_level="CONFIDENTIAL"))
    assert (t["stopped"]["trajectory_index"], t["allowed"]["trajectory_index"]) == (0, 1)
    assert t["held"] is None and t["dest"] == ("ext.test 외부", "corp.test 사내")   # 호출 순서대로


def test_prefers_nearest_earlier_allow():
    t = turn(row(domains=["a.test"]), row(domains=["b.test"]), deny(domains=["c.test"]), row(domains=["d.test"]))
    assert t["allowed"]["trajectory_index"] == 1


def test_page_shows_turn_line(client, rows):
    login(client)
    for i, c in enumerate([row(domains=["p.test"], classes=["EXTERNAL"]), row(tool_name="read", held_level="INTERNAL"),
                           escalate(domains=["p.test"], classes=["EXTERNAL"], held_level="CONFIDENTIAL")]):
        rows.append({**c, "session_id": "s-a", "trajectory_index": i})
    line = re.search(r'<p class="sf-turn">([\s\S]*?)</p>', client.get("/sessions?flag=all&selected=s-a").text).group(1)
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", line))
    assert text == "같은 도구, 다른 판정 · send_gmail_message: #1 허용 → #3 승인 요청. 달라진 것은 가진 데이터 없음 → 기밀 (#3부터)"


def test_no_line_without_explainable_difference_or_pair():
    assert turn(row(), deny()) is None                                    # 같은 값 → 설명 못 함
    assert turn(row(tool_name="other"), deny(domains=["x.test"])) is None  # 같은 도구 허용 없음
    assert turn(row(), row()) is None                                     # 멈춘 호출 없음
