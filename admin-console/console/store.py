"""화면과 DB 사이의 약속 (설계 문서 7절). 화면은 이 모듈의 함수만 부른다.

shortcut: 지금은 fixtures/decisions.json(PD tools/export_audit_rows.py로 만든 실제 판정 행)을 메모리에서 읽는다.
정책 버전·적용 기록은 fixtures/policy_*.json (CONSOLE_DATA_DIR). DB 마이그레이션 후(CTRLAI-141) 같은 함수를 SQL 버전으로 바꾼다.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from functools import cache, lru_cache
from itertools import groupby
from pathlib import Path
from typing import Any

from console import explain, labels, policy_check, review

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "decisions.json"
# 정책 버전·적용 기록 JSON이 있는 폴더. 기본은 fixtures/, 테스트·로컬 실험은 CONSOLE_DATA_DIR로 바꾼다
DATA_DIR = Path(os.environ.get("CONSOLE_DATA_DIR") or FIXTURE.parent)
KST = timezone(timedelta(hours=9))
PERIODS = ("today", "24h", "7d", "30d")
SESSION_FLAGS = ("needs_review", "all")
DECISIONS = ("ALLOW", "DENY", "ESCALATE", "TRANSFORM")
STOPPED = ("DENY", "ESCALATE")   # 실행 전에 멈춘 판정. 변환은 줄여서 실행되므로 뺀다 (11-04, Figma 기준)
LIMIT, MAX_LIMIT = 50, 200


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def _rows() -> tuple[dict[str, Any], ...]:
    """DATA_DIR/decisions.jsonl이 있으면 그 기록(목데이터 또는 PD DECISION_AUDIT_PATH)을, 없으면 fixture를 읽는다."""
    path = DATA_DIR / "decisions.jsonl"
    if path.exists():
        st = path.stat()
        return _jsonl_rows(path, (st.st_mtime_ns, st.st_size))   # 파일이 바뀌면 다시 읽는다
    return _fixture_rows()


@lru_cache(maxsize=1)
def _jsonl_rows(path: Path, _stamp: tuple[int, int]) -> tuple[dict[str, Any], ...]:
    # 마지막 줄바꿈 뒤는 PD가 아직 쓰는 중일 수 있어 버린다
    lines = path.read_text(encoding="utf-8").split("\n")[:-1]
    rows = [{**r, "decided_at": _parse(r["decided_at"])} for r in map(json.loads, filter(None, lines))]
    return tuple(review.latest_per_evaluation(rows))


@cache
def _fixture_rows() -> tuple[dict[str, Any], ...]:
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


def _found(r: dict[str, Any], q: str) -> bool:
    """검색 1칸: 세션 ID · 목적지 도메인 · 대상 ID 중 하나에 들어 있으면 (부분 일치, 대소문자 무시)."""
    q = q.lower()
    return any(q in v.lower() for v in [r["session_id"], *r["destination_domains"], *r["target_ids"]])


def _match(r: dict[str, Any], decision: str | None, fail_closed: bool | None, reason_code: str | None,
           rule_id: str | None, tool_name: str | None, session_id: str | None, has_unknown: bool | None,
           q: str | None = None, dest_class: str | None = None, sensitive: bool | None = None) -> bool:
    if decision == "stopped" and r["decision"] not in STOPPED:
        return False
    if decision in DECISIONS and r["decision"] != decision:
        return False
    return ((fail_closed is None or r["fail_closed"] == fail_closed)
            and (not reason_code or r["reason_code"] == reason_code)
            and (not rule_id or r["rule_id"] == rule_id)
            and (not tool_name or r["tool_name"] == tool_name)
            and (not session_id or r["session_id"] == session_id)
            and (has_unknown is None or review.unknown_escalated(r) == has_unknown)
            and (not q or _found(r, q))
            and (not dest_class or dest_class in r["destination_classes"])
            # 등급 모름(held_level 없음)은 '기밀 이상'으로 치지 않는다
            and (not sensitive or labels.is_sensitive(r["held_level"])))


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
                   q: str | None = None, dest_class: str | None = None, sensitive: bool | None = None,
                   cursor: str | None = None, limit: int = LIMIT) -> dict[str, Any]:
    rows = _in_period(period)
    rest = dict(fail_closed=fail_closed, reason_code=reason_code, rule_id=rule_id, tool_name=tool_name,
                session_id=session_id, has_unknown=has_unknown, q=q, dest_class=dest_class, sensitive=sensitive)
    base = [r for r in rows if _match(r, None, **rest)]   # 칩 건수는 decision 조건만 빼고 센다
    c = Counter(r["decision"] for r in base)
    counts = {"all": len(base), "stopped": sum(c[d] for d in STOPPED), **{d: c[d] for d in DECISIONS},
              "fail_closed": sum(r["fail_closed"] for r in base)}
    matched = [r for r in rows if _match(r, decision, **rest)]
    items, next_cursor = _page(matched, cursor, limit)
    items = [{**with_explanation(r), "reason_name": explain.short_name(r), "unknown": review.unknown_escalated(r)}
             for r in items]
    return {"items": items, "next_cursor": next_cursor,
            "counts": counts, "total": len(matched),
            "reason_codes": sorted({r["reason_code"] for r in rows if r["decision"] != "ALLOW"}),
            "rule_ids": sorted({r["rule_id"] for r in rows if r["rule_id"]}),
            "tool_names": sorted({r["tool_name"] for r in rows}),
            "dest_classes": sorted({c for r in rows for c in r["destination_classes"]})}


def decision_trend(period: str = "today", **filters) -> list[dict[str, Any]]:
    """판정 추이 (차단·승인 요청·변환·전체). today·24h는 시간 단위, 7d·30d는 일 단위 (KST). 빈 칸도 0으로 넣어 축이 끊기지 않게 한다."""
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
        if _match(r, None, **{k: filters.get(k) for k in (
                "fail_closed", "reason_code", "rule_id", "tool_name", "session_id", "has_unknown")}):
            bucket = buckets.get(floor(r["decided_at"]))
            if bucket is not None:   # 시계가 어긋난 미래 행은 버린다
                bucket[r["decision"]] += 1
                bucket["total"] += 1
    return [{"t": t.strftime("%H시" if hourly else "%m/%d"), "deny": c["DENY"], "escalate": c["ESCALATE"],
             "transform": c["TRANSFORM"], "total": c["total"]} for t, c in buckets.items()]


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
        # earlier: 앞 호출에서 옴 / here: 이 호출이 처음 다룬 데이터(읽기 호출) / unknown: 근거를 못 찾음
        origin = "earlier" if src else ("here" if cid in r["target_ids"] else "unknown")
        flows.append({"carried_id": cid, "origin": origin, "source": src and {k: src[k] for k in (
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
            "checked": _checked(r),
            "flows": _flows(r)}


_CHECK_ORDER = {"MATCH": 0, "INDETERMINATE": 1}   # 그 외(NOT_MATCH 등) = 통과


def _checked(r: dict[str, Any]) -> dict[str, Any]:
    """함께 검사한 규칙: rule_results 전부를 걸림 · 판단 불가 · 통과로 센다. 막대는 그 순, 같은 칸 안에서는 결정한 규칙 먼저."""
    bar = sorted(((k, v.get("status")) for k, v in r["rule_results"].items()),
                 key=lambda x: (_CHECK_ORDER.get(x[1], 2), x[0] != r["rule_id"], x[0]))
    n = Counter(_CHECK_ORDER.get(s, 2) for _, s in bar)
    return {"total": len(bar), "match": n[0], "indeterminate": n[1], "pass": n[2], "bar": bar}


def patterns(decision_id: str, period: str) -> list[dict[str, Any]]:
    """같은 패턴: 기간 안 멈춘 판정 중 같은 세션 / 같은 목적지(없으면 같은 도구) / 같은 규칙인 것의 수.
    목적지는 첫 도메인, 대소문자 무시. 규칙이 없으면(시스템 오류) 규칙 칸은 뺀다."""
    r = next((x for x in _rows() if x["decision_id"] == decision_id), None)
    if r is None:
        return []
    stopped = [x for x in _in_period(period) if x["decision"] in STOPPED]
    out = [("session", r["session_id"], lambda x: x["session_id"] == r["session_id"])]
    if r["destination_domains"]:
        dest = r["destination_domains"][0]
        out.append(("destination", dest, lambda x: dest.lower() in (d.lower() for d in x["destination_domains"])))
    else:
        out.append(("tool", r["tool_name"], lambda x: x["tool_name"] == r["tool_name"]))
    if r["rule_id"]:
        out.append(("rule", r["rule_id"], lambda x: x["rule_id"] == r["rule_id"]))
    return [{"kind": k, "value": v, "count": sum(map(f, stopped))} for k, v, f in out]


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
        "external_destinations": sorted({d for r in rows if _outside(r) for d in r["destination_domains"]}),
        "rows": rows,
    }


def _sessions(period: str) -> list[dict[str, Any]]:
    by_id: dict[str, list] = defaultdict(list)
    for r in _in_period(period):
        by_id[r["session_id"]].append(r)
    return sorted((_session(rows) for rows in by_id.values()), key=lambda s: s["ended_at"], reverse=True)


SESSION_MAX = 1000   # 목록 한 번에 최대. 넘으면 검색으로 좁힌다


def list_sessions(period: str = "today", flag: str = "needs_review", q: str | None = None,
                  n: int = LIMIT) -> dict[str, Any]:
    """목록 = 앞에서부터 n개 ('더 보기'는 n을 늘려 이어 붙임. 넘기기가 아니라 고른 세션·위치가 그대로)."""
    sessions = _sessions(period)
    counts = {"total": len(sessions), "needs_review": sum(bool(s["review_reasons"]) for s in sessions)}
    matched = [s for s in sessions
               if (flag != "needs_review" or s["review_reasons"]) and (not q or any(_found(r, q) for r in s["rows"]))]
    n = max(1, min(n, SESSION_MAX))
    return {"items": matched[:n], "n": n, "matched": len(matched), "more": len(matched) > n, "counts": counts}


def _outside(r: dict[str, Any]) -> bool:
    # shortcut: 판정 행에는 요청 전체의 목적지 분류만 있어 도메인별 분류를 모른다. 사내만이 아니면 모든 도메인을 외부로 셈
    return any(c != "INTERNAL" for c in r["destination_classes"])


def get_session(session_id: str) -> dict[str, Any] | None:
    rows = [r for r in _rows() if r["session_id"] == session_id]
    if not rows:
        return None
    s = _session(rows)
    rows = s["rows"]
    s["held_from"] = next((r["trajectory_index"] for r in rows
                           if s["max_held_level"] and r["held_level"] == s["max_held_level"]), None)
    # 흐름 한 줄 = 목적지 있는 호출이 실어 간 ID 하나 (출처는 판정 상세와 같은 _flows)
    s["flows"] = [{**f, "call": r} for r in rows if r["destination_domains"] for f in _flows(r)]
    s["story"] = _story(rows, s["flows"])
    s["steps"] = [{**with_explanation(r), "reason_name": explain.short_name(r)} for r in rows]
    return s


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
            "inside": sum(1 for r in rows if r["destination_domains"] and not _outside(r))}


def _read(name: str) -> list[dict[str, Any]]:
    path = DATA_DIR / name
    return json.loads(path.read_text()) if path.exists() else []


def _policy_version(v: dict[str, Any]) -> str:
    """판정 기록의 policy_version과 같은 모양: core 버전 + 기업 설정의 enterprise_version."""
    return f"{v['core_version']}+{v['config']['policy'].get('enterprise_version')}"


def _applies() -> list[dict[str, Any]]:
    return sorted(({**a, "applied_at": _parse(a["applied_at"])} for a in _read("policy_applies.json")),
                  key=lambda a: (a["applied_at"], a["id"]))


def policy_state() -> dict[str, Any]:
    """적용 중 = 가장 최근 적용 기록의 버전 (되돌리기도 새 기록). DE가 쓰는 버전 = 가장 최근 판정의 버전 (12.4절)."""
    versions = {v["version_no"]: v for v in _read("policy_versions.json")}
    applies = _applies()
    active = versions.get(applies[-1]["to_version"]) if applies else None
    latest = max(_rows(), key=lambda r: r["decided_at"], default=None)
    return {"active_version": _policy_version(active) if active else None,
            "active_label": active["config"]["policy"].get("enterprise_version") if active else None,
            "active_no": active["version_no"] if active else None,
            "applied_at": applies[-1]["applied_at"] if active else None,
            "latest_decision_version": latest["policy_version"] if latest else None,
            "last_decided_at": latest["decided_at"] if latest else None}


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
                    "created_at": _parse(v["created_at"]), "changed_count": len(changed),
                    "status": "active" if no == active_no else ("previous" if no in windows else "draft"),
                    "applied_from": windows.get(no, (None, None))[0], "applied_until": windows.get(no, (None, None))[1],
                    "stats": {"total": total,
                              "deny_rate": stopped["DENY"][pv] / total if total else None,
                              "escalate_rate": stopped["ESCALATE"][pv] / total if total else None}})
    return out[::-1]


# 설정 항목 묶음 (적용안 목업 순서): 이 버전에서 바뀜 → 회사 설정 → Core 기본값 → 설정 안 됨
SETTING_GROUPS = {"changed": "이 버전에서 바뀜", "company": "회사 설정", "core": "Core 기본값", "unset": "설정 안 됨"}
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


def version_settings(version_no: int, show_all: bool = False) -> dict[str, Any] | None:
    """버전의 설정 항목. 기본은 직전 버전(첫 버전은 Core만) 대비 바뀐 것만."""
    versions = sorted(_read("policy_versions.json"), key=lambda v: v["version_no"])
    me = next((v for v in versions if v["version_no"] == version_no), None)
    if me is None:
        return None
    prev = max((v for v in versions if v["version_no"] < version_no), key=lambda v: v["version_no"], default=None)
    mine, before = me["config"]["policy"], (prev["config"]["policy"] if prev else {})
    core = policy_check.core()["policy"]
    merged = policy_check.effective(me["config"])
    changed_keys = _changed_keys(mine, before)
    rows = []
    for key in _setting_keys():
        setting = merged.get(key) or {}
        value = setting.get("value")
        status = STATUS_LABEL.get(setting.get("status"), setting.get("status"))
        rows.append({"key": key, "source": "회사" if key in mine else "Core", "status": status,
                     "floor": bool((core.get(key) or {}).get("floor")), "value": value,
                     "changed": key in changed_keys,
                     "group": "changed" if key in changed_keys else "company" if key in mine
                     else "core" if status == STATUS_LABEL["AVAILABLE"] else "unset",
                     # 접힌 한 줄 요약: 최상위 키 이름 ('_' 메모 키 제외). 객체가 아니면 None
                     "keys": [k for k in value if not k.startswith("_")] if isinstance(value, dict) else None})
    order = list(labels.SETTING)
    rows.sort(key=lambda r: (list(SETTING_GROUPS).index(r["group"]),
                             order.index(r["key"]) if r["key"] in order else len(order), r["key"]))
    changed = [r for r in rows if r["changed"]]
    return {"version_no": version_no, "previous": prev["version_no"] if prev else None,
            "changed_count": len(changed), "total": len(rows), "rows": rows if show_all else changed}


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
    outbound = [r for r in stopped if labels.is_sensitive(r["held_level"])
                and {"EXTERNAL", "UNKNOWN"} & set(r["destination_classes"])]
    methods = Counter("NONE" if r["fail_closed"] or not r["rule_id"] else r["rule_id"].split("-")[0] for r in stopped)
    indeterminate = Counter(k for r in rows for k, v in r["rule_results"].items() if v.get("status") == "INDETERMINATE")
    tools: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        tools[r["tool_name"]][r["decision"]] += 1
    tool_rows = sorted(({"tool_name": t, "total": sum(n.values()), "escalate": n["ESCALATE"], "deny": n["DENY"],
                         "stopped": n["DENY"] + n["ESCALATE"],
                         "rate": (n["DENY"] + n["ESCALATE"]) / sum(n.values())} for t, n in tools.items()),
                       key=lambda x: x["stopped"], reverse=True)
    reasons = Counter((r["reason_code"], r["rule_id"], r["decision"]) for r in stopped)
    sample = {(r["reason_code"], r["rule_id"], r["decision"]): r for r in stopped}

    return {
        "total": len(rows), "stopped": len(stopped),
        "stop_rate": len(stopped) / len(rows) if rows else None, "stop_rate_7d": week_rate,
        "deny_avg_7d": sum(r["decision"] == "DENY" for r in week) / days if week else None,
        "prev_total": sum(prev_from <= r["decided_at"] < prev_to for r in _rows()),
        "tiles": {**{d: c[d] for d in DECISIONS}, "fail_closed": sum(r["fail_closed"] for r in rows)},
        "sensitive_outbound": {"deny": sum(r["decision"] == "DENY" for r in outbound),
                               "escalate": sum(r["decision"] == "ESCALATE" for r in outbound), "total": len(outbound)},
        "methods": {k: methods[k] for k in ("AUTH", "TRJ", "INV", "UNC", "NONE")},   # 결정한 규칙 ID 앞부분, NONE = 규칙 없이 막힘
        "evidence_rate": sum(bool(r["rule_results"]) for r in rows) / len(rows) if rows else None,
        "tools": tool_rows[:5],
        "tools_other_stopped": sum(t["stopped"] for t in tool_rows[5:]),
        "reasons": [{"reason_code": k[0], "rule_id": k[1], "decision": k[2], "count": n,
                     "name": explain.short_name(sample[k])} for k, n in reasons.most_common(6)],
        "checks": {
            "held_sensitive_allowed": sum(review.held_sensitive_allowed(r) for r in rows),
            # 그중 실어 간 데이터 ID가 있는 것: 실제로 기밀을 담아 보냈을 가능성이 높아 먼저 볼 것
            "held_sensitive_carried": sum(review.held_sensitive_allowed(r) and bool(r["carried_ids"]) for r in rows),
            "unknown_escalated": sum(review.unknown_escalated(r) for r in rows),
            # shortcut: '적용 후 (DE 확인 주기×2) 안의 판정 제외'는 확인 주기가 정해지면 추가 (설계 6.2·11절)
            "policy_version_mismatch": sum(r["policy_version"] != state["active_version"] for r in rows),
            "needs_review_sessions": sum(bool(s["review_reasons"]) for s in _sessions(period)),
            # 판단 불가가 5번 이상인 규칙: 근거 입력이 들어오지 않는 신호. shortcut: 기준 5는 제안값, 팀이 정하면 바꿈
            "indeterminate_rules": sorted(((k, n) for k, n in indeterminate.items() if n >= 5), key=lambda x: (-x[1], x[0])),
        },
        "state": state,
        "updated_at": datetime.now(timezone.utc),   # shortcut: 화면 연 시각. htmx 60초 갱신 넣으면 그 시각
    }
