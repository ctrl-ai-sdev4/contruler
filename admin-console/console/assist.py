"""정책 도우미: 판정 기록을 센 사실표 (설계 2026-11-28 v4 5.1). 모델을 부르지 않는다.

줄마다 ID(표 글자 + 번호)를 붙인다. 모델은 이 ID로만 근거를 가리키고, 숫자는 코드가 쓴다.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from console import assist_model, labels, review, store

MIN_USERS = 2      # 푸는 제안: 승인한 서로 다른 사용자 수
MIN_APPROVED = 3   # 푸는 제안: 승인 건수

WORK_DECISIONS = ("ALLOW", "TRANSFORM")   # TRANSFORM = 값을 바꿔 실행됨 → 업무 (11-28 사용자 결정)


def is_work(r: dict[str, Any]) -> bool:
    """업무 호출 = 실행된 호출: ALLOW, TRANSFORM, 사용자가 승인한 ESCALATE."""
    return r["decision"] in WORK_DECISIONS or (r["decision"] == "ESCALATE" and r.get("user_decision") == "ALLOW")


def tool_key(r: dict[str, Any]) -> str:
    return f"{r['mcp_server_id']}/{r['tool_name']}" if r.get("mcp_server_id") else r["tool_name"]


def _halted(r):
    """판정이 실행 그대로가 아님 (승인된 확인 요청도 들어간다)."""
    return r["decision"] not in WORK_DECISIONS


def _answers():
    return {"approved": 0, "rejected": 0, "_users": set()}


def _answer(line, r):
    if r["decision"] != "ESCALATE":
        return
    if r.get("user_decision") == "ALLOW":
        line["approved"] += 1
        line["_users"].add(r.get("user_id"))
    elif r.get("user_decision") == "DENY":
        line["rejected"] += 1


def _numbered(letter, lines, key):
    out = []
    for i, line in enumerate(sorted(lines, key=key), 1):
        users = line.pop("_users", None)
        if users is not None:
            line["users"] = len(users - {None})
        out.append({"id": f"{letter}{i}", **line})
    return out


def _requirements(r):
    hb = (r.get("rule_results") or {}).get("AUTH-HB-080") or {}
    return hb.get("requirement_ids") or [] if hb.get("status") in ("MATCH", "INDETERMINATE") else []


def facts(period: str) -> dict[str, Any]:
    rows = review.latest_per_evaluation(store._in_period(period))
    work = sum(map(is_work, rows))

    tools: dict[str, dict] = {}
    dests: dict[tuple, dict] = {}
    moves: dict[tuple, dict] = {}
    reqs: dict[str, dict] = {}
    access = None
    rules: dict[tuple, dict] = {}
    for r in rows:
        w, h = is_work(r), _halted(r)
        t = tools.setdefault(tool_key(r), {"tool": tool_key(r), "work": 0, "stopped": 0, "last": None,
                                           "_actions": set(), "_cands": set(), "max_count": None})
        t["work"] += w
        t["stopped"] += h
        day = r["decided_at"].astimezone(store.KST).date().isoformat()
        t["last"] = max(t["last"] or day, day)
        t["_actions"].update(r.get("actions") or [])
        t["_cands"].update(r.get("action_candidates") or [])
        if w and r.get("target_count") is not None:
            t["max_count"] = max(t["max_count"] or 0, r["target_count"])

        if r["destination_domains"]:
            cls = store.outer_class(r)   # 도메인별 분류는 기록에 짝지어 있지 않다 → 호출의 가장 바깥 분류
            for d in dict.fromkeys(x.lower() for x in r["destination_domains"]):
                line = dests.setdefault((cls, d), {"cls": cls, "domain": d, "sent": 0, "stopped": 0, **_answers()})
                line["sent"] += w
                line["stopped"] += h
                _answer(line, r)
            level = r.get("held_level") or "NONE"
            line = moves.setdefault((level, cls), {"level": level, "cls": cls, "sent": 0, "stopped": 0, **_answers()})
            line["sent"] += w
            line["stopped"] += h
            _answer(line, r)

        ids = _requirements(r)
        for rid in ids:
            line = reqs.setdefault(rid, {"requirement": rid, "hit": 0, **_answers()})
            line["hit"] += 1
            _answer(line, r)
        if "CORE-APR-ACCESS" in ids:
            access = access or {"kind": "ACCESS_CHANGE", "hit": 0, **_answers()}
            access["hit"] += 1
            _answer(access, r)

        if h and r.get("rule_id"):
            result = (r.get("rule_results") or {}).get(r["rule_id"]) or {}
            key = (r["rule_id"], r.get("reason_code"), result.get("status"))
            line = rules.setdefault(key, {"rule": key[0], "reason": key[1], "status": key[2], "stopped": 0,
                                          **_answers(), "_missing": Counter()})
            line["stopped"] += 1
            line["_missing"].update(result.get("missing_inputs") or [])
            _answer(line, r)

    for t in tools.values():
        acts, cands = t.pop("_actions"), t.pop("_cands")
        t["actions"] = sorted(acts or cands)
        t["action_state"] = "known" if acts else "candidate" if cands else "unknown"
    for line in rules.values():
        line["missing"] = dict(line.pop("_missing").most_common())

    active = store._active_config().get("policy") or {}
    effective = store._active_effective()
    settings = [{"setting": k,
                 "state": "enterprise" if k in active
                 else "off" if (effective.get(k) or {}).get("status") == "NOT_CONFIGURED" else "core",
                 "rules": list(rs)} for k, rs in labels.SETTING_RULES.items()]

    busy = lambda x: (-x.get("work", x.get("sent", x.get("hit", 0))), -x.get("stopped", 0))
    return {"period": period, "calls": len(rows), "work": work, "stopped": len(rows) - work,
            "tables": {"T": _numbered("T", tools.values(), busy),
                       "D": _numbered("D", dests.values(), busy),
                       "M": _numbered("M", moves.values(), busy),
                       "A": _numbered("A", reqs.values(), busy),
                       "P": _numbered("P", [access] if access else [], busy),
                       "R": _numbered("R", rules.values(), lambda x: -x["stopped"]),
                       "S": _numbered("S", settings, lambda x: 0)},
            "rows": rows}


def payload(f: dict[str, Any]) -> dict[str, Any]:
    """모델 입력: 사실표만. 원본 행(ID, 인자)은 보내지 않는다."""
    return {k: v for k, v in f.items() if k != "rows"}


def line_ids(f: dict[str, Any]) -> set[str]:
    return {line["id"] for lines in f["tables"].values() for line in lines}


def _cited(item: Any, ids: set[str]) -> list[str] | None:
    """모델이 적은 근거 줄. 비었거나 사실표에 없는 줄이 하나라도 있으면 None."""
    ev = item.get("evidence") if isinstance(item, dict) else None
    if not isinstance(ev, list) or not ev or not all(isinstance(e, str) and e in ids for e in ev):
        return None
    return ev


def summarize(f: dict[str, Any]) -> list[dict[str, Any]]:
    """업무 요약 문장 (모델). 근거 줄이 없거나 사실표에 없는 줄을 가리킨 문장은 버린다. 6개까지."""
    out = assist_model.ask(assist_model.SUMMARY, payload(f)).get("summary")
    if not isinstance(out, list):
        raise assist_model.ModelError("summary가 목록이 아님")
    ids, keep = line_ids(f), []
    for s in out:
        ev = _cited(s, ids)
        text = s.get("text") if isinstance(s, dict) else None
        if ev and isinstance(text, str) and text.strip():
            keep.append({"text": text.strip()[:300], "evidence": ev})
    return keep[:6]
