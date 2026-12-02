"""정책 도우미: 판정 기록을 센 사실표 (설계 2026-11-28 v4 5.1). 모델을 부르지 않는다.

줄마다 ID(표 글자 + 번호)를 붙인다. 모델은 이 ID로만 근거를 가리키고, 숫자는 코드가 쓴다.
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import re
from collections import Counter, defaultdict
from functools import cache
from typing import Any

from console import assist_model, explain, labels, policy_check, review, store

log = logging.getLogger("console.assist")   # 못 고쳐요 · 필요한 입력 (ID 없음)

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


def annotate(summary: list[dict[str, Any]], f: dict[str, Any], groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """요약 문장에 화면용 꼬리표 (12-02 사용자). 모델이 아니라 코드가 사실표에서 센다.
    held = 근거 줄 중 절반 넘게 막힌 줄 (줄마다 따로: 합치면 잘 되는 도구에 묻힌다). 건수를 같이 줘 1건 중 1건도 보이게.
    related = 근거 줄이 하나라도 겹치는 기록 제안 (문장으로 만든 제안의 근거는 관리자 요청이라 잇지 않는다)."""
    lines = {x["id"]: x for table in f["tables"].values() for x in table}
    props = [p for g in groups if not g["text"] for p in g["proposals"]]
    out = []
    for s in summary:
        held = []
        for e in s["evidence"]:
            x = lines.get(e, {})   # 기록이 늘어 번호가 밀린 옛 문장: 없는 줄은 건너뜀
            work, stopped = x.get("work", x.get("sent")), x.get("stopped")
            if work is not None and stopped is not None and stopped > work:
                held.append({"id": e, "name": x.get("tool") or x.get("domain") or e, "stopped": stopped, "total": work + stopped})
        out.append({**s, "held": held,
                    "related": [{"id": p["id"], "title": p["title"]} for p in props if set(p["evidence"]) & set(s["evidence"])]})
    return out


# ---------- 설정 제안 (설계 5.3 · 5.4) ----------

SETTINGS = ("tool_policy", "operation_policy", "limits", "privilege_policy", "destination_policy",
            "data_movement_controls", "secret_policy", "resource_policy", "approval_requirements")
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
        relax = s["properties"]["policy"]["properties"][k]["properties"].get("relax")
        if relax:   # 완화는 value 안이 아니라 옆 칸 (policy.<설정>.relax)
            out[f"{k}.relax"] = relax
            refs(relax)
    return out


def _union(a: list | None, b: list | None) -> list:
    out = []   # 항목이 dict일 수 있어(자원 금지) 집합 대신 == 로 겹침을 본다
    for x in [*(b or []), *(a or [])]:
        if x not in out:
            out.append(x)
    return out


UNBLOCKABLE = ("tool_policy", "destination_policy")   # (가) 12-01 사용자: 관리자 요청이면 회사 금지를 풀 수 있는 칸


def merge(active: dict[str, Any], changes: dict[str, Any], unblock: Any = None) -> dict[str, Any]:
    """적용 중 기업 설정에 changes의 항목을 바꿔 끼운 새 설정. 적용 중 설정의 금지 항목은 빠졌으면 다시 넣는다
    (모델이 값을 통째로 다시 쓰다 빠뜨린 금지). unblock = {설정: [항목]}에 적힌 금지만 되살리지 않는다 — 부르는 쪽이
    관리자 요청일 때만 넘긴다."""
    out = copy.deepcopy(active)
    pol = out.setdefault("policy", {})
    before = active.get("policy") or {}
    for key, item in changes.items():
        new = pol[key] = copy.deepcopy(item)
        old = (before.get(key) or {}).get("value")
        val = new.get("value") if isinstance(new, dict) else None
        if not isinstance(old, dict) or not isinstance(val, dict):
            continue
        lifted = set(_unblocked(unblock, key))
        for field in {"tool_policy": ("deny",), "destination_policy": ("deny",), "resource_policy": ("deny_resources",)}.get(key, ()):
            if old.get(field):
                val[field] = [x for x in _union(old[field], val.get(field)) if not (field == "deny" and x in lifted)]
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


def _unblocked(unblock: Any, key: str) -> list[str]:
    items = unblock.get(key) if isinstance(unblock, dict) and key in UNBLOCKABLE else None
    return [x for x in items if isinstance(x, str)] if isinstance(items, list) else []


def _value(item: dict[str, Any] | None) -> dict[str, Any]:
    v = (item or {}).get("value")
    return v if isinstance(v, dict) else {}


def _grows(before: list | None, after: list | None) -> bool:
    return bool(set(map(json.dumps, after or [])) - set(map(json.dumps, before or [])))


def is_relax(setting: str, before: dict[str, Any] | None, after: dict[str, Any]) -> bool:
    """설정 한 항목의 변화가 '풀기'인지 (설계 5.4-5). before가 None이면 Core 값과 비교한다."""
    if before is None:
        before = policy_check.core()["policy"].get(setting)
    if (after or {}).get("relax") and after.get("relax") != (before or {}).get("relax"):
        return True
    b, a = _value(before), _value(after)
    if setting == "approval_requirements":   # 회사는 Core 요건을 relax.disable로 끄기만 할 수 있다 (PD ADR-058)
        ids = lambda item: {r.get("id") for r in (item or {}).get("value") or [] if isinstance(r, dict)}
        return bool(ids(before) - ids(after))
    on = lambda v: v.get("allow_enforced") is True
    if setting in UNBLOCKABLE and _grows(a.get("deny"), b.get("deny")):   # (가) 회사 금지를 푼다
        return True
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
        for field in ("per_request", "cumulative"):   # 한 번 요청 한도 · 세션 누적 한도
            after_lines = {json.dumps(x.get("actions")): x for x in a.get(field) or []}
            for x in b.get(field) or []:
                y = after_lines.get(json.dumps(x.get("actions")))
                if y is None or any(isinstance(x.get(k), int) and (y.get(k) is None or y[k] > x[k])
                                    for k in ("max_targets", "max_items")):
                    return True
        return False
    if setting == "privilege_policy":
        return _grows(b.get("allowed_access_changes"), a.get("allowed_access_changes"))
    if setting == "destination_policy":
        # 등록 + 목록 밖 막기를 새로 켬 = 조이기. 그 밖에 목록이 늘면 분류가 바뀌어 덜 물을 수 있으니 풀기로 본다
        # shortcut: 막기를 켜면서 등록한 도메인의 분류 변화(비밀정보 목적지 등)는 보지 않음, 등록된 외부 완화를 허용하게 되면 다시 본다
        return ((_grows(b.get("allow"), a.get("allow")) and not (on(a) and not on(b)))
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
    out = pairs + [f"(없음) → {y}" for y in new[len(gone):]] + [f"{x} → (없음)" for x in gone[len(new):]]
    return out or store._changed_parts(before, after) or [setting]   # 문장에 안 나오는 칸만 바뀜


def _diff(setting: str, before: Any, after: Any) -> list[dict[str, Any]]:
    """카드용 바뀐 값 (12-01 목업 v6.1): 같은 이름 줄끼리 맞춰 더해진 값 · 빠진 값만. 이름이 없는 줄은 줄 통째로."""
    b, a = explain.setting_lines(setting, before), explain.setting_lines(setting, after)
    if a is None:
        return [{"label": "", "minus": [], "plus": [x]} for x in _changed_lines(setting, before, after)]
    b = b or []
    gone, new = [x for x in b if x not in a], [x for x in a if x not in b]
    name = lambda s: s.split(": ", 1)[0] if ": " in s else ""
    items = lambda s: [] if s.split(": ", 1)[1] == "없음" else s.split(": ", 1)[1].split(", ")
    olds = {name(x): x for x in gone if name(x)}
    out = []
    for y in new:
        x = olds.pop(name(y), None) if name(y) else None
        if x is None and before is None and name(y):   # 꺼진 설정 켜기: 값만 더해짐
            x = f"{name(y)}: 없음"
        if x is None:
            out.append({"label": "", "minus": [], "plus": [y]})
            continue
        bi, ai = items(x), items(y)
        out.append({"label": name(y), "minus": [i for i in bi if i not in ai], "plus": [i for i in ai if i not in bi]})
    out += [{"label": "", "minus": [x], "plus": []} for x in gone if not name(x) or olds.get(name(x)) == x]
    return out or [{"label": "", "minus": [], "plus": [x]} for x in _changed_lines(setting, before, after)]


def _allowed_tool(t: Any, tools: set[str], servers: set[str], spoken: set[str]) -> bool:
    if not isinstance(t, str):
        return False
    server, _, name = t.rpartition("/")
    return t in tools or t in spoken or (name == "*" and server in servers)


def _filter_tools(setting: str, value: dict[str, Any], tools, servers, spoken, kept: frozenset = frozenset()) -> bool:
    """허용 목록에서 기록에도 관리자 문장에도 없는 도구를 뺀다 (모르는 도구로 넓히기 막기). 빼고 나서 목록이 비면 False.
    kept = 회사 설정에 원래 있던 도구: 빼면 숨은 차단이 된다 (12-02 채점 E35). 금지만 있는 행동 규칙은 넓힐 일이 없어
    거르지 않는다 (12-02 채점 E03: 모델이 from_text를 빠뜨림)."""
    ok = lambda xs: [t for t in xs if t in kept or _allowed_tool(t, tools, servers, spoken)]
    if setting == "tool_policy" and value.get("allow"):
        value["allow"] = ok(value["allow"])
        return bool(value["allow"])
    if setting == "operation_policy":
        for r in value.get("rules") or []:
            if r.get("tools") and (r.get("allow") or r.get("allow_enforced") is True):
                r["tools"] = ok(r["tools"])
        value["rules"] = [r for r in value.get("rules") or [] if r.get("tools")]
        return bool(value["rules"])
    return True


# ---------- 목록 항목 하나씩 고르기 (12-02 사용자: sookmyung.ac.kr · gmail.com을 한 번에 넣지 않게) ----------

# 고를 수 있는 목록 칸 → 화면 이름 (explain.setting_lines와 같은 말). 행동 허용 · 금지는 규칙마다라 _lists에서 따로
_ITEM_FIELDS = {"tool_policy": {"allow": "허용 목록", "deny": "금지 도구"},
                "destination_policy": {"org_boundary.domains": "사내 도메인", "allow": "등록된 외부(허용 목록)", "deny": "금지 목적지"},
                "resource_policy": {"deny_resources": "접근 금지 폴더 · 파일"},
                "secret_policy": {"categories": "비밀로 볼 데이터"}}


def _lists(setting: str, value: Any) -> dict[str, list]:
    """고를 수 있는 목록 칸: 이름 → 목록 (value 안의 바로 그 목록, 고치면 value가 바뀐다)."""
    out: dict[str, list] = {}
    if not isinstance(value, dict):
        return out
    if setting == "operation_policy":
        for r in value.get("rules") or []:
            for k in ("deny", "allow"):
                if isinstance(r, dict) and isinstance(r.get(k), list):
                    out[f"{k}@{json.dumps(r.get('tools'), ensure_ascii=False)}"] = r[k]
        return out
    for name in _ITEM_FIELDS.get(setting, ()):
        box: Any = value
        for k in name.split("."):
            box = box.get(k) if isinstance(box, dict) else None
        if isinstance(box, list):
            out[name] = box
    return out


def _item_key(setting: str, name: str, x: Any) -> str:
    return hashlib.sha1(json.dumps([setting, name, x], sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:10]


def _items(setting: str, before: Any, after: Any) -> list[dict[str, Any]]:
    """제안이 목록에 더하는 항목. 둘 이상일 때만 (하나면 카드 체크와 같다). before · after = 설정 value."""
    was, out = _lists(setting, before), []
    for name, xs in _lists(setting, after).items():
        kind, _, tools = name.partition("@")
        field = (_ITEM_FIELDS.get(setting, {}).get(name) if setting != "operation_policy"
                 else f"{', '.join(json.loads(tools) or ['모든'])} 도구 · {'금지' if kind == 'deny' else '허용'} 행동")
        for x in xs:
            if x in was.get(name, []):
                continue
            label = (labels.ACTION.get(x, x) if setting == "operation_policy" else x if isinstance(x, str)
                     else " ".join(str(v) for v in (x.get("entity"), x.get("id_pattern")) if v) if isinstance(x, dict) else str(x))
            out.append({"key": _item_key(setting, name, x), "field": field, "label": label, "on": True})
    return out if len(out) > 1 else []


def _picked(p: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    """고른 항목만 남긴 changes. 항목 체크가 없거나 하나도 안 골랐으면 제안 그대로. base = 적용 중 유효 설정.
    항목은 값에서 다시 세고, 숨은 칸에서는 '뺀 key'만 읽는다."""
    changes = copy.deepcopy(p["changes"])
    off = {i.get("key") for i in p.get("items") or [] if isinstance(i, dict) and i.get("on") is False}
    for setting, item in changes.items():
        value, was = item.get("value"), _lists(setting, _value(base.get(setting)))
        keys = {i["key"] for i in _items(setting, _value(base.get(setting)), value)}
        if not keys & off or keys <= off:
            continue
        for name, xs in _lists(setting, value).items():
            xs[:] = [x for x in xs if x in was.get(name, []) or _item_key(setting, name, x) not in off]
    return changes


def _carry(setting: str, base: Any, prev: Any, new: Any) -> None:
    """같은 설정을 고친 제안을 둘 이상 담았을 때: 앞 제안이 목록에 더한 항목을 뒤 제안 값(new)에 다시 넣는다.
    merge는 설정을 통째로 바꿔 끼워서, 이게 없으면 뒤에 담은 제안만 남는다. base = 적용 중 회사 값, prev = 앞 제안까지 합친 값.
    shortcut: 목록 항목만 합친다. 켜기 · 끄기 같은 값이 서로 다르면 뒤 제안 값, 그런 조합이 나오면 충돌을 알리는 쪽으로."""
    if not isinstance(prev, dict) or not isinstance(new, dict):
        return
    base = base if isinstance(base, dict) else {}
    if setting == "operation_policy":   # 뒤 제안에 없는 도구 묶음의 규칙은 통째로
        tools = lambda v: [json.dumps(r.get("tools")) for r in v.get("rules") or []]
        new.setdefault("rules", []).extend(copy.deepcopy(r) for r in prev.get("rules") or []
                                           if json.dumps(r.get("tools")) not in tools(new) + tools(base))
    was, now = _lists(setting, base), _lists(setting, new)
    for name, xs in _lists(setting, prev).items():
        added = [x for x in xs if x not in was.get(name, [])]
        if not added or (setting == "operation_policy" and name not in now):
            continue
        if name not in now:   # 뒤 제안에 그 목록이 아예 없음: 만들어 넣는다
            box = new
            *head, last = name.split(".")
            for k in head:
                box = box.setdefault(k, {})
            now[name] = box.setdefault(last, [])
        now[name].extend(x for x in added if x not in now[name])


PARTNER = {"destination_policy", "data_movement_controls"}
PARTNER_NOTE = ("파트너 도메인에 매번 묻지 않게 하려면 데이터 등급별로 풀어야 하는데, "
                "지금 설정은 최고 등급까지 한꺼번에만 열 수 있어요")   # PD 개선 후보 (11-28 사용자: 묶음 제안 안 함)


REQUEST_LINE = "Q1"   # 자연어 경로: 관리자 문장 자체를 근거 줄로 (11-29부터 풀기도, 화면에 '관리자 요청')

# 설정이 모자라 못 쓴 요구의 분류 (12-02 사용자: PD 담당이 보기 좋게, 기능 이름이 아니라 일반적인 축으로). 모델은 이 중에서만 고른다
NEEDS = {"CONDITION": "상황 조건 (언제 · 누가 · 어디서)",
         "SCOPE": "대상 범위 (어떤 도메인 · 협력사 · 폴더 · 파일)",
         "RESPONSE": "대응 방식 (막기 · 묻기 · 알림 · 기한 있는 예외)",
         "INFORMATION": "판단 정보 (기록 · 입력에 없는 정보)",
         "OTHER": "그 밖"}


def gap(u: Any) -> dict[str, str] | None:
    """못 쓴 요구 하나 → {text, needs}. 옛 모양(문장만) · 목록 밖 분류는 OTHER, 문장이 없으면 None."""
    text = u if isinstance(u, str) else u.get("text") if isinstance(u, dict) else None
    if not isinstance(text, str) or not text.strip():
        return None
    needs = u.get("needs") if isinstance(u, dict) else None
    return {"text": text.strip()[:200], "needs": needs if isinstance(needs, str) and needs in NEEDS else "OTHER"}


def _title(p: Any) -> str:
    t = p.get("title") if isinstance(p, dict) else None
    return t.strip()[:120] if isinstance(t, str) and t.strip() else "제목 없는 제안"


def _meaning(item: Any) -> Any:
    """설정 항목에서 뜻이 있는 칸만 (출처 표시 source · version · floor · 메모 '_' 칸 빼고). 11-28 실제 DB: 출처만 달라도 '바뀜'으로 봤다."""
    if not isinstance(item, dict):
        return item
    return {k: v for k, v in item.items() if k not in ("source", "version", "floor") and not k.startswith("_")}


FIXED_APPROVAL = "CORE-APR-ACCESS"   # 12-02 사용자: 끄면 실질적으로 권한 풀기 → 권한 · 자원과 같이 고정 막기 (11-29)
UNCOUNTABLE_RELAX = ("privilege_policy", "resource_policy")   # 권한 변경 종류 · 자원 ID가 기록에 없다 (11-28)


def _restricts(item: dict[str, Any] | None) -> bool:
    """도구 · 행동 설정이 무엇이든 막는지. PD: deny 없음 + allow_enforced false = '제한 없음' (ADR-026)."""
    v = _value(item)
    return any(isinstance(x, dict) and (x.get("allow_enforced") is True or bool(x.get("deny")))
               for x in [v, *(v.get("rules") or [])])


def _gate(effect: dict[str, Any]) -> str | None:
    """풀기 관문 (승인 3 · 사람 2 · 거부 0). 실제로 풀릴 호출(impact)에서 센다 (11-28 검토: 근거 줄 합계는 같은 호출이
    여러 표에 겹치고 다른 호출의 승인이 섞인다). 못 넘으면 화면에 보일 이유 한 줄."""
    if not effect["released"]:
        return "지난 기록에서 풀리는 호출이 없어 기준을 확인할 수 없어요"
    if effect["released_rejected"]:
        return f"직원이 거부한 호출 {effect['released_rejected']}건이 풀려요"
    if effect["released_users"] < MIN_USERS:
        return f"풀리는 호출을 승인한 사람이 {effect['released_users']}명뿐이에요"
    if effect["released_approved"] < MIN_APPROVED:
        return f"풀리는 호출 중 승인이 {effect['released_approved']}번뿐이에요"
    return None


def _check(p: Any, f: dict[str, Any], text: str, active: dict[str, Any], gaps: list[dict[str, str]],
           dropped: list[dict[str, str]]):
    """제안 하나 확인 (설계 5.4). (통과한 제안, None) · (None, PD 오류 문장) · (None, None = 버림).
    버린 제안은 dropped에 제목 · 이유를 쌓는다 (화면 '검산에서 빠진 제안', 11-28). 서버 로그에도 한 줄 (ID 없음).
    이미 gaps(못 쓴 요구)로 알린 것(listed=False)은 dropped에 다시 넣지 않는다."""
    def drop(why: str, listed: bool = True):
        names = "+".join(p["changes"]) if isinstance(p, dict) and isinstance(p.get("changes"), dict) else "?"
        log.info("dropped %s: %s", names, why)
        if listed:
            dropped.append({"title": _title(p), "why": why})
        return None, None
    if not isinstance(p, dict) or not isinstance(p.get("changes"), dict) or not p["changes"]:
        return drop("AI 답 모양이 맞지 않아요")
    outside = [k for k in p["changes"] if k not in SETTINGS]
    if outside:
        gaps.extend({"text": f"{k}: 지금은 제안하지 않는 설정", "needs": "OTHER"} for k in outside)
        return drop("제안하지 않는 설정이에요", listed=False)
    dmc = p["changes"].get("data_movement_controls")
    relax = dmc.get("relax") if isinstance(dmc, dict) else None
    cells = relax.get("cells") if isinstance(relax, dict) else None
    trusted_relax = isinstance(cells, list) and any(isinstance(c, dict) and c.get("destination") == "TRUSTED_EXTERNAL" for c in cells)
    if len(p["changes"]) > 1 or trusted_relax:   # 등록된 외부 칸 완화는 지금 PD에서 최고 등급까지 열림
        if set(p["changes"]) == PARTNER or trusted_relax:
            gaps.append({"text": PARTNER_NOTE, "needs": "SCOPE"})
            return drop("등록된 외부 칸 완화는 지금 설정으로 못 해요", listed=False)
        return drop("설정 두 개를 한 번에 바꾸려 했어요")
    evidence = _cited(p, line_ids(f) | ({REQUEST_LINE} if text.strip() else set()))
    if not evidence or not all(isinstance(i, dict) and isinstance(i.get("value"), (dict, list)) for i in p["changes"].values()):
        return drop("근거로 든 줄이 기록 표에 없어요")
    changes = copy.deepcopy(p["changes"])
    asked = dict(p["unblock"]) if isinstance(p.get("unblock"), dict) else {}
    for k, item in changes.items():   # 12-02 채점 E37: 모델이 unblock을 설정 항목 안에도 썼다 (PD가 모르는 칸이라 검증 실패)
        inner = item.pop("unblock", None) if isinstance(item, dict) else None
        if isinstance(inner, dict):
            asked = {**inner, **asked}
    if "approval_requirements" in changes:
        changes["approval_requirements"] = _core_copy_to_disable(changes["approval_requirements"], p.get("reason"))
        relax = changes["approval_requirements"].get("relax") if isinstance(changes["approval_requirements"], dict) else None
        if isinstance(relax, dict) and FIXED_APPROVAL in (relax.get("disable") or []):
            gaps.append({"text": "AI 제안에 권한 변경 승인을 끄는 내용이 있어 뺐어요. 권한 변경 승인은 정책 설정 화면에서만 바꿀 수 있어요",
                         "needs": "OTHER"})
            return drop("권한 변경 승인 끄기", listed=False)
    plain = next((x.strip()[:200] for x in (p.get("reason"), p.get("title")) if isinstance(x, str) and x.strip()), None)
    for item in changes.values():   # 완화 사유는 질문 폼 '완화 사유' 칸에 보인다 → 관리자용으로 쓴 이유 문장으로 (12-02 채점: 'Q1에서 …')
        if isinstance(item, dict) and isinstance(item.get("relax"), dict) and plain:
            item["relax"]["reason"] = plain
    res = _value(changes.get("resource_policy")).get("deny_resources")
    if isinstance(res, list):
        old = {r.get("id_pattern") for r in _value(_policy(active).get("resource_policy")).get("deny_resources") or [] if isinstance(r, dict)}
        new = [r.get("id_pattern") for r in res if isinstance(r, dict) and r.get("id_pattern") not in old]
        seen = [_spoken_pattern(x, text) for x in new]
        if not all(seen):   # 문장에 없는 글자로 지어낸 패턴
            gaps.append({"text": "폴더나 파일을 막으려면 경로나 ID를 요청 문장에 적어 주세요", "needs": "INFORMATION"})
            return drop("요청에 없는 자원 패턴", listed=False)
        guessed = [x for x, how in zip(new, seen) if how == "name"]
        if guessed:   # 12-02 사용자: 이름으로 추측한 패턴도 받되, 정확한 경로가 아니라고 알린다
            gaps.append({"text": f"'{', '.join(guessed)[:60]}'는 이름으로 추측한 패턴이에요. "
                                 "실제 폴더 경로나 ID를 알려 주시면 그 자료를 정확히 막을 수 있어요", "needs": "INFORMATION"})
    requested = bool(text.strip())   # 11-29 사용자: 관리자 문장 요청의 풀기는 기록 기준 면제 (본인 의도는 위협 범위 밖)
    company = _policy(active)
    unblock = {k: [x for x in _unblocked(asked, k) if x in (_value(company.get(k)).get("deny") or [])]
               for k in changes if requested} if requested else {}
    unblock = {k: v for k, v in unblock.items() if v}
    tools = {t["tool"] for t in f["tables"]["T"]}
    for setting, item in changes.items():
        if setting in _TOOL_SETTINGS:
            if not any("/" in t for t in tools):   # 파일 모드 기록: 서버 이름이 없어 도구 패턴을 맞출 수 없다
                return drop("기록에 서버 이름이 없어 도구를 맞출 수 없어요")
            spoken = {t for t in p.get("from_text") or [] if isinstance(t, str)} if text.strip() else set()
            servers = {t.rpartition("/")[0] for t in tools if "/" in t}
            v = _value(company.get(setting))
            kept = frozenset(v.get("allow") or []) | {t for r in v.get("rules") or [] if isinstance(r, dict) for t in r.get("tools") or []}
            if not _filter_tools(setting, item["value"], tools, servers, spoken, kept):
                return drop("기록에 없는 도구만 들어 있었어요")
    if not requested:   # 문장 경로는 관리자가 말하지 않은 막기를 켜지 않는다
        _enforce_allow(changes, active, f["rows"])
    merged = merge(active, changes, unblock)
    if "data_movement_controls" in changes and _partner_lowered(_value(company.get("data_movement_controls")),
                                                              _value(_policy(merged).get("data_movement_controls"))):
        gaps.append({"text": PARTNER_NOTE, "needs": "SCOPE"})   # 12-02 채점 E21: relax가 아니라 값의 행을 낮춰도 같다
        return drop("등록된 외부 칸 완화는 지금 설정으로 못 해요", listed=False)
    try:
        policy_check.check(json.dumps(merged, ensure_ascii=False).encode(), enterprise_version="assist-draft")
    except policy_check.PolicyError as exc:
        return None, str(exc)
    before, after = policy_check.effective(active), policy_check.effective(merged)
    same = lambda x, y: _meaning(x) == _meaning(y)
    if all(same(before.get(k), after.get(k)) for k in changes):
        return drop("지금 설정과 같아요")
    (setting,) = changes
    if setting in _TOOL_SETTINGS and not (_restricts(before.get(setting)) or _restricts(after.get(setting))):
        return drop("허용 목록을 강제하지 않고 금지도 없어 바뀌는 게 없어요")
    kind = "relax" if is_relax(setting, before.get(setting), after.get(setting)) else "tighten"
    if kind == "relax" and setting in UNCOUNTABLE_RELAX:
        gaps.append({"text": f"'{_title(p)[:60]}': {labels.SETTING.get(setting, setting)} 풀기는 기록에 종류가 없어 영향을 셀 수 없어요",
                     "needs": "INFORMATION"})
        return drop("셀 수 없는 풀기", listed=False)
    effect = impact(setting, after.get(setting), f["rows"], before.get(setting), policy=after)
    if effect["released"]:   # 설정 비교로는 조이기여도 기록상 멈췄던 호출이 풀리면 풀기 (11-29: 예전 금지가 빠진 도구 허용)
        kind = "relax"
    if kind == "relax" and not requested:
        why = _gate(effect)
        if why:
            return drop(why)
    off = {s["setting"] for s in f["tables"]["S"] if s["state"] == "off"}
    title, reason = p.get("title"), p.get("reason")
    turn_on = any(k in off for k in changes)
    return {"id": str(p.get("id")), "kind": kind, "setting": setting, "changes": changes,
            "meaning": meaning({"impact": effect, "kind": kind, "turn_on": turn_on}),
            "evidence": evidence, "title": title.strip()[:120] if isinstance(title, str) and title.strip() else setting,
            "reason": reason.strip()[:500] if isinstance(reason, str) else "",
            "lines": [x for k in changes for x in _changed_lines(k, _value(before.get(k)) or None, _value(after.get(k)))],
            "diff": [x for k in changes for x in _diff(k, _value(before.get(k)) or None, _value(after.get(k)))],
            "impact": effect, "turn_on": any(k in off for k in changes), "requested": requested, "unblock": unblock,
            "items": _items(setting, _value(before.get(setting)), _value(after.get(setting)))}, None


def _partner_lowered(before: dict[str, Any], after: dict[str, Any]) -> bool:
    """회사 통제표에서 등록된 외부(협력사) 칸이 어느 등급에서든 낮아졌는지. 등급 계산은 PD와 같은 _control."""
    return any(_control(after, "TRUSTED_EXTERNAL", lv) < _control(before, "TRUSTED_EXTERNAL", lv) for lv in labels.LEVELS)


def _split(raw: list[Any]) -> list[Any]:
    """12-02 사용자 (채점 E25 · E37): 설정 여러 개를 한 제안에 섞으면 설정별로 나눠 각각 검산한다.
    협력사 쌍(목적지 + 통제표)은 나누지 않는다 — _check가 고정 막기로 알린다."""
    out = []
    for p in raw:
        ch = p.get("changes") if isinstance(p, dict) else None
        if not isinstance(ch, dict) or len(ch) < 2 or set(ch) == PARTNER:
            out.append(p)
            continue
        ub = p.get("unblock") if isinstance(p.get("unblock"), dict) else {}
        for k, v in ch.items():
            out.append({**p, "id": f"{p.get('id')}-{k}", "changes": {k: v}, "unblock": {k: ub[k]} if k in ub else {},
                        "title": f"{_title(p)} ({labels.SETTING.get(k, k)})"})
    return out


def _policy(config: dict[str, Any]) -> dict[str, Any]:
    return config.get("policy") or {}


def _core_copy_to_disable(item: Any, reason: Any) -> Any:
    """12-02 채점 E16: 모델이 Core 승인 요건을 회사 값에 통째로 복사하고 하나를 뺐다 (PD는 Core id를 회사 값에 받지 않는다).
    값에 Core id가 있으면 그 모양으로 본다: 빠진 Core id = 끄기(relax.disable), 값에는 회사 자신의 요건만 남긴다."""
    v = item.get("value") if isinstance(item, dict) else None
    core = [r["id"] for r in policy_check.core()["policy"]["approval_requirements"]["value"]]
    if not isinstance(v, list) or not any(isinstance(r, dict) and r.get("id") in core for r in v):
        return item
    present = {r.get("id") for r in v if isinstance(r, dict)}
    relax = item.get("relax") if isinstance(item.get("relax"), dict) else {}
    disable = _union(relax.get("disable"), [i for i in core if i not in present])
    out = {"status": "AVAILABLE", "source": "enterprise", "value": [r for r in v if not (isinstance(r, dict) and r.get("id") in core)]}
    if disable:
        out["relax"] = {"disable": disable, "reason": str(relax.get("reason") or reason or "관리자 요청")[:200]}
    return out


def _enforce_allow(changes: dict[str, Any], active: dict[str, Any], rows: list[dict[str, Any]]) -> None:
    """12-02 기록 채점: 모델이 도구 허용 목록 · 목적지 등록만 적고 목록 밖 막기(allow_enforced)를 빠뜨린다 (PD에서는
    바뀌는 게 없는 모양). 그 목록이 제안의 전부면 켠다 — 영향은 켠 값으로 검산돼 화면에 나온다. 회사가 이미 켰거나
    금지를 같이 더하는 제안, 등록만으로 멈춤이 풀리는 제안(풀기 관문으로 간다)은 그대로 둔다."""
    for setting in ("tool_policy", "destination_policy"):
        v, old = _value(changes.get(setting)), _value(_policy(active).get(setting))
        if (not _grows(old.get("allow"), v.get("allow")) or v.get("allow_enforced") is True or old.get("allow_enforced") is True
                or _grows(old.get("deny"), v.get("deny"))):
            continue
        if setting == "destination_policy":
            new = [d for d in v["allow"] if d not in (old.get("allow") or [])]
            if not all(any(_dom(x, [d]) for r in rows for x in r["destination_domains"]) for d in new):
                continue   # 기록에 보낸 적 없는 도메인만으로 '등록한 곳으로만'을 켜지 않는다
            after = policy_check.effective(merge(active, changes))
            before = policy_check.effective(active).get(setting)
            if impact(setting, after.get(setting), rows, before, policy=after, _inner=True)["released"]:
                continue
        v["allow_enforced"] = True


def _spoken_pattern(pattern: Any, text: str) -> str | None:
    """자원 패턴이 관리자 문장에서 왔는지 (12-02 채점 E23 · 사용자). "exact" = 문장에 그대로 있는 경로(/ 포함)나 ID,
    "name" = 문장의 이름에서 추측 ('HR 폴더' → hr/*, '인사팀' → .*인사.*), None = 문장에 없는 글자로 지어냄."""
    if not isinstance(pattern, str):
        return None
    core = re.sub(r"^[\^.*/]+|[.*$/]+$", "", pattern)
    if not core:
        return None
    exact = re.sub(r"[.*$]+$", "", pattern.lstrip("^.*"))
    if exact in text and ("/" in exact or re.fullmatch(r"[A-Za-z0-9_-]{6,}", exact)):
        return "exact"
    return "name" if core.lower() in text.lower() else None


# ---------- 영향 검산 (설계 5.4-4, Task 5) ----------

_RANK = {"NONE": 0, "ESCALATE": 1, "DENY": 2}
_HOLD_RULES = ("TRJ-010", "TRJ-080")   # 통제표로 멈추는 규칙


def _dom(domain: str, patterns: list[str]) -> bool:
    """PD lib/destination과 같은 맞춤: 같거나 하위 도메인."""
    d = domain.lower()
    return any(d == p.lower() or d.endswith("." + p.lower()) for p in patterns)


def _control(dmc: dict[str, Any], cls: str | None, level: str | None) -> int:
    """통제표에서 (목적지 분류, 데이터 등급)의 통제 수준. PD TRJ-010 control_for와 같게 '이상' 줄 중 가장 센 것."""
    levels = dmc.get("levels") or labels.LEVELS
    if level not in levels:
        return 0
    return max((_RANK.get(m.get("control"), 0) for m in dmc.get("matrix") or []
                if m.get("destination") == cls and m.get("min_level") in levels
                and levels.index(level) >= levels.index(m["min_level"])), default=0)


def _only(r: dict[str, Any], rule: str) -> bool:
    """그 규칙 하나로 멈춘 호출 (11-28): 다른 규칙도 걸려 있으면(MATCH · INDETERMINATE) 하나를 풀어도 계속 멈춘다."""
    return _halted(r) and r.get("rule_id") == rule and not any(
        k != rule and (v or {}).get("status") in ("MATCH", "INDETERMINATE") for k, v in (r.get("rule_results") or {}).items())


def impact(setting: str, value: dict[str, Any] | None, rows: list[dict[str, Any]], before: dict[str, Any] | None,
           policy: dict[str, Any] | None = None, _inner: bool = False) -> dict[str, Any]:
    """기록 기준 추정: 새 설정 항목(value)을 적용했다면 달라졌을 호출 수. PD 재실행이 아니라 이름 · 값 맞춤이다.
    policy = 합친 뒤 유효 설정 (다른 설정을 같이 봐야 할 때: 목적지 → 통제표). 없으면 Core."""
    v, b = _value(value), _value(before)
    policy = policy or policy_check.effective({"policy": {}})
    out = {"blocked_work": 0, "more_asks": 0, "released": 0, "released_rejected": 0, "note": None, "uncounted": False, "caught": 0}
    released: list[dict[str, Any]] = []
    match = lambda patterns, r: any(store._tool_match(p, tool_key(r)) for p in patterns)

    # 풀림(도구 · 행동 · 한도) = 지금 설정(before)이면 멈추고 새 설정이면 안 멈추는 호출. 12-02 기록 채점: 설정이 꺼져 있으면
    # PD 규칙이 돌지 않아 예전 설정으로 멈춘 호출은 이미 통과한다 → 새로 조이는 제안이 '풀기'로 세져 관문에서 빠졌다
    if setting == "tool_policy":
        allow, deny, enforced = v.get("allow") or [], v.get("deny") or [], v.get("allow_enforced") is True
        out["blocked_work"] = sum(1 for row in rows if is_work(row) and (
            match(deny, row) or (enforced and not any(store._tool_match(p, tool_key(row)) for p in allow))))   # 사용자가 쓴 조건
        barred = lambda val, r: match(val.get("deny") or [], r) or (val.get("allow_enforced") is True and not match(val.get("allow") or [], r))
        released = [r for r in rows if _only(r, "AUTH-HB-010") and barred(b, r) and not barred(v, r)]
    elif setting == "operation_policy":
        halts = lambda val, acts, r: any(acts & set(x.get("deny") or []) or (x.get("allow_enforced") and acts - set(x.get("allow") or []))
                                         for x in val.get("rules") or [] if match(x.get("tools") or [], r))
        stops = lambda acts, r: halts(v, acts, r)
        released = [r for r in rows if _only(r, "AUTH-HB-020") and r.get("actions")   # 행동을 모르면 안 셈
                    and halts(b, set(r["actions"]), r) and not stops(set(r["actions"]), r)]
        for r in filter(is_work, rows):
            rules = [x for x in v.get("rules") or [] if match(x.get("tools") or [], r)]
            acts = set(r.get("actions") or [])
            if acts and stops(acts, r):
                out["blocked_work"] += 1
            elif not acts and any(x.get("allow_enforced") or set(x.get("deny") or []) - {"DELETE"} for x in rules):
                out["more_asks"] += 1   # 행동을 모르면 PD가 판단 보류 → 확인 요청이 늘 수 있음
    elif setting == "limits":
        # shortcut: 행동별 줄을 가리지 않고 가장 작은 한도로 셈, 행동별 한도가 생기면 actions로 맞춘다
        cap = lambda val, field, key: min((x[key] for x in val.get(field) or [] if isinstance(x.get(key), int)), default=None)
        over = lambda n, c: n is not None and c is not None and n > c
        per, old_per = cap(v, "per_request", "max_targets"), cap(b, "per_request", "max_targets")
        cum, old_cum = cap(v, "cumulative", "max_items"), cap(b, "cumulative", "max_items")
        # 누적 규칙(TRJ-060)은 세션 합계로 멈춘다: PD가 판정에 남긴 합계를 쓴다. 건수를 몰라 멈춘 호출은 안 센다
        total = lambda r: ((r.get("rule_results") or {}).get("TRJ-060") or {}).get("possible_total") if r.get("target_count") is not None else None
        out["blocked_work"] = sum(1 for r in rows if is_work(r) and over(r.get("target_count"), per))
        released = [r for r in rows if _halted(r) and (
            (r.get("rule_id") == "AUTH-HB-040" and over(r.get("target_count"), old_per) and not over(r.get("target_count"), per))
            or (r.get("rule_id") == "TRJ-060" and over(total(r), old_cum) and not over(total(r), cum)))]
    elif setting == "destination_policy":
        new_deny = [d for d in v.get("deny") or [] if d not in (b.get("deny") or [])]
        org = (v.get("org_boundary") or {}).get("domains") or []
        known = (v.get("allow") or []) + org
        fenced = v.get("allow_enforced") is True and b.get("allow_enforced") is not True   # 등록한 곳으로만 보내기를 새로 켬
        out["blocked_work"] = sum(1 for r in rows if is_work(r) and (
            any(_dom(d, new_deny) for d in r["destination_domains"])
            or (fenced and any(not _dom(d, known) for d in r["destination_domains"]))))
        dmc = _value(policy.get("data_movement_controls"))
        for r in rows:   # 풀림 = 분류가 바뀐 뒤 통제표 칸이 실제로 약해진 호출만 (11-28 사용자: 등록만으로는 안 풀림)
            ds = r["destination_domains"]
            if not (_halted(r) and r.get("rule_id") in _HOLD_RULES and ds and all(_dom(d, known) for d in ds)):
                continue
            new_cls = "INTERNAL" if all(_dom(d, org) for d in ds) else "TRUSTED_EXTERNAL"
            if _control(dmc, new_cls, r.get("held_level")) < _control(dmc, store.outer_class(r), r.get("held_level")):
                released.append(r)
    elif setting == "data_movement_controls":
        old = b or _value(policy_check.effective({"policy": {}})["data_movement_controls"])
        for r in rows:
            cls, lvl = store.outer_class(r), r.get("held_level")
            new_c, old_c = _control(v, cls, lvl), _control(old, cls, lvl)
            if is_work(r) and new_c == _RANK["DENY"] > old_c:
                out["blocked_work"] += 1
            if _halted(r) and r.get("rule_id") in _HOLD_RULES and new_c < old_c:
                released.append(r)
    elif setting == "secret_policy":
        cats = set(v.get("categories") or [])
        dests = set(v.get("destinations") or ["TRUSTED_EXTERNAL", "EXTERNAL", "UNKNOWN"])
        # shortcut: 이 호출이 돌려받은 범주로 셈 (PD는 세션의 앞 호출들), 세션을 다시 엮게 되면 앞 호출로 바꾼다
        hits = lambda r: set(r["destination_classes"]) & dests and any(cats & set(x.get("categories") or []) for x in r.get("returned") or [])
        out["blocked_work"] = sum(1 for r in rows if is_work(r) and hits(r))
        released = [r for r in rows if _only(r, "AUTH-HB-090") and not hits(r)]
    elif setting == "privilege_policy":
        out["blocked_work"] = sum(1 for r in rows if is_work(r) and "CORE-APR-ACCESS" in _requirements(r))
        out["note"] = "권한 변경 종류는 기록에 없어 전체 건수예요"
    elif setting == "resource_policy":
        out["note"], out["uncounted"] = "폴더 · 파일 ID는 세지 않았어요", True   # 화면이 '기록상 0건'으로 보이지 않게 (11-29)
    elif setting == "approval_requirements":
        kept = {r.get("id") for r in (value or {}).get("value") or [] if isinstance(r, dict)}
        old = {r.get("id") for r in (before or policy_check.effective({"policy": {}})["approval_requirements"]).get("value") or []
               if isinstance(r, dict)}
        # 풀림 = 걸린 요건이 전부 꺼진 호출 (하나라도 남으면 여전히 승인 요청)
        released = [r for r in rows if _halted(r) and r.get("rule_id") == "AUTH-HB-080" and _requirements(r)
                    and not set(_requirements(r)) & kept]
        if kept - old:
            out["note"], out["uncounted"] = "새로 승인을 묻게 될 건수는 세지 못했어요", True   # 새 요건의 조건은 기록 칸으로 맞출 수 없다
    out["released"] = len(released)
    out["released_rejected"] = sum(1 for r in released if r.get("user_decision") == "DENY")
    approved = [r for r in released if r.get("user_decision") == "ALLOW"]
    out["released_approved"] = len(approved)
    out["released_users"] = len({r["user_id"] for r in approved if r.get("user_id")})   # ID 없는 기록(파일 모드)은 사람으로 안 센다
    if not _inner:   # 12-02 "의미 있는 제안": 직원이 거부한 호출 중 이 설정이 앞으로 바로 막을 수 (업무를 막는 것과 같은 셈법)
        said_no = [{**r, "decision": "ALLOW"} for r in rows if r["decision"] == "ESCALATE" and r.get("user_decision") == "DENY"]
        out["caught"] = impact(setting, value, said_no, before, policy, True)["blocked_work"] if said_no else 0
    return out


MEANING = ("caught", "released", "turn_on", "changes", "none")   # 기록 제안을 보여 주는 순서 (12-02 사용자: 의미 있는 제안부터)


def meaning(p: dict[str, Any]) -> str:
    """제안이 기록에서 바꾸는 것. caught = 거부된 호출을 막음, released = 승인되던 확인을 풂, turn_on = 꺼진 설정을 켬,
    changes = 그 밖에 결과가 바뀌는 호출이 있음(못 센 것 포함), none = 기록상 아무 호출도 안 바뀜."""
    i = p["impact"]
    if i.get("caught") and i["caught"] >= (i.get("blocked_work") or 0):   # 업무를 더 많이 막으면 그냥 넓게 막는 제안
        return "caught"
    if p["kind"] == "relax" and i.get("released"):
        return "released"
    if p.get("turn_on"):
        return "turn_on"
    return "changes" if i.get("blocked_work") or i.get("more_asks") or i.get("uncounted") or i.get("released") else "none"


def propose(f: dict[str, Any], summary: list[dict[str, Any]], text: str = "") -> dict[str, Any]:
    """설정 제안 목록 (모델 1회, PD 검증 실패가 있으면 1회 더). 숫자 · 조이기/풀기 · 바뀌는 설정은 코드가 정한다.
    두 경로 (11-28 사용자): text가 비면 기록 분석(PROPOSALS, 요약 사용), 있으면 관리자 문장 해석(REQUEST).
    어느 경로든 같은 검사(_check)를 거친다. 사실표는 두 경로 모두 보낸다 (근거 · 풀기 관문용)."""
    active = store._active_config()
    core = policy_check.core()["policy"]
    user = {"facts": payload(f), "active_enterprise": active.get("policy") or {}, "core": {k: core.get(k) for k in SETTINGS},
            "schema": _schema(), "approval_rule": {"min_users": MIN_USERS, "min_approved": MIN_APPROVED, "max_rejected": 0}}
    if text.strip():
        user, prompt = {"request": text.strip(), "request_line": REQUEST_LINE, **user}, assist_model.REQUEST
    else:
        user, prompt = {"summary": summary, **user}, assist_model.PROPOSALS
    answer = assist_model.ask(prompt, user)
    raw = _split(answer.get("proposals") if isinstance(answer.get("proposals"), list) else [])
    said = answer.get("unexpressible") if isinstance(answer.get("unexpressible"), list) else []
    gaps = [g for g in map(gap, said) if g][:10]
    n_model = len(gaps)   # 뒤에 붙는 것은 코드가 정한 이유 (화면 요청 결과 줄은 이것만, 11-29)
    kept, failed, dropped = [], {}, []
    for p in raw:
        ok, err = _check(p, f, text, active, gaps, dropped)
        if ok:
            kept.append(ok)
        elif err and isinstance(p, dict):
            failed[str(p.get("id"))] = (err, p)
    if failed:   # PD 검증 실패만 한 번 더 묻는다. 돌아온 답에서 그 id들만 본다
        again = assist_model.ask(prompt, {**user, "errors": [{"id": k, "error": v} for k, (v, _) in failed.items()]})
        retried = {str(p.get("id")): p for p in _split(again.get("proposals") or []) if isinstance(p, dict)}
        for pid, (err, first) in failed.items():
            ok, again_err = _check(retried[pid], f, text, active, gaps, dropped) if pid in retried else (None, "답 없음")
            if ok:
                kept.append(ok)
            elif again_err:   # 다시 물어도 PD 검증 실패 (다른 이유로 버렸으면 _check가 이미 dropped에 넣었다)
                log.info("dropped %s: PD 검증 실패 뒤 다시 물어도 통과 못 함 (%s)", pid, err[:200])
                dropped.append({"title": _title(first), "why": "정책 엔진 검증을 통과하지 못했어요"})
    ids = line_ids(f)
    review = [{"tool": r["tool"], "evidence": _cited(r, ids), "why": str(r.get("why") or "")[:200]}
              for r in answer.get("review") or [] if isinstance(r, dict) and isinstance(r.get("tool"), str) and _cited(r, ids)]
    seen = set()
    if not text.strip():   # 기록 경로: 의미 있는 제안부터, 같으면 업무를 덜 막는 것부터. 문장 경로는 관리자가 말한 순서
        kept.sort(key=lambda p: (MEANING.index(p["meaning"]), p["impact"]["blocked_work"]))
    for p in kept:   # id가 겹치면 화면 체크박스가 섞인다
        while p["id"] in seen:
            p["id"] += "+"
        seen.add(p["id"])
    unexpressible = [g["text"] for g in gaps]   # 화면은 문장만, 분류는 보고서용
    for g in gaps:
        log.info("unexpressible %s %s", g["needs"], g["text"])
    return {"proposals": kept, "review": review[:10], "unexpressible": unexpressible, "gaps": gaps, "dropped": dropped,
            "blocked": unexpressible[n_model:]}


# ---------- 골라 담기 (Task 6) ----------

TEXT_MAX = 500


def draft(f: dict[str, Any], chosen: list[Any], add_tools: list[str], picks: bool = True) -> dict[str, Any]:
    """고른 제안을 지금 적용 중 설정에 차례로 합친 초안 미리보기. 모델을 부르지 않는다.
    제안은 브라우저 숨은 칸에서 왔으므로 믿지 않는다 (11-28 사용자): 설정 종류 확인 + PD 검증을 다시 하고,
    조이기/풀기 · 영향 · 바뀌는 설정은 설정 값으로 다시 계산한다. 숨은 칸의 kind · impact는 읽지 않는다.
    picks = 목록 항목 체크를 따른다 (12-02). False면 제안 값 그대로 (recheck가 제안 자체를 볼 때)."""
    if not chosen and not add_tools:
        raise ValueError("고른 제안이 없어요")
    active = store._active_config()
    merged, base, touched = active, policy_check.effective(active), set()
    for p in chosen:
        changes = p.get("changes") if isinstance(p, dict) else None
        if not isinstance(changes, dict) or not changes or any(
                k not in SETTINGS or not isinstance(v, dict) for k, v in changes.items()):
            raise ValueError("제안 모양이 맞지 않아요")
        changes = _picked(p, base) if picks else changes
        prev, merged = merged, merge(merged, changes, p.get("unblock") if p.get("requested") is True else None)   # 금지는 merge가 다시 넣는다
        for k in touched & set(changes):   # 같은 설정을 또 고침: 앞 제안이 더한 목록 항목을 잇는다
            _carry(k, _value((active.get("policy") or {}).get(k)), _value(prev["policy"].get(k)), merged["policy"][k].get("value"))
        touched |= set(changes)
    if add_tools:
        tool = (merged.get("policy") or {}).get("tool_policy")
        if not isinstance(tool, dict) or not isinstance(tool.get("value"), dict):
            raise ValueError("도구를 더하려면 도구 허용 제안을 같이 골라야 해요")
        tool["value"]["allow"] = _union(tool["value"].get("allow"), [t for t in add_tools if isinstance(t, str)])
    config, _ = policy_check.check(json.dumps(merged, ensure_ascii=False).encode(), enterprise_version="assist-draft")
    before, after = policy_check.effective(active), policy_check.effective(config)
    keys = [k for k in SETTINGS if before.get(k) != after.get(k)]
    if not keys:   # 12-01: 허용 목록 강제가 꺼진 채 도구만 더하면 판정이 그대로라 빈 미리보기가 떴다
        raise ValueError("바뀌는 게 없어요. 도구를 더하려면 허용 목록을 강제하는 도구 허용 제안을 같이 담아 주세요")
    effect = {k: impact(k, after.get(k), f["rows"], before.get(k), policy=after) for k in keys}
    relax = {k for k in keys if is_relax(k, before.get(k), after.get(k)) or effect[k]["released"]}   # 제안 때와 같은 기준 (11-29)
    has_relax = bool(relax)
    # 관리자 요청 풀기는 관문 면제. 같은 설정을 기록 제안도 건드리면 관문을 본다.
    # requested는 서버가 recheck에서 정한 값 (app._group); 숨은 칸을 고쳐도 관리자는 JSON 올리기로 같은 일을 할 수 있다
    gated = {k for p in chosen if p.get("requested") is not True for k in p["changes"]}
    for k in keys:   # 11-28 검토: 숨은 칸에서 온 풀기도 제안 때와 같은 관문을 다시 넘어야 한다
        why = _gate(effect[k]) if k in relax and k in gated else None
        if why:
            raise ValueError(f"{labels.SETTING.get(k, k)}: {why}")
    titles = [str(p.get("title") or "")[:60] for p in chosen if isinstance(p, dict)]
    return {"config": config, "has_relax": has_relax,
            "lines": {k: _changed_lines(k, _value(before.get(k)) or None, _value(after.get(k))) for k in keys},
            "impact": effect,
            "note": ("AI 제안 · " + ", ".join(t for t in titles if t))[:store.NOTE_MAX]}


# ---------- 규칙 개선 후보 (설계 5.5, Task 7) ----------

# 조건에 쓸 수 있는 칸: 호출의 성질만. 도구 이름 · 도메인은 못 쓴다 (우회 · 한 회사 기록에 맞춘 과적합, 11-28 사용자)
FIELDS = ("actions", "action_candidates", "destination_classes", "held_level", "held_unknown", "decisive_states",
          "returned_categories", "returned_levels")
OPS = ("eq", "in", "includes", "not_includes")
_COMPANY_BANS = ("_DENYLISTED", "_NOT_ALLOWLISTED")   # 회사가 정한 금지는 규칙 개선 대상이 아니다


def values(row: dict[str, Any]) -> dict[str, Any]:
    """행에서 조건 칸의 값만 (목록은 정렬)."""
    res = (row.get("rule_results") or {}).get(row.get("rule_id")) or {}
    returned = [x for x in row.get("returned") or [] if isinstance(x, dict)]
    return {"actions": sorted(row.get("actions") or []),
            "action_candidates": sorted(row.get("action_candidates") or []),
            "destination_classes": sorted(row.get("destination_classes") or []),
            "held_level": row.get("held_level"),
            "held_unknown": bool(row.get("held_unknown")),
            "decisive_states": sorted({i["state"] for i in res.get("decisive_inputs") or [] if isinstance(i, dict) and i.get("state")}),
            "returned_categories": sorted({c for x in returned for c in x.get("categories") or []}),
            "returned_levels": sorted({x["level"] for x in returned if x.get("level")})}


def matches(condition: Any, row: dict[str, Any]) -> bool:
    """조건 줄이 전부 맞으면 True. FIELDS · OPS 밖이거나 모양이 틀리면 ValueError."""
    if not isinstance(condition, list) or not condition:
        raise ValueError("조건이 비었어요")
    v = values(row)
    for c in condition:
        if not isinstance(c, dict) or c.get("field") not in FIELDS or c.get("op") not in OPS:
            raise ValueError("쓸 수 없는 조건 칸이나 연산자예요")
        got, want, op = v[c["field"]], c.get("value"), c["op"]
        ok = (got == want if op == "eq" else
              isinstance(want, list) and got in want if op == "in" else
              isinstance(got, list) and want in got if op == "includes" else
              isinstance(got, list) and want not in got)
        if not ok:
            return False
    return True


def targets(f: dict[str, Any], used: set[str]) -> list[dict[str, Any]]:
    """설정으로 못 고치는 멈춤 (사실표 R). used = 살아남은 설정 제안의 근거 줄 (그 줄은 '늘 승인됨'에서 뺀다)."""
    out = []
    for line in f["tables"]["R"]:
        if str(line["reason"] or "").endswith(_COMPANY_BANS) or line["rule"].startswith("INV-"):
            continue   # 회사가 정한 금지, 필수 보안 조건(바닥)은 규칙 개선 대상이 아니다 (11-28 사용자)
        if line["status"] == "INDETERMINATE":
            kind = "no_evidence"
        elif line["status"] == "MATCH" and line["approved"] and line["rejected"]:
            kind = "mixed"
        elif (line["status"] == "MATCH" and line["approved"] >= MIN_APPROVED and line["users"] >= MIN_USERS
              and not line["rejected"] and line["id"] not in used):
            kind = "always_approved"
        else:
            continue
        key = (line["rule"], line["reason"], line["status"])
        rows = [r for r in f["rows"] if _halted(r) and (r.get("rule_id"), r.get("reason_code"),
                ((r.get("rule_results") or {}).get(r.get("rule_id")) or {}).get("status")) == key]
        out.append({"line": line, "kind": kind,
                    "approved_rows": [r for r in rows if r.get("user_decision") == "ALLOW"],
                    "rejected_rows": [r for r in rows if r.get("user_decision") == "DENY"]})
    return out


def _combos(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """같은 칸 값 조합은 합쳐서 건수로 (모델 입력: ID · 이름 없음)."""
    counts = Counter(json.dumps(values(r), sort_keys=True) for r in rows)
    return [{"values": json.loads(k), "count": n} for k, n in counts.most_common(20)]


def rule_candidates(f: dict[str, Any], used: set[str], model: bool = True) -> list[dict[str, Any]]:
    """규칙 개선 후보 (PD 담당용). 모델은 조건 가설만 내고, 코드가 기록에 대어 검산한다.
    model=False: 모델 없이 근거 부족 줄만 (모델 호출이 실패했을 때 보고서용)."""
    base = lambda t: {"rule": t["line"]["rule"], "reason": t["line"]["reason"], "kind": t["kind"],
                      "missing": t["line"]["missing"], "stopped": t["line"]["stopped"]}
    found = targets(f, used)
    out = [{**base(t), "problem": None, "condition": None, "needs_input": [], "why": "", "check": None}
           for t in found if t["kind"] == "no_evidence"]   # 근거 부족은 묻지 않는다: 빠진 입력과 건수만
    asked = {t["line"]["id"]: t for t in found if t["kind"] != "no_evidence"}
    if not asked or not model:
        return out
    user = {"fields": FIELDS, "ops": OPS,
            "lines": [{"line": i, "rule": t["line"]["rule"], "reason": t["line"]["reason"], "kind": t["kind"],
                       "approved": _combos(t["approved_rows"]), "rejected": _combos(t["rejected_rows"])}
                      for i, t in asked.items()]}
    for c in assist_model.ask(assist_model.RULES, user).get("candidates") or []:
        t = asked.get(c.get("line")) if isinstance(c, dict) else None
        if t is None:
            continue
        needs = [s.strip()[:200] for s in c.get("needs_input") or [] if isinstance(s, str) and s.strip()][:5]
        condition, check = c.get("condition"), None
        if condition:
            try:
                released = sum(matches(condition, r) for r in t["approved_rows"])
                rejected_released = sum(matches(condition, r) for r in t["rejected_rows"])
            except ValueError:
                continue
            if released == 0 or rejected_released > 0:   # 사용자가 쓴 줄 (11-28): 쓸모없거나 거부된 호출이 풀림
                continue
            check = {"released": released, "of": len(t["approved_rows"]), "rejected_released": rejected_released}
        elif not needs:
            continue
        for need in needs:
            log.info("needs_input %s %s", t["line"]["rule"], need)
        out.append({**base(t), "problem": str(c.get("problem") or "")[:300], "condition": condition if check else None,
                    "needs_input": needs, "why": str(c.get("why") or "")[:500], "check": check})
    return out


# ---------- Core 후보 · 보고서 (설계 5.5.1, Task 8) ----------

_NAME_SHAPE = re.compile(r"[a-z0-9-]+\.[a-z]{2,}|://", re.I)   # 사실표에 없는 도메인 · 주소


def _company_names(f: dict[str, Any], changes: dict[str, Any]) -> bool:
    """제안 값에 회사 고유 이름(이 회사의 도구 · 도메인, 도메인 모양, 주소)이 있으면 True → Core 후보가 아니다."""
    text = json.dumps(changes, ensure_ascii=False)
    names = {t["tool"] for t in f["tables"]["T"]} | {d["domain"] for d in f["tables"]["D"]}
    found = any(name in text for name in names)   # 사용자가 쓴 줄 (11-28)
    return found or bool(_NAME_SHAPE.search(text))


def recheck(f: dict[str, Any], p: Any, requested: bool = False) -> dict[str, Any] | None:
    """숨은 칸에서 돌아온 제안 하나: 근거 줄 · 설정 · PD 검증을 다시 보고 조이기/풀기 · 켜기 · 영향을 다시 계산.
    맞지 않으면 None (11-28 사용자: 숨은 칸은 믿지 않는다). requested = 문장 그룹의 제안 (숨은 칸 값이 아니라 그룹으로 정함)."""
    evidence = _cited(p, line_ids(f) | {REQUEST_LINE})
    if not evidence:
        return None
    p = {**p, "requested": requested}
    try:
        d = draft(f, [p], [], picks=False)   # 제안 자체가 맞는지는 항목 체크와 상관없이 본다
    except (ValueError, policy_check.PolicyError):
        return None
    if len(d["impact"]) != 1:
        return None
    (setting,) = d["impact"]
    off = {s["setting"] for s in f["tables"]["S"] if s["state"] == "off"}
    was = {i.get("key"): i.get("on") for i in p.get("items") or [] if isinstance(i, dict)}
    items = _items(setting, _value(policy_check.effective(store._active_config()).get(setting)),
                   _value(policy_check.effective(d["config"]).get(setting)))
    for i in items:   # 항목은 값에서 다시 만들고, 숨은 칸에서는 고른 것만 key로 이어 받는다
        i["on"] = was.get(i["key"]) is not False
    return repick(f, {**p, "evidence": evidence, "setting": setting, "kind": "relax" if d["has_relax"] else "tighten",
                      "turn_on": setting in off, "impact": d["impact"][setting], "items": items}, d["impact"][setting])


def repick(f: dict[str, Any], p: dict[str, Any], whole: dict[str, Any] | None = None) -> dict[str, Any]:
    """항목을 일부만 골랐으면 카드의 영향을 고른 것 기준으로 다시 센다. 못 세면(검증 · 관문) 제안 전체 기준 그대로.
    whole = 제안 전체의 영향 (항목을 다시 다 골랐을 때 돌아갈 값)."""
    whole = whole or p.get("whole") or p["impact"]
    p = {**p, "whole": whole, "impact": whole}
    if any(not i["on"] for i in p["items"]) and any(i["on"] for i in p["items"]):
        try:
            d = draft(f, [p], [])
        except (ValueError, policy_check.PolicyError):
            d = None
        if d and list(d["impact"]) == [p["setting"]]:
            p["impact"] = d["impact"][p["setting"]]
    return {**p, "meaning": meaning(p)}


def core_candidates(f: dict[str, Any], proposals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Core 기본값 후보 (모델 없음). 과함: Core 값을 겨냥한 풀기이고 회사 고유 이름이 없음. 부족함: 켜도 업무 영향 0건."""
    active = store._active_config().get("policy") or {}
    by = {line["id"]: line for lines in f["tables"].values() for line in lines}
    out = []
    for p in proposals:
        setting = p["setting"]
        if p["kind"] == "relax" and setting not in active and not _company_names(f, p["changes"]):
            kind = "too_strict"
        elif p.get("turn_on") and not p["impact"]["blocked_work"]:
            kind = "could_be_on"
        else:
            continue
        lines = [by[e] for e in p.get("evidence") or [] if e in by]
        out.append({"kind": kind, "setting": setting, "title": p.get("title") or setting, "evidence": p.get("evidence") or [],
                    "counts": {k: sum(x.get(k, 0) for x in lines) for k in ("stopped", "approved", "rejected")}})
    return out


_KIND = {"mixed": "구분 불가 (승인과 거부가 섞임)", "always_approved": "늘 승인됨", "no_evidence": "근거 부족"}


def report_md(f: dict[str, Any], rules: list[dict[str, Any]], core: list[dict[str, Any]], gaps: list[dict[str, str]]) -> str:
    """PD 담당용 보고서. 사용자 · 세션 · 판정 ID는 넣지 않는다. 숫자는 기록 기준 추정 (PD 재실행 아님).
    gaps = 못 쓴 요구 {text, needs, request}. request = 관리자 문장 원문 (12-02 사용자: 일단 넣는다), 비면 기록 분석."""
    period = {"7d": "최근 7일", "30d": "최근 30일"}.get(f["period"], f["period"])
    out = [f"# 정책 도우미 보고서 ({period})", "", f"판정 기록 {f['calls']}건 기준 · 기록에 대어 센 추정이에요. 후보는 ADR을 거쳐 정해요.", ""]

    def section(title, items):
        out.extend([f"## {title}", ""] + (items or ["없음"]) + [""])

    improve = []
    for r in (r for r in rules if r["kind"] != "no_evidence"):
        improve.append(f"- **{r['rule']}** `{r['reason']}` · {_KIND[r['kind']]} · 멈춤 {r['stopped']}건")
        if r.get("problem"):
            improve.append(f"  - 문제: {r['problem']}")
        if r.get("condition"):
            cond = " 그리고 ".join(f"`{c['field']} {c['op']} {json.dumps(c.get('value'), ensure_ascii=False)}`" for c in r["condition"])
            improve.append(f"  - 조건: {cond}")
        if r.get("check"):
            c = r["check"]
            improve.append(f"  - 검산: 승인된 {c['of']}건 중 {c['released']}건이 풀리고, 거부된 호출은 {c['rejected_released']}건 풀려요")
        if r.get("needs_input"):
            improve.append(f"  - 필요한 입력: {', '.join(r['needs_input'])}")
        if r.get("why"):
            improve.append(f"  - 이유: {r['why']}")
    section("규칙 개선 후보", improve)
    name = {"too_strict": "Core 기본값이 과함", "could_be_on": "기본으로 켜도 될 후보"}
    section("Core 기본값 후보", [f"- [{name[c['kind']]}] {labels.SETTING.get(c['setting'], c['setting'])} (`{c['setting']}`): {c['title']}"
                                 f" · 멈춤 {c['counts']['stopped']} · 승인 {c['counts']['approved']} · 거부 {c['counts']['rejected']}"
                                 for c in core])
    by: dict[str, list] = defaultdict(list)
    for g in gaps:
        by[g["needs"]].append(g)
    need = []
    for k, items in sorted(by.items(), key=lambda x: -len(x[1])):   # 많이 나온 분류부터
        need += [f"### {NEEDS.get(k, k)} ({len(items)}건)", ""]
        need += [f"- {g['text']} — " + (f'관리자 요청: "{" ".join(g["request"].split())}"' if g.get("request") else "기록 분석")
                 for g in items] + [""]
    section("PD에 필요한 설정", need)
    section("근거가 부족한 규칙", [f"- **{r['rule']}** `{r['reason']}` · 멈춤 {r['stopped']}건"
                                  + (" · 빠진 입력: " + ", ".join(f"`{k}` {n}건" for k, n in r["missing"].items()) if r["missing"] else "")
                                  for r in rules if r["kind"] == "no_evidence"])
    return "\n".join(out)
