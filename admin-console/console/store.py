"""화면과 DB 사이의 약속 (설계 문서 7절). 화면은 이 모듈의 함수만 부른다.

shortcut: 지금은 fixtures/decisions.json(PD tools/export_audit_rows.py로 만든 실제 판정 행)을 메모리에서 읽는다.
DB 마이그레이션 후 같은 함수를 SQL 버전으로 바꾼다. 정책 버전·적용 기록은 그때 추가 (3번 작업).
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from functools import cache
from itertools import groupby
from pathlib import Path
from typing import Any

from console import explain, labels, review

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "decisions.json"
KST = timezone(timedelta(hours=9))
PERIODS = ("today", "24h", "7d", "30d")
SESSION_FLAGS = ("needs_review", "all")
DECISIONS = ("ALLOW", "DENY", "ESCALATE", "TRANSFORM")
STOPPED = ("DENY", "ESCALATE")   # 실행 전에 멈춘 판정. 변환은 줄여서 실행되므로 뺀다 (11-04, Figma 기준)
LIMIT, MAX_LIMIT = 50, 200


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


@cache
def _rows() -> tuple[dict[str, Any], ...]:
    """fixture 시각을 옮겨 가장 최근 판정이 1분 전이 되게 한다 (시연 화면에 '오늘'로 보이도록)."""
    rows = [{**r, "decided_at": _parse(r["decided_at"])} for r in json.loads(FIXTURE.read_text())]
    shift = datetime.now(timezone.utc) - timedelta(minutes=1) - max(r["decided_at"] for r in rows)
    # 같은 실행에서 만든 행은 시각이 거의 같으니 순서대로 몇 초씩 벌린다 (세션 흐름이 보이게)
    for i, r in enumerate(sorted(rows, key=lambda r: r["decided_at"])):
        r["decided_at"] = r["decided_at"] + shift - timedelta(seconds=37 * (len(rows) - 1 - i))
    return tuple(review.latest_per_evaluation(rows))


def since(period: str, now: datetime | None = None) -> datetime:
    now = now or datetime.now(timezone.utc)
    if period == "today":
        return now.astimezone(KST).replace(hour=0, minute=0, second=0, microsecond=0)
    return now - {"24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30)}[period]


def _in_period(period: str) -> list[dict[str, Any]]:
    start = since(period)
    return sorted((r for r in _rows() if r["decided_at"] >= start), key=lambda r: r["decided_at"], reverse=True)


def _match(r: dict[str, Any], decision: str | None, fail_closed: bool | None, reason_code: str | None,
           rule_id: str | None, tool_name: str | None, session_id: str | None, has_unknown: bool | None) -> bool:
    if decision == "stopped" and r["decision"] not in STOPPED:
        return False
    if decision in DECISIONS and r["decision"] != decision:
        return False
    return ((fail_closed is None or r["fail_closed"] == fail_closed)
            and (not reason_code or r["reason_code"] == reason_code)
            and (not rule_id or r["rule_id"] == rule_id)
            and (not tool_name or r["tool_name"] == tool_name)
            and (not session_id or r["session_id"] == session_id)
            and (has_unknown is None or review.unknown_escalated(r) == has_unknown))


def _page(rows: list, cursor: str | None, limit: int) -> tuple[list, str | None]:
    # shortcut: 메모리 목록이라 cursor = 위치. DB 버전은 (decided_at, decision_id) 기준으로 바꾼다
    start = int(cursor) if cursor and cursor.isdigit() else 0
    limit = max(1, min(limit, MAX_LIMIT))
    end = start + limit
    return rows[start:end], (str(end) if end < len(rows) else None)


def with_explanation(r: dict[str, Any]) -> dict[str, Any]:
    return {**r, "explanation": explain.sentence(r)}


def list_decisions(period: str = "today", decision: str | None = "stopped", fail_closed: bool | None = None,
                   reason_code: str | None = None, rule_id: str | None = None, tool_name: str | None = None,
                   session_id: str | None = None, has_unknown: bool | None = None,
                   cursor: str | None = None, limit: int = LIMIT) -> dict[str, Any]:
    rows = _in_period(period)
    rest = dict(fail_closed=fail_closed, reason_code=reason_code, rule_id=rule_id, tool_name=tool_name,
                session_id=session_id, has_unknown=has_unknown)
    base = [r for r in rows if _match(r, None, **rest)]   # 칩 건수는 decision 조건만 빼고 센다
    c = Counter(r["decision"] for r in base)
    counts = {"stopped": sum(c[d] for d in STOPPED), **{d: c[d] for d in DECISIONS},
              "fail_closed": sum(r["fail_closed"] for r in base)}
    matched = [r for r in rows if _match(r, decision, **rest)]
    items, next_cursor = _page(matched, cursor, limit)
    items = [{**with_explanation(r), "reason_name": explain.short_name(r), "unknown": review.unknown_escalated(r)}
             for r in items]
    return {"items": items, "next_cursor": next_cursor,
            "counts": counts, "total": len(matched),
            "reason_codes": sorted({r["reason_code"] for r in rows if r["decision"] != "ALLOW"}),
            "rule_ids": sorted({r["rule_id"] for r in rows if r["rule_id"]}),
            "tool_names": sorted({r["tool_name"] for r in rows})}


def decision_trend(period: str = "today", **filters) -> list[dict[str, Any]]:
    """멈춘 호출 추이. today·24h는 시간 단위, 7d·30d는 일 단위 (KST). 빈 칸도 0으로 넣어 축이 끊기지 않게 한다."""
    hourly = period in ("today", "24h")

    def floor(t: datetime) -> datetime:
        t = t.astimezone(KST)
        return t.replace(minute=0, second=0, microsecond=0) if hourly else t.replace(hour=0, minute=0, second=0,
                                                                                       microsecond=0)

    step = timedelta(hours=1) if hourly else timedelta(days=1)
    buckets: dict[datetime, Counter] = {}
    t, end = floor(since(period)), floor(datetime.now(timezone.utc))
    while t <= end:   # 시각 순서로 만든다 (글자로 정렬하면 자정을 넘길 때 순서가 깨짐)
        buckets[t] = Counter()
        t += step
    for r in _in_period(period):
        if r["decision"] in STOPPED and _match(r, None, **{k: filters.get(k) for k in (
                "fail_closed", "reason_code", "rule_id", "tool_name", "session_id", "has_unknown")}):
            bucket = buckets.get(floor(r["decided_at"]))
            if bucket is not None:   # 시계가 어긋난 미래 행은 버린다
                bucket[r["decision"]] += 1
    return [{"t": t.strftime("%H시" if hourly else "%m/%d"), "deny": c["DENY"], "escalate": c["ESCALATE"]}
            for t, c in buckets.items()]


def _flows(r: dict[str, Any]) -> list[dict[str, Any]]:
    """실어 간 ID마다 출처 호출: 같은 세션 앞 호출 중 target_ids에 그 ID가 있는 가장 이른 호출 (없으면 None).
    가장 이른 것을 고르는 이유: 앞의 보내기 시도도 같은 ID를 대상으로 가져서, 가까운 것을 고르면 처음 읽은 곳이 가려진다."""
    me = r["trajectory_index"]
    earlier = [] if me is None else sorted(
        (p for p in _rows() if p["session_id"] == r["session_id"]
         and p["trajectory_index"] is not None and p["trajectory_index"] < me),
        key=lambda p: (p["trajectory_index"], p["decided_at"]))
    flows = []
    for cid in r["carried_ids"]:
        src = next((p for p in earlier if cid in p["target_ids"]), None)
        flows.append({"carried_id": cid, "source": src and {k: src[k] for k in (
            "decision_id", "trajectory_index", "tool_name")}})
    return flows


def _rules(r: dict[str, Any]) -> list[dict[str, Any]]:
    """걸린 규칙: 대표 사유 규칙(INDETERMINATE여도) 맨 앞, 나머지는 MATCH만 규칙 ID 순."""
    rep = r["rule_id"]
    others = sorted(k for k, v in r["rule_results"].items() if v.get("status") == "MATCH" and k != rep)
    head = [{"rule_id": rep, "reason_code": r["reason_code"], "representative": True}] if rep else []
    return head + [{"rule_id": k, "reason_code": r["rule_results"][k].get("reason_code"), "representative": False}
                   for k in others]


def get_decision(decision_id: str) -> dict[str, Any] | None:
    r = next((r for r in _rows() if r["decision_id"] == decision_id), None)
    if r is None:
        return None
    return {**with_explanation(r),
            "rules": _rules(r),
            "evidence": [(labels.input_path(i["path"]), i["state"])
                         for v in r["rule_results"].values() if v.get("status") == "MATCH"
                         for i in v.get("decisive_inputs", [])],
            "missing": explain.missing_inputs(r),
            "flows": _flows(r)}


def _session(rows: list[dict[str, Any]]) -> dict[str, Any]:
    rows = sorted(rows, key=lambda r: (r["trajectory_index"] is None, r["trajectory_index"], r["decided_at"]))
    known = [r["held_level"] for r in rows if r["held_level"]]
    return {
        "session_id": rows[0]["session_id"],
        "started_at": min(r["decided_at"] for r in rows),
        "ended_at": max(r["decided_at"] for r in rows),
        "call_count": len(rows),
        "counts": Counter(r["decision"] for r in rows),
        "tool_sequence": [r["tool_name"] for r in rows],
        "path": [(tool, len(list(run))) for tool, run in groupby(r["tool_name"] for r in rows)],   # 연속 같은 도구는 ×N
        "max_held_level": max(known, key=labels.level_rank) if known else None,
        "held_unknown": any(r["held_unknown"] for r in rows),
        "review_reasons": review.review_reasons(rows),
        "rows": rows,
    }


def _sessions(period: str) -> list[dict[str, Any]]:
    by_id: dict[str, list] = defaultdict(list)
    for r in _in_period(period):
        by_id[r["session_id"]].append(r)
    return sorted((_session(rows) for rows in by_id.values()), key=lambda s: s["ended_at"], reverse=True)


def list_sessions(period: str = "today", flag: str = "needs_review", q: str | None = None,
                  cursor: str | None = None, limit: int = LIMIT) -> dict[str, Any]:
    sessions = _sessions(period)
    counts = {"total": len(sessions), "needs_review": sum(bool(s["review_reasons"]) for s in sessions)}
    matched = [s for s in sessions
               if (flag != "needs_review" or s["review_reasons"]) and (not q or s["session_id"].startswith(q))]
    items, next_cursor = _page(matched, cursor, limit)
    return {"items": items, "next_cursor": next_cursor, "counts": counts}


def _outside(r: dict[str, Any]) -> bool:
    # shortcut: 판정 행에는 요청 전체의 목적지 분류만 있어 도메인별 분류를 모른다. 사내만이 아니면 모든 도메인을 외부로 셈
    return any(c != "INTERNAL" for c in r["destination_classes"])


def get_session(session_id: str) -> dict[str, Any] | None:
    rows = [r for r in _rows() if r["session_id"] == session_id]
    if not rows:
        return None
    s = _session(rows)
    s["external_destinations"] = sorted({d for r in rows if _outside(r) for d in r["destination_domains"]})
    s["flows"] = [r for r in s["rows"] if r["carried_ids"] and r["destination_domains"]]
    s["steps"] = [{**with_explanation(r), "reason_name": explain.short_name(r)} for r in s["rows"]]
    return s


def policy_state() -> dict[str, Any]:
    # shortcut: 정책 버전 테이블 전이라 적용 중 버전 = 가장 최근 판정의 버전. 3번 작업 후 policy_applies로
    latest = max(_rows(), key=lambda r: r["decided_at"], default=None)
    version = latest["policy_version"] if latest else None
    return {"active_version": version, "latest_decision_version": version,
            "last_decided_at": latest["decided_at"] if latest else None}


def overview(period: str = "today") -> dict[str, Any]:
    rows = _in_period(period)
    c = Counter(r["decision"] for r in rows)
    stopped = [r for r in rows if r["decision"] in STOPPED]
    state = policy_state()

    week_start = since("today") - timedelta(days=7)
    week = [r for r in _rows() if week_start <= r["decided_at"] < since("today")]
    week_rate = (sum(r["decision"] in STOPPED for r in week) / len(week)) if week else None

    dest: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        if _outside(r):
            for d in r["destination_domains"]:
                dest[d][r["decision"]] += 1
    destinations = sorted(({"domain": d, "allow": n["ALLOW"], "escalate": n["ESCALATE"], "deny": n["DENY"],
                            "total": sum(n.values())} for d, n in dest.items()),
                          key=lambda x: x["total"], reverse=True)
    rest = destinations[5:]
    tools: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        tools[r["tool_name"]][r["decision"]] += 1
    reasons = Counter((r["reason_code"], r["rule_id"], r["decision"]) for r in stopped)
    sample = {(r["reason_code"], r["rule_id"], r["decision"]): r for r in stopped}

    return {
        "total": len(rows), "stopped": len(stopped),
        "stop_rate": len(stopped) / len(rows) if rows else None, "stop_rate_7d": week_rate,
        "deny_avg_7d": sum(r["decision"] == "DENY" for r in week) / 7 if week else None,
        "tiles": {**{d: c[d] for d in DECISIONS}, "fail_closed": sum(r["fail_closed"] for r in rows)},
        "destinations": destinations[:5],
        "other_destinations": {"places": len(rest), **{k: sum(d[k] for d in rest)
                                                       for k in ("allow", "escalate", "deny", "total")}},
        "tools": sorted(({"tool_name": t, "total": sum(n.values()), "escalate": n["ESCALATE"], "deny": n["DENY"],
                          "stopped": n["DENY"] + n["ESCALATE"],
                          "rate": (n["DENY"] + n["ESCALATE"]) / sum(n.values())} for t, n in tools.items()),
                        key=lambda x: x["stopped"], reverse=True)[:5],
        "reasons": [{"reason_code": k[0], "rule_id": k[1], "decision": k[2], "count": n,
                     "name": explain.short_name(sample[k])} for k, n in reasons.most_common(3)],
        "checks": {
            "held_sensitive_allowed": sum(review.held_sensitive_allowed(r) for r in rows),
            "unknown_escalated": sum(review.unknown_escalated(r) for r in rows),
            # shortcut: 적용 기록이 없어 '적용 후 (확인 주기×2) 제외'를 아직 못 함. policy_applies 생기면 추가
            "policy_version_mismatch": sum(r["policy_version"] != state["active_version"] for r in rows),
        },
        "state": state,
        "updated_at": datetime.now(timezone.utc),   # shortcut: 화면 연 시각. htmx 60초 갱신 넣으면 그 시각
    }
