"""ISSUE-06 (11-23): 같은 "7일"이 화면마다 다른 기간이라 이름으로 구분한다.
판정 목록·세션·개요 = 지금부터 7×24시간, 보고서 = 오늘 포함 달력 7일(날짜로 표시)."""
from datetime import datetime, timedelta

from console import store
from test_app import client, login  # noqa: F401  (client는 fixture)


def test_rolling_periods_say_they_count_back_from_now(client):
    login(client)
    assert "최근 7일(지금부터 7×24시간)" in client.get("/decisions?range=7d").text
    assert "최근 30일(지금부터 30×24시간)" in client.get("/sessions?range=30d").text
    assert "최근 7일(지금부터 7×24시간)" in client.get("/?range=7d").text


def test_report_period_shows_calendar_dates(client):
    login(client)
    today = datetime.now(store.KST).date()
    dates = f"{today - timedelta(days=6):%m/%d} – {today:%m/%d} · 7일"
    page = client.get("/reports?range=7d").text
    assert f"<dt>기간</dt><dd>{dates}</dd>" in page
    assert "최근 7일" not in page
