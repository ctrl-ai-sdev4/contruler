"""R4 (11-22): 판정 목록·세션에서 시각까지 골라 보기.

기간 "YYYY-MM-DDTHH:MM~YYYY-MM-DDTHH:MM" (KST). [시작, 끝) — 끝 시각은 포함 안 함.
날짜만 쓴 기간("시작일~끝일", 끝일 포함)은 그대로. 보고서는 날짜 단위 그대로 (시각 기간 안 받음).
"""

from __future__ import annotations

from datetime import datetime, timedelta

from console import store
from factory import row
from test_app import client, login  # noqa: F401  (client = fixture)

KST = store.KST
DAY = (datetime.now(KST) - timedelta(days=1)).date()   # 어제 (미래 시각 거절에 안 걸리게)
A = datetime(DAY.year, DAY.month, DAY.day, 1, 3, tzinfo=KST)
B = datetime(DAY.year, DAY.month, DAY.day, 1, 10, tzinfo=KST)
PERIOD = f"{DAY}T01:03~{DAY}T01:10"


def test_parse_and_bounds():
    assert store._moment(PERIOD) == (A, B)
    assert store.bounds(PERIOD) == (A, B)
    for bad in (f"{DAY}~{DAY}", f"{DAY}T01:03", f"{DAY}T25:00~{DAY}T01:10", "7d"):
        assert store._moment(bad) is None, bad


def test_date_only_range_is_unchanged():
    start, end = store.bounds(f"{DAY}~{DAY}")
    assert (start, end) == (datetime(DAY.year, DAY.month, DAY.day, tzinfo=KST),
                            datetime(DAY.year, DAY.month, DAY.day, tzinfo=KST) + timedelta(days=1))


def test_moment_range_checks():
    assert store.moment_range(PERIOD)
    assert not store.moment_range(f"{DAY}T01:10~{DAY}T01:03")            # 뒤집힘
    assert not store.moment_range(f"{DAY}T01:03~{DAY}T01:03")            # 빈 구간
    tomorrow = DAY + timedelta(days=2)
    assert not store.moment_range(f"{DAY}T01:03~{tomorrow}T01:10")       # 미래
    old = DAY - timedelta(days=400)
    assert not store.moment_range(f"{old}T01:03~{DAY}T01:10")            # 1년 넘음


def test_boundary_rows(rows):
    at = {"before": A - timedelta(seconds=1), "start": A, "inside": B - timedelta(seconds=1), "end": B}
    rows.extend(row("DENY", reason_code="X", rule_id="AUTH-HB-050", decided_at=t, decision_id=f"dec-{k}") for k, t in at.items())
    got = {r["decision_id"] for r in store.list_decisions(PERIOD, decision="stopped")["items"]}
    assert got == {"dec-start", "dec-inside"}


def test_pages_take_from_to_and_show_form(client, rows):
    login(client)
    for path in ("/decisions", "/sessions"):
        page = client.get(f"{path}?from={DAY}T01:03&to={DAY}T01:10").text
        assert 'type="datetime-local" form="filters" name="from"' in page, path
        assert f'value="{DAY}T01:03"' in page and f'value="{DAY}T01:10"' in page, path
        assert f"{DAY:%m/%d} 01:03 – 01:10" in page, path
    assert 'type="datetime-local"' not in client.get("/?range=today").text


def test_bad_moment_is_400_and_reports_stay_date_only(client):
    login(client)
    assert client.get(f"/decisions?from={DAY}T01:10&to={DAY}T01:03").status_code == 400
    assert client.get(f"/reports?range={PERIOD}").status_code == 400
