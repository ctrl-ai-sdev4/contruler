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
    assert len(trend) == 24 and trend[-1]["t"] == f"{now.hour:02d}시"   # 글자 정렬이면 00시가 맨 앞으로 감


def test_trend_7d_has_every_day(rows):
    rows += [deny(days_ago=3)]
    trend = store.decision_trend("7d")
    today = datetime.now(store.KST).date()
    # '7일' = 오늘 포함 7칸 (11-08: 지금부터 거꾸로 7일이면 8칸이 되어 '7일인데 8칸'으로 보였음)
    assert [t["t"] for t in trend] == [(today - timedelta(days=n)).strftime("%m/%d") for n in range(6, -1, -1)]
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


def test_held_filter_groups_by_level_before_the_call(rows):
    # 11-07 '기밀 이상만' 체크를 등급 드롭다운으로 합침. 모르는 결과가 섞이면 낮은 등급으로 치지 않는다 (labels.held와 같은 기준)
    rows += [a := deny(held_level="CONFIDENTIAL"), e := deny(held_level="CONFIDENTIAL", held_unknown=True),
             b := deny(held_level="INTERNAL"), d := deny(held_level="INTERNAL", held_unknown=True),
             f := deny(held_unknown=True), c := deny()]
    got = lambda h: ids(store.list_decisions("today", held=h))
    assert got("sensitive") == sorted([a["decision_id"], e["decision_id"]])
    assert got("normal") == [b["decision_id"]]
    assert got("unknown") == sorted([d["decision_id"], f["decision_id"]])
    assert got("none") == [c["decision_id"]]


def test_check_filter_matches_any_rule_result_not_only_deciding_rule(rows):
    # 11-07 Codex 검토: '결정한 규칙' 필터로는 판단 보류였던 판정이 안 보인다 → 함께 검사한 규칙 결과로 거른다
    ind, hit = {"status": "INDETERMINATE"}, {"status": "MATCH"}
    rows += [a := deny(rule_results={"AUTH-HB-050": hit, "TRJ-020": ind}),
             b := row("ESCALATE", rule_id="TRJ-020", status="INDETERMINATE"),
             deny(rule_results={"AUTH-HB-050": hit, "TRJ-020": hit}), deny(rule_results={"TRJ-020": {"status": "NOT_MATCH"}})]
    page = store.list_decisions("today", check="TRJ-020:INDETERMINATE")
    assert ids(page) == sorted([a["decision_id"], b["decision_id"]])
    assert page["checks"] == [("AUTH-HB-050", "MATCH"), ("TRJ-020", "INDETERMINATE"), ("TRJ-020", "MATCH")]   # 통과는 목록에 안 넣음
    assert ids(store.list_decisions("today", check="TRJ-020")) == ids(store.list_decisions("today"))   # 모양이 틀리면 조건 없음


def test_domain_filter_is_exact_and_ignores_case(rows):
    # 검색칸(부분 일치)과 달리 relay.test가 mail-relay.test에 걸리지 않는다
    rows += [a := deny(domains=["mail-relay.test"]), deny(domains=["relay.test"]),
             c := deny(domains=["Mail-Relay.test", "x.test"])]
    page = store.list_decisions("today", domain="MAIL-relay.test")
    assert ids(page) == sorted([a["decision_id"], c["decision_id"]])
    assert page["domains"] == ["mail-relay.test", "relay.test", "x.test"]


def test_detail_counts_checked_rules(rows):
    # 함께 검사한 규칙 = rule_results 전부. 일치(MATCH) · 판단 보류(INDETERMINATE) · 통과(NOT_MATCH), 막대 순서도 그 순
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


def test_list_shows_first_n_like_sessions(rows):
    # 더 보기 = 이어 붙이기 (Sessions와 같은 방식, 11-07). CSV는 cursor 그대로
    rows += [deny(session_id=f"s{i}") for i in range(7)]
    page = store.list_decisions("today", n=3)
    assert (len(page["items"]), page["total"], page["more"], page["n"]) == (3, 7, True, 3)
    assert [r["i"] for r in page["items"]] == [0, 1, 2]   # 원래 순번: 묶음(×N) 뒤에도 새 줄 위치를 찾는다
    assert store.list_decisions("today", n=10**6)["n"] == store.LIST_MAX
    assert len(store.list_decisions("today", cursor="5")["items"]) == 2   # n 없이 cursor = CSV용


def test_rows_carry_kst_day_and_day_counts(rows):
    # 날짜 구분 줄: 그날 조건에 맞는 전체 건수 (불러온 줄 수가 아님). 날짜는 KST
    rows += [deny(), deny(), deny(days_ago=2)]
    page = store.list_decisions("7d", n=2)
    today = store.since("today").astimezone(store.KST).date()
    assert [r["day"] for r in page["items"]] == [today, today]
    assert page["day_counts"] == {today: 2, today - timedelta(days=2): 1}


def test_repeat_group_breaks_at_day_change(rows):
    # 자정을 사이에 둔 같은 세션·도구·사유는 한 줄로 묶지 않는다
    from console import review
    rows += [deny(session_id="s"), deny(session_id="s", days_ago=1)]
    grouped = review.group_repeats(store.list_decisions("7d", n=50)["items"])
    assert [g["repeat"] for g in grouped] == [1, 1]
