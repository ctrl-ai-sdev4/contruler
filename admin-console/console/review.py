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


# ---------- Overview '확인할 호출' (11-27): 세션 "확인 필요"보다 좁은 4종류. 급한 순 ----------
CHECK_KINDS = ("out_of_control", "sensitive_sent", "repeat", "judge_failed")
REPEAT_MIN = 3   # shortcut: 제안값. 차단 뒤 같은 도구·같은 목적지로 다시 요청한 횟수, 팀이 정하면 바꾼다


def check_kind(row: dict[str, Any]) -> str | None:
    """호출 하나만 보고 아는 종류 (반복 시도는 세션을 봐야 해서 repeat_calls).
    실행 기록이 없는 모드(파일)는 '실제로 실행됨'을 몰라 통제 밖 실행은 없고, 기밀 반출은 허용 판정으로 본다."""
    tracked = row.get("execution_tracked", True)
    ran = tracked and row.get("execution") == "EXECUTED"
    stopped = row["decision"] == "DENY" or (row["decision"] == "ESCALATE" and row.get("user_decision") != "ALLOW")
    if ran and stopped:
        return "out_of_control"            # 멈췄는데 실행됨 (차단됐는데 실행 · 승인 기록 없이 실행)
    out = labels.is_sensitive(row["held_level"]) and bool({"EXTERNAL", "UNKNOWN"} & set(row["destination_classes"]))
    if out and (ran if tracked else row["decision"] == "ALLOW"):
        return "sensitive_sent"            # 기밀 이상을 가진 채 등록 안 된 외부로 실제 나감
    if row.get("fail_closed"):
        return "judge_failed"              # 판단을 받지 못해 실행하지 않음 (시스템 오류로 막음)
    return None


def repeat_calls(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """한 세션의 호출(순서대로)에서, 차단된 뒤 같은 도구·같은 목적지로 다시 요청한 호출들.
    REPEAT_MIN번 이상 다시 요청한 묶음만 (한두 번은 흔한 재시도). 첫 차단은 포함하지 않는다."""
    after_block: dict[tuple, list] = {}
    for r in rows:
        key = (r["tool_name"], frozenset(d.lower() for d in r["destination_domains"]))
        if key in after_block:
            after_block[key].append(r)
        elif r["decision"] == "DENY":
            after_block[key] = []
    return [r for again in after_block.values() if len(again) >= REPEAT_MIN for r in again]


def session_checks(rows: Iterable[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """한 세션의 확인할 호출을 종류별로 (급한 순, 없는 종류는 빼고). 빈 dict = 확인할 것 없음."""
    rows = list(rows)
    found: dict[str, list] = {k: [r for r in rows if check_kind(r) == k] for k in CHECK_KINDS if k != "repeat"}
    found["repeat"] = repeat_calls(rows)
    return {k: found[k] for k in CHECK_KINDS if found[k]}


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
