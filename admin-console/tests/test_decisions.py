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


# ---------- 11-06 Decisions v3: 검색 · 목적지 분류 · 기밀 이상만 · 규칙 집계 · 같은 패턴 ----------

def test_search_matches_session_destination_or_target(rows):
    # 검색 1칸 = 세션 ID · 목적지 · 대상 ID 중 하나라도 들어 있으면 (부분 일치, 대소문자 무시)
    rows += [a := deny(session_id="ses_7f3a"), b := deny(domains=["Rival-Medical.test"]),
             c := deny(target_ids=["msg-ref-101"]), deny()]
    assert ids(store.list_decisions("today", q="7f3a")) == [a["decision_id"]]
    assert ids(store.list_decisions("today", q="rival-medical")) == [b["decision_id"]]
    assert ids(store.list_decisions("today", q="ref-101")) == [c["decision_id"]]
    assert store.list_decisions("today", q="ref-101")["counts"]["all"] == 1   # 칩 숫자도 검색 기준


def test_destination_class_filter_and_options(rows):
    rows += [a := deny(domains=["x.test"], classes=["EXTERNAL"]), deny(domains=["in.test"], classes=["INTERNAL"]),
             deny(), deny(classes=["UNKNOWN"], days_ago=40)]
    page = store.list_decisions("today", dest_class="EXTERNAL")
    assert ids(page) == [a["decision_id"]]
    assert page["dest_classes"] == ["EXTERNAL", "INTERNAL"]   # 기간 안 기록에 있는 분류만


def test_sensitive_only_keeps_confidential_and_above(rows):
    rows += [a := deny(held_level="CONFIDENTIAL"), deny(held_level="INTERNAL"), deny(),
             deny(held_unknown=True)]   # 등급 모름은 '기밀 이상'으로 치지 않음
    assert ids(store.list_decisions("today", sensitive=True)) == [a["decision_id"]]


def test_detail_counts_checked_rules(rows):
    # 함께 검사한 규칙 = rule_results 전부. 걸림(MATCH) · 판단 불가(INDETERMINATE) · 통과(NOT_MATCH), 막대 순서도 그 순
    rr = {"AUTH-HB-050": {"status": "MATCH"}, "TRJ-010": {"status": "MATCH"}, "INV-020": {"status": "INDETERMINATE"},
          "AUTH-HB-010": {"status": "NOT_MATCH"}, "AUTH-HB-030": {"status": "NOT_MATCH"}}
    rows += [d := deny(rule_results=rr)]
    c = store.get_decision(d["decision_id"])["checked"]
    assert (c["total"], c["match"], c["indeterminate"], c["pass"]) == (5, 2, 1, 2)
    assert [s for _, s in c["bar"]] == ["MATCH", "MATCH", "INDETERMINATE", "NOT_MATCH", "NOT_MATCH"]
    assert c["bar"][0][0] == "AUTH-HB-050"   # 결정한 규칙이 맨 앞


def test_patterns_count_stopped_by_session_destination_rule(rows):
    rows += [d := deny(session_id="s1", domains=["evil.test"], classes=["EXTERNAL"]),
             deny(session_id="s1"), escalate(session_id="s1"), row(session_id="s1"),   # 허용은 안 셈
             deny(domains=["evil.test"]), escalate(domains=["Evil.test"]),
             deny(session_id="s1", days_ago=40)]   # 기간 밖
    p = store.patterns(d["decision_id"], "today")
    assert [(x["kind"], x["value"], x["count"]) for x in p] == [
        ("session", "s1", 3), ("destination", "evil.test", 3), ("rule", "AUTH-HB-050", 3)]


def test_patterns_use_tool_without_destination_and_skip_missing_rule(rows):
    rows += [d := row("DENY", reason_code="INTERNAL_ERROR", fail_closed=True, tool_name="manage_drive_access"),
             deny(tool_name="manage_drive_access")]
    p = store.patterns(d["decision_id"], "today")
    assert [(x["kind"], x["count"]) for x in p] == [("session", 1), ("tool", 2)]   # 규칙 없음 → 규칙 칸 빼기
