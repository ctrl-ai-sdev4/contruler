"""ISSUE-17·19·R2 (TC-084·087): '멈춘 판정'을 실제 실행 결과로 나눠 말한다. 승인 후 실행은 '실행 전에 멈춤'이 아니다."""

from __future__ import annotations

import re

from factory import deny, escalate, row
from test_app import client, login  # noqa: F401  (client = fixture)

from console import store


def words(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def c52940_like():
    """AWS 세션 c52940 모양: 외부 발송 승인 요청 → 사용자 승인 → 실행."""
    s = "s-c52940"
    return [row("ALLOW", session_id=s, trajectory_index=0, execution="EXECUTED", tool_name="notion-fetch"),
            escalate(session_id=s, trajectory_index=1, execution="EXECUTED", user_decision="ALLOW",
                     domains=["gmail.com"], classes=["EXTERNAL"], held_level="CONFIDENTIAL")]


def test_split_counts_each_outcome(rows):
    rows += [escalate(execution="NOT_EXECUTED"), escalate(execution="NOT_EXECUTED", user_decision="DENY"),
             escalate(execution="EXECUTED", user_decision="ALLOW"), escalate(execution="EXECUTED"),
             deny(execution="EXECUTED"), deny(execution="NOT_EXECUTED"), escalate(execution=None),
             row("ALLOW", execution="EXECUTED")]
    got = store.overview("today")["stop_split"]
    assert got == {"not_run": 3, "approved_run": 1, "unapproved_run": 1, "denied_run": 1, "unknown": 1}


def test_split_is_none_without_execution_records(rows):
    rows += [escalate(), deny()]          # 파일 모드: 실행 기록 없음 → 예전 문장 그대로
    assert store.overview("today")["stop_split"] is None


def test_session_summary_does_not_call_approved_run_stopped(client, rows):
    login(client)
    rows += c52940_like()
    text = words(client.get("/sessions?flag=all&selected=s-c52940").text)
    assert "외부(gmail.com)로 1번" in text
    assert "실행 전에 멈췄어요" not in text and "승인 후 실행 1" in text


def test_overview_lead_names_outcomes(client, rows):
    login(client)
    rows += [escalate(execution="NOT_EXECUTED"), escalate(execution="EXECUTED", user_decision="ALLOW"),
             escalate(execution="EXECUTED")]
    text = words(client.get("/").text)
    assert re.search(r"3건 ?을 멈춰 확인했어요", text) and "실행 전에 멈췄어요" not in text
    assert "실행 안 됨 1 승인 후 실행 1 승인 기록 없이 실행 1" in text   # 숫자 칸 (11-27)


def test_report_sensitive_line_is_not_green_when_approved_and_sent(client, rows):
    login(client)
    rows += c52940_like()
    page = client.get("/reports?range=7d").text
    text = words(page)
    assert "허용된 건 없습니다" not in text
    assert "판정 허용 0건 · 사용자 승인 후 실행 1건" in text
    assert "승인 후 실행 1" in text


def test_detail_wording_differs_for_deny_and_escalate(client, rows):
    from test_execution import detail_line
    login(client)
    d, e, ok = deny(execution="EXECUTED"), escalate(execution="EXECUTED"), escalate(execution="EXECUTED", user_decision="ALLOW")
    rows += [d, e, ok]
    assert detail_line(client, d) == "실행됨 차단됐는데 실행 기록이 있음"
    assert detail_line(client, e) == "실행됨 승인 기록 없이 실행됨"
    assert detail_line(client, ok) == "실행됨"
