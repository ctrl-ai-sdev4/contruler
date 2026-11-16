"""판정 행에서 계산하는 감사 기준 (설계 문서 6.2·6.3·10절)."""

from __future__ import annotations

from itertools import groupby
from typing import Any, Iterable

from console import labels


def held_sensitive_allowed(row: dict[str, Any]) -> bool:
    """기밀 이상 데이터를 들고 목적지(사내·등록된 외부 포함)로 보냈는데 허용된 호출."""
    return row["decision"] == "ALLOW" and bool(row["destination_classes"]) and labels.is_sensitive(row["held_level"])


def held_sensitive_out(row: dict[str, Any]) -> bool:
    """기밀 이상을 들고 회사 밖(사내가 아닌 곳)으로 보냈는데 허용된 호출. 확인 필요 기준 (리뷰 S-1).
    사내만은 받는 사람(개인·전사 목록)을 몰라 위험을 판단할 수 없어 경고하지 않고 참고로만 보인다."""
    return held_sensitive_allowed(row) and any(c != "INTERNAL" for c in row["destination_classes"])


def unknown_escalated(row: dict[str, Any]) -> bool:
    """'모름' 때문에 멈춘 판정: 대표 사유 규칙이 INDETERMINATE인 ESCALATE."""
    rep = row["rule_results"].get(row.get("rule_id") or "", {})
    return row["decision"] == "ESCALATE" and rep.get("status") == "INDETERMINATE"


def review_reasons(rows: Iterable[dict[str, Any]]) -> list[str]:
    """세션 "확인 필요" 이유. 빈 목록이면 확인 필요 아님."""
    rows = list(rows)
    reasons = []
    if any(r["decision"] != "ALLOW" for r in rows):
        reasons.append("non_allow")
    if any(held_sensitive_out(r) for r in rows):
        reasons.append("held_sensitive_out")
    return reasons


def latest_per_evaluation(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """같은 (세션, evaluation_id)가 여러 행이면 최신 행만 (재시작 뒤 재시도, 설계 8절)."""
    latest: dict[tuple, dict[str, Any]] = {}
    for r in rows:
        key = (r.get('company_id'),r.get('user_id'),r.get('device_id'),r["session_id"], r["evaluation_id"] or r["decision_id"])
        if key not in latest or r["decided_at"] > latest[key]["decided_at"]:
            latest[key] = r
    return list(latest.values())


def group_repeats(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """연속된 같은 세션·도구·사유는 한 줄로 묶고 repeat에 횟수를 둔다 (받은 페이지 안에서만).
    날짜(day, 있으면)가 바뀌면 끊는다: 자정을 사이에 둔 두 판정이 날짜 구분 줄을 넘어 합쳐지지 않게."""
    out = []
    for _, run in groupby(rows, key=lambda r: (r.get('company_id'),r.get('user_id'),r.get('device_id'),r["session_id"], r["tool_name"], r["decision"], r["reason_code"], r.get("day"), r.get("user_decision"))):
        run = list(run)
        out.append({**run[0], "repeat": len(run)})
    return out
