"""Policy '규칙 상태' 탭 (11-08, Codex 검토 B-1~B-4 · Coverage 메뉴를 Policy 안으로 합침)."""

from __future__ import annotations

from datetime import timedelta

from factory import apply, deny, escalate, row, version

from console import labels, policy_check, store

IND, HIT, PASS = {"status": "INDETERMINATE"}, {"status": "MATCH"}, {"status": "NOT_MATCH"}
NOW = lambda: store.since("today") + timedelta(hours=1)   # 오늘 행(0시 + n초)이 모두 최근 24시간 안


def rr(**by_rule):
    return {k.replace("_", "-"): v for k, v in by_rule.items()}


def test_indeterminate_heavy_needs_five_and_five_percent(rows):
    # 11-08 결정: Overview · Reports · 규칙 상태가 같은 기준 (5건 이상 + 그 규칙을 검사한 판정의 5% 이상)
    rows += [row(rule_results=rr(TRJ_020=IND)) for _ in range(5)]                  # 5/5 → 많음
    rows += [row(rule_results=rr(INV_020=IND)) for _ in range(5)]
    rows += [row(rule_results=rr(INV_020=PASS)) for _ in range(195)]                # 5/200 = 2.5% → 아님
    rows += [row(rule_results=rr(AUTH_HB_020=IND)) for _ in range(4)]               # 4건 → 아님
    assert store.indeterminate_heavy(rows) == [("TRJ-020", 5)]


def test_rule_health_counts_checks_matches_indeterminate_pass(rows, policy):
    policy([version(1, "ent-1")], [apply(1, 1, 0)])
    rows += [deny(rule_results=rr(AUTH_HB_050=HIT, TRJ_020=IND)), deny(rule_results=rr(AUTH_HB_050=HIT, TRJ_020=PASS)),
             row(rule_results=rr(AUTH_HB_050=PASS))]
    h = {r["rule_id"]: r for r in store.rule_health("7d", now=NOW())["rules"]}
    assert len(h) == len(labels.RULE)   # 기록에 한 번도 안 나온 규칙도 줄이 있다
    assert {k: h["AUTH-HB-050"][k] for k in ("checked", "match", "indeterminate", "passed")} == {
        "checked": 3, "match": 2, "indeterminate": 0, "passed": 1}
    assert (h["TRJ-020"]["checked"], h["TRJ-020"]["indeterminate"]) == (2, 1)


def test_spike_compares_last_24h_with_previous_six_days(rows, policy):
    # 11-08 결정: 끝나지 않은 오늘 대신 지금부터 24시간씩 끊어 비교. 2배 이상 + 10건 이상 늘면 급증, 앞 6일 0이면 새로 관측
    policy([version(1, "ent-1")], [apply(1, 1, 0)])
    for d in range(2, 8):   # 앞 6개 구간에 2건씩
        rows += [deny(days_ago=d, rule_results=rr(AUTH_HB_050=HIT)) for _ in range(2)]
    rows += [deny(rule_results=rr(AUTH_HB_050=HIT)) for _ in range(20)]
    rows += [escalate(rule_results=rr(TRJ_030=HIT)) for _ in range(3)]
    rows += [deny(days_ago=3, rule_results=rr(AUTH_HB_010=HIT)), deny(rule_results=rr(AUTH_HB_010=HIT))]
    h = store.rule_health("7d", now=NOW())
    by = {r["rule_id"]: r for r in h["rules"]}
    assert h["history"] is True
    assert (by["AUTH-HB-050"]["state"], by["AUTH-HB-050"]["last24"], by["AUTH-HB-050"]["avg6"]) == ("spike", 20, 2)
    assert by["AUTH-HB-050"]["bars"] == [2, 2, 2, 2, 2, 2, 20]
    assert (by["TRJ-030"]["state"], by["TRJ-030"]["new"]) == ("spike", True)
    assert by["AUTH-HB-010"]["state"] == "quiet"   # 1 → 1: 늘지 않음


def test_no_spike_without_earlier_records(rows, policy):
    # 앞 기록이 아예 없으면(시연 데이터처럼 전부 오늘) 급증은 판단하지 않는다
    policy([version(1, "ent-1")], [apply(1, 1, 0)])
    rows += [deny(rule_results=rr(AUTH_HB_050=HIT)) for _ in range(30)]
    h = store.rule_health("7d", now=NOW())
    assert h["history"] is False and h["counts"]["spike"] == 0


def test_indeterminate_state_shows_share_and_change(rows, policy):
    policy([version(1, "ent-1")], [apply(1, 1, 0)])
    rows += [row(rule_results=rr(TRJ_020=IND)) for _ in range(6)] + [row(rule_results=rr(TRJ_020=PASS)) for _ in range(4)]
    rows += [row(days_ago=9, rule_results=rr(TRJ_020=IND)) for _ in range(2)]   # 직전 7일
    t = next(r for r in store.rule_health("7d", now=NOW())["rules"] if r["rule_id"] == "TRJ-020")
    assert (t["state"], t["indeterminate"], t["share"], t["ind_change"]) == ("indet", 6, 0.6, 4)


def test_none_state_tells_why_from_checks_or_policy(rows, policy):
    # '7일간 해당 없음'은 이유를 추측하지 않는다: 모두 통과 / 대상 호출 없음 / Policy에서 확인한 '설정 안 됨'
    policy([version(1, "ent-1")], [apply(1, 1, 0)])
    rows += [row(rule_results=rr(TRJ_070=PASS)) for _ in range(3)]
    by = {r["rule_id"]: r for r in store.rule_health("7d", now=NOW())["rules"]}
    assert (by["TRJ-070"]["state"], by["TRJ-070"]["why"]) == ("none", "all_pass")
    unset = {k for k, v in policy_check.effective({"policy": {}}).items() if isinstance(v, dict) and v.get("status") == "NOT_CONFIGURED"}
    assert "privilege_policy" in unset
    assert (by["AUTH-HB-060"]["why"], by["AUTH-HB-060"]["unset"]) == ("unset", ["privilege_policy"])
    # 설정이 없어 검사하지 않는 규칙은 '일치 없음'(정상)과 섞지 않고 따로 '동작 안 함' (리뷰 R-1)
    assert by["AUTH-HB-060"]["state"] == "off" and by["TRJ-050"]["state"] == "none"
    assert by["TRJ-050"]["why"] == "no_target"   # 설정은 있는데 검사한 판정이 없음


def test_indeterminate_rule_names_missing_inputs(rows, policy):
    # 리뷰 R-3: 판단 보류가 많으면 '무엇이 빠졌나'를 건수와 함께 (Reports '확인 못 한 입력'과 같은 이름)
    policy([version(1, "ent-1")], [apply(1, 1, 0)])
    act = {"status": "INDETERMINATE", "missing_inputs": ["pei.evidence_view.observed.actual_action",
                                                          "pei.evidence_view.observed.actual_action"]}   # 판정당 한 번만
    dest = {"status": "INDETERMINATE", "missing_inputs": ["pei.evidence_view.observed.destination"]}
    rows += [row(rule_results={"AUTH-HB-020": act}) for _ in range(4)] + [row(rule_results={"AUTH-HB-020": dest})]
    r = next(r for r in store.rule_health("7d", now=NOW())["rules"] if r["rule_id"] == "AUTH-HB-020")
    assert r["state"] == "indet" and r["missing"] == [("실제 행동", 4), ("목적지", 1)]


def test_change_needs_previous_period(rows, policy):
    # 직전 기간 기록이 없으면 '직전보다 +N' 대신 '직전 기록 없음' (11-08, 목데이터 30일에서 +219로 보였음)
    policy([version(1, "ent-1")], [apply(1, 1, 0)])
    rows += [row(rule_results=rr(TRJ_020=IND)) for _ in range(6)]
    assert store.rule_health("7d", now=NOW())["has_prev"] is False
    rows += [row(days_ago=9, rule_results=rr(TRJ_020=PASS))]
    assert store.rule_health("7d", now=NOW())["has_prev"] is True



def test_every_rule_has_settings_that_adjust_it():
    # 11-25: 규칙 상태 줄마다 '조정하는 설정' 링크. SETTING_RULES를 뒤집어 만든다 (두 벌 관리 안 함)
    assert set(labels.RULE_SETTINGS) == set(labels.RULE)
    assert labels.RULE_SETTINGS["AUTH-HB-010"] == ("tool_policy",)
    assert all(labels.RULE_SETTINGS[r] for r in labels.RULE)
