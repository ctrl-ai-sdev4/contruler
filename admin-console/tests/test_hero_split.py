"""Overview 한 줄 요약 (11-27 목업 최종안 1단계): 멈춘 호출의 결말은 숫자 칸으로, 기밀 반출 시도는 결말까지,
판정 범위 가운데 칸은 도구 대신 Profile(직원 식별값) 수."""

import re

from factory import deny, escalate, row
from test_app import client, login  # noqa: F401  (client는 fixture)

from console import store

OUT = dict(domains=["gmail.com"], classes=["EXTERNAL"], held_level="CONFIDENTIAL")


def words(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def outbound():
    return [escalate(execution="EXECUTED", user_decision="ALLOW", **OUT),       # 승인 뒤 실제로 나감
            deny(execution="NOT_EXECUTED", **OUT),                               # 차단
            escalate(execution="NOT_EXECUTED", user_decision="DENY", **OUT),     # 사용자 거부
            escalate(execution="NOT_EXECUTED", **OUT), escalate(execution=None, **OUT),   # 응답 대기
            escalate(execution="EXECUTED", user_decision="ALLOW")]               # 기밀·외부 아님 → 세지 않음


def test_sensitive_outbound_counts_how_each_ended(rows):
    rows += outbound()
    got = store.overview("today")["sensitive_outbound"]
    assert got == {"deny": 1, "escalate": 4, "total": 5, "sent": 1, "refused": 1, "waiting": 2}


def test_hero_shows_outcome_cells_and_outbound_line(client, rows):
    login(client)
    rows += outbound()
    page = client.get("/").text
    cells = re.findall(r"<div><dt>([^<]+)</dt><dd>([^<]+)</dd></div>", page[page.index('class="ov-split"'):page.index("ov-facts")])
    assert cells == [("실행 안 됨", "3"), ("승인 후 실행", "2"), ("결과 모름", "1")]   # 0건인 결말은 칸을 만들지 않음
    assert "그중 1건 은 승인 뒤 실제로 나감 · 차단 1 · 거부 1 · 응답 대기 2" in words(page)


def test_hero_in_file_mode_keeps_plain_sentence(client, rows):
    login(client)
    rows += [escalate(**OUT), deny(**OUT)]   # 실행 기록 없음
    page = client.get("/").text
    assert 'class="ov-split"' not in page and "실제로 나감" not in page
    assert "(차단 1 · 승인 요청 1)" in words(page)


def test_scope_counts_profiles(client, rows):
    login(client)
    rows += [row(user_id="emp-001", session_id="s-1"), row(user_id="emp-001", session_id="s-2"), row(user_id="emp-002")]
    assert store.overview("today")["scope"]["profiles"] == 2
    assert re.search(r"<span>Profile</span><b>2개</b>", client.get("/").text)


def test_scope_profile_is_dash_without_user_ids(client, rows):
    login(client)
    rows += [row(), row()]   # 파일 모드: 직원 값 없음
    assert re.search(r"<span>Profile</span><b>—</b>", client.get("/").text)
