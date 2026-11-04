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


def test_reasons_are_top3_with_short_name(rows):
    rows += [deny() for _ in range(3)] + [escalate() for _ in range(2)]
    rows += [row("DENY", reason_code="ACCESS_DENIED_BY_AUTHORIZATION", rule_id="AUTH-HB-030")]
    rows += [row("TRANSFORM", reason_code="ADJUSTABLE_LIMIT_EXCEEDED", rule_id="AUTH-HB-040")]   # 변환은 멈춤 아님
    reasons = store.overview("today")["reasons"]
    assert [(r["reason_code"], r["count"], r["name"]) for r in reasons] == [
        ("DESTINATION_DENYLISTED", 3, "보내면 안 되는 곳으로 발송"),
        ("HELD_DATA_MOVEMENT_CONTROLLED", 2, "기밀 데이터를 외부로 발송"),
        ("ACCESS_DENIED_BY_AUTHORIZATION", 1, "접근 금지 자료 열람"),
    ]


def test_destinations_top5_and_the_rest(rows):
    for n, d in enumerate(["a.test", "b.test", "c.test", "d.test", "e.test", "f.test", "g.test"]):
        rows += [deny(domains=[d], classes=["EXTERNAL"]) for _ in range(7 - n)]
    rows += [row(domains=["g.test"], classes=["EXTERNAL"]), row(domains=["in.test"], classes=["INTERNAL"])]
    o = store.overview("today")
    assert [d["domain"] for d in o["destinations"]] == ["a.test", "b.test", "c.test", "d.test", "e.test"]
    # f.test 2건(차단) + g.test 1건(차단) + 1건(허용). 사내만인 in.test는 세지 않음
    assert o["other_destinations"] == {"places": 2, "allow": 1, "escalate": 0, "deny": 3, "total": 4}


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
    assert o["checks"] == {"held_sensitive_allowed": 1, "held_sensitive_carried": 0, "unknown_escalated": 1,
                           "policy_version_mismatch": 1}
    assert o["state"]["active_version"] == "core-0.1.0+ent-3"


def test_held_sensitive_sent_counts_carried_evidence_separately(rows):
    # 기준은 넓게(가진 채 보낸 허용 호출), 그중 실어 간 근거가 있는 것을 따로 센다 (11-04)
    sent = dict(domains=["x.test"], classes=["EXTERNAL"], held_level="CONFIDENTIAL")
    rows += [row(carried_ids=["msg-A"], **sent), row(**sent), row(domains=["x.test"], classes=["EXTERNAL"])]
    checks = store.overview("today")["checks"]
    assert (checks["held_sensitive_allowed"], checks["held_sensitive_carried"]) == (2, 1)


def test_updated_at_is_render_time(rows):
    assert store.overview("today")["updated_at"].tzinfo is not None
