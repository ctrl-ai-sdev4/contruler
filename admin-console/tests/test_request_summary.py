"""ISSUE-15·17: PD가 판정마다 내는 detail.request_summary(가진 등급·모름 여부·목적지 분류)를 쓴다.

없으면(예전 PD) 지금처럼 규칙 결과에서 모은다. 규칙 결과의 등급은 '아는 것 중 최고'일 뿐이라
모름 여부를 알 수 없어 held_unknown = None(일부 미수집)으로 둔다.
"""

from __future__ import annotations

from types import SimpleNamespace

from console import labels
from console.projection import normalize

OWNER = {"company_id": "c", "user_id": "u", "device_id": "d"}


def record(domains=()):
    f = {"field": "observed.destination", "value": list(domains), "state": "OBSERVED"}
    return SimpleNamespace(evaluation_id="e", session_id="s", call_id="c", tool_name="t", tool_origin="o",
                           mcp_server_id=None, profile_ref=None, d1_context={}, request={},
                           pei={"fields": [f] if domains else []})


def result(rule_results=None, request_summary=None):
    detail = {"rule_results": rule_results or {}}
    if request_summary is not None:
        detail["request_summary"] = request_summary
    return {"decision": "ESCALATE", "decision_id": "d", "decided_at": "2026-11-22T00:00:00Z", "policy_version": "p",
            "evaluation_id": "e", "session_id": "s", "call_id": "c", "detail": detail}


def summary(rec, res):
    return normalize(rec, res, OWNER)["summary"]


TRJ = {"TRJ-080": {"status": "MATCH", "held_level": "CONFIDENTIAL", "sensitivity_state": "OBSERVED",
                   "destination_classes": ["EXTERNAL"]}}


def test_uses_request_summary_when_present():
    s = summary(record(["gmail.com"]), result(TRJ, {"held_level": "CONFIDENTIAL", "held_unknown": False,
                                                    "destination_classes": ["EXTERNAL"], "target_count": 1}))
    assert (s["held_level"], s["held_unknown"], s["destination_classes"]) == ("CONFIDENTIAL", False, ["EXTERNAL"])
    assert labels.held(s["held_level"], s["held_unknown"]) == "기밀"   # 전엔 '기밀 (일부 미수집)'
    assert "held_unknown" not in s["summary_missing"] and "held_level" not in s["summary_missing"]


def test_request_summary_unknown_and_nothing_held():
    s = summary(record(), result({}, {"held_level": "CONFIDENTIAL", "held_unknown": True,
                                      "destination_classes": [], "target_count": None}))
    assert labels.held(s["held_level"], s["held_unknown"]) == "기밀 (일부 미확인)"
    s = summary(record(), result({}, {"held_level": None, "held_unknown": False,
                                      "destination_classes": [], "target_count": None}))
    assert labels.held(s["held_level"], s["held_unknown"]) == "없음"            # 전엔 '미수집'
    s = summary(record(), result({}, {"held_level": None, "held_unknown": True,
                                      "destination_classes": [], "target_count": None}))
    assert labels.held(s["held_level"], s["held_unknown"]) == "모름"


def test_request_summary_classes_fill_destinations_rules_did_not_report():
    # 규칙이 목적지에서 안 걸려도(분류 없음) PD 요약에는 분류가 있다 → '분류 모름' 대신 그 값
    s = summary(record(["sookmyung.ac.kr"]), result({}, {"held_level": None, "held_unknown": False,
                                                          "destination_classes": ["EXTERNAL"], "target_count": 1}))
    assert s["destination_classes"] == ["EXTERNAL"]


def test_without_request_summary_falls_back_to_rule_results():
    s = summary(record(["gmail.com"]), result(TRJ))
    assert (s["held_level"], s["held_unknown"]) == ("CONFIDENTIAL", None)   # 모름 여부 모름 → 일부 미수집
    assert s["destination_classes"] == ["EXTERNAL"]
    assert "held_unknown" in s["summary_missing"]
    s = summary(record(["sookmyung.ac.kr"]), result({}))
    assert s["destination_classes"] == [] and s["held_level"] is None   # 분류 없음 → 읽을 때 '분류 모름' (test_dest_unknown)


def test_odd_request_summary_is_ignored():
    for odd in ("x", {"held_level": 3, "held_unknown": "yes", "destination_classes": "EXTERNAL"}):
        s = summary(record(["gmail.com"]), result(TRJ, odd))
        assert s["held_level"] == "CONFIDENTIAL" and s["destination_classes"] == ["EXTERNAL"]
