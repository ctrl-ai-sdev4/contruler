"""Overview 요약 카드 가운데 칸: 판정 범위 (에이전트 세션 · 직원 · 회사 밖 목적지). 11-12 "비어 보임" 피드백."""

import re

from factory import deny, row
from test_app import client, login  # noqa: F401  (client는 fixture)

from console import store


def test_scope_counts_distinct_sessions_tools_and_outside_destinations(rows):
    rows += [row(session_id="s-a", tool_name="send_gmail_message", domains=["a.test"], classes=["EXTERNAL"]),
             row(session_id="s-a", tool_name="send_gmail_message", domains=["A.test"], classes=["EXTERNAL"]),   # 대소문자만 다름
             deny(session_id="s-b", tool_name="manage_drive_access", domains=["b.test"], classes=["UNKNOWN"]),
             row(session_id="s-b", tool_name="search_drive_files"),                                             # 목적지 없음
             row(session_id="s-c", tool_name="send_gmail_message", domains=["corp.test"], classes=["INTERNAL"]),  # 사내는 빠짐
             row(session_id="s-old", tool_name="other_tool", domains=["old.test"], classes=["EXTERNAL"], days_ago=3)]  # 기간 밖
    assert store.overview("today")["scope"] == {"sessions": 3, "tools": 3, "profiles": 0, "outside": 2}


def test_overview_shows_scope_between_lead_and_proof(client):
    login(client)
    page = client.get("/?range=7d").text
    side = page[page.index('class="ov-facts"'):page.index("ov-kpis")]
    names = ["에이전트 세션", "직원", "회사 밖 목적지"]
    assert [side.index(n) for n in names] == sorted(side.index(n) for n in names)
    assert side.count('class="cell"') == 3   # 11-27: 신뢰 지표 3칸은 뺌 (정책 버전은 머리줄, 시스템 오류는 차단 카드에 있음)
    for gone in ("판정 근거 남김", "정책 버전 추적", "시스템 오류로 막은 호출"):
        assert gone not in side
    s = store.overview("7d")["scope"]
    for n, unit in ((s["sessions"], "개"), (s["outside"], "곳")):
        assert re.search(rf"<b>{n:,}{unit}</b>", side)
    assert 'href="/sessions?range=7d"' in side and 'href="/decisions/flow?range=7d"' in side   # 숫자에서 근거로


def test_scope_shows_dash_without_decisions(client, rows):
    login(client)
    page = client.get("/").text
    side = page[page.index('class="ov-facts"'):page.index("ov-kpis")]
    for n in ("에이전트 세션", "직원", "회사 밖 목적지"):
        assert re.search(rf"<span>{n}</span><b>—</b>", side)
