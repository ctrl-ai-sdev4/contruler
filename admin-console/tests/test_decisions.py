"""Decisions 목록 조건 (설계 6.3절 + 11-04 결정)."""

from __future__ import annotations

from datetime import datetime, timedelta

from factory import deny, escalate, row, unknown

from console import store


def ids(page) -> list[str]:
    return sorted(r["decision_id"] for r in page["items"])


def test_rule_filter_keeps_only_that_rule(rows):
    rows += [a := deny(), b := deny(), escalate()]
    page = store.list_decisions("today", rule_id="AUTH-HB-050")
    assert ids(page) == sorted([a["decision_id"], b["decision_id"]])
    assert (page["counts"]["DENY"], page["counts"]["ESCALATE"]) == (2, 0)   # 칩 숫자도 규칙 기준


def test_rule_options_are_rules_seen_in_period(rows):
    rows += [deny(), deny(), escalate(), row(), deny(days_ago=40)]   # 허용(규칙 없음)·기간 밖은 빠짐
    rows += [row("DENY", reason_code="TOOL_DENYLISTED", rule_id="AUTH-HB-010", days_ago=40)]
    assert store.list_decisions("today")["rule_ids"] == ["AUTH-HB-050", "TRJ-010"]


def test_system_error_checkbox(rows):
    rows += [err := deny(fail_closed=True), deny(), escalate()]
    assert ids(store.list_decisions("today", fail_closed=True)) == [err["decision_id"]]
    assert len(store.list_decisions("today", fail_closed=None)["items"]) == 3   # 체크 안 함 = 조건 없음


def test_unknown_checkbox(rows):
    rows += [u := unknown(), escalate(), deny()]
    assert ids(store.list_decisions("today", has_unknown=True)) == [u["decision_id"]]


def test_both_checkboxes_are_and(rows):
    rows += [unknown(), deny(fail_closed=True)]
    assert store.list_decisions("today", fail_closed=True, has_unknown=True)["items"] == []


def test_stopped_chip_is_deny_and_escalate(rows):
    rows += [d := deny(), e := escalate(), row("TRANSFORM"), row()]
    page = store.list_decisions("today", decision="stopped")
    assert ids(page) == sorted([d["decision_id"], e["decision_id"]])
    assert page["counts"]["stopped"] == 2


def test_trend_today_has_every_hour_until_now(rows):
    rows += [deny(), escalate(), row()]   # 셋 다 0시대
    trend = store.decision_trend("today")
    now = datetime.now(store.KST)
    assert [t["t"] for t in trend] == [f"{h:02d}시" for h in range(now.hour + 1)]   # 빈 시간도 0으로
    assert (trend[0]["deny"], trend[0]["escalate"]) == (1, 1)
    assert sum(t["deny"] + t["escalate"] for t in trend[1:]) == 0


def test_trend_24h_is_in_time_order_across_midnight(rows):
    trend = store.decision_trend("24h")
    now = datetime.now(store.KST)
    assert len(trend) == 25 and trend[-1]["t"] == f"{now.hour:02d}시"   # 글자 정렬이면 00시가 맨 앞으로 감


def test_trend_7d_has_every_day(rows):
    rows += [deny(days_ago=3)]
    trend = store.decision_trend("7d")
    today = datetime.now(store.KST).date()
    assert [t["t"] for t in trend] == [(today - timedelta(days=n)).strftime("%m/%d") for n in range(7, -1, -1)]
    assert sum(t["deny"] for t in trend) == 1


def test_all_chip_counts_every_decision(rows):
    rows += [deny(), escalate(), row(), row("TRANSFORM")]
    page = store.list_decisions("today", decision=None)   # 전체 = decision 조건 없음
    assert page["counts"]["all"] == 4 and len(page["items"]) == 4
