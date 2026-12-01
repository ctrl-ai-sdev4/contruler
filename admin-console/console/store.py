"""화면과 DB 사이의 약속 (설계 문서 7절). 화면은 이 모듈의 함수만 부른다.

shortcut: 지금은 fixtures/decisions.json(PD tools/export_audit_rows.py로 만든 실제 판정 행)을 메모리에서 읽는다.
정책 버전·적용 기록은 fixtures/policy_*.json (CONSOLE_DATA_DIR). DB 마이그레이션 후(CTRLAI-141) 같은 함수를 SQL 버전으로 바꾼다.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import threading
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from functools import cache, lru_cache
from itertools import groupby
from pathlib import Path
from typing import Any

from console import explain, labels, policy_check, review
from console import database
from console.projection import row_shape
from contextvars import ContextVar

_request_cache = ContextVar('console_request_rows', default=None)


def _db_rows(**filters):
    from console.postgres_repository import Repository
    cache = _request_cache.get()
    key = tuple(sorted(filters.items()))
    if cache is not None and key in cache:
        return cache[key]
    rows = Repository().rows(**filters)
    if cache is not None:
        cache[key] = rows
    return rows


def _session_key(row):
    return row.get('session_ref') or row['session_id']


def _held_unknown(rows):
    values=[r.get('held_unknown') for r in rows]
    return True if True in values else None if None in values else False

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "decisions.json"
# 정책 버전·적용 기록 JSON이 있는 폴더. 기본은 fixtures/, 테스트·로컬 실험은 CONSOLE_DATA_DIR로 바꾼다
DATA_DIR = Path(os.environ.get("CONSOLE_DATA_DIR") or FIXTURE.parent)
KST = timezone(timedelta(hours=9))
PERIODS = ("today", "24h", "7d", "30d")
SESSION_FLAGS = ("needs_review", "all", "by_user", "undecided")   # by_user = 직원별 표 (DB 모드)
DECISIONS = ("ALLOW", "DENY", "ESCALATE", "TRANSFORM")
STOPPED = ("DENY", "ESCALATE")   # 실행 전에 멈춘 판정. 변환(원래 요청 실행 안 함, ADR-054)을 넣을지는 미정 — 11-16 문구만 고침
LIMIT, MAX_LIMIT = 50, 200
LIST_MAX = 1000   # 화면 목록(판정·세션) '더 보기'로 늘릴 수 있는 최대. 넘으면 검색으로 좁힌다


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def _rows() -> tuple[dict[str, Any], ...]:
    """DATA_DIR/decisions.jsonl이 있으면 그 기록(목데이터 또는 PD DECISION_AUDIT_PATH)을, 없으면 fixture를 읽는다."""
    if database.enabled():
        return _db_rows()
    path = DATA_DIR / "decisions.jsonl"
    if path.exists():
        st = path.stat()
        return _jsonl_rows(path, (st.st_mtime_ns, st.st_size))[0]   # 파일이 바뀌면 다시 읽는다
    return _fixture_rows()


def _clean(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """실제 Runtime 기록의 빈 값 맞추기. held_unknown 없음(NULL) = 수집 안 됨 → 모름 ('없음'으로 보이면 안전해 보임).
    reason_code 'UNKNOWN' = 기록 없음 (PD 사유 코드에 'UNKNOWN' 단독은 없음)."""
    return [{**r, "held_unknown": True if r.get("held_unknown") is None else r["held_unknown"],
             "reason_code": None if r.get("reason_code") == "UNKNOWN" else r.get("reason_code"),
             # 직원·기기는 DB 기록에만 있다. 파일 모드는 None → 화면에서 숨김
             "user_id": r.get("user_id"), "device_id": r.get("device_id"),
             # 실제 실행 여부는 DB(runtime_status)에만 있다. tracked = 실행 기록을 받는 모드, None = 결과 미보고
             "execution_tracked": "execution" in r, "execution": r.get("execution")} for r in map(row_shape, rows)]


def unreadable_lines() -> int:
    """판정 기록에서 읽지 못하고 건너뛴 줄 수 (Overview에 보여 준다). fixture는 0."""
    if database.enabled():
        return 0
    path = DATA_DIR / "decisions.jsonl"
    if not path.exists():
        return 0
    st = path.stat()
    return _jsonl_rows(path, (st.st_mtime_ns, st.st_size))[1]


@lru_cache(maxsize=1)
def _jsonl_rows(path: Path, _stamp: tuple[int, int]) -> tuple[tuple[dict[str, Any], ...], int]:
    """(판정 행, 읽지 못한 줄 수). 깨진 줄 하나 때문에 화면 전체가 멈추지 않게 건너뛰고 센다
    (예: PD가 줄을 쓰다 죽은 뒤 다시 켜져 그 뒤에 이어 붙인 줄)."""
    # 마지막 줄바꿈 뒤는 PD가 아직 쓰는 중일 수 있어 버린다
    lines = path.read_text(encoding="utf-8", errors="replace").split("\n")[:-1]
    rows, bad = [], 0
    for line in filter(None, lines):
        try:
            r = json.loads(line)
            rows.append({**r, "decided_at": _parse(r["decided_at"])})
        except (ValueError, KeyError, TypeError, AttributeError):
            bad += 1
    return tuple(review.latest_per_evaluation(_clean(rows))), bad


@cache
def _fixture_rows() -> tuple[dict[str, Any], ...]:
    """fixture 시각을 옮겨 가장 최근 판정이 1분 전이 되게 한다 (시연 화면에 '오늘'로 보이도록)."""
    rows = [{**r, "decided_at": _parse(r["decided_at"])} for r in json.loads(FIXTURE.read_text())]
    shift = datetime.now(timezone.utc) - timedelta(minutes=1) - max(r["decided_at"] for r in rows)
    # 같은 실행에서 만든 행은 시각이 거의 같으니 순서대로 몇 초씩 벌린다 (세션 흐름이 보이게)
    for i, r in enumerate(sorted(rows, key=lambda r: r["decided_at"])):
        r["decided_at"] = r["decided_at"] + shift - timedelta(seconds=37 * (len(rows) - 1 - i))
    return tuple(review.latest_per_evaluation(_clean(rows)))


def _day(t: datetime):
    """날짜 구분 줄의 날짜: 화면과 같은 KST 기준."""
    return t.astimezone(KST).date()


def since(period: str, now: datetime | None = None) -> datetime:
    now = now or datetime.now(timezone.utc)
    if period == "today":
        return now.astimezone(KST).replace(hour=0, minute=0, second=0, microsecond=0)
    return now - {"24h": timedelta(hours=24), "7d": timedelta(days=7), "14d": timedelta(days=14),
                  "30d": timedelta(days=30)}[period]


CUSTOM_MAX_DAYS = 366
TREND_MAX_DAYS, TREND_MAX_WEEKS = 31, 26   # 보고서 추이: 31일 넘으면 주별, 26주 넘으면 월별 (막대 수를 A4 폭에 맞춤)


def _custom(period: str) -> tuple[date, date] | None:
    """직접 고른 기간 "YYYY-MM-DD~YYYY-MM-DD" (KST 날짜, 끝 날 포함)의 (시작일, 끝일). 형식이 아니면 None."""
    a, sep, b = period.partition("~")
    try:
        return (date.fromisoformat(a), date.fromisoformat(b)) if sep else None
    except ValueError:
        return None


def _moment(period: str) -> tuple[datetime, datetime] | None:
    """시각까지 고른 기간 "YYYY-MM-DDTHH:MM~YYYY-MM-DDTHH:MM" (KST, 끝 시각 미포함)의 (시작, 끝). 형식이 아니면 None (R4, 11-22)."""
    a, sep, b = period.partition("~")
    if not sep or "T" not in a or "T" not in b:
        return None
    try:
        return datetime.fromisoformat(a).replace(tzinfo=KST), datetime.fromisoformat(b).replace(tzinfo=KST)
    except ValueError:
        return None


def moment_range(period: str, now: datetime | None = None) -> bool:
    """고를 수 있는 시각 기간인지: 시작 < 끝 <= 지금(+1분), 1년(366일) 이내. 판정 목록·세션만 받는다 (보고서는 날짜 단위)."""
    ab = _moment(period)
    now = now or datetime.now(timezone.utc)
    return bool(ab) and ab[0] < ab[1] <= now + timedelta(minutes=1) and ab[1] - ab[0] <= timedelta(days=CUSTOM_MAX_DAYS)


def _is_custom(period: str) -> bool:
    """직접 고른 기간(날짜 또는 시각)인지. 정해진 기간(today·7d 등)은 끝이 '지금'이다."""
    return _custom(period) is not None or _moment(period) is not None


def custom_range(period: str, now: datetime | None = None) -> bool:
    """고를 수 있는 직접 기간인지: 시작 <= 끝 <= 오늘(KST), 1년(366일) 이내."""
    ab = _custom(period)
    today = (now or datetime.now(timezone.utc)).astimezone(KST).date()
    return bool(ab) and ab[0] <= ab[1] <= today and (ab[1] - ab[0]).days < CUSTOM_MAX_DAYS


def fit_range(period: str, now: datetime | None = None) -> tuple[str | None, str | None]:
    """직접 고른 기간을 되는 선으로 맞춘다 (11-13: 오류 화면 대신). 뒤집힘 → 바꿈, 오늘 뒤 → 오늘, 1년 넘음 → 끝일부터 1년.
    (맞춘 기간, 맞췄으면 알림 문장). 날짜가 아니면 (None, None)."""
    ab = _custom(period)
    if ab is None:
        return None, None
    today = (now or datetime.now(timezone.utc)).astimezone(KST).date()
    a, b = sorted(ab)
    b = min(b, today)
    a = min(max(a, b - timedelta(days=CUSTOM_MAX_DAYS - 1)), b)
    fixed = f"{a}~{b}"
    return fixed, None if fixed == period else f"고른 기간을 {a:%Y.%m.%d} – {b:%Y.%m.%d}로 맞췄어요 (오늘까지 · 최대 1년)"


def bounds(period: str, now: datetime | None = None) -> tuple[datetime, datetime]:
    """기간의 [시작, 끝). 정해진 기간은 지금부터 거꾸로, 직접 고른 기간은 시작일 0시 ~ 끝일 다음 날 0시 (지금을 넘지 않음)."""
    now = now or datetime.now(timezone.utc)
    if m := _moment(period):
        return m[0], min(m[1], now)
    ab = _custom(period)
    if ab is None:
        return since(period, now), now
    start = datetime(ab[0].year, ab[0].month, ab[0].day, tzinfo=KST)
    return start, min(start + timedelta(days=(ab[1] - ab[0]).days + 1), now)


def _in_period(period: str) -> list[dict[str, Any]]:
    start, end = bounds(period)
    custom = _is_custom(period)
    if database.enabled():
        return list(_db_rows(start=start, end=end)) if custom else list(_db_rows(start=start))
    if not custom:
        end = datetime.max.replace(tzinfo=timezone.utc)
    return sorted((r for r in _rows() if start <= r["decided_at"] < end), key=lambda r: r["decided_at"], reverse=True)


def undecided(period: str) -> dict[str, int] | None:
    """판정 없이 끝난 호출 수 (11-16). 판정 행이 없어 _rows()에 안 잡힌다. 파일 모드는 실행 기록이 없어 None."""
    if not database.enabled():
        return None
    from console.postgres_repository import Repository
    start, end = bounds(period)
    c = Repository().undecided(start=start, end=end if _is_custom(period) else None)   # _in_period와 같은 범위
    n, unknown, failed = c.get("NOT_EXECUTED", 0), c.get("EXECUTION_UNKNOWN", 0), c.get("FAILED", 0)
    return {"not_executed": n, "unknown": unknown, "failed": failed, "total": n + unknown + failed}


def _undecided_in_period(period: str) -> list[dict[str, Any]] | None:
    """기간 안 판정 없는 호출 (세션 정보 포함). 파일 모드 None."""
    if not database.enabled():
        return None
    from console.postgres_repository import Repository
    start, end = bounds(period)
    return list(Repository().undecided_calls(start=start, end=end if _is_custom(period) else None))


def _undecided_session(calls: list[dict[str, Any]]) -> dict[str, Any]:
    """판정 행이 하나도 없는 세션: 판정 없는 호출만으로 만든 세션 (11-16). 판정·등급 칸은 비움."""
    calls = sorted(calls, key=lambda c: c["received_at"])
    first = calls[0]
    return {"session_id": first["session_id"], "session_ref": first["session_ref"], "company_id": first.get("company_id"),
            "user_id": first.get("user_id"), "device_id": first.get("device_id"),
            "started_at": first["received_at"], "ended_at": calls[-1]["received_at"], "call_count": len(calls),
            "counts": Counter(), "tool_sequence": [c["tool_name"] for c in calls],
            "path": [(tool, len(list(run))) for tool, run in groupby(c["tool_name"] for c in calls)],
            "max_held_level": None, "held_unknown": None,   # 근거 수집 전에 끝남 → '미수집'
            "checks": {}, "held_out": False, "held_internal": False, "external_destinations": [], "rows": [],
            "dots": [None] * len(calls), "undecided_calls": calls}


def _add_undecided(s: dict[str, Any], calls) -> None:
    if calls:
        s["call_count"] += len(calls)
        s["started_at"] = min(s["started_at"], *(c["received_at"] for c in calls))
        s["ended_at"] = max(s["ended_at"], *(c["received_at"] for c in calls))
        # 목록 점: 판정 없는 호출(None = 회색)을 받은 시각 자리에 (흐름 띠 · 호출 순서와 같은 규칙)
        s["dots"] = [None if t.get("undecided") else t["decision"]
                     for t in _with_undecided(s["rows"], sorted(calls, key=lambda c: c["received_at"]))]


def _session_hit(s: dict[str, Any], q: str) -> bool:
    return any(_found(r, q) for r in s["rows"]) or any(
        _found({**c, "destination_domains": (), "target_ids": ()}, q) for c in s.get("undecided_calls", ()))


def _undecided_calls(session_id: str) -> list[dict[str, Any]]:
    if not database.enabled():
        return []
    from console.postgres_repository import Repository
    return list(Repository().undecided_calls(session=session_id))


def _with_undecided(steps: list[dict[str, Any]], extra: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """판정 없는 호출을 받은 시각 자리에 끼운다. 판정 줄 순서는 그대로 (11-16).
    shortcut: 판정 줄은 판정 시각 기준이라 몇 초 차이로 앞뒤가 바뀔 수 있음, trajectory_index가 runtime_status에 생기면 그걸로."""
    out, extra = [], [{**u, "undecided": True, "decided_at": u["received_at"]} for u in extra]
    for t in steps:
        while extra and extra[0]["received_at"] < t["decided_at"]:
            out.append(extra.pop(0))
        out.append(t)
    return out + extra


def _found(r: dict[str, Any], q: str) -> bool:
    """검색 1칸: 세션 ID · 목적지 도메인 · 대상 ID 중 하나에 들어 있으면 (부분 일치, 대소문자 무시)."""
    q = q.lower()
    return any(q in v.lower() for v in [r["session_id"], r.get('user_id') or '',r.get('device_id') or '',*r["destination_domains"], *r["target_ids"]])


def held_group(r: dict[str, Any]) -> str:
    """호출 전 데이터 등급 묶음. 모르는 결과가 섞이면 낮은 등급으로 치지 않는다 (labels.held와 같은 기준)."""
    if labels.is_sensitive(r["held_level"]):
        return "sensitive"
    if r.get('held_unknown') is None and r.get('summary_status'):
        return 'unknown'
    if r["held_unknown"]:
        return "unknown"
    return "normal" if r["held_level"] else "none"


# 한 호출에 목적지가 여러 곳이면 가장 바깥 하나로 센다. 외부로 확인된 쪽을 모름보다 우선 (11-07 결정)
OUTER_RANK = {"INTERNAL": 0, "TRUSTED_EXTERNAL": 1, "UNKNOWN": 2, "EXTERNAL": 3}
FLOW_COLS = ("INTERNAL", "TRUSTED_EXTERNAL", "EXTERNAL", "UNKNOWN")   # 화면 열 순서
HELD_GROUPS = ("sensitive", "normal", "unknown", "none")


def outer_class(r: dict[str, Any]) -> str | None:
    """목적지 분류 중 가장 바깥. 처음 보는 분류 값은 모름으로 친다."""
    return max(r["destination_classes"], key=lambda c: OUTER_RANK.get(c, OUTER_RANK["UNKNOWN"]), default=None)


def _dest_top_is(r: dict[str, Any], dest_top: str) -> bool:
    top = outer_class(r)
    if dest_top == "beyond":   # 사내가 아닌 곳 = 회사 밖. 확인할 것 카드와 같은 기준
        return top not in (None, "INTERNAL")
    if dest_top == "any":   # 목적지가 하나라도 있는 호출 (사내·등록된 외부·외부·모름 전부)
        return top is not None
    return top in ("EXTERNAL", "UNKNOWN") if dest_top == "outside" else top == dest_top


def _rule_result_is(r: dict[str, Any], check: str) -> bool:
    """check = '규칙:상태' (쉼표로 여럿이면 하나라도). 결정한 규칙만이 아니라 함께 검사한 규칙 결과 전체에서 찾는다."""
    for one in check.split(","):
        rule, _, status = one.partition(":")
        if (r["rule_results"].get(rule) or {}).get("status") == status:
            return True
    return False


METHODS = ("AUTH", "TRJ", "INV", "UNC")   # 규칙 종류 = 대표 사유 규칙 ID 앞부분


def _method(r: dict[str, Any]) -> str:
    """개요 '어떤 방식으로 잡았나'와 판정 목록 종류 필터가 같이 쓰는 기준. NONE = 규칙 없이 막힘(시스템 오류)."""
    return "NONE" if r["fail_closed"] or not r["rule_id"] else r["rule_id"].split("-")[0]


def _match(r: dict[str, Any], decision: str | None, fail_closed: bool | None, reason_code: str | None,
           rule_id: str | None, tool_name: str | None, session_id: str | None, has_unknown: bool | None,
           q: str | None = None, dest_class: str | None = None, held: str | None = None,
           check: str | None = None, domain: str | None = None, dest_top: str | None = None,
           policy_version: str | None = None, user_id: str | None = None, execution: str | None = None,
           answer: str | None = None) -> bool:
    if decision == "stopped" and r["decision"] not in STOPPED:
        return False
    if decision in DECISIONS and r["decision"] != decision:
        return False
    return ((fail_closed is None or r["fail_closed"] == fail_closed)
            and (not reason_code or r["reason_code"] == reason_code)
            and (not rule_id or (_method(r) == rule_id if rule_id in METHODS else r["rule_id"] == rule_id))
            and (not tool_name or r["tool_name"] == tool_name)
            and (not session_id or _session_key(r) == session_id)
            and (not user_id or r.get("user_id") == user_id)
            and (execution != "unknown" or _result_unknown(r))
            and (execution != "check" or _execution_check(r) is not None)
            # 사용자 응답 = 승인 요청에만 있음. none = 사용자 응답 기록 없음
            and (not answer or (r["decision"] == "ESCALATE" and (r.get("user_decision") or "none") == answer))
            and (has_unknown is None or review.unknown_escalated(r) == has_unknown)
            and (not q or _found(r, q))
            and (not dest_class or dest_class in r["destination_classes"])
            and (not held or held_group(r) == held)
            and (not check or _rule_result_is(r, check))
            and (not dest_top or _dest_top_is(r, dest_top))
            and (not policy_version or r["policy_version"] == policy_version)
            # 검색칸(부분 일치)과 달리 정확히 같은 도메인만
            and (not domain or domain.lower() in (d.lower() for d in r["destination_domains"])))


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
                   q: str | None = None, dest_class: str | None = None, held: str | None = None,
                   check: str | None = None, domain: str | None = None, dest_top: str | None = None,
                   policy_version: str | None = None, user_id: str | None = None, execution: str | None = None,
                   answer: str | None = None, cursor: str | None = None, limit: int = LIMIT, n: int | None = None,
                   needs: str | None = None) -> dict[str, Any]:
    """n = 화면: 앞에서부터 n개 ('더 보기'는 n을 늘려 이어 붙임). n 없으면 cursor·limit 넘김 (CSV)."""
    rows = _in_period(period)
    check = check if check and ":" in check else None   # '규칙:상태' 모양이 아니면 조건 없음
    rest = dict(fail_closed=fail_closed, reason_code=reason_code, rule_id=rule_id, tool_name=tool_name,
                session_id=session_id, has_unknown=has_unknown, q=q, dest_class=dest_class, held=held,
                check=check, domain=domain, dest_top=dest_top, policy_version=policy_version, user_id=user_id, execution=execution, answer=answer)
    # needs = Overview '지금 확인할 것' 카드에서 옴: 그 종류의 확인할 호출만 (반복 시도는 세션을 봐야 해서 _match 밖)
    only = {r["decision_id"] for r in _checks(rows)[needs]} if needs in review.CHECK_KINDS else None
    base = [r for r in rows if _match(r, None, **rest) and (only is None or r["decision_id"] in only)]   # 칩 건수는 decision 조건만 빼고 센다
    c = Counter(r["decision"] for r in base)
    counts = {"all": len(base), "stopped": sum(c[d] for d in STOPPED), **{d: c[d] for d in DECISIONS},
              "fail_closed": sum(r["fail_closed"] for r in base)}
    matched = [r for r in base if _match(r, decision, **rest)]
    if n is None:
        start = int(cursor) if cursor and cursor.isdigit() else 0
        items, next_cursor = _page(matched, cursor, limit)
    else:
        start, n = 0, max(1, min(n, LIST_MAX))
        items, next_cursor = matched[:n], None
    # i = 원래 순번: ×N 묶음 뒤에도 '더 보기'로 새로 붙은 첫 줄을 찾는다
    items = [{**with_explanation(r), "reason_name": explain.short_name(r), "act": explain.action_line(r), "unknown": review.unknown_escalated(r),
              "i": start + k, "day": _day(r["decided_at"])} for k, r in enumerate(items)]
    return {"items": items, "next_cursor": next_cursor, "n": n, "more": n is not None and len(matched) > n,
            "day_counts": Counter(_day(r["decided_at"]) for r in matched),   # 날짜 구분 줄: 그날 조건에 맞는 전체 수
            "today": _day(datetime.now(timezone.utc)),
            "counts": counts, "total": len(matched),
            # 세션 조건 칩에 보일 이름 (주소에는 구분 키)
            "session_name": next((r["session_id"] for r in rows if _session_key(r) == session_id), session_id),
            "reason_codes": sorted({r["reason_code"] for r in rows if r["decision"] != "ALLOW" and r["reason_code"]}),
            "rule_ids": sorted({r["rule_id"] for r in rows if r["rule_id"]}),
            "tool_names": sorted({r["tool_name"] for r in rows}),
            "user_ids": sorted({r["user_id"] for r in rows if r["user_id"]}),   # 파일 모드 = 빈 목록 → 필터 숨김
            "dest_classes": sorted({c for r in rows for c in r["destination_classes"]}),
            "domains": sorted({d.lower() for r in rows for d in r["destination_domains"]}),
            # 통과(NOT_MATCH)는 고를 일이 없어 빼고, 일치·판단 보류만
            "checks": sorted({(k, v.get("status")) for r in rows for k, v in r["rule_results"].items()
                              if v.get("status") in ("MATCH", "INDETERMINATE")})}


def decision_trend(period: str = "today") -> list[dict[str, Any]]:
    """판정 추이 (차단·승인 요청·변환·전체). today·24h는 시간 단위, 7d·30d는 일 단위 (KST). 빈 칸도 0으로 넣어 축이 끊기지 않게 한다."""
    m = _moment(period)
    hourly = period in ("today", "24h") or bool(m and m[1] - m[0] <= timedelta(days=2))   # 시각 기간이 짧으면 시간 단위

    def floor(t: datetime) -> datetime:
        t = t.astimezone(KST)
        return t.replace(minute=0, second=0, microsecond=0) if hourly else t.replace(hour=0, minute=0, second=0,
                                                                                       microsecond=0)

    step = timedelta(hours=1) if hourly else timedelta(days=1)
    buckets: dict[datetime, Counter] = {}
    start, stop = bounds(period)
    t, end = floor(start), floor(stop - timedelta(microseconds=1))   # 직접 고른 기간의 끝은 다음 날 0시라 그 칸은 빼기
    while t <= end:   # 시각 순서로 만든다 (글자로 정렬하면 자정을 넘길 때 순서가 깨짐)
        buckets[t] = Counter()
        t += step
    # 24h·7d·30d는 이번 칸 포함 24·7·30칸만 (11-08). 거꾸로 세면 걸치는 첫 칸이 하나 더 생겨 '7일인데 8칸'이 됨
    keep = {"24h": 24, "7d": 7, "14d": 14, "30d": 30}.get(period)
    if keep:
        buckets = dict(list(buckets.items())[-keep:])
    for r in _in_period(period):
        bucket = buckets.get(floor(r["decided_at"]))
        if bucket is not None:   # 시계가 어긋난 미래 행은 버린다
            bucket[r["decision"]] += 1
            bucket["total"] += 1
    return [{"t": t.strftime("%H시" if hourly else "%m/%d"), "deny": c["DENY"], "escalate": c["ESCALATE"],
             "transform": c["TRANSFORM"], "allow": c["ALLOW"], "total": c["total"]} for t, c in buckets.items()]


def _flows(r: dict[str, Any], session: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """실어 간 ID마다 출처 호출: 같은 세션 앞 호출 중 target_ids에 그 ID가 있는 가장 이른 호출 (없으면 None).
    가장 이른 것을 고르는 이유: 앞의 보내기 시도도 같은 ID를 대상으로 가져서, 가까운 것을 고르면 처음 읽은 곳이 가려진다."""
    me = r["trajectory_index"]
    earlier = [] if me is None else sorted(
        (p for p in session if p["trajectory_index"] is not None and p["trajectory_index"] < me),
        key=lambda p: (p["trajectory_index"], p["decided_at"]))
    flows = []
    for cid in r["carried_ids"]:
        src = next((p for p in earlier if cid in p["target_ids"]), None)
        # earlier: 앞 호출에서 옴 / here: 이 호출이 처음 다룬 데이터(읽기 호출) / unknown: 근거를 못 찾음
        origin = "earlier" if src else ("here" if cid in r["target_ids"] else "unknown")
        flows.append({"carried_id": cid, "origin": origin, "source": src and {k: src[k] for k in (
            "decision_id", "trajectory_index", "tool_name")}})
    return flows


def _rules(r: dict[str, Any]) -> list[dict[str, Any]]:
    """기본 목록: 대표 사유 규칙(INDETERMINATE여도) 맨 앞, 나머지는 일치 → 판단 보류 순, 같은 칸 안은 규칙 ID 순.
    판단 보류는 승인 요청의 원인이라 대표가 아니어도 전부 보인다 (11-25)."""
    rep = r["rule_id"]
    others = sorted((k for k, v in r["rule_results"].items() if v.get("status") in _CHECK_ORDER and k != rep),
                    key=lambda k: (_CHECK_ORDER[r["rule_results"][k]["status"]], k))
    head = [{"rule_id": rep, "reason_code": r["reason_code"], "representative": True}] if rep else []
    return head + [{"rule_id": k, "reason_code": r["rule_results"][k].get("reason_code"), "representative": False}
                   for k in others]


def get_decision(decision_id: str) -> dict[str, Any] | None:
    r = next((r for r in (_db_rows(decision_id=decision_id) if database.enabled() else _rows()) if r["decision_id"] == decision_id), None)
    if r is None:
        return None
    return {**with_explanation(r),
            "rules": _rules(r),
            "evidence": [(labels.input_path(i["path"]), labels.evidence_state(i["state"]))
                         for v in r["rule_results"].values() if v.get("status") == "MATCH"
                         for i in v.get("decisive_inputs", [])],
            "missing": explain.missing_inputs(r),
            "allow_reasons": explain.allow_reasons(r),
            "basis": [*explain.approval_basis(r), *filter(None, [explain.bulk_basis(r)])] if r["decision"] == "ESCALATE" else [],
            "checked": _checked(r),
            "flows": _flows(r, list(_db_rows(session=_session_key(r))) if database.enabled() else [p for p in _rows() if _session_key(p) == _session_key(r)]),
            "policy_version_no": version_no(r["policy_version"])}


def version_no(policy_version: str) -> int | None:
    """판정 기록의 버전 이름(core+enterprise) → 버전 기록 번호. 기록에 없으면 None (링크 없이 글자만)."""
    return next((v["version_no"] for v in _read("policy_versions.json") if _policy_version(v) == policy_version), None)


_CHECK_ORDER = {"MATCH": 0, "INDETERMINATE": 1}   # 그 외(NOT_MATCH 등) = 통과


def _checked(r: dict[str, Any]) -> dict[str, Any]:
    """함께 검사한 규칙: rule_results 전부를 일치 · 판단 보류 · 통과로 센다. 막대는 그 순, 같은 칸 안에서는 결정한 규칙 먼저."""
    bar = sorted(((k, v.get("status")) for k, v in r["rule_results"].items()),
                 key=lambda x: (_CHECK_ORDER.get(x[1], 2), x[0] != r["rule_id"], x[0]))
    n = Counter(_CHECK_ORDER.get(s, 2) for _, s in bar)
    rows = [{"rule_id": k, "status": s, "reason_code": r["rule_results"][k].get("reason_code"),
             "missing": list(dict.fromkeys(labels.input_path(p) for p in r["rule_results"][k].get("missing_inputs") or []))}
            for k, s in bar]   # '규칙 모두 보기' 줄: 막대와 같은 순서, 빠진 근거는 사람이 읽는 이름 (중복 제거)
    return {"total": len(bar), "match": n[0], "indeterminate": n[1], "pass": n[2], "bar": bar, "rows": rows}


def patterns(decision_id: str, period: str) -> list[dict[str, Any]]:
    """같은 패턴: 기간 안 멈춘 판정 중 같은 세션 / 같은 목적지(없으면 같은 도구) / 같은 규칙인 것의 수.
    목적지는 첫 도메인, 대소문자 무시. 규칙이 없으면(시스템 오류) 규칙 칸은 뺀다."""
    r = next((x for x in _rows() if x["decision_id"] == decision_id), None)
    if r is None:
        return []
    stopped = [x for x in _in_period(period) if x["decision"] in STOPPED]
    out = [("session", _session_key(r), lambda x: _session_key(x) == _session_key(r))]
    if r["destination_domains"]:
        dest = r["destination_domains"][0]
        out.append(("destination", dest, lambda x: dest.lower() in (d.lower() for d in x["destination_domains"])))
    else:
        out.append(("tool", r["tool_name"], lambda x: x["tool_name"] == r["tool_name"]))
    if r["rule_id"]:
        out.append(("rule", r["rule_id"], lambda x: x["rule_id"] == r["rule_id"]))
    # value = 목록 조건(세션은 구분 키), label = 화면에 보일 값
    return [{"kind": k, "value": v, "label": r["session_id"] if k == "session" else v, "count": sum(map(f, stopped))}
            for k, v, f in out]


def _call_order(r: dict[str, Any]):
    return (r["trajectory_index"] is None, r["trajectory_index"], r["decided_at"])


def _checks(rows) -> dict[str, list[dict[str, Any]]]:
    """확인할 호출을 종류별로, 최근 것 먼저 (review.session_checks를 세션마다)."""
    out: dict[str, list] = {k: [] for k in review.CHECK_KINDS}
    for calls in _by_session(rows).values():
        for kind, found in review.session_checks(sorted(calls, key=_call_order)).items():
            out[kind] += found
    return {k: sorted(v, key=lambda r: r["decided_at"], reverse=True) for k, v in out.items()}


def _check_cards(rows, und: dict[str, int] | None) -> list[dict[str, Any]]:
    """Overview '지금 확인할 것' 카드 4장. n = 카드 큰 숫자 (반복 시도는 세션 수, 나머지는 호출 수).
    판단 실패에는 판정 없이 실패한 호출(판정 행이 없음, DB 모드)을 더한다."""
    found, failed = _checks(rows), (und or {}).get("failed", 0)
    cards = []
    for kind in review.CHECK_KINDS:
        calls = found[kind]
        last = calls[0] if calls else None
        same = [r for r in calls if _session_key(r) == _session_key(last)] if last else []
        by_ses = _by_session(calls)   # 반복 시도: 최근 세션 둘까지 (직원 · 횟수)
        repeats = [{"user_id": v[0].get("user_id"), "n": len(v)} for v in sorted(by_ses.values(), key=lambda v: max(r["decided_at"] for r in v), reverse=True)[:2]]
        cards.append({"kind": kind, "calls": len(calls), "last": last, "last_session_calls": len(same), "repeats": repeats,
                      "sessions": len({_session_key(r) for r in calls}),
                      "undecided_failed": failed if kind == "judge_failed" else 0,
                      "n": len({_session_key(r) for r in calls}) if kind == "repeat"
                      else len(calls) + (failed if kind == "judge_failed" else 0)})
    return cards


def _session(rows: list[dict[str, Any]]) -> dict[str, Any]:
    rows = sorted(rows, key=_call_order)
    known = [r["held_level"] for r in rows if r["held_level"]]
    return {
        "session_id": rows[0]["session_id"],
        "session_ref": _session_key(rows[0]),
        "company_id": rows[0].get('company_id'),
        "user_id": rows[0].get('user_id'), "device_id": rows[0].get('device_id'),
        "started_at": min(r["decided_at"] for r in rows),
        "ended_at": max(r["decided_at"] for r in rows),
        "call_count": len(rows),
        "counts": Counter(r["decision"] for r in rows),
        "tool_sequence": [r["tool_name"] for r in rows],
        "path": [(tool, len(list(run))) for tool, run in groupby(r["tool_name"] for r in rows)],   # 연속 같은 도구는 ×N
        "max_held_level": max(known, key=labels.level_rank) if known else None,
        "held_unknown": _held_unknown(rows),
        "checks": review.session_checks(rows),   # 확인 필요 = Overview '확인할 호출'과 같은 기준 (11-29)
        "held_out": any(map(review.held_sensitive_out, rows)),   # 참고: 기밀 가진 채 사내 밖 허용 (등록된 외부 포함)
        # 참고: 기밀을 사내로만 보낸 허용 호출이 있음 (확인 필요는 아님)
        "held_internal": any(review.held_sensitive_allowed(r) and not review.held_sensitive_out(r) for r in rows),
        "external_destinations": sorted({d for r in rows if _outside(r) for d in r["destination_domains"]}),
        "dots": [r["decision"] for r in rows],   # 목록 판정 점 (11-26), 호출 순서대로
        "rows": rows,
    }


def _sessions(period: str) -> list[dict[str, Any]]:
    by_id: dict[str, list] = defaultdict(list)
    for r in _in_period(period):
        by_id[_session_key(r)].append(r)
    return sorted((_session(rows) for rows in by_id.values()), key=lambda s: s["ended_at"], reverse=True)




def _tracked(r: dict[str, Any]) -> bool:
    """실행 기록을 받는 모드인가. DB 행은 _clean을 안 거치고 늘 runtime_status를 붙여 읽으므로 True."""
    return r.get("execution_tracked", True)


def _result_unknown(r: dict[str, Any]) -> bool:
    """실행 결과 모름 = 실행 기록을 받는 모드인데 확인 못 함 또는 미보고."""
    return _tracked(r) and r.get("execution") not in ("EXECUTED", "NOT_EXECUTED")


STOP_OUTCOMES = ("not_run", "approved_run", "unapproved_run", "denied_run", "unknown")


def stop_outcome(r: dict[str, Any]) -> str | None:
    """멈춘 판정(차단·승인 요청)이 실제로 어떻게 끝났나. 실행 기록이 없는 모드는 None (판정만 말한다)."""
    if r["decision"] not in STOPPED or not _tracked(r):
        return None
    ex = r.get("execution")
    if ex == "NOT_EXECUTED":
        return "not_run"
    if ex != "EXECUTED":
        return "unknown"
    if r["decision"] == "DENY":
        return "denied_run"
    return "approved_run" if r.get("user_decision") == "ALLOW" else "unapproved_run"


def _stop_split(rows) -> dict[str, int] | None:
    got = [o for o in map(stop_outcome, rows) if o]
    if not got:
        return None
    c = Counter(got)
    return {k: c[k] for k in STOP_OUTCOMES}


def _execution_check(r: dict[str, Any]) -> str | None:
    """실행 기록이 판정·사용자 응답과 어긋나거나 모르는 호출 (11-16 Overview '실행 기록 확인 필요').
    화면 표시와 같은 기준: 멈춘 판정인데 실행됨 · 승인했는데 실행 안 됨 · 실행돼야 하는데 결과 모름."""
    if not _tracked(r):
        return None
    approved = r["decision"] == "ESCALATE" and r.get("user_decision") == "ALLOW"
    ex = r.get("execution")
    if stop_outcome(r) in ("denied_run", "unapproved_run"):
        return stop_outcome(r)
    if approved and ex == "NOT_EXECUTED":
        return "approved_not_run"
    if (r["decision"] == "ALLOW" or approved) and _result_unknown(r):
        return "unknown"
    return None


def _session_states(rows) -> dict[str, Any]:
    """Overview '세션 상태' (11-27 목업 최종안): 확인 필요(확인할 호출이 있음) → 아니면 마지막 호출로 기다리는 중 · 끝남.
    실행 기록이 없는 모드는 응답·실행을 몰라 '끝남'이라 하지 않고 모름 (변환 뒤 다시 요청 없음만 앎)."""
    out = {"total": 0, "check": 0, "waiting": {"answer": 0, "revise": 0, "report": 0}, "done": {"ok": 0, "user_stop": 0}, "unknown": 0}
    for calls in _by_session(rows).values():
        calls = sorted(calls, key=_call_order)
        last, tracked = calls[-1], _tracked(calls[-1])
        out["total"] += 1
        if review.session_checks(calls):
            out["check"] += 1
        elif last["decision"] == "TRANSFORM":
            out["waiting"]["revise"] += 1   # shortcut: 추정. 고친 요청이 같은 세션에 아직 없음 = 수정 요청 대기로 봄
        elif not tracked:
            out["unknown"] += 1
        elif last["decision"] == "ESCALATE" and not last.get("user_decision") and last.get("execution") != "EXECUTED":
            out["waiting"]["answer"] += 1
        elif last["decision"] == "ALLOW" and last.get("execution") is None:
            out["waiting"]["report"] += 1
        elif last["decision"] == "ESCALATE" and last.get("user_decision") == "DENY":
            out["done"]["user_stop"] += 1
        else:
            out["done"]["ok"] += 1
    return out


def _allow_split(rows) -> dict[str, int] | None:
    """허용 호출이 실제로 어떻게 끝났나 (Overview 허용 카드). 허용 = 실행 허락일 뿐이라 실행은 따로 센다.
    실행 기록을 안 받는 모드(파일)는 None."""
    got = [r.get("execution") for r in rows if r["decision"] == "ALLOW" and _tracked(r)]
    if not got:
        return None
    c = Counter(got)
    return {"executed": c["EXECUTED"], "not_run": c["NOT_EXECUTED"], "not_reported": c[None], "unknown": c["EXECUTION_UNKNOWN"]}


def _execution_counts(rows) -> dict[str, int]:
    c = Counter(_execution_check(r) for r in rows)
    out = {k: c[k] for k in ("denied_run", "unapproved_run", "approved_not_run", "unknown")}
    return {**out, "total": sum(out.values())}


def users_summary(period: str) -> list[dict[str, Any]]:
    """Sessions [직원별]: 직원마다 세션·멈춘 호출·확인 필요 세션·기밀 가진 채 회사 밖 허용 호출.
    확인 필요 = 세션 목록·Overview와 같은 기준 (review.session_checks), 회사 밖 = held_sensitive_out. 직원 값이 없는 행(파일 모드)은 뺀다.
    확인 필요 세션이 많은 직원부터 (담당자가 먼저 볼 사람)."""
    by_user: dict[str, list] = defaultdict(list)
    for s in _sessions(period):
        if s["user_id"]:
            by_user[s["user_id"]].append(s)
    out = []
    for user, ss in by_user.items():
        rows = [r for s in ss for r in s["rows"]]
        c = Counter(r["decision"] for r in rows)
        out.append({"user_id": user, "devices": len({s["device_id"] for s in ss}), "sessions": len(ss),
                    "deny": c["DENY"], "escalate": c["ESCALATE"], "stopped": sum(c[d] for d in STOPPED),
                    "needs_review": sum(bool(s["checks"]) for s in ss),
                    "sensitive_out": sum(review.held_sensitive_out(r) for r in rows),
                    "last_at": max(s["ended_at"] for s in ss)})
    return sorted(out, key=lambda u: (-u["needs_review"], -u["stopped"], u["user_id"]))


FIRST_USERS = 5              # Overview '먼저 볼 직원' 줄 수
OPEN_FLOWS = 4               # 펼친 줄 세션 수 상한 (11-27 "4개 정도"), 나머지는 Sessions 링크
BAR_MAX, BAR_MIN = 30, 6     # 시간 칸 막대 높이(px). 최소 6 = 1건도 보이게


def _cell_plan(period: str, now: datetime):
    """먼저 볼 직원의 시간 칸: (칸 이름들, 판정 시각 → 칸 번호 또는 None, 지금 시(오늘만)).
    오늘 = 업무 외 + 09~17시. 그 밖은 10칸 이하로 묶는다 (24시간 = 3시간씩, 7일 = 하루씩, 30일 = 일주일씩 11-28).
    묶음은 지금 쪽부터 끊는다: 마지막 칸이 온전한 묶음이고, 나누어떨어지지 않으면 맨 앞 칸만 짧다 (30일 = 2일 + 7일 × 4)."""
    local = now.astimezone(KST)
    if period == "today":
        def cell(t: datetime) -> int:
            h = t.astimezone(KST).hour
            return h - 8 if 9 <= h < 18 else 0
        names = ["업무 외"] + [f"{h:02d}시" for h in range(9, 18)]
        if cell(now):                       # 업무 외(0번)는 여러 시간을 묶은 칸이라 이름을 지킨다
            names[cell(now)] = "지금"
        return names, cell, local.hour
    unit, count, group, fmt = {"24h": (timedelta(hours=1), 24, 3, "%H시"), "7d": (timedelta(days=1), 7, 1, "%m/%d"),
                               "30d": (timedelta(days=1), 30, 7, "%m/%d")}[period]
    last = local.replace(minute=0, second=0, microsecond=0)
    first = (last if unit < timedelta(days=1) else last.replace(hour=0)) - unit * (count - 1)
    n = -(-count // group)

    def cell(t: datetime) -> int | None:
        k = (t.astimezone(KST) - first) // unit
        return n - 1 - (count - 1 - k) // group if 0 <= k < count else None
    starts = [max(0, count - (n - c) * group) for c in range(n)]   # 칸마다 첫 단위 (지금 쪽부터 끊은 묶음)
    tail = "~" if group > 1 and unit >= timedelta(days=1) else ""   # 여러 날 묶음은 시작일 + ~
    return [(first + unit * s).strftime(fmt) + tail for s in starts], cell, None


def _needs(rows) -> int:
    """확인 필요 건수 = '지금 확인할 것' 카드와 같은 단위 (반복 시도는 세션 수, 나머지는 호출 수)."""
    return sum(len({_session_key(r) for r in calls}) if kind == "repeat" else len(calls) for kind, calls in _checks(rows).items())


def _first_open(rows) -> dict[str, Any]:
    """'먼저 볼 직원' 펼친 줄: 그 직원의 세션 전부를 한 줄씩 (확인 필요 → 멈춘 호출 많은 순 → 최근 순), 기기별로 묶음.
    흐름 = 가운데 호출(확인할 호출 또는 마지막 멈춘 호출, 테두리)과 앞뒤 2개씩. 멈춘 호출이 없으면 마지막 호출들."""
    ranked = []
    for ref, calls in _by_session(rows).items():
        calls = sorted(calls, key=_call_order)
        checks = review.session_checks(calls)
        stops = [r for r in calls if r["decision"] in STOPPED]
        if checks:
            kind, found = next(iter(checks.items()))
            name = labels.CHECK_UNTRACKED.get(kind) if not _tracked(found[-1]) else None   # '실제 나감'은 실행 기록이 있어야
            focus, title = found[-1], f"{name or labels.CHECK_CARDS[kind][3]} {len(found)}{'번' if kind == 'repeat' else '건'}"
        elif stops:
            kind = None
            focus, title = stops[-1], f"멈춘 호출 {len(stops)}건"   # 판정별 수는 아랫줄 counts에
        else:
            kind, focus, title = None, None, "멈춘 호출 없음"
        rank = review.CHECK_KINDS.index(kind) if checks else len(review.CHECK_KINDS)
        ranked.append(((rank, -len(stops), -max(r["decided_at"] for r in calls).timestamp()), ref, calls, focus, title, kind))
    ranked.sort(key=lambda x: x[0])
    flows: dict[str, list] = defaultdict(list)
    for _, ref, calls, focus, title, kind in ranked[:OPEN_FLOWS]:
        if focus is None:
            lo, hi = max(0, len(calls) - 5), len(calls)
        else:
            i = calls.index(focus)
            lo, hi = max(0, i - 2), min(len(calls), i + 3)
        flows[calls[0]["device_id"]].append({
            "session_ref": ref, "kind": kind, "title": title, "focus": (focus or calls[-1])["decision_id"], "started_at": calls[0]["decided_at"],
            "calls": len(calls), "before": lo, "after": len(calls) - hi,
            "counts": [(labels.DECISION[d], n) for d in DECISIONS if (n := sum(r["decision"] == d for r in calls))],
            "nodes": [{"no": r["trajectory_index"], "tool": r["tool_name"], "decision": r["decision"], "ring": r is focus,
                       "ex": _step_result(r)} for r in calls[lo:hi]]})
    per_device = Counter(r["device_id"] for r in {_session_key(r): r for r in rows}.values())
    devices = sorted(per_device, key=lambda d: (d not in flows, list(flows).index(d) if d in flows else 0, d or ""))
    return {"devices": [{"device_id": d, "sessions": per_device[d], "flows": flows.get(d, [])} for d in devices],
            "more": max(0, len(ranked) - OPEN_FLOWS)}


def _step_result(r: dict[str, Any]) -> str | None:
    """흐름 칸 아래 글자: 사용자 응답 · 실제 실행. 실행 기록을 안 받는 모드는 None (모르는 걸 '미보고'로 보이지 않게)."""
    if not _tracked(r):
        return None
    answer = {"ALLOW": "사용자 승인 · ", "DENY": "사용자 거부 · "}.get(r.get("user_decision") or "", "")
    return answer + labels.EXECUTION[r.get("execution")]


def users_first(period: str, now: datetime | None = None) -> dict[str, Any]:
    """Overview '먼저 볼 직원': 멈춘 호출이나 확인 필요가 있는 직원을 확인 필요 → 멈춘 호출 많은 순으로 FIRST_USERS명.
    막대는 모든 줄 같은 눈금: 높이 = BAR_MAX × √(건수 ÷ 보이는 줄들의 최대 칸). 큰 값을 눌러 그려 1건도 보이고, 정확한 값은 숫자로."""
    now = now or datetime.now(timezone.utc)
    axis, cell, hour = _cell_plan(period, now)
    by_user: dict[str, list] = defaultdict(list)
    for r in _in_period(period):
        if r["user_id"]:
            by_user[r["user_id"]].append(r)
    users = []
    for user, rows in by_user.items():
        cells = [Counter() for _ in axis]
        for r in rows:
            i = cell(r["decided_at"])
            if r["decision"] in STOPPED and i is not None:
                cells[i][r["decision"]] += 1
        users.append({"user_id": user, "sessions": len({_session_key(r) for r in rows}), "calls": len(rows),
                      "devices": len({r["device_id"] for r in rows}), "stopped": sum(r["decision"] in STOPPED for r in rows),
                      "needs": _needs(rows), "cells": cells})
    users.sort(key=lambda u: (-u["needs"], -u["stopped"], u["user_id"]))
    shown = [u for u in users if u["needs"] or u["stopped"]][:FIRST_USERS]
    rest = [u for u in users if u not in shown]
    peak = max((sum(c.values()) for u in shown for c in u["cells"]), default=0)
    for u in shown:
        u["cells"] = [{"label": axis[i], "n": (n := c["DENY"] + c["ESCALATE"]), "deny": c["DENY"],
                       "h": max(BAR_MIN, round(BAR_MAX * (n / peak) ** .5)) if n else 0,
                       "now": hour is not None and i == cell(now), "later": hour is not None and i > 0 and i + 8 > hour}
                      for i, c in enumerate(u["cells"])]
        u["open"] = _first_open(by_user[u["user_id"]])
    return {"rows": shown, "axis": axis, "profiles": len(users),
            "needs_profiles": sum(bool(u["needs"]) for u in users), "needs": sum(u["needs"] for u in users),
            "rest": {"profiles": len(rest), "stopped": sum(u["stopped"] for u in rest),
                     "needs_profiles": sum(bool(u["needs"]) for u in rest), "needs": sum(u["needs"] for u in rest)}}


def list_sessions(period: str = "today", flag: str = "needs_review", q: str | None = None,
                  n: int = LIMIT, user_id: str | None = None) -> dict[str, Any]:
    """목록 = 앞에서부터 n개 ('더 보기'는 n을 늘려 이어 붙임. 넘기기가 아니라 고른 세션·위치가 그대로)."""
    sessions = _sessions(period)
    und = _undecided_in_period(period)   # 파일 모드 None → 칩 숨김
    by_ref: dict[str, list] = defaultdict(list)
    for c in und or ():
        by_ref[c["session_ref"]].append(c)
    for s in sessions:   # 호출 수·시각 = 판정 + 판정 없음 (판정 칸은 판정만)
        _add_undecided(s, by_ref.get(s["session_ref"], ()))
    known = {s["session_ref"] for s in sessions}
    sessions = sorted(sessions + [_undecided_session(c) for ref, c in by_ref.items() if ref not in known],
                      key=lambda s: s["ended_at"], reverse=True)
    counts = {"total": len(sessions), "needs_review": sum(bool(s["checks"]) for s in sessions),
              "undecided": None if und is None else len(by_ref)}
    matched = [s for s in sessions
               if (flag != "needs_review" or s["checks"]) and (flag != "undecided" or s["session_ref"] in by_ref)
               and (not q or _session_hit(s, q))
               and (not user_id or s.get("user_id") == user_id)]   # 직원 = 정확 일치 (검색 q는 부분 일치)
    n = max(1, min(n, LIST_MAX))
    return {"items": [{**s, "day": _day(s["ended_at"])} for s in matched[:n]], "n": n, "matched": len(matched),
            "more": len(matched) > n, "counts": counts, "day_counts": Counter(_day(s["ended_at"]) for s in matched),
            "today": _day(datetime.now(timezone.utc))}


def _outside(r: dict[str, Any]) -> bool:
    # shortcut: 판정 행에는 요청 전체의 목적지 분류만 있어 도메인별 분류를 모른다. 사내만이 아니면 모든 도메인을 외부로 셈
    return any(c != "INTERNAL" for c in r["destination_classes"])


def get_session(session_id: str) -> dict[str, Any] | None:
    rows = list(_db_rows(session=session_id)) if database.enabled() else [r for r in _rows() if _session_key(r) == session_id]
    calls = _undecided_calls(session_id)
    if not rows:   # 판정 없는 호출만 있는 세션 (11-16)
        if not calls:
            return None
        s = _undecided_session(calls)
        del s["undecided_calls"]   # steps에 같은 내용
        return {**s, "held_from": None, "flows": [], "story": None, "links": {"arcs": [], "more": 0, "levels": 0},
                "steps": _lanes(_with_undecided([], calls))}
    s = _session(rows)
    _add_undecided(s, calls)
    rows = s["rows"]
    s["held_from"] = next((r["trajectory_index"] for r in rows
                           if s["max_held_level"] and r["held_level"] == s["max_held_level"]), None)
    # 흐름 한 줄 = 목적지 있는 호출이 실어 간 ID 하나 (출처는 판정 상세와 같은 _flows)
    s["flows"] = [{**f, "call": r} for r in rows if r["destination_domains"] for f in _flows(r, rows)]
    if s["flows"]:   # 실어 간 기록 없는 보내기(초안 발송 등)도 한 줄로. 전부 없으면 화면이 이유 한 줄 (11-06)
        s["flows"] += [{"carried_id": None, "origin": "none", "source": None, "call": r}
                       for r in rows if r["destination_domains"] and not r["carried_ids"]]
        s["flows"].sort(key=lambda f: f["call"]["trajectory_index"] or 0)
    s["story"] = _story(rows, s["flows"])
    s["steps"] = _lanes(_with_undecided([{**with_explanation(r), "reason_name": explain.short_name(r)} for r in rows], calls))
    s["links"] = id_arcs(s["steps"])   # 띠 위 선 = 자료 연결 (11-27 목업). 판정 근거는 판정 패널이 보여 줌
    for t, c in zip(s["steps"], call_causes(s["steps"], cause_arcs(s["steps"])["arcs"])):
        t["cause"] = c   # 판정 패널 재료 (판정 없는 호출 = None)
    return s


ANSWER_SHORT = {"ALLOW": "승인됨", "DENY": "거부됨"}


def after_call(t: dict[str, Any]) -> tuple[str, str]:
    """흐름 띠 '판정 뒤' (11-26): (글, tone). 승인 요청은 사용자 응답 + 실행, 나머지는 실행만.
    실행 기록을 받지 않는 모드는 실행 칸을 비운다(지어내지 않음). tone odd = 멈춘 판정인데 실행됨, rej = 사용자 거부, unk = 결과 모름."""
    ex = t.get("execution")
    if t.get("undecided"):   # 판정 없는 호출: 호출 순서 목록과 같은 말
        return ("실행 안 됨", "") if ex == "NOT_EXECUTED" else ("결과 미보고", "unk") if ex is None else ("실행 여부 모름", "unk")
    parts, tone = [], ""
    if t["decision"] == "ESCALATE":
        a = ANSWER_SHORT.get(t.get("user_decision"))
        if a or _tracked(t):
            parts.append(a or "응답 없음")
    if _tracked(t):
        if ex in ("EXECUTED", "NOT_EXECUTED"):
            parts.append("실행됨" if ex == "EXECUTED" else "실행 안 됨")
            odd = t["decision"] == "DENY" or (t["decision"] == "ESCALATE" and t.get("user_decision") != "ALLOW")
            tone = "odd" if ex == "EXECUTED" and odd else ""
        else:
            parts.append("결과 모름")
            tone = "unk"
    if not tone and t["decision"] == "ESCALATE" and t.get("user_decision") == "DENY":
        tone = "rej"   # 목업: 사용자 거부 = 빨강 (판정 상세 결말 줄과 같음)
    return " · ".join(parts), tone


def dest_short(t: dict[str, Any]) -> tuple[str, bool]:
    """흐름 띠 '목적지' (11-26): ("가장 바깥 분류 · 첫 도메인 외 N", 회사 밖인가). 회사 밖 = 외부 · 모름 (목록 dclass와 같은 기준)."""
    domains = t.get("destination_domains") or []
    if not domains:
        return "", False
    top = outer_class({"destination_classes": t.get("destination_classes") or []})
    more = f" 외 {len(domains) - 1}" if len(domains) > 1 else ""
    return " · ".join(filter(None, [labels.DEST_CLASS.get(top, top), domains[0] + more])), top in ("EXTERNAL", "UNKNOWN")


# 판정 근거 아치 (11-26): PD 규칙 결과에서 "이 판정을 만든 앞 호출" 번호를 담는 필드 → (번호 꺼내기, 이유 이름).
# 규칙별 코드 없이 이 표만 늘린다. 번호는 trajectory_index (0부터). 새 규칙이 같은 모양 필드를 남기면 한 줄 추가.
CAUSE_FIELDS: dict[str, tuple[Any, Any]] = {
    "change_indexes": (lambda v: v, lambda src: "같은 폴더 · 파일 바꾼 뒤"),              # TRJ-050
    "grant_indexes": (lambda v: v, lambda src: "권한 준 뒤"),                       # TRJ-030
    "source_indexes": (lambda v: v, lambda src: "앞 결과 값 사용"),                 # TRJ-020
    "recurrences": (lambda v: [x.get("from_index") for x in v], lambda src: "앞 결과 값 사용"),   # TRJ-010
    "counted_calls": (lambda v: v, lambda src: f"{src.get('target_count') or 0}건 누적"),        # TRJ-060
}


def cause_arcs(steps: list[dict[str, Any]]) -> dict[str, Any]:
    """흐름 띠 '판정 근거' 아치: 허용이 아닌 호출의 일치 · 판단 보류 규칙 결과가 가리키는 앞 호출 → 그 호출.
    칸 위치로 그린다 (판정 없는 호출이 끼면 trajectory_index와 다름). 화면에 없는 번호는 버린다.
    같은 두 칸 사이 이유는 한 아치에 모음. level = 겹치는 아치 높이 층 (짧은 것이 아래)."""
    pos = {t["trajectory_index"]: k for k, t in enumerate(steps) if not t.get("undecided") and t.get("trajectory_index") is not None}
    pairs: dict[tuple[int, int], list[str]] = {}
    for j, t in enumerate(steps):
        if t.get("undecided") or t["decision"] == "ALLOW":
            continue
        for v in (t.get("rule_results") or {}).values():
            if v.get("status") not in _CHECK_ORDER:   # 일치 · 판단 보류만
                continue
            for field, (indexes, label) in CAUSE_FIELDS.items():
                for idx in indexes(v.get(field) or []):
                    i = pos.get(idx)
                    if i is not None and i < j and label(steps[i]) not in pairs.setdefault((i, j), []):
                        pairs[(i, j)].append(label(steps[i]))
    arcs: list[dict[str, Any]] = []
    for (i, j), names in sorted(pairs.items(), key=lambda p: (p[0][1] - p[0][0], p[0][0])):
        under = [a["level"] for a in arcs if a["from"] < j and i < a["to"]]
        arcs.append({"from": i, "to": j, "label": " · ".join(names), "level": max(under) + 1 if under else 0})
    return {"arcs": arcs, "levels": max((a["level"] for a in arcs), default=-1) + 1}


def id_arcs(steps: list[dict[str, Any]], limit: int = 3) -> dict[str, Any]:
    """흐름 띠 '자료 연결' 아치 (11-27 Sessions 목업): 실린 자료 ID마다 앞 호출 → 이 호출.
    carry(실선) = 같은 ID를 바로 앞에서 실은 호출. 없으면 found(점선) = 그 ID를 결과로 처음 돌려준 호출
    (EV carries_origin → carries_from). 둘 다 없으면 그리지 않는다. 칸 위치로 그림 (판정 없는 호출이 끼면 번호와 다름).
    ID는 처음 실린 순으로 limit개까지, 같은 두 칸 · 같은 모양 아치는 하나로 모음. level = 겹치는 높이 층 (짧은 것이 아래)."""
    pos = {t["trajectory_index"]: k for k, t in enumerate(steps) if not t.get("undecided") and t.get("trajectory_index") is not None}
    order = list(dict.fromkeys(c for t in steps if not t.get("undecided") for c in t.get("carried_ids") or []))
    shown = set(order[:limit])
    pairs: dict[tuple[int, int, str], list[str]] = {}
    for j, t in enumerate(steps):
        if t.get("undecided"):
            continue
        for cid in t.get("carried_ids") or []:
            if cid not in shown:
                continue
            i = next((k for k in range(j - 1, -1, -1) if not steps[k].get("undecided") and cid in (steps[k].get("carried_ids") or [])), None)
            kind = "carry"
            if i is None:
                i, kind = pos.get((t.get("carries_from") or {}).get(cid)), "found"
            if i is not None and i < j and cid not in pairs.setdefault((i, j, kind), []):
                pairs[(i, j, kind)].append(cid)
    arcs: list[dict[str, Any]] = []
    for (i, j, kind), ids in sorted(pairs.items(), key=lambda p: (p[0][1] - p[0][0], p[0][0])):
        under = [a["level"] for a in arcs if a["from"] < j and i < a["to"]]
        arcs.append({"from": i, "to": j, "ids": ids, "kind": kind, "level": max(under) + 1 if under else 0})
    return {"arcs": arcs, "more": max(len(order) - limit, 0), "levels": max((a["level"] for a in arcs), default=-1) + 1}


def call_causes(steps: list[dict[str, Any]], arcs: list[dict[str, Any]]) -> list[dict[str, Any] | None]:
    """판정 패널 재료 (11-27), 호출마다 하나 (판정 없는 호출 = None). arcs = cause_arcs(steps)["arcs"].
    원인 칸(cause)은 대표 규칙 하나로만: 판단 보류 = missing · 흐름 규칙(TRJ) = prior · 그 외 = this · 허용 · 시스템 오류 = None.
    도구 · 시나리오별 분기를 두지 않는다. prior.causes = 이 호출로 오는 아치를 이유별로 모은 (이유, 앞 호출 번호들)."""
    out: list[dict[str, Any] | None] = []
    for k, t in enumerate(steps):
        if t.get("undecided"):
            out.append(None)
            continue
        rep = explain.representative(t)
        stopped = t["decision"] != "ALLOW" and _method(t) != "NONE"
        cause = None if not stopped else "missing" if rep.get("status") == "INDETERMINATE" else \
            "prior" if _method(t) == "TRJ" else "this"
        by_label: dict[str, list[int]] = {}
        for a in arcs:
            if a["to"] == k:
                by_label.setdefault(a["label"], []).append(steps[a["from"]]["trajectory_index"])
        since = None
        if t.get("held_level"):   # 같은 등급이 이어진 첫 호출 (판정 없는 호출은 건너뜀)
            run = [p for p in steps[:k + 1] if not p.get("undecided")]
            since = t["trajectory_index"]
            for p in reversed(run[:-1]):
                if p.get("held_level") != t["held_level"]:
                    break
                since = p["trajectory_index"]
        a = explain.action_line(t)
        d = explain.decisive(t)   # 판단 근거 (11-29): hl = 패널에서 칠할 칸, decisive = 근거 줄
        out.append({
            "cause": cause, "hl": sorted(d["keys"]), "decisive": d["rules"],   # 목록: 세션 JSON 내려받기에 들어감
            # held = 줄이 없을 때 칸에 쓰는 말 (없음 · 미수집 등). since = 예전 행의 가진 데이터 출처 추정에만 씀
            "prior": {"held": labels.held(t.get("held_level"), t.get("held_unknown")), "rows": _prior_rows(steps, k, by_label, since)},
            "compare": call_compare(steps, k),
            "this": {"actions": a["names"] if a else [], "confirmed": bool(a and a["confirmed"]),
                     "count": t.get("target_count") if (t.get("target_count") or 0) > 1 else None,
                     "dest": dest_short(t)[0], "tool": explain.tool_traits(t, d["keys"]), "missing": explain.missing_inputs(t) if cause == "missing" else []},
            "rule": {"rule_id": t["rule_id"], "name": labels.RULE.get(t["rule_id"], t["rule_id"]), "status": rep.get("status"),
                     "others": len(_rules(t)) - 1} if stopped else None,
            "checked": len(t.get("rule_results") or {})})
    return out


def call_compare(steps: list[dict[str, Any]], k: int) -> dict[str, Any] | None:
    """판정 패널 '판정을 가른 입력' (11-27, 목업 11번): 같은 도구의 바로 앞 호출, 없으면 바로 앞 호출과 줄마다 비교.
    판정 없는 호출은 건너뜀. 첫 호출 · 판정 없는 호출 = None (tests/test_call_compare.py)."""
    if steps[k].get("undecided"):
        return None
    earlier = [p for p in range(k) if not steps[p].get("undecided")]
    if not earlier:
        return None
    t = steps[k]
    same = [p for p in earlier if steps[p]["tool_name"] == t["tool_name"]]
    c = (same or earlier)[-1]
    held = lambda s: labels.held(s.get("held_level"), s.get("held_unknown"))  # noqa: E731
    vals = lambda s: [("가진 데이터", held(s)), ("목적지", dest_short(s)[0]),  # noqa: E731
                      ("실린 자료", list(s.get("carried_ids") or [])), ("확인 못 한 입력", explain.missing_inputs(s))]
    rows = []
    for (name, prev), (_, cur) in zip(vals(steps[c]), vals(t)):
        why = None
        if prev != cur and name == "가진 데이터":   # 비교 대상 뒤 처음 바뀐 호출의 바로 앞 호출
            chain = [c] + [p for p in earlier if p > c] + [k]
            src = next((a for a, b in zip(chain, chain[1:]) if held(steps[a]) != held(steps[b])), None)
            if src is not None:   # basis = EV가 읽은 그 결과의 종류 · 등급 (내용 X). 예전 행은 returned 없음 = None
                got = next((r for r in t.get("returned") or [] if r.get("index") == steps[src]["trajectory_index"]), None)
                basis = got and " · ".join([labels.DATA_CATEGORY.get(c, c) for c in got.get("categories") or []]
                                           + [labels.LEVEL.get(got.get("level"), got.get("level"))] * bool(got.get("level")))
                why = {"kind": "held", "at": steps[src]["trajectory_index"], "pos": src, "tool": steps[src]["tool_name"],
                       "basis": basis or None}
        elif prev != cur and name == "확인 못 한 입력" and prev:
            why = {"kind": "prev_missing"}
        rows.append({"name": name, "prev": prev, "cur": cur, "changed": prev != cur, "why": why})

    def hits(s):   # 걸린 규칙 (일치 · 판단 보류, 대표 먼저)
        return {r["rule_id"]: (s["rule_results"].get(r["rule_id"]) or {}).get("status") for r in _rules(s)}

    def only(a, b):   # 판정이 갈린 이유 = 한쪽에만 걸린 규칙. 규칙별 분기 없이 차이만
        return [{"rule_id": k, "name": labels.RULE.get(k, k), "status": v} for k, v in a.items() if k not in b]

    new, old = hits(t), hits(steps[c])
    return {"new": only(new, old), "gone": only(old, new),"at": steps[c]["trajectory_index"], "pos": c, "tool": steps[c]["tool_name"], "same_tool": bool(same),
            "rows": rows, "prev_decision": steps[c]["decision"], "cur_decision": t["decision"],
            "changed": sum(r["changed"] for r in rows),
            # 11-29: 목적지 없는 호출 = 가진 데이터가 판정에 안 쓰임 (반출 규칙은 목적지가 있어야 봄)
            "sends": bool(t.get("destination_domains") or t.get("destination_classes"))}


def _prior_rows(steps: list[dict[str, Any]], k: int, by_label: dict[str, list[int]], since: int | None) -> list[dict[str, Any]]:
    """판정 패널 '앞에서 온 것' 줄 (11-27 개선안): 앞 호출 하나 = 한 줄. 종류 rule · held · data (tests/test_prior_rows.py).
    held는 projection returned(EV가 읽은 앞 호출 결과 등급)를 쓰고, 없으면 등급이 처음 그 값이 된 호출의 바로 앞 호출 (guess)."""
    t = steps[k]
    pos = {s["trajectory_index"]: p for p, s in enumerate(steps) if not s.get("undecided") and s.get("trajectory_index") is not None}
    pos = {i: p for i, p in pos.items() if p < k}

    def row(kind, at, text=None, ids=(), more=0, guess=False, seen=None):
        s = steps[pos[at]]
        return {"kind": kind, "at": at, "pos": pos[at], "tool": s["tool_name"], "decision": s["decision"],
                "text": text, "ids": list(ids), "more": more, "guess": guess, "seen": seen}

    out = [row("rule", idx[0], name, more=len(idx) - 1) for name, idx in ((n, sorted(i for i in v if i in pos)) for n, v in by_label.items()) if idx]
    level = t.get("held_level")
    if level:
        same = sorted(r["index"] for r in t.get("returned") or [] if r.get("level") == level and r["index"] in pos)
        name = labels.LEVEL.get(level, level)
        if same:
            first = next(r for r in t["returned"] if r["index"] == same[0])
            kinds = " · ".join(labels.DATA_CATEGORY.get(c, c) for c in first.get("categories") or [])
            # seen = 그 등급이 항목 확인으로 나왔나 · 종류 기본 등급인가 (11-29 기밀 근거)
            out.append(row("held", same[0], " · ".join(filter(None, [kinds, name])), more=len(same) - 1, seen=first.get("seen")))
        else:   # 예전 행: 등급이 처음 그 값이 된 호출(since)의 바로 앞 호출로 추정
            before = [i for i in pos if since is not None and i < since]
            if before:
                out.append(row("held", max(before), name, guess=True))
    by_src: dict[tuple[int, bool], list[str]] = {}
    for cid in t.get("carried_ids") or []:
        src = next((steps[p]["trajectory_index"] for p in range(k - 1, -1, -1)
                    if not steps[p].get("undecided") and cid in (steps[p].get("carried_ids") or [])), None)
        guess = False
        if src is None:
            src = (t.get("carries_from") or {}).get(cid)
        if src is None and "carries_from" not in t:   # 예전 행: 그 ID를 대상으로 처음 다룬 앞 호출 (_flows와 같은 기준)
            src = next((steps[p]["trajectory_index"] for p in sorted(pos.values()) if cid in (steps[p].get("target_ids") or [])), None)
            guess = src is not None
        if src in pos and cid not in by_src.setdefault((src, guess), []):
            by_src[(src, guess)].append(cid)
    out += [row("data", i, ids=ids, guess=g) for (i, g), ids in by_src.items()]
    return sorted(out, key=lambda r: r["at"])   # 같은 호출이면 rule · held · data 순 (안정 정렬)


def _lanes(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{**t, "after": after_call(t), "dest_short": dest_short(t), "act": _act(t)} for t in steps]


def _act(t: dict[str, Any]) -> str:
    """흐름 띠 도구 아래 한 줄 (목업): 확인된 행동, 후보만 있으면 '행동 확인 안 됨', 판정 없는 호출 · 기록 없음은 빈칸.
    대상 2건 이상이면 ' · 대상 N건' (Decisions 목록과 같은 기준, 11-26: 대량 · 누적 처리에서 건수가 판정 근거)."""
    if t.get("undecided"):
        return ""
    a = explain.action_line(t)
    act = "" if a is None else ", ".join(a["names"]) if a["confirmed"] else "행동 확인 안 됨"
    n = a["count"] if a else (t.get("target_count") if (t.get("target_count") or 0) > 1 else None)
    return " · ".join(filter(None, [act, n and f"대상 {n:,}건"]))


def _story(rows: list[dict[str, Any]], flows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """요약 문장 재료. 외부로 보내려 한 호출이 없으면 None (문장 없이 4칸만).
    read = 외부로 보내려 한 호출이 실어 간 데이터 중 처음 읽은 곳 (등급은 그 보내기 호출이 가진 등급)."""
    out = [r for r in rows if r["destination_domains"] and _outside(r)]
    if not out:
        return None
    reads = [f for f in flows if f["source"] and f["call"] in out]
    first = min(reads, key=lambda f: f["source"]["trajectory_index"], default=None)
    stopped = Counter(r["decision"] for r in out if r["decision"] in STOPPED)
    return {"read": first and {**first["source"], "carried_id": first["carried_id"],
                               "held_level": first["call"]["held_level"]},
            "domains": sorted({d for r in out for d in r["destination_domains"]}),
            "out": len(out), "stopped": sum(stopped.values()), "stopped_by": dict(stopped),
            "split": _stop_split(out),   # 실행 기록이 있으면 '멈춤'을 실제 결과로 나눠 말한다
            "inside": sum(1 for r in rows if r["destination_domains"] and not _outside(r))}


def _read(name: str) -> list[dict[str, Any]]:
    if database.enabled():
        from console.postgres_repository import Repository
        return Repository().policy_rows(name)
    path = DATA_DIR / name
    return json.loads(path.read_text()) if path.exists() else []


def _policy_version(v: dict[str, Any]) -> str:
    """판정 기록의 policy_version과 같은 모양: core 버전 + 기업 설정의 enterprise_version."""
    return f"{v['core_version']}+{v['config']['policy'].get('enterprise_version')}"


def _applies() -> list[dict[str, Any]]:
    return sorted(({**a, "applied_at": _parse(a["applied_at"])} for a in _read("policy_applies.json")),
                  key=lambda a: a['id'] if database.enabled() else (a["applied_at"], a["id"]))


def _policy_observation(row, state):
    """Compare only decisions eligible for the current apply; old pinned contexts are valid."""
    if not state['active_version']:
        return None
    if 'policy_apply_id' in row:
        binding=row['policy_apply_id']
        if binding is None:
            return None if row['decided_at'] < state['applied_at'] else 'UNVERIFIED'
        if binding > state['apply_id']:
            return 'UNVERIFIED'
        if binding < state['apply_id']:
            return 'PREVIOUS_CONTEXT'
    elif row['decided_at'] < state['applied_at']:
        return None
    return 'MATCH' if row['policy_version']==state['active_version'] else 'MISMATCH'


def policy_state() -> dict[str, Any]:
    """적용 중 = 가장 최근 적용 기록의 버전 (되돌리기도 새 기록). DE가 쓰는 버전 = 가장 최근 판정의 버전 (12.4절)."""
    versions = {v["version_no"]: v for v in _read("policy_versions.json")}
    applies = _applies()
    active = versions.get(applies[-1]["to_version"]) if applies else None
    rows = _rows()
    latest = max(rows, key=lambda r: r["decided_at"], default=None)
    state = {"active_version": _policy_version(active) if active else None,
            "apply_id": applies[-1]['id'] if applies else 0,
            "active_label": active["config"]["policy"].get("enterprise_version") if active else None,
            "active_no": active["version_no"] if active else None,
            "applied_at": applies[-1]["applied_at"] if active else None,
            "latest_decision_version": latest["policy_version"] if latest else None,
            "last_decided_at": latest["decided_at"] if latest else None}
    observed=[(r,_policy_observation(r,state)) for r in rows]
    current=max((r for r,status in observed if status in ('MATCH','MISMATCH')),
                key=lambda r:r['decided_at'],default=None)
    unverified=max((r for r,status in observed if status=='UNVERIFIED'),
                   key=lambda r:r['decided_at'],default=None)
    evidence=current or unverified
    status=('NO_TARGET' if not active else _policy_observation(current,state) if current else
            'UNVERIFIED' if unverified else 'WAITING')
    state.update(verification_status=status,
                 observed_version=evidence['policy_version'] if evidence else None,
                 observed_at=evidence['decided_at'] if evidence else None)
    return state


def list_versions() -> list[dict[str, Any]]:
    """버전 기록, 최신 번호부터. 상태: 적용 중 / 이전(적용된 적 있음) / 초안(적용된 적 없음)."""
    applies = _applies()
    active_no = applies[-1]["to_version"] if applies else None
    windows: dict[int, tuple] = {}   # 버전마다 마지막으로 적용된 기간 (다음 적용 기록 전까지)
    for a, nxt in zip(applies, applies[1:] + [None]):
        windows[a["to_version"]] = (a["applied_at"], nxt["applied_at"] if nxt else None)
    by_version = Counter(r["policy_version"] for r in _rows())
    stopped = {d: Counter(r["policy_version"] for r in _rows() if r["decision"] == d) for d in STOPPED}
    out = []
    ordered = sorted(_read("policy_versions.json"), key=lambda v: v["version_no"])
    for prev, v in zip([None] + ordered[:-1], ordered):
        pv, no = _policy_version(v), v["version_no"]
        total = by_version[pv]
        changed = _changed_keys(v["config"]["policy"], prev["config"]["policy"] if prev else {})
        out.append({**v, "label": v["config"]["policy"].get("enterprise_version"), "policy_version": pv,
                    "created_at": _parse(v["created_at"]), "changed_count": len(changed), "changed_keys": sorted(changed),
                    "status": "active" if no == active_no else ("previous" if no in windows else "draft"),
                    # 지난 기준 초안: 지금 적용 중인 버전이 적용되기 전에 만든 초안 (옛 기준 위에서 고친 것)
                    "stale": no not in windows and bool(applies) and _parse(v["created_at"]) < applies[-1]["applied_at"],
                    "applied_from": windows.get(no, (None, None))[0], "applied_until": windows.get(no, (None, None))[1],
                    "stats": {"total": total,
                              "deny_rate": stopped["DENY"][pv] / total if total else None,
                              "escalate_rate": stopped["ESCALATE"][pv] / total if total else None}})
    return out[::-1]


# 설정 항목 묶음 (적용안 목업 순서): 이 버전에서 변경 → 회사 설정 → Core 기본값 → 설정 안 됨
SETTING_GROUPS = {"changed": "이 버전에서 변경", "company": "회사 설정", "core": "Core 기본값", "unset": "설정 안 됨 · 규칙이 동작하지 않음"}
STATUS_LABEL = {"AVAILABLE": "적용", "NOT_CONFIGURED": "설정 안 됨", "LOAD_FAILED": "불러오기 실패"}
_PROVENANCE = ("source", "version")   # 출처·버전 표시만 바뀐 건 설정 변경이 아님 (PD inspect_policy와 같은 기준)


def _control(setting: Any) -> Any:
    return {k: v for k, v in setting.items() if k not in _PROVENANCE} if isinstance(setting, dict) else setting


def _setting_keys() -> list[str]:
    return sorted(k for k in policy_check.core()["policy"]
                  if k not in ("bundle_version", "enterprise_version") and not k.startswith("_"))


def _changed_keys(mine: dict[str, Any], before: dict[str, Any]) -> set[str]:
    """직전 버전(없으면 Core만 = 빈 설정) 대비 회사 설정이 바뀐 키. 배너·버전 표·설정 카드가 모두 이 기준."""
    return {k for k in _setting_keys() if _control(mine.get(k)) != _control(before.get(k))}


def _changed_parts(before: Any, after: Any) -> list[str] | None:
    """값이 둘 다 객체면 바뀐 최상위 키 ('_' 메모 키 제외). 아니면 None (값 전체 변경)."""
    if not (isinstance(before, dict) and isinstance(after, dict)):
        return None
    return sorted(k for k in before.keys() | after.keys() if not k.startswith("_") and before.get(k) != after.get(k))


def version_settings(version_no: int, show_all: bool = False, against: int | None = None) -> dict[str, Any] | None:
    """버전의 설정 항목. 기본은 직전 버전(첫 버전은 Core만) 대비 바뀐 것만.
    against = 비교할 버전 번호 (버전 표 펼침은 적용 중 버전, 0 = Core만 있을 때)."""
    versions = sorted(_read("policy_versions.json"), key=lambda v: v["version_no"])
    me = next((v for v in versions if v["version_no"] == version_no), None)
    if me is None:
        return None
    if against is None:
        prev = max((v for v in versions if v["version_no"] < version_no), key=lambda v: v["version_no"], default=None)
    else:
        prev = next((v for v in versions if v["version_no"] == against), None)
    mine, before = me["config"]["policy"], (prev["config"]["policy"] if prev else {})
    core = policy_check.core()["policy"]
    merged = policy_check.effective(me["config"])
    # 비교 기준 = 직전 버전의 적용 값 (첫 버전이면 Core만 있을 때). 11-07 버전 비교
    merged_before = policy_check.effective(prev["config"] if prev else {"policy": {}})
    changed_keys = _changed_keys(mine, before)
    rows = []
    for key in _setting_keys():
        setting = merged.get(key) or {}
        value = setting.get("value")
        status = STATUS_LABEL.get(setting.get("status"), setting.get("status"))
        rows.append({"key": key, "source": "회사" if key in mine else "Core", "status": status,
                     "floor": bool((core.get(key) or {}).get("floor")), "value": value,
                     "rules": list(labels.SETTING_RULES.get(key, ())),   # 이 설정을 쓰는 규칙 (설정 안 됨이면 동작 안 함)
                     "changed": key in changed_keys,
                     "before": (merged_before.get(key) or {}).get("value") if key in changed_keys else None,
                     "changed_parts": _changed_parts((merged_before.get(key) or {}).get("value"), value)
                     if key in changed_keys else None,
                     "group": "changed" if key in changed_keys else "company" if key in mine
                     else "core" if status == STATUS_LABEL["AVAILABLE"] else "unset",
                     # 접힌 한 줄 요약: 최상위 키 이름 ('_' 메모 키 제외). 객체가 아니면 None
                     "keys": [k for k in value if not k.startswith("_")] if isinstance(value, dict) else None})
    order = list(labels.SETTING)
    rows.sort(key=lambda r: (list(SETTING_GROUPS).index(r["group"]),
                             order.index(r["key"]) if r["key"] in order else len(order), r["key"]))
    changed = [r for r in rows if r["changed"]]
    return {"version_no": version_no, "previous": prev["version_no"] if prev else None,
            "changed_count": len(changed), "total": len(rows), "rows": rows if show_all else changed,
            # 보기와 상관없이: 기본 보기(바뀐 것만)에서도 보호 공백을 알린다 (리뷰 P-1)
            "unset": [{"key": r["key"], "rules": r["rules"]} for r in rows if r["group"] == "unset"]}


def list_applies() -> list[dict[str, Any]]:
    """적용 기록, 최신부터. from_version은 칸이 없고 바로 앞 기록의 to_version (12.3절)."""
    labels_ = {v["version_no"]: v["config"]["policy"].get("enterprise_version") for v in _read("policy_versions.json")}
    applies = _applies()
    return [{**a, "to_label": labels_.get(a["to_version"], f"#{a['to_version']}"),
             "from_label": labels_.get(prev["to_version"], f"#{prev['to_version']}") if prev else None}
            for prev, a in zip([None] + applies[:-1], applies)][::-1]


def policy_history() -> list[dict[str, Any]]:
    """적용 기록 패널: 초안 등록과 적용을 시간순으로 섞어 최신부터 (6.6절 history)."""
    uploads = [{"kind": "upload", "at": _parse(v["created_at"]), "label": v["config"]["policy"].get("enterprise_version"),
                "by": v["created_by"], "note": v["note"], "warnings": len(v["validation"].get("warnings", []))}
               for v in _read("policy_versions.json")]
    applies = [{"kind": "apply", "at": a["applied_at"], "label": a["to_label"], "from_label": a["from_label"],
                "by": a["applied_by"], "note": a["note"]} for a in list_applies()]
    return sorted(uploads + applies, key=lambda h: h["at"], reverse=True)


NOTE_MAX = 500
_write_lock = threading.Lock()


def _write(name: str, data: list[dict[str, Any]]) -> None:
    """임시 파일에 다 쓴 뒤 바꿔치기: 쓰다가 죽어도 원래 파일이 반쯤 덮이지 않는다."""
    path = DATA_DIR / name
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    os.replace(tmp, path)


def create_version(raw: bytes, *, note: str, by: str) -> dict[str, Any]:
    """초안 올리기: PD 검사를 통과하면 다음 번호(ent-N)로 저장한다. 실패하면 아무것도 쓰지 않고 PolicyError.
    적용은 하지 않는다 (적용·되돌리기는 2차)."""
    if len(note) > NOTE_MAX:
        raise policy_check.PolicyError(f"메모는 {NOTE_MAX}자까지입니다")
    if database.enabled():
        from console.postgres_repository import Repository
        return Repository().create_version(raw, note=note, by=by)
    # shortcut: 프로세스 안 잠금이라 서버 1개(worker 1개)에서만 번호가 안 겹친다. DB로 옮기면(CTRLAI-141) PK로 막음
    with _write_lock:
        versions = _read("policy_versions.json")
        no = max((v["version_no"] for v in versions), default=0) + 1
        config, report = policy_check.check(raw, enterprise_version=f"ent-{no}")
        canonical = json.dumps(config, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        v = {"version_no": no, "config": config, "sha256": "sha256:" + hashlib.sha256(canonical).hexdigest(),
             "core_version": report["bundle_version"],
             "validation": {"warnings": report["warnings"], "changes": [c["path"] for c in report["changes"]]},
             "note": note, "created_by": by, "created_at": datetime.now(timezone.utc).isoformat()}
        _write("policy_versions.json", versions + [v])
    return v


def overview(period: str = "today") -> dict[str, Any]:
    rows = _in_period(period)
    c = Counter(r["decision"] for r in rows)
    stopped = [r for r in rows if r["decision"] in STOPPED]
    state = policy_state()

    today = since("today")
    week = [r for r in _rows() if today - timedelta(days=7) <= r["decided_at"] < today]
    # 하루 평균의 분모 = 기록이 있는 날부터 어제까지 (최대 7일). 시작한 지 며칠 안 됐을 때 평균이 작게 나오지 않게
    first_day = min((r["decided_at"] for r in week), default=today).astimezone(KST).replace(
        hour=0, minute=0, second=0, microsecond=0)
    days = max(1, (today - first_day).days)
    week_rate = (sum(r["decision"] in STOPPED for r in week) / len(week)) if week else None

    # 바로 앞의 같은 길이 기간 (오늘은 어제 0시~어제 이 시각)
    now = datetime.now(timezone.utc)
    span = timedelta(days=1) if period == "today" else now - since(period, now)
    prev_from, prev_to = since(period, now) - span, now - span
    outbound = [r for r in stopped if _sensitive_out(r)]   # 보고서와 같은 기준
    methods = Counter(_method(r) for r in stopped)
    tools: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        tools[r["tool_name"]][r["decision"]] += 1
    tool_rows = sorted(({"tool_name": t, "total": sum(n.values()), "escalate": n["ESCALATE"], "deny": n["DENY"],
                         "stopped": n["DENY"] + n["ESCALATE"],
                         "rate": (n["DENY"] + n["ESCALATE"]) / sum(n.values())} for t, n in tools.items()),
                       key=lambda x: x["stopped"], reverse=True)
    # 11-12: 멈춘 호출이 가진 데이터 (판정 목록 held 필터와 같은 묶음). 행동 도넛은 '모름'이 대부분이라 뺌
    held = Counter(held_group(r) for r in stopped)
    reasons = Counter((r["reason_code"], r["rule_id"], r["decision"]) for r in stopped)
    sample = {(r["reason_code"], r["rule_id"], r["decision"]): r for r in stopped}
    # 규칙마다 걸린 직원 · 세션 · 도구 · 최근 시각 (정책 근거별 판정 카드와 마우스 올림 카드)
    who: dict[tuple, Counter] = defaultdict(Counter)
    by_reason: dict[tuple, list] = defaultdict(list)
    for r in stopped:
        k = (r["reason_code"], r["rule_id"], r["decision"])
        by_reason[k].append(r)
        if r.get("user_id"):
            who[k][r["user_id"]] += 1

    und = undecided(period)
    return {
        "total": len(rows), "stopped": len(stopped), "stop_split": _stop_split(stopped),
        "stop_rate": len(stopped) / len(rows) if rows else None, "stop_rate_7d": week_rate,
        "deny_avg_7d": sum(r["decision"] == "DENY" for r in week) / days if week else None,
        "prev_total": sum(prev_from <= r["decided_at"] < prev_to for r in _rows()),
        "tiles": {**{d: c[d] for d in DECISIONS}, "fail_closed": sum(r["fail_closed"] for r in rows)},
        "sensitive_outbound": {"deny": sum(r["decision"] == "DENY" for r in outbound),
                               "escalate": sum(r["decision"] == "ESCALATE" for r in outbound), "total": len(outbound),
                               # 결말 (실행 기록을 받는 모드에서만 화면에): 승인 뒤 실제로 나감 · 사용자 거부 · 아직 응답 없음
                               "sent": sum(stop_outcome(r) == "approved_run" for r in outbound),
                               "refused": sum(r["decision"] == "ESCALATE" and r.get("user_decision") == "DENY" for r in outbound),
                               "waiting": sum(r["decision"] == "ESCALATE" and not r.get("user_decision")
                                              and r.get("execution") != "EXECUTED" for r in outbound)},
        "methods": {k: methods[k] for k in ("AUTH", "TRJ", "INV", "UNC", "NONE")},   # 결정한 규칙 ID 앞부분, NONE = 규칙 없이 막힘
        "evidence_rate": sum(bool(r["rule_results"]) for r in rows) / len(rows) if rows else None,
        # 11-12 판정 범위. 회사 밖 목적지 = 데이터 흐름 화면의 목적지 표와 같은 기준 (사내로 분류된 호출의 목적지는 뺌)
        "scope": {"sessions": len({_session_key(r) for r in rows}), "tools": len({r["tool_name"] for r in rows}),
                  "profiles": len({r["user_id"] for r in rows if r.get("user_id")}),   # 직원 값은 DB 기록에만 → 파일 모드 0
                  "outside": len({d.lower() for r in rows if r["destination_classes"] and outer_class(r) != "INTERNAL"
                                  for d in r["destination_domains"]})},
        "allow_exec": _allow_split(rows),
        "session_states": _session_states(rows),
        "tools": tool_rows[:5],
        "tools_other_stopped": sum(t["stopped"] for t in tool_rows[5:]),
        "held_mix": {g: held[g] for g in ("sensitive", "unknown", "normal", "none")},
        # 11-12: 차단·승인 요청을 따로 Top 3 (한쪽이 많아도 다른 쪽이 묻히지 않게)
        **{f"reasons_{d.lower()}": [{"reason_code": k[0], "rule_id": k[1], "decision": k[2], "count": n,
                                     "name": explain.short_name(sample[k]),
                                     "users": [u for u, _ in sorted(who[k].items(), key=lambda x: (-x[1], x[0]))],
                                     "user_counts": sorted(who[k].items(), key=lambda x: (-x[1], x[0])),
                                     "sessions": len({_session_key(r) for r in by_reason[k]}),
                                     "last": max(r["decided_at"] for r in by_reason[k]),
                                     "tool": Counter(r["tool_name"] for r in by_reason[k]).most_common(1)[0][0]}
                                    for k, n in reasons.most_common() if k[2] == d][:3] for d in ("DENY", "ESCALATE")},
        "checks": {
            "held_sensitive_allowed": sum(map(review.held_sensitive_out, rows)),
            # 그중 실어 간 데이터 ID가 있는 것: 실제로 기밀을 담아 보냈을 가능성이 높아 먼저 볼 것
            "held_sensitive_carried": sum(review.held_sensitive_out(r) and bool(r["carried_ids"]) for r in rows),
            # 실행 기록 확인 필요 (11-16). tracked = 실행 기록을 받는 모드(DB)에서만 카드
            "execution_check": _execution_counts(rows),
            "execution_tracked": any(_tracked(r) for r in _rows()),
            "undecided": und,
            "kinds": _check_cards(rows, und),   # 11-27 카드 4장 (위 세 값은 카드에서는 안 쓰고 필터·보고서 기준으로 남김)
            # shortcut: '적용 후 (DE 확인 주기×2) 안의 판정 제외'는 확인 주기가 정해지면 추가 (설계 6.2·11절)
            "policy_version_mismatch": sum(_policy_observation(r,state)=='MISMATCH' for r in rows),
        },
        "state": state,
        "unreadable": unreadable_lines(),
        "shape_fixed": sum(bool(r.get("shape_fixed")) for r in rows),   # 일부 항목을 비우고 읽은 판정 (projection.row_shape)
        "updated_at": datetime.now(timezone.utc),   # shortcut: 화면 연 시각. htmx 60초 갱신 넣으면 그 시각
    }


# ---------- 판단 보류 기준 · Policy '규칙 상태' (11-08 Codex 검토 B-1~B-4) ----------

# shortcut: 기준값(5건 · 5% · 2배 · +10건)은 제안값. 팀이 정하면 바꾼다
INDETERMINATE_MIN, INDETERMINATE_SHARE = 5, 0.05
SPIKE_RATIO, SPIKE_MIN_RISE = 2, 10
RULE_STATES = ("spike", "indet", "off", "none", "quiet")   # off = 정책에 설정이 없어 검사하지 않음 (리뷰 R-1)


def indeterminate_heavy(rows) -> list[tuple[str, int]]:
    """판단 보류가 많은 규칙 = 5건 이상이면서 그 규칙을 검사한 판정의 5% 이상. Overview · Reports · 규칙 상태 공통."""
    checked = Counter(k for r in rows for k in r["rule_results"])
    ind = Counter(k for r in rows for k, v in r["rule_results"].items() if v.get("status") == "INDETERMINATE")
    return sorted(((k, n) for k, n in ind.items() if n >= INDETERMINATE_MIN and n >= INDETERMINATE_SHARE * checked[k]),
                  key=lambda x: (-x[1], x[0]))


def rule_health(period: str, now: datetime | None = None) -> dict[str, Any]:
    """규칙마다 검사 · 일치 · 판단 보류 · 통과와 상태. 추이는 지금부터 24시간씩 7구간 (끝나지 않은 날과 비교하지 않음)."""
    now = now or datetime.now(timezone.utc)
    span, day = timedelta(days=RULE_PERIODS[period]), timedelta(days=1)
    every = [r for r in _rows() if r["decided_at"] < now]
    rows, prev_rows = _between(every, now - span, now), _between(every, now - 2 * span, now - span)
    windows = [_between(every, now - day * (7 - k), now - day * (6 - k)) for k in range(7)]
    history = any(r["decided_at"] < now - day for r in every)   # 앞 기록이 없으면 급증은 판단하지 않는다
    effective = _active_effective()
    heavy = dict(indeterminate_heavy(rows))
    status = lambda rs, k, st: sum((r["rule_results"].get(k) or {}).get("status") == st for r in rs)
    out = []
    for rid in labels.RULE:
        checked = sum(rid in r["rule_results"] for r in rows)
        match, ind = status(rows, rid, "MATCH"), status(rows, rid, "INDETERMINATE")
        bars = [status(w, rid, "MATCH") for w in windows]
        last24, avg6 = bars[-1], sum(bars[:-1]) / 6
        new = history and avg6 == 0 and last24 > 0
        spike = history and (new or (last24 >= SPIKE_RATIO * avg6 and last24 - avg6 >= SPIKE_MIN_RISE))
        unset = _unset_settings(rid, effective)
        state = ("spike" if spike else "indet" if rid in heavy else "quiet" if match or ind
                 else "off" if unset else "none")
        out.append({"rule_id": rid, "checked": checked, "match": match, "indeterminate": ind,
                    "passed": checked - match - ind, "share": ind / checked if checked else 0,
                    "ind_change": ind - status(prev_rows, rid, "INDETERMINATE"),
                    "bars": bars, "last24": last24, "avg6": avg6, "new": new, "state": state, "unset": unset,
                    # 판단 보류 판정에서 빠진 입력 (Reports '확인 못 한 입력'과 같은 이름), 많은 순 (리뷰 R-3)
                    "missing": Counter(name for r in rows
                                       if (r["rule_results"].get(rid) or {}).get("status") == "INDETERMINATE"
                                       for name in {labels.input_path(p) for p in r["rule_results"][rid].get("missing_inputs", [])}
                                       ).most_common(),   # 판정 건수 (한 판정에 같은 이름 여러 경로여도 1)
                    "why": None if state not in ("off", "none") else "unset" if unset else "all_pass" if checked else "no_target"})
    out.sort(key=lambda r: RULE_STATES.index(r["state"]))   # 같은 상태 안은 규칙 목록 순서
    return {"rules": out, "history": history, "has_prev": bool(prev_rows), "counts": Counter(r["state"] for r in out),
            "start": now - span, "end": now}


# ---------- Decisions '데이터 흐름' 보기 (11-07 Codex 검토) ----------

def _registry(effective: dict[str, Any]) -> dict[str, str]:
    """지금 정책에 등록된 목적지 → org(사내) · allow(등록된 외부) · deny(금지). 같은 도메인이 여러 곳이면 금지가 이긴다."""
    dp = _value(effective, "destination_policy")
    out: dict[str, str] = {}
    for kind, names in (("org", (dp.get("org_boundary") or {}).get("domains", [])),
                        ("allow", dp.get("allow", [])), ("deny", dp.get("deny", []))):
        out.update({d.lower(): kind for d in names if isinstance(d, str)})
    return out


def _active_config() -> dict[str, Any]:
    """적용 중 버전의 회사 설정 그대로 (없으면 빈 설정 = Core만)."""
    state = policy_state()
    active = next((v for v in _read("policy_versions.json") if v["version_no"] == state["active_no"]), None)
    return active["config"] if active else {"policy": {}}


def _active_effective() -> dict[str, Any]:
    return policy_check.effective(_active_config())


def _unset_settings(rid: str, effective: dict[str, Any]) -> list[str]:
    """이 규칙에 필요한데 설정 안 된 키. 하나라도 있으면 규칙이 검사하지 않는다 (규칙 상태 '동작 안 함')."""
    return [k for k, rs in labels.SETTING_RULES.items()
            if rid in rs and (effective.get(k) or {}).get("status") == "NOT_CONFIGURED"]


def protection_summary() -> dict[str, Any]:
    """Policy '지금 적용 중' 카드 3칸 (11-25): 승인 요청 칸 = 금지선 밖 규칙 중 Core만으로 도는 수 · 지금 도는 수,
    차단 칸 = 회사가 정한 금지선."""
    mine = _active_config()["policy"]
    core, now = policy_check.effective({"policy": {}}), _active_effective()
    company = [k for k in _setting_keys() if k in mine]
    guards = [rid for rid in labels.RULE if rid not in labels.BLOCK_RULES]   # 승인 요청 칸 = 금지선 밖 규칙
    return {"total": len(guards),
            "core_rules": sum(not _unset_settings(rid, core) for rid in guards),
            "running": sum(not _unset_settings(rid, now) for rid in guards),
            "company_count": len(company),
            "blocks": [(k, k in company) for k in labels.BLOCK_SETTINGS],
            "blocks_set": [k for k in labels.BLOCK_SETTINGS if k in company]}


def _decision_counts(rs) -> dict[str, int]:
    c = Counter(r["decision"] for r in rs)
    return {d: c[d] for d in ("ALLOW", "TRANSFORM", "ESCALATE", "DENY")}


def data_flow(period: str) -> dict[str, Any]:
    """목적지가 있는 호출만. 표 = 가진 데이터 묶음 × 가장 바깥 목적지 (호출마다 1번), 목적지 표 = 목적지마다."""
    sends = [r for r in _in_period(period) if r["destination_classes"]]
    grid = [{"held": h, "cells": [{"cls": c, "counts": _decision_counts(rs), "total": len(rs)}
                                  for c in FLOW_COLS for rs in [[r for r in sends if held_group(r) == h and outer_class(r) == c]]]}
            for h in HELD_GROUPS]
    out = [r for r in sends if _sensitive_out(r)]
    registry = _registry(_active_effective())
    by_dest: dict[str, list] = defaultdict(list)
    for r in sends:
        if outer_class(r) != "INTERNAL":   # 사내로 분류된 호출의 목적지는 표에서 뺀다
            for d in {d.lower() for d in r["destination_domains"]}:
                by_dest[d].append(r)
    dests = [{"domain": d, "was": outer_class(rs[0]), "now": registry.get(d),
              "calls": len(rs), "allowed": sum(r["decision"] == "ALLOW" for r in rs),
              "stopped": sum(r["decision"] in STOPPED for r in rs),
              "sensitive_allowed": sum(r["decision"] == "ALLOW" and labels.is_sensitive(r["held_level"]) for r in rs),
              "last": rs[0]["decided_at"]}   # _in_period는 최신순이라 rs[0] = 마지막 시도
             for d, rs in by_dest.items()]
    dests.sort(key=lambda x: (-x["sensitive_allowed"], -x["stopped"], -x["calls"], x["domain"]))
    return {"grid": grid, "cols": FLOW_COLS, "total": len(sends),
            "lead": {"total": len(out), **_decision_counts(out), "carried": sum(bool(r["carried_ids"]) for r in out)},
            "destinations": dests[:20]}


# ---------- Reports (CONTRULER 운영 보고서) ----------

REPORT_PERIODS = {"7d": ("W", 7), "14d": ("B", 14)}   # 기간 → 문서 번호 끝 글자, 일 수. 다른 길이는 C
RULE_PERIODS = {"7d": 7, "30d": 30}   # Policy '규칙 상태' 탭 기간 (보고서와 따로, 11-12)


def report_days(period: str) -> tuple[str, int]:
    """보고서 기간의 (문서 번호 끝 글자, 일 수)."""
    if period in REPORT_PERIODS:
        return REPORT_PERIODS[period]
    a, b = _custom(period)
    days = (b - a).days + 1
    return {7: "W", 14: "B"}.get(days, "C"), days
REPORT_KPIS = ("total", "stopped", "sensitive_out", "sensitive_allowed_out", "review_sessions", "fail_closed")
NEW_LOOKBACK = timedelta(days=30)   # '처음 나타난 것' = 기간 시작 전 30일 기록에 없던 것


def _between(rows, start: datetime, end: datetime) -> list[dict[str, Any]]:
    return [r for r in rows if start <= r["decided_at"] < end]


def _sensitive_out(r: dict[str, Any]) -> bool:
    """기밀 이상을 가진 채 등록 안 된 외부(외부·분류 모름)로 보내려 한 호출. 등록된 외부는 따로 센다."""
    return labels.is_sensitive(r["held_level"]) and bool({"EXTERNAL", "UNKNOWN"} & set(r["destination_classes"]))


def _by_session(rows) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list] = defaultdict(list)
    for r in rows:
        out[_session_key(r)].append(r)
    return out


def _report_kpis(rows: list[dict[str, Any]]) -> dict[str, int]:
    return {"total": len(rows), "stopped": sum(r["decision"] in STOPPED for r in rows),
            "sensitive_out": sum(map(_sensitive_out, rows)),
            "sensitive_allowed_out": sum(map(review.held_sensitive_out, rows)),
            "review_sessions": sum(bool(review.session_checks(sorted(v, key=_call_order))) for v in _by_session(rows).values()),
            "fail_closed": sum(r["fail_closed"] for r in rows)}


def _numbers(x: Any, path: tuple = ()) -> dict[tuple, float]:
    """설정 값 안의 숫자를 경로별로 (한도를 낮췄는지 비교용)."""
    if isinstance(x, bool):
        return {}
    if isinstance(x, (int, float)):
        return {path: x}
    items = x.items() if isinstance(x, dict) else enumerate(x) if isinstance(x, list) else ()
    return {p: n for k, v in items for p, n in _numbers(v, path + (k,)).items()}


def _tool_match(pattern: str, ref: str) -> bool:
    """PD lib/request tool_in과 같은 기준: glob.match(p, ["/"], ref) — '*'는 '/'를 넘지 않는다.
    shortcut: 파일 모드 행은 mcp_server_id가 없어 "srv/..." 패턴에 안 맞음(0으로 셈), DB 행은 있음."""
    p, r = pattern.split("/"), ref.split("/")
    return len(p) == len(r) and all(fnmatch.fnmatchcase(x, y) for y, x in zip(p, r))


def _value(policy: dict[str, Any], key: str) -> Any:
    return (policy.get(key) or {}).get("value") or {}


def report(period: str, now: datetime | None = None) -> dict[str, Any]:
    """CONTRULER 운영 보고서 재료. 기간 = 지금부터 7일·14일 앞 또는 직접 고른 날짜, 전 기간 = 바로 앞 같은 일 수.
    아래 now = 기간 끝 (직접 고른 기간이면 끝일 다음 날 0시). 문장은 화면이 만든다."""
    suffix, days = report_days(period)
    made = now or datetime.now(timezone.utc)
    start, now = bounds(period, made)
    last_day = (now - timedelta(microseconds=1)).astimezone(KST).date()   # 기간의 마지막 날 (문서 번호 · 대기 일수)
    span, week = timedelta(days=days), timedelta(days=7)
    every = [r for r in _rows() if r["decided_at"] < now]
    rows, prev_rows = _between(every, start, now), _between(every, start - span, start)

    # 핵심 지표: 이번 / 전 기간 / 최근 4주 평균(7일만, 이번 주 포함)
    cur, prev = _report_kpis(rows), _report_kpis(prev_rows)
    weeks4 = [_report_kpis(_between(every, now - week * (k + 1), now - week * k)) for k in range(4)]
    kpi = [{"key": k, "cur": cur[k], "prev": prev[k],
            "avg4": sum(w[k] for w in weeks4) / 4 if days == 7 else None} for k in REPORT_KPIS]
    kpi[2]["allowed"] = sum(r["decision"] == "ALLOW" for r in rows if _sensitive_out(r))
    kpi[2]["approved_run"] = sum(stop_outcome(r) == "approved_run" for r in rows if _sensitive_out(r))

    # 적용 중 정책 (없으면 Core만)
    versions = _read("policy_versions.json")
    state = policy_state()
    active = next((v for v in versions if v["version_no"] == state["active_no"]), None)
    effective = policy_check.effective(active["config"] if active else {"policy": {}})
    unset = [k for k in labels.SETTING if k in labels.SETTING_RULES
             and (effective.get(k) or {}).get("status") == "NOT_CONFIGURED"]

    # 결정이 필요한 항목: 등록 안 된 목적지(멈춘 호출이 있는 곳) + 설정 안 된 보호
    registered = set(_registry(effective))
    first_seen: dict[str, datetime] = {}
    for r in every:
        for d in {d.lower() for d in r["destination_domains"]}:
            first_seen[d] = min(first_seen.get(d, r["decided_at"]), r["decided_at"])
    dest: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        for d in {d.lower() for d in r["destination_domains"]} - registered:
            dest[d].update(calls=1, stopped=r["decision"] in STOPPED, sensitive=labels.is_sensitive(r["held_level"]))
    asks: list[dict[str, Any]] = sorted(
        ({"kind": "destination", "domain": d, "calls": c["calls"], "stopped": c["stopped"],
          "sensitive": c["sensitive"], "first_seen": first_seen[d],
          "days": (last_day - first_seen[d].astimezone(KST).date()).days + 1}
         for d, c in dest.items() if c["stopped"]), key=lambda a: (-a["stopped"], a["domain"]))[:3]   # 목업: 한 쪽에 3줄
    if unset:
        asks.append({"kind": "settings", "keys": unset,
                     "rules": sorted({x for k in unset for x in labels.SETTING_RULES[k]}),
                     "from_start": not any(k in v["config"]["policy"] for v in versions for k in unset)})

    # 추이 = 보고서 기간을 KST 날짜별 (31일 넘으면 시작일부터 7일씩, 26주 넘으면 달력 달별) + 그 칸에 적용된 정책 버전.
    # 막대 수를 A4 폭에 맞춘다. 점선 = 전 기간의 같은 단위 평균 (월 = 365/12일 환산) (11-13).
    # 칸 이름과 판정 날짜가 어긋나지 않게 KST 0시로 자른다 (지금부터 거꾸로 센 기간이면 첫 칸 · 마지막 칸은 일부 시간만)
    unit = "day" if days <= TREND_MAX_DAYS else "week" if days <= TREND_MAX_WEEKS * 7 else "month"
    # 첫 기록보다 앞 칸 = "기록 없음" (0건과 다름). 평균으로 채우지 않는다 (판정 기록 값만 · PRODUCT.md 원칙 1)
    since = min((r["decided_at"] for r in every), default=None)
    applies, out = list_applies(), []
    d = start.astimezone(KST).date()
    while (ds := max(start, datetime(d.year, d.month, d.day, tzinfo=KST))) < now:
        label = f"{d:%y.%m}" if unit == "month" else f"{ds.astimezone(KST):%m/%d}"
        d = (d + timedelta(days=1 if unit == "day" else 7) if unit != "month"
             else date(d.year + d.month // 12, d.month % 12 + 1, 1))
        de = min(now, datetime(d.year, d.month, d.day, tzinfo=KST))
        c = Counter(r["decision"] for r in _between(rows, ds, de))
        out.append({"start": ds, "end": de, "label": label, "deny": c["DENY"], "escalate": c["ESCALATE"],
                    "empty": since is None or de <= since,
                    "versions": [a["to_label"] for a in applies[::-1] if ds <= a["applied_at"] < de]})
    trend = {"days": out, "unit": unit, "since": since,   # 전 기간에 기록이 없으면 평균 없음 (0.0으로 그리지 않음)
             "avg": prev["stopped"] / days * {"day": 1, "week": 7, "month": 365 / 12}[unit] if prev_rows else None}

    # 많이 멈춘 위험 Top 5: 규칙 × 첫 목적지
    def risk_key(r):
        return r["rule_id"], (r["destination_domains"][0].lower() if r["destination_domains"] else None)

    stopped = [r for r in rows if r["decision"] in STOPPED]
    groups: dict[tuple, list] = defaultdict(list)
    for r in stopped:
        groups[risk_key(r)].append(r)
    prev_n = Counter(risk_key(r) for r in prev_rows if r["decision"] in STOPPED)
    top = sorted(({"rule_id": k[0], "domain": k[1], "n": len(g), "prev": prev_n[k],
                   "sessions": len({_session_key(r) for r in g}), "name": explain.short_name(g[0]),
                   "decision": Counter(r["decision"] for r in g).most_common(1)[0][0]}
                  for k, g in groups.items()), key=lambda x: (-x["n"], x["rule_id"] or "", x["domain"] or ""))[:5]

    # 먼저 볼 세션 Top 5: 막힌 뒤 같은 도구 다시 호출 → 기밀을 가진 채 등록 안 된 외부 시도 → 멈춘 수
    sess = []
    for sid, rs in _by_session(rows).items():
        rs.sort(key=lambda r: (r["trajectory_index"] is None, r["trajectory_index"] or 0, r["decided_at"]))
        blocked = next((i for i, r in enumerate(rs) if r["decision"] == "DENY"), None)
        retried = None if blocked is None else next(
            (r["tool_name"] for r in rs[blocked + 1:] if r["tool_name"] == rs[blocked]["tool_name"]), None)
        out = sorted({d for r in rs if _sensitive_out(r) for d in r["destination_domains"]})
        n = sum(r["decision"] in STOPPED for r in rs)
        if retried or out or n:
            known = [r["held_level"] for r in rs if r["held_level"]]
            sess.append({"session_id": rs[0]['session_id'], "session_ref": sid, "last_at": max(r["decided_at"] for r in rs), "retried": retried,
                         "retries": sum(r["tool_name"] == retried for r in rs[blocked + 1:]) if retried else 0,
                         "sensitive_out": out, "stopped": n,
                         "held": labels.held(max(known, key=labels.level_rank) if known else None,
                                             _held_unknown(rs))})
    sess.sort(key=lambda s: (not s["retried"], not s["sensitive_out"], -s["stopped"], -s["last_at"].timestamp()))

    # 처음 나타난 목적지·도구
    look = _between(every, start - NEW_LOOKBACK, now)
    new = []
    for kind, names in (("destination", lambda r: {d.lower() for d in r["destination_domains"]}),
                        ("tool", lambda r: {r["tool_name"]})):
        first: dict[str, datetime] = {}
        calls: Counter = Counter()
        halted: Counter = Counter()
        for r in look:
            for name in names(r):
                first[name] = min(first.get(name, r["decided_at"]), r["decided_at"])
                if r["decided_at"] >= start:
                    calls[name] += 1
                    halted[name] += r["decision"] in STOPPED
        new += [{"kind": kind, "name": name, "first_at": t, "calls": calls[name], "stopped": halted[name]}
                for name, t in sorted(first.items(), key=lambda x: x[1]) if t >= start]

    # 허용돼서 회사 밖(등록된 외부 포함)으로 나간 기밀. 사내로 간 것은 수만
    allowed = [r for r in rows if review.held_sensitive_allowed(r)]
    leak: dict[str, list] = defaultdict(list)
    for r in allowed:
        if _outside(r):
            for d in r["destination_domains"]:
                leak[d].append(r)
    leaks = sorted(({"domain": d, "n": len(g), "sessions": len({_session_key(r) for r in g}),
                     "classes": sorted({c for r in g for c in r["destination_classes"]}),
                     "levels": Counter(r["held_level"] for r in g)} for d, g in leak.items()),
                   key=lambda x: (-x["n"], x["domain"]))

    # 보호가 동작하지 않는 곳: 설정 안 됨 + 판단 보류가 많은 규칙
    gaps = [{"kind": "unset", "key": k, "rules": list(labels.SETTING_RULES[k])} for k in unset]
    gaps += [{"kind": "indeterminate", "rule_id": k, "n": n, "missing": list(dict.fromkeys(
        labels.input_path(p) for r in rows for p in r["rule_results"].get(k, {}).get("missing_inputs", [])
        if r["rule_results"][k].get("status") == "INDETERMINATE"))}
        for k, n in indeterminate_heavy(rows)]

    # 기간 중 정책 변경과 '바뀐 설정으로 멈춤': 적용 기록마다 한 줄 (같은 버전을 다시 적용해도 따로, TC-092 ①).
    # 비교 기준 = 그 적용 직전에 걸려 있던 버전 (첫 적용이면 Core만). 멈춤은 그 적용 ~ 다음 적용 사이 판정만.
    # 세는 것 = 새 금지 목적지 · 낮춘 한도 · 새 금지 도구. 그 밖의 변경은 uncounted로 이름만 (TC-092 ②)
    by_no = {v["version_no"]: v for v in list_versions()}
    applies = _applies()
    changes = []
    for prev, a, nxt in zip([None] + applies[:-1], applies, applies[1:] + [None]):
        v = by_no.get(a["to_version"])
        if not (v and start <= a["applied_at"] < now):
            continue
        before = by_no.get(prev["to_version"]) if prev else None
        mine, old = v["config"]["policy"], (before["config"]["policy"] if before else {})
        new_deny = sorted({d.lower() for d in _value(mine, "destination_policy").get("deny", [])}
                          - {d.lower() for d in _value(old, "destination_policy").get("deny", [])})
        was, now_n = _numbers(_value(old, "limits")), _numbers(_value(mine, "limits"))
        lowered = ["limits"] if any(p in was and n < was[p] for p, n in now_n.items()) else []
        new_tool = sorted(set(_value(mine, "tool_policy").get("deny", [])) - set(_value(old, "tool_policy").get("deny", [])))
        until = nxt["applied_at"] if nxt else now
        under = [r for r in stopped if r["policy_version"] == v["policy_version"] and a["applied_at"] <= r["decided_at"] < until]
        changed = sorted(_changed_keys(mine, old))
        counted = {k for k, hit in (("destination_policy", new_deny), ("limits", lowered), ("tool_policy", new_tool)) if hit}
        changes.append({"label": v["label"], "policy_version": v["policy_version"], "applied_at": a["applied_at"],
                        "active": nxt is None, "note": v["note"],
                        "changed": changed, "new_deny": new_deny, "lowered": lowered, "new_tool_deny": new_tool,
                        "uncounted": [k for k in changed if k not in counted],
                        "stopped_new_deny": sum(any(d.lower() in new_deny for d in r["destination_domains"])
                                                for r in under),
                        "stopped_lowered": sum(r["rule_id"] in labels.SETTING_RULES["limits"] for r in under)
                        if lowered else 0,
                        "stopped_new_tool": sum(r["reason_code"] == "TOOL_DENYLISTED" and any(
                            _tool_match(p, f"{r.get('mcp_server_id') or ''}/{r['tool_name']}") for p in new_tool)
                            for r in under)})
    changes.reverse()   # 최신 적용부터 (예전 버전 순서와 같음)

    return {"period": period, "days": days,
            "doc": {"no": f"RPT-{last_day:%Y%m%d}-{suffix}", "start": start, "end": now, "created_at": made,
                    "last": now - timedelta(microseconds=1),   # 표지에 쓰는 마지막 날 (end는 다음 날 0시일 수 있음)
                    "total": len(rows), "versions": sorted({r["policy_version"] for r in rows}),
                    "sessions": len(_by_session(rows)), "active_version": state["active_version"]},
            "kpi": kpi, "asks": asks, "trend": trend, "top": top, "sessions": sess[:5], "new": new,
            "leaks": leaks, "leaks_internal": len(allowed) - sum(map(_outside, allowed)),
            "gaps": gaps, "changes": changes,
            # 실제 실행 (실행 기록을 받는 모드에서만). 결과 모름 = 확인 못 함 + 미보고 (세션 화면과 같은 기준)
            "execution": None if not any(_tracked(r) for r in every) else {
                "allowed": sum(r["decision"] == "ALLOW" for r in rows),
                "executed": sum(r["decision"] == "ALLOW" and r["execution"] == "EXECUTED" for r in rows),
                "unknown": sum(r["decision"] == "ALLOW" and _result_unknown(r) for r in rows),
                "stopped_executed": sum(stop_outcome(r) in ("denied_run", "unapproved_run") for r in rows),
                "stop_split": _stop_split(rows)}}


def audit_bundle(period: str, end: datetime) -> dict[str, Any]:
    """감사 근거 묶음 재료: [end - 기간, end) 판정 원본(허용 포함) · 쓰인 정책 버전 · 규칙 목록.
    end를 주소로 고정해 화면 확인값과 ZIP 파일이 같은 행으로 만들어지게 한다."""
    start, end = bounds(period, end)
    rows = sorted(_between(_rows(), start, end), key=lambda r: (r["decided_at"], r["decision_id"]))
    used = {r["policy_version"] for r in rows}
    versions = [{k: v[k] for k in ("version_no", "label", "policy_version", "sha256", "applied_from", "applied_until",
                                   "note", "config")}
                for v in list_versions()[::-1]
                if v["policy_version"] in used or (v["applied_from"] and v["applied_from"] < end
                                                   and (v["applied_until"] is None or v["applied_until"] > start))]
    return {"no": f"AUD-{end.astimezone(KST):%Y%m%d}", "start": start, "end": end, "rows": rows,
            "stopped": [with_explanation(r) for r in rows if r["decision"] in STOPPED],
            "allowed": [with_explanation(r) for r in rows if r["decision"] not in STOPPED],   # ALLOW · TRANSFORM
            "versions": versions, "rules": [{"rule_id": k, "name": n} for k, n in labels.RULE.items()]}
