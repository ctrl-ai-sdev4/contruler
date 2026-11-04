"""Overview 계산값 (설계 6.2절 + 11-04 결정). fixture 대신 직접 만든 행으로 숫자를 정확히 맞춘다."""

from __future__ import annotations

from datetime import timedelta
from itertools import count

import pytest

from console import store

_ids = count()


def row(decision="ALLOW", *, days_ago=0, reason_code="NO_MATCHING_RULE", rule_id=None, status="MATCH",
        domains=(), classes=(), held_level=None, fail_closed=False, version="core-0.1.0+ent-3", **extra):
    """판정 행 1개. days_ago=0 이면 오늘(KST 0시 이후), 1 이상이면 오늘 이전 그만큼 앞."""
    i = next(_ids)
    at = store.since("today") + timedelta(seconds=i) if days_ago == 0 else store.since("today") - timedelta(days=days_ago - 1, hours=1)
    return {"decision_id": f"dec-{i}", "decided_at": at, "session_id": f"s-{i}", "trajectory_index": 1,
            "evaluation_id": f"eval-{i}", "tool_name": "send_gmail_message", "target_ids": ["msg-1"], "target_count": 1,
            "destination_domains": list(domains), "destination_classes": list(classes), "carried_ids": [],
            "held_level": held_level, "held_unknown": False, "decision": decision, "reason_code": reason_code,
            "rule_id": rule_id, "fail_closed": fail_closed, "policy_version": version,
            "rule_results": {rule_id: {"status": status, "missing_inputs": ["pei.evidence_view.observed.actual_action"]}}
            if rule_id else {}, "message": None, **extra}


@pytest.fixture()
def rows(monkeypatch):
    data: list[dict] = []
    monkeypatch.setattr(store, "_rows", lambda: tuple(data))
    return data


def deny(code="DESTINATION_DENYLISTED", **kw):
    return row("DENY", reason_code=code, rule_id="AUTH-HB-050", **kw)


def escalate(code="HELD_DATA_MOVEMENT_CONTROLLED", **kw):
    return row("ESCALATE", reason_code=code, rule_id="TRJ-010", **kw)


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


def test_checks_and_version_mismatch(rows):
    rows += [row(domains=["x.test"], classes=["TRUSTED_EXTERNAL"], held_level="CONFIDENTIAL")]
    rows += [row("ESCALATE", reason_code="ACTION_UNKNOWN", rule_id="AUTH-HB-020", status="INDETERMINATE")]
    rows += [deny(version="core-0.1.0+ent-2"), deny()]   # 가장 최근 판정 = ent-3
    o = store.overview("today")
    assert o["checks"] == {"held_sensitive_allowed": 1, "unknown_escalated": 1, "policy_version_mismatch": 1}
    assert o["state"]["active_version"] == "core-0.1.0+ent-3"


def test_updated_at_is_render_time(rows):
    assert store.overview("today")["updated_at"].tzinfo is not None
