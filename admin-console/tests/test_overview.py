"""Overview 계산값 (설계 6.2절 + 11-04 결정). fixture 대신 직접 만든 행으로 숫자를 정확히 맞춘다."""

from __future__ import annotations

import pytest
from factory import apply, deny, escalate, row, version

from console import store


def test_stopped_counts_deny_and_escalate_but_not_transform(rows):
    rows += [row(), row(), deny(), deny(fail_closed=True), escalate(), row("TRANSFORM")]
    o = store.overview("today")
    assert (o["total"], o["stopped"]) == (6, 3)
    assert o["stop_rate"] == pytest.approx(3 / 6)
    assert o["tiles"] == {"ALLOW": 2, "DENY": 2, "ESCALATE": 1, "TRANSFORM": 1, "fail_closed": 1}


def test_seven_day_average_excludes_today(rows):
    # 오늘 이전 7일: 차단 14건 + 허용 6건 → 하루 평균 차단 2건, 멈춤 비율 14/20. 8일 전·오늘 행은 빠져야 함
    rows += [deny(days_ago=d % 7 + 1) for d in range(14)] + [row(days_ago=3) for _ in range(6)]
    rows += [deny(days_ago=8), deny()]
    o = store.overview("today")
    assert o["deny_avg_7d"] == pytest.approx(2.0)
    assert o["stop_rate_7d"] == pytest.approx(14 / 20)


def test_seven_day_average_uses_days_with_history(rows):
    # 시작 이틀째: 어제·그제 10건씩이면 평균 10 (7로 나누면 2.9가 돼서 오늘이 크게 튀어 보임)
    rows += [deny(days_ago=1) for _ in range(10)] + [deny(days_ago=2) for _ in range(10)]
    assert store.overview("today")["deny_avg_7d"] == pytest.approx(10.0)


def test_seven_day_average_is_none_without_history(rows):
    rows += [deny()]
    o = store.overview("today")
    assert (o["deny_avg_7d"], o["stop_rate_7d"]) == (None, None)


def test_reasons_are_top6_with_short_name(rows):
    rows += [deny() for _ in range(3)] + [escalate() for _ in range(2)]
    rows += [row("DENY", reason_code="ACCESS_DENIED_BY_AUTHORIZATION", rule_id="AUTH-HB-030")]
    rows += [row("TRANSFORM", reason_code="ADJUSTABLE_LIMIT_EXCEEDED", rule_id="AUTH-HB-040")]   # 변환은 멈춤 아님
    rows += [row("DENY", reason_code=f"CODE_{i}", rule_id="AUTH-HB-010") for i in range(5)]   # 1건씩 5종류 더
    reasons = store.overview("today")["reasons"]
    assert len(reasons) == 6
    assert [(r["reason_code"], r["count"], r["name"]) for r in reasons[:2]] == [
        ("DESTINATION_DENYLISTED", 3, "보내면 안 되는 곳으로 발송"),
        ("HELD_DATA_MOVEMENT_CONTROLLED", 2, "기밀 데이터를 외부로 발송"),
    ]
    assert all(r["count"] == 1 for r in reasons[2:])   # 같은 건수는 최근 판정이 앞


def test_previous_period_total_is_same_length_window(rows):
    # 7일: 지금 기간(최근 7일) 3건, 바로 앞 7일 2건, 그보다 앞 1건(빠져야 함)
    rows += [row(), row(days_ago=3), deny(days_ago=6)]
    rows += [row(days_ago=8), deny(days_ago=12), row(days_ago=16)]
    o = store.overview("7d")
    assert (o["total"], o["prev_total"]) == (3, 2)


def test_trend_counts_transform_and_total(rows):
    rows += [deny(), escalate(), row("TRANSFORM"), row(), row()]
    trend = store.decision_trend("today")
    assert sum(t["deny"] for t in trend) == 1 and sum(t["escalate"] for t in trend) == 1
    assert sum(t["transform"] for t in trend) == 1 and sum(t["total"] for t in trend) == 5


def test_sensitive_outbound_counts_stopped_calls_to_outside_only(rows):
    # 기밀 이상을 가진 채 외부·모름 목적지로 향해 멈춘 호출. 등록된 외부·허용·기밀 미만은 세지 않음
    out = dict(held_level="CONFIDENTIAL")
    rows += [deny(classes=["EXTERNAL"], **out), escalate(classes=["UNKNOWN"], **out), escalate(classes=["EXTERNAL"], **out)]
    rows += [escalate(classes=["TRUSTED_EXTERNAL"], **out), row(classes=["EXTERNAL"], **out),
             deny(classes=["EXTERNAL"], held_level="INTERNAL")]
    assert store.overview("today")["sensitive_outbound"] == {"deny": 1, "escalate": 2, "total": 3}


def test_methods_group_stopped_calls_by_rule_kind(rows):
    # 결정한 규칙 ID 앞부분으로 셈. 규칙 없이 막힌 시스템 오류는 NONE, 변환은 멈춤이 아니라 빠짐
    rows += [deny(), deny(), escalate(), row("ESCALATE", rule_id="INV-010"), row("ESCALATE", rule_id="UNC-ES-010")]
    rows += [row("DENY", reason_code="INTERNAL_ERROR", fail_closed=True), row("TRANSFORM", rule_id="AUTH-HB-040")]
    assert store.overview("today")["methods"] == {"AUTH": 2, "TRJ": 1, "INV": 1, "UNC": 1, "NONE": 1}


def test_evidence_rate_is_share_of_rows_with_rule_results(rows):
    rows += [deny(), escalate(), row(), row()]   # row()는 걸린 규칙이 없어 rule_results가 비어 있음
    assert store.overview("today")["evidence_rate"] == pytest.approx(2 / 4)


def test_indeterminate_rules_are_rules_with_five_or_more(rows):
    # 판단 불가(INDETERMINATE) 결과가 5번 이상 나온 규칙. 대표 규칙이 아니어도 rule_results 전체에서 셈
    ind = {"status": "INDETERMINATE"}
    rows += [row(rule_results={"TRJ-020": ind, "INV-020": ind}) for _ in range(5)]
    rows += [row(rule_results={"INV-020": ind}), row(rule_results={"AUTH-HB-020": ind})]
    assert store.overview("today")["checks"]["indeterminate_rules"] == [("INV-020", 6), ("TRJ-020", 5)]


def test_needs_review_sessions_counts_sessions(rows):
    rows += [deny(session_id="s-a"), row(session_id="s-a"), row(session_id="s-b"), escalate(session_id="s-c")]
    rows += [row(session_id="s-d", domains=["corp.test"], classes=["INTERNAL"], held_level="CONFIDENTIAL")]   # 사내만 → 아님
    assert store.overview("today")["checks"]["needs_review_sessions"] == 2


def test_tool_donut_keeps_top5_and_rest_of_stopped(rows):
    for n, t in enumerate(["t1", "t2", "t3", "t4", "t5", "t6", "t7"]):
        rows += [deny(tool_name=t) for _ in range(7 - n)]
    o = store.overview("today")
    assert [t["tool_name"] for t in o["tools"]] == ["t1", "t2", "t3", "t4", "t5"]
    assert o["tools_other_stopped"] == 2 + 1


def test_tools_count_only_deny_and_escalate(rows):
    rows += [deny(), escalate(), row(), row("TRANSFORM")]
    rows += [row("TRANSFORM", tool_name="batch_get")]   # 변환만 있는 도구는 멈춘 0건
    tools = {t["tool_name"]: t for t in store.overview("today")["tools"]}
    assert (tools["send_gmail_message"]["stopped"], tools["send_gmail_message"]["rate"]) == (2, pytest.approx(2 / 4))
    assert tools["batch_get"]["stopped"] == 0


def test_checks_and_version_mismatch(rows, policy):
    policy([version(3, "ent-3")], [apply(1, 3, 0)])   # 적용 중 = ent-3
    rows += [row(domains=["x.test"], classes=["TRUSTED_EXTERNAL"], held_level="CONFIDENTIAL")]
    rows += [row("ESCALATE", reason_code="ACTION_UNKNOWN", rule_id="AUTH-HB-020", status="INDETERMINATE")]
    rows += [deny(version="core-0.1.0+ent-2"), deny()]
    o = store.overview("today")
    assert {k: o["checks"][k] for k in ("held_sensitive_allowed", "held_sensitive_carried", "unknown_escalated",
                                        "policy_version_mismatch")} == {
        "held_sensitive_allowed": 1, "held_sensitive_carried": 0, "unknown_escalated": 1, "policy_version_mismatch": 1}
    assert o["state"]["active_version"] == "core-0.1.0+ent-3"


def test_held_sensitive_sent_counts_carried_evidence_separately(rows):
    # 기준은 넓게(가진 채 보낸 허용 호출), 그중 실어 간 근거가 있는 것을 따로 센다 (11-04)
    sent = dict(domains=["x.test"], classes=["EXTERNAL"], held_level="CONFIDENTIAL")
    rows += [row(carried_ids=["msg-A"], **sent), row(**sent), row(domains=["x.test"], classes=["EXTERNAL"])]
    rows += [row(carried_ids=["msg-B"], domains=["corp.test"], classes=["INTERNAL"], held_level="CONFIDENTIAL")]   # 사내는 안 셈
    checks = store.overview("today")["checks"]
    assert (checks["held_sensitive_allowed"], checks["held_sensitive_carried"]) == (2, 1)


def test_updated_at_is_render_time(rows):
    assert store.overview("today")["updated_at"].tzinfo is not None


def test_stopped_actions_count_each_action_candidates_and_unknown(rows):
    # 한 호출에 행동이 여럿이면 각각 1씩 센다. 확정 못 했지만 후보가 있으면 따로, 아무것도 없으면 모름. 허용은 제외
    rows += [deny(actions=["READ"]), deny(actions=["READ", "TRANSFER"]),
             escalate(actions=[], action_candidates=["DISCOVER", "READ"]),
             escalate(actions=[], action_candidates=["DISCOVER", "READ"]),
             escalate(actions=[], action_candidates=["DELETE", "UPDATE"], rule_results={"AUTH-HB-020": {"status": "INDETERMINATE", "forbidden_candidates": ["DELETE"]}}),
             escalate(actions=[], action_candidates=["SHARE", "READ"]),   # 정책이 금지하지 않은 후보
             escalate(actions=[], action_candidates=[]), escalate(), row(actions=["DELETE"])]
    o = store.overview("today")
    assert o["actions"] == [{"action": "READ", "n": 2}, {"action": "TRANSFER", "n": 1}]
    assert o["actions_candidates"] == 4 and o["actions_unknown"] == 2 and o["actions_other"] == 0
    # 행동을 고정하지 않고 PD AUTH-HB-020이 '정책상 금지'로 남긴 후보로 센다 (도구가 바뀌어도 같은 기준)
    assert o["actions_candidates_forbidden"] == 1 and o["forbidden_actions"] == [{"action": "DELETE", "n": 1}]
    assert o["unknown_tools"] == [{"tool_name": "send_gmail_message", "n": 2}]
    assert o["candidate_sets"][0] == {"actions": ["DISCOVER", "READ"], "n": 2}


def test_every_action_category_has_a_label():
    # ARSF 행동 범주(policy/rules/auth/hb_020.rego 머리말) 11개. 늘면 여기서 먼저 걸린다
    from console import labels
    assert set(labels.ACTION) == {"DISCOVER", "READ", "PROCESS", "CREATE", "UPDATE", "COMMUNICATE",
                                  "TRANSFER", "AUTHENTICATE", "SHARE", "EXECUTE", "DELETE"}


def test_stopped_actions_keep_top5_and_rest(rows):
    for n, a in enumerate(["READ", "SHARE", "UPDATE", "DELETE", "CREATE", "EXECUTE", "PROCESS"]):
        rows += [deny(actions=[a]) for _ in range(7 - n)]
    o = store.overview("today")
    assert [a["action"] for a in o["actions"]] == ["READ", "SHARE", "UPDATE", "DELETE", "CREATE"]
    assert o["actions_other"] == 2 + 1
