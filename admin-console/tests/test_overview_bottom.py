"""Overview 아래 카드를 목업 최종안처럼 (11-27): 정책 근거별 판정 (규칙마다 걸린 직원) · 세션 상태 (확인 필요 · 기다리는 중 · 끝남).
'지금 확인할 것'은 기밀 반출 카드에 응답 대기, 반복 시도는 직원 둘까지. 따로 있던 응답 대기 줄은 세션 상태로 옮김."""

import html
import re

from console import store
from factory import deny, escalate, row
from test_app import client, login  # noqa: F401  (client는 fixture)
from test_check_kinds import OUT, retry


def words(page):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(page)))


def test_reasons_carry_employees_most_first(rows):
    rows += [deny(user_id="emp-2"), deny(user_id="emp-1"), deny(user_id="emp-1"), deny(), escalate(user_id="emp-3")]
    got = store.overview("today")
    assert got["reasons_deny"][0]["users"] == ["emp-1", "emp-2"] and got["reasons_escalate"][0]["users"] == ["emp-3"]


def sessions():
    return [deny(session_id="s-check", execution="EXECUTED"),                                   # 통제 밖 실행 → 확인 필요
            row(session_id="s-ans", execution="EXECUTED", trajectory_index=0), escalate(session_id="s-ans", execution=None, trajectory_index=1),
            row(session_id="s-rev", execution="EXECUTED", trajectory_index=0), row("TRANSFORM", session_id="s-rev", execution="NOT_EXECUTED", trajectory_index=1),
            row(session_id="s-rep", execution=None),
            escalate(session_id="s-stop", execution="NOT_EXECUTED", user_decision="DENY"),
            row(session_id="s-ok", execution="EXECUTED")]


def test_session_state_comes_from_last_call(rows):
    rows += sessions()
    assert store.overview("today")["session_states"] == {
        "total": 6, "check": 1, "waiting": {"answer": 1, "revise": 1, "report": 1}, "done": {"ok": 1, "user_stop": 1}, "unknown": 0}


def test_session_state_without_execution_records_says_unknown(rows):
    rows += [row(session_id="s-1"), row(session_id="s-2", trajectory_index=0), row("TRANSFORM", session_id="s-2", trajectory_index=1)]
    got = store.overview("today")["session_states"]
    assert (got["unknown"], got["waiting"]["revise"], got["done"]) == (1, 1, {"ok": 0, "user_stop": 0})   # '완료'라고 하지 않음


def test_bottom_cards_replace_old_ones(client, rows):
    login(client)
    rows += sessions() + [deny(user_id="emp-7", execution="NOT_EXECUTED")]
    page = words(client.get("/").text)
    assert "정책 근거별 판정" in page and "세션 상태" in page
    for old in ("많이 멈춘 이유", "멈춘 호출이 가진 데이터", "wait-line", "사용자 응답 기록이 없는 승인 요청"):
        assert old not in page and old not in client.get("/").text
    assert "AUTH-HB-050 · emp-7" in page and "잡은 방식 · 단일 호출 검사(AUTH)" in page
    assert "세션 7개 중 1개 는 확인이 필요하고, 3개 는 아직 기다리는 중이에요" in page
    assert "사용자 응답 대기 1 · 수정 요청 대기 1 (추정) · 결과 보고 대기 1" in page and "완료 2 · 사용자가 거부 1" in page


def test_check_cards_extra_lines(client, rows):
    login(client)
    rows += [escalate(execution=None, session_id="s-w", **OUT), row(execution="EXECUTED", user_id="emp-8", session_id="s-x", **OUT)]
    a = retry(3, user_id="emp-1", session_id="s-a")
    b = retry(5, user_id="emp-2", session_id="s-b")
    rows += a + b
    page = words(client.get("/").text)
    assert "emp-8 · #2 send_gmail_message" in page and "· 응답 대기 1건" in page              # 기밀 반출 카드 안
    assert "emp-2 · send_gmail_message · 다시 시도 5번 · emp-1 · 3번" in page                    # 반복 시도는 직원 둘까지
    assert "위 직원 카드의 확인 필요와 같은 합계" in page


def test_policy_donut_hover_card_says_who_and_where(client, rows):
    # 11-27: 조각·범례에 올리면 걸린 직원(많은 순, 건수) · 세션 수 · 최근 시각 · 주로 쓴 도구 (tip.js 카드)
    login(client)
    rows += ([deny(user_id="emp-1", session_id="s-1", tool_name="send_gmail_message") for _ in range(3)]
             + [deny(user_id="emp-2", session_id="s-2", tool_name="send_gmail_message"),
                deny(user_id="emp-3", session_id="s-3", tool_name="terminal"), deny(user_id="emp-4", session_id="s-4")])
    got = store.overview("today")["reasons_deny"][0]
    assert (got["user_counts"][:2], got["sessions"], got["tool"]) == ([("emp-1", 3), ("emp-2", 1)], 4, "send_gmail_message")
    page = html.unescape(client.get("/").text)
    card = page[page.index("<h2>정책 근거별 판정</h2>"):page.index("<h2>세션 상태</h2>")]
    last = got["last"].astimezone(store.KST).strftime("%H:%M")
    hint = f"AUTH-HB-050|직원 4명: emp-1 3건 · emp-2 1건 · emp-3 1건 외 1명|세션 4개 · 최근 {last} · 주로 send_gmail_message|누르면 이 사유의 판정 목록"
    assert card.count(f'data-hint="{hint}"') == 1 and 'data-tip="보내면 안 되는 곳으로 발송 · 6건 (100%)"' in card
    assert "data-tipbox" in card and 'class="ui-tip"' in card and card.count('data-i="0"') == 2   # 조각 1 + 범례 1
