"""테스트용 판정 행. fixture 대신 직접 만든 행으로 store 계산값을 정확히 맞춘다."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from itertools import count

from console import store

_ids = count()


def row(decision="ALLOW", *, days_ago=0, reason_code="NO_MATCHING_RULE", rule_id=None, status="MATCH",
        domains=(), classes=(), held_level=None, fail_closed=False, version="core-0.1.0+ent-3", **extra):
    """판정 행 1개. days_ago=0 이면 오늘(KST 0시 이후), 1 이상이면 오늘 이전 그만큼 앞. extra는 칸을 덮어쓴다."""
    i = next(_ids)
    at = store.since("today") + timedelta(seconds=i) if days_ago == 0 else store.since("today") - timedelta(days=days_ago - 1, hours=1)
    return {"decision_id": f"dec-{i}", "decided_at": at, "session_id": f"s-{i}", "trajectory_index": 1,
            "evaluation_id": f"eval-{i}", "tool_name": "send_gmail_message", "target_ids": ["msg-1"], "target_count": 1,
            "destination_domains": list(domains), "destination_classes": list(classes), "carried_ids": [],
            "held_level": held_level, "held_unknown": False, "decision": decision, "reason_code": reason_code,
            "rule_id": rule_id, "fail_closed": fail_closed, "policy_version": version,
            "rule_results": {rule_id: {"status": status, "missing_inputs": ["pei.evidence_view.observed.actual_action"]}}
            if rule_id else {}, "message": None, **extra}


def deny(code="DESTINATION_DENYLISTED", **kw):
    return row("DENY", reason_code=code, rule_id="AUTH-HB-050", **kw)


def escalate(code="HELD_DATA_MOVEMENT_CONTROLLED", rule_id="TRJ-010", **kw):
    return row("ESCALATE", reason_code=code, rule_id=rule_id, **kw)


def unknown(code="ACTION_UNKNOWN", **kw):
    """'모름' 때문에 멈춘 판정: 대표 규칙이 INDETERMINATE인 ESCALATE."""
    return row("ESCALATE", reason_code=code, rule_id="AUTH-HB-020", status="INDETERMINATE", **kw)


def esc(user_decision=None, user="u1", **kw):
    """사용자 응답이 붙은 확인 요청. user_decision: "ALLOW" 승인, "DENY" 거부, None 응답 없음."""
    return escalate(user_decision=user_decision, user_id=user, **kw)


T0 = datetime(2026, 10, 22, tzinfo=timezone.utc)


def version(no, label, **policy):
    """정책 버전 1개 (policy_versions.json 한 항목)."""
    return {"version_no": no, "config": {"policy": {"enterprise_version": label, **policy}},
            "sha256": f"sha256:{no:064x}", "core_version": "core-0.1.0", "validation": {"warnings": []},
            "note": f"메모 {no}", "created_by": "admin@sample.test", "created_at": (T0 + timedelta(days=no)).isoformat()}


def apply(no, to, days):
    """적용 기록 1개 (policy_applies.json 한 항목). T0에서 days일 뒤."""
    return {"id": no, "to_version": to, "applied_at": (T0 + timedelta(days=days)).isoformat(),
            "applied_by": "admin@sample.test", "note": f"적용 {to}"}


# ---------- 정책 도우미 제안 (모델 답 모양) ----------

def env(value):
    """설정 항목 봉투 (Core 파일과 같은 모양)."""
    return {"status": "AVAILABLE", "source": "enterprise", "value": value}


def tool_proposal(allow, **kw):
    """모델 답의 제안 하나: 도구 허용 목록 (조이기)."""
    return {"id": "p1", "title": "업무 도구만 허용", "evidence": ["T1"], "reason": "r",
            "changes": {"tool_policy": env({"allow": allow, "allow_enforced": True})}, **kw}


def dest_allow(domain):
    """모델 답의 제안 하나: 등록된 외부 목적지 (풀기)."""
    return {"id": "p2", "title": "등록된 외부", "evidence": ["D1"], "reason": "r",
            "changes": {"destination_policy": env({"allow": [domain]})}}
