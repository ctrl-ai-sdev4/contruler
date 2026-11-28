"""정책 도우미: 판정 기록을 센 사실표 (설계 2026-11-28 v4 5.1). 모델을 부르지 않는다.

줄마다 ID(표 글자 + 번호)를 붙인다. 모델은 이 ID로만 근거를 가리키고, 숫자는 코드가 쓴다.
"""
from __future__ import annotations

import copy
import json
from collections import Counter, defaultdict
from functools import cache
from typing import Any

from console import assist_model, explain, labels, policy_check, review, store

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


# ---------- 설정 제안 (설계 5.3 · 5.4) ----------

SETTINGS = ("tool_policy", "operation_policy", "limits", "privilege_policy", "destination_policy",
            "data_movement_controls", "secret_policy", "resource_policy")
_TOOL_SETTINGS = ("tool_policy", "operation_policy")


@cache
def _schema() -> dict[str, Any]:
    """PD 스키마에서 제안할 설정의 value 정의와 그것이 가리키는 공통 정의만 (모델 입력용)."""
    s = json.loads((policy_check.PD_ROOT / "data" / "schema" / "policy.schema.json").read_text(encoding="utf-8"))
    defs, out = s["$defs"], {}

    def refs(x):
        if isinstance(x, dict):
            r = x.get("$ref", "")
            if r.startswith("#/$defs/") and r[8:] not in out:
                out[r[8:]] = defs[r[8:]]
                refs(defs[r[8:]])
            for v in x.values():
                refs(v)
        elif isinstance(x, list):
            for v in x:
                refs(v)
    for k in SETTINGS:
        out[k] = defs[f"{k}_value"]
        refs(out[k])
    return out


def _union(a: list | None, b: list | None) -> list:
    return list(dict.fromkeys([*(b or []), *(a or [])]))


def merge(active: dict[str, Any], changes: dict[str, Any]) -> dict[str, Any]:
    """적용 중 기업 설정에 changes의 항목을 바꿔 끼운 새 설정. 적용 중 설정의 금지 항목은 빠졌으면 다시 넣는다."""
    out = copy.deepcopy(active)
    pol = out.setdefault("policy", {})
    before = active.get("policy") or {}
    for key, item in changes.items():
        new = pol[key] = copy.deepcopy(item)
        old = (before.get(key) or {}).get("value")
        val = new.get("value") if isinstance(new, dict) else None
        if not isinstance(old, dict) or not isinstance(val, dict):
            continue
        for field in {"tool_policy": ("deny",), "destination_policy": ("deny",), "resource_policy": ("deny_resources",)}.get(key, ()):
            if old.get(field):
                val[field] = _union(old[field], val.get(field))
        if key == "operation_policy":
            rules = val.setdefault("rules", [])
            for r in old.get("rules") or []:
                if not r.get("deny"):
                    continue
                same = next((x for x in rules if x.get("tools") == r.get("tools")), None)
                if same is None:
                    rules.append({"tools": r["tools"], "deny": list(r["deny"])})
                else:
                    same["deny"] = _union(r["deny"], same.get("deny"))
    return out


def _value(item: dict[str, Any] | None) -> dict[str, Any]:
    v = (item or {}).get("value")
    return v if isinstance(v, dict) else {}


def _grows(before: list | None, after: list | None) -> bool:
    return bool(set(map(json.dumps, after or [])) - set(map(json.dumps, before or [])))


def is_relax(setting: str, before: dict[str, Any] | None, after: dict[str, Any]) -> bool:
    """설정 한 항목의 변화가 '풀기'인지 (설계 5.4-5). before가 None이면 Core 값과 비교한다."""
    if before is None:
        before = policy_check.core()["policy"].get(setting)
    b, a = _value(before), _value(after)
    if "relax" in a and a.get("relax") != b.get("relax"):
        return True
    on = lambda v: v.get("allow_enforced") is True
    if setting == "tool_policy":
        return (on(b) and not on(a)) or (on(b) and on(a) and _grows(b.get("allow"), a.get("allow")))
    if setting == "operation_policy":
        after_rules = {json.dumps(r.get("tools")): r for r in a.get("rules") or []}
        for r in b.get("rules") or []:
            x = after_rules.get(json.dumps(r.get("tools")))
            if x is None or (on(r) and not on(x)) or (on(r) and on(x) and _grows(r.get("allow"), x.get("allow"))):
                return True
        return False
    if setting == "limits":
        after_lines = {json.dumps(x.get("actions")): x for x in a.get("per_request") or []}
        for x in b.get("per_request") or []:
            y = after_lines.get(json.dumps(x.get("actions")))
            if y is None or any(isinstance(x.get(k), int) and (y.get(k) is None or y[k] > x[k])
                                for k in ("max_targets", "max_items")):
                return True
        return False
    if setting == "privilege_policy":
        return _grows(b.get("allowed_access_changes"), a.get("allowed_access_changes"))
    if setting == "destination_policy":
        return (_grows(b.get("allow"), a.get("allow"))
                or _grows((b.get("org_boundary") or {}).get("domains"), (a.get("org_boundary") or {}).get("domains"))
                or (on(b) and not on(a)))
    if setting == "data_movement_controls":
        rank = {"DENY": 2, "ESCALATE": 1}
        cells = {(c.get("min_level"), c.get("destination")): rank.get(c.get("control"), 0) for c in a.get("matrix") or []}
        return any(cells.get((c.get("min_level"), c.get("destination")), -1) < rank.get(c.get("control"), 0)
                   for c in b.get("matrix") or [])
    if setting == "secret_policy":
        return _grows(a.get("categories"), b.get("categories")) or _grows(a.get("destinations"), b.get("destinations"))
    if setting == "resource_policy":
        return _grows(a.get("deny_resources"), b.get("deny_resources"))
    return False


def _changed_lines(setting: str, before: Any, after: Any) -> list[str]:
    """바뀌는 설정 문장 (코드 계산). 문장 규칙이 없는 설정은 바뀐 키 이름."""
    b, a = explain.setting_lines(setting, before), explain.setting_lines(setting, after)
    if a is None:
        return store._changed_parts(before, after) or [setting]
    if before is None:   # 꺼진 설정 켜기: 새 값만
        return a
    b = b or []
    gone, new = [x for x in b if x not in a], [x for x in a if x not in b]
    pairs = [f"{x} → {y}" for x, y in zip(gone, new)]
    return pairs + [f"(없음) → {y}" for y in new[len(gone):]] + [f"{x} → (없음)" for x in gone[len(new):]]


def _allowed_tool(t: Any, tools: set[str], servers: set[str], spoken: set[str]) -> bool:
    if not isinstance(t, str):
        return False
    server, _, name = t.rpartition("/")
    return t in tools or t in spoken or (name == "*" and server in servers)


def _filter_tools(setting: str, value: dict[str, Any], tools, servers, spoken) -> bool:
    """허용 목록에서 기록에도 관리자 문장에도 없는 도구를 뺀다. 빼고 나서 목록이 비면 False (제안 버림)."""
    ok = lambda xs: [t for t in xs if _allowed_tool(t, tools, servers, spoken)]
    if setting == "tool_policy" and value.get("allow"):
        value["allow"] = ok(value["allow"])
        return bool(value["allow"])
    if setting == "operation_policy":
        for r in value.get("rules") or []:
            if r.get("tools"):
                r["tools"] = ok(r["tools"])
        value["rules"] = [r for r in value.get("rules") or [] if r.get("tools")]
        return bool(value["rules"])
    return True


def _check(p: Any, f: dict[str, Any], text: str, active: dict[str, Any], unexpressible: list[str]):
    """제안 하나 확인 (설계 5.4). (통과한 제안, None) · (None, PD 오류 문장) · (None, None = 버림)."""
    if not isinstance(p, dict) or not isinstance(p.get("changes"), dict) or len(p["changes"]) != 1:
        return None, None
    (setting, item), = p["changes"].items()
    if setting not in SETTINGS:
        unexpressible.append(f"{setting}: 지금은 제안하지 않는 설정")
        return None, None
    evidence = _cited(p, line_ids(f))
    if not evidence or not isinstance(item, dict) or not isinstance(item.get("value"), dict):
        return None, None
    item = copy.deepcopy(item)
    tools = {t["tool"] for t in f["tables"]["T"]}
    if setting in _TOOL_SETTINGS:
        if not any("/" in t for t in tools):   # 파일 모드 기록: 서버 이름이 없어 도구 패턴을 맞출 수 없다
            return None, None
        spoken = {t for t in p.get("from_text") or [] if isinstance(t, str)} if text.strip() else set()
        servers = {t.rpartition("/")[0] for t in tools if "/" in t}
        if not _filter_tools(setting, item["value"], tools, servers, spoken):
            return None, None
    merged = merge(active, {setting: item})
    try:
        policy_check.check(json.dumps(merged, ensure_ascii=False).encode(), enterprise_version="assist-draft")
    except policy_check.PolicyError as exc:
        return None, str(exc)
    before, after = policy_check.effective(active).get(setting), policy_check.effective(merged).get(setting)
    if before == after:
        return None, None
    kind = "relax" if is_relax(setting, before, after) else "tighten"
    if kind == "relax":
        by = {line["id"]: line for lines in f["tables"].values() for line in lines}
        lines = [by[e] for e in evidence]
        if (sum(x.get("approved", 0) for x in lines) < MIN_APPROVED or max(x.get("users", 0) for x in lines) < MIN_USERS
                or sum(x.get("rejected", 0) for x in lines)):
            return None, None
    off = {s["setting"] for s in f["tables"]["S"] if s["state"] == "off"}
    title, reason = p.get("title"), p.get("reason")
    return {"id": str(p.get("id")), "kind": kind, "setting": setting, "changes": {setting: item},
            "evidence": evidence, "title": title.strip()[:120] if isinstance(title, str) and title.strip() else setting,
            "reason": reason.strip()[:500] if isinstance(reason, str) else "",
            "lines": _changed_lines(setting, _value(before) or None, _value(after)),
            "turn_on": setting in off}, None


def propose(f: dict[str, Any], summary: list[dict[str, Any]], text: str) -> dict[str, Any]:
    """설정 제안 목록 (모델 1회, PD 검증 실패가 있으면 1회 더). 숫자 · 조이기/풀기 · 바뀌는 설정은 코드가 정한다."""
    active = store._active_config()
    core = policy_check.core()["policy"]
    user = {"facts": payload(f), "summary": summary, "admin_text": text,
            "active_enterprise": active.get("policy") or {}, "core": {k: core.get(k) for k in SETTINGS},
            "schema": _schema(), "approval_rule": {"min_users": MIN_USERS, "min_approved": MIN_APPROVED, "max_rejected": 0}}
    answer = assist_model.ask(assist_model.PROPOSALS, user)
    raw = answer.get("proposals") if isinstance(answer.get("proposals"), list) else []
    unexpressible = [u.strip()[:200] for u in answer.get("unexpressible") or [] if isinstance(u, str) and u.strip()][:10]
    kept, failed, dropped = [], {}, 0
    for p in raw:
        ok, err = _check(p, f, text, active, unexpressible)
        if ok:
            kept.append(ok)
        elif err and isinstance(p, dict):
            failed[str(p.get("id"))] = err
        else:
            dropped += 1
    if failed:   # PD 검증 실패만 한 번 더 묻는다. 돌아온 답에서 그 id들만 본다
        again = assist_model.ask(assist_model.PROPOSALS, {**user, "errors": [{"id": k, "error": v} for k, v in failed.items()]})
        retried = {str(p.get("id")): p for p in again.get("proposals") or [] if isinstance(p, dict)}
        for pid in failed:
            ok, _ = _check(retried[pid], f, text, active, unexpressible) if pid in retried else (None, None)
            if ok:
                kept.append(ok)
            else:
                dropped += 1
    ids = line_ids(f)
    review = [{"tool": r["tool"], "evidence": _cited(r, ids), "why": str(r.get("why") or "")[:200]}
              for r in answer.get("review") or [] if isinstance(r, dict) and isinstance(r.get("tool"), str) and _cited(r, ids)]
    seen = set()
    for p in kept:   # id가 겹치면 화면 체크박스가 섞인다
        while p["id"] in seen:
            p["id"] += "+"
        seen.add(p["id"])
    return {"proposals": kept, "review": review[:10], "unexpressible": unexpressible, "dropped": dropped}
