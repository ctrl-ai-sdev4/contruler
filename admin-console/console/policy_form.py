"""Policy '질문으로 만들기' (11-25): 화면 값 ↔ 회사 정책 JSON 변환만 한다.

검증·저장은 store.create_version(PD inspect_policy)이 한다. 여기서는 PD가 거부할 조합을 사람이 읽을 말로 먼저 막는다.
폼이 다루는 설정은 FORM_KEYS뿐이고, 시작한 버전의 나머지 설정과 폼으로 보여 줄 수 없는 값(예: 허용·금지가 섞인
행동 규칙, 자원 종류가 붙은 금지 자원)은 그대로 둔다. 값 키 이름·결합 규칙은 PD data/schema/policy.schema.json,
adapter/config.py, adapter/merge_controls.py 기준.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from console import labels, policy_check

FORM_KEYS = ("destination_policy", "tool_policy", "operation_policy", "resource_policy", "limits",
             "data_movement_controls", "privilege_policy", "approval_requirements", "secret_policy")
LEVELS = tuple(labels.LEVEL)                      # PUBLIC → CRITICAL (낮은 등급부터)
DESTS = ("INTERNAL", "TRUSTED_EXTERNAL", "EXTERNAL", "UNKNOWN")
ACTIONS = tuple(labels.ACTION)
READ_ONLY = ["DISCOVER", "READ"]                  # '읽기만 허용' 기본 체크 (11-25 사용자)
LIMIT_ACTIONS = ["UPDATE", "DELETE", "COMMUNICATE"]
ACCESS_CHANGES = ("GRANT_ACCESS", "CHANGE_OWNER")
SECRET_CATEGORIES = tuple(labels.DATA_CATEGORY)   # EV config/taxonomy/data.json 종류. PD 스키마는 아무 글자나 받는다


class FormError(ValueError):
    """저장하지 않는 이유. 메시지는 화면에 그대로 보인다."""


def _value(policy: dict, key: str) -> Any:
    s = policy.get(key) or {}
    return s.get("value") if s.get("status") == "AVAILABLE" else None


def core_approvals() -> list[str]:
    return [a["id"] for a in _value(policy_check.core()["policy"], "approval_requirements") or []]


def _thresholds(matrix: list[dict], dest: str) -> dict[str, str | None]:
    """목적지마다 '이 등급 이상이면' 승인 요청·차단이 시작되는 가장 낮은 등급."""
    def lowest(control):
        found = [LEVELS.index(r["min_level"]) for r in matrix if r["destination"] == dest and r["control"] == control]
        return LEVELS[min(found)] if found else None
    return {"esc": lowest("ESCALATE"), "deny": lowest("DENY")}


def core_thresholds() -> dict[str, dict[str, str | None]]:
    """Core 데이터 반출 기준 (목적지마다 승인 요청·차단 시작 등급). 화면에서 고를 수 있는 등급을 정할 때 쓴다."""
    matrix = _value(policy_check.core()["policy"], "data_movement_controls")["matrix"]
    return {d: _thresholds(matrix, d) for d in DESTS}


def approval_names() -> dict[str, tuple[str, str]]:
    """Core 승인 항목 → (이름, 언제 묻는지 한 줄). 조건은 PD data/core-0.1.0.json approval_requirements, 건수는 Core 값에서."""
    known = {"CORE-APR-EXEC": ("실행 효과가 있는 작업", "명령·스크립트 실행처럼 실행 효과가 있는 호출"),
             "CORE-APR-ACCESS": ("권한·공유 변경", "공유·권한을 바꾸는 호출. 사내 대상은 묻지 않아요"),
             "CORE-APR-AUTOMATION": ("자동화 생성", "메일 전달 필터·예약 작업처럼 호출 뒤에도 계속 동작하는 자동화")}
    out = {}
    for a in _value(policy_check.core()["policy"], "approval_requirements") or []:
        if a["id"] in known:
            out[a["id"]] = known[a["id"]]
        elif "scope" in a:
            n = a["scope"]["count_greater_than"]
            out[a["id"]] = (f"대량 변경 ({n}건 초과)",
                            f"{n}건 넘게 바꾸는 호출. 건수를 모르면 기존 대상을 지우거나 바꾸는 되돌릴 수 없는 변경만")
        else:
            out[a["id"]] = (a["id"], "")
    return out


def _op_row(rule: dict) -> dict | None:
    """폼 한 줄로 보여 줄 수 있는 행동 규칙만 (허용만 + 강제, 또는 금지만). 아니면 None = 그대로 둠."""
    keys = set(rule) - {"tools"}
    if keys == {"allow", "allow_enforced"} and rule["allow_enforced"]:
        return {"tools": rule["tools"], "mode": "allow", "actions": rule["allow"]}
    if keys == {"deny"}:
        return {"tools": rule["tools"], "mode": "deny", "actions": rule["deny"]}
    return None


def from_config(config: dict) -> dict:
    """버전 설정 → 화면 값. 데이터 반출은 Core와 합친 실제 적용 값에서 읽는다 (Core 기준이 이미 있어서)."""
    p = config["policy"]
    dest = _value(p, "destination_policy") or {}
    boundary = dest.get("org_boundary") or {}
    tool = _value(p, "tool_policy") or {}
    rules = (_value(p, "operation_policy") or {}).get("rules", [])
    limits = _value(p, "limits") or {}
    per, cum = (limits.get("per_request") or [None])[0], (limits.get("cumulative") or [None])[0]
    matrix = _value(policy_check.effective(config), "data_movement_controls")["matrix"]
    priv = _value(p, "privilege_policy")
    secret = _value(p, "secret_policy")
    relaxes = [(p.get(k) or {}).get("relax") or {} for k in ("data_movement_controls", "approval_requirements")]
    return {
        "org": boundary.get("domains", []) if boundary.get("source") == "CONFIGURED" else [],
        "trusted": dest.get("allow", []), "deny_dest": dest.get("deny", []),
        "tool_deny": tool.get("deny", []), "tool_allow": tool.get("allow", []), "tool_enforced": bool(tool.get("allow_enforced")),
        "op_rules": [row for r in rules if (row := _op_row(r))],
        "res": [r["id_pattern"] for r in (_value(p, "resource_policy") or {}).get("deny_resources", []) if set(r) == {"id_pattern"}],
        "per_max": per["max_targets"] if per else None, "per_kind": per["kind"] if per else "ADJUSTABLE",
        "cum_max": cum["max_items"] if cum else None,
        "limit_actions": (per or cum or {}).get("actions", LIMIT_ACTIONS),
        "unknown_count": (per or cum or {}).get("on_unknown_count", "INDETERMINATE"),
        "move": {d: _thresholds(matrix, d) for d in DESTS},
        "priv_on": priv is not None, "priv_allowed": (priv or {}).get("allowed_access_changes", []),
        "secret_on": secret is not None, "secret_cats": (secret or {}).get("categories", []),
        "appr_off": relaxes[1].get("disable", []),
        "reason": next((r["reason"] for r in relaxes if r.get("reason")), ""),
    }


def _lines(text: str | None, lower: bool = False) -> list[str]:
    out = []
    for x in re.split(r"[\n,]", text or ""):
        x = x.strip().lower() if lower else x.strip()
        if x and x not in out:
            out.append(x)
    return out


def _count(text: str | None) -> int | str | None:
    """빈칸 = 한도 없음. 숫자가 아니면 적은 그대로 돌려줘서 오류 화면에 입력이 남게 한다 (검사는 to_config)."""
    text = (text or "").strip()
    return int(text) if text.isdigit() else (text or None)


def parse(form) -> dict:
    """제출한 폼(FormData) → 화면 값. 형식이 틀리면 FormError."""
    rows = []
    for i in range(int(form.get("op_n") or 0)):
        if tools := _lines(form.get(f"op_tools_{i}")):
            rows.append({"tools": tools, "mode": "deny" if form.get(f"op_mode_{i}") == "deny" else "allow",
                         "actions": [a for a in form.getlist(f"op_act_{i}") if a in ACTIONS]})
    on = set(form.getlist("appr_on"))
    pick = lambda name: form.get(name) if form.get(name) in LEVELS else None
    return {
        "org": _lines(form.get("org"), lower=True), "trusted": _lines(form.get("trusted"), lower=True),
        "deny_dest": _lines(form.get("deny_dest"), lower=True),
        "tool_deny": _lines(form.get("tool_deny")), "tool_allow": _lines(form.get("tool_allow")),
        "tool_enforced": form.get("tool_enforced") == "1",
        "op_rules": rows, "res": _lines(form.get("res")),
        "per_max": _count(form.get("per_max")), "per_kind": "ABSOLUTE" if form.get("per_kind") == "ABSOLUTE" else "ADJUSTABLE",
        "cum_max": _count(form.get("cum_max")),
        "limit_actions": [a for a in form.getlist("limit_act") if a in ACTIONS],
        "unknown_count": "NOT_APPLICABLE" if form.get("unknown_count") == "NOT_APPLICABLE" else "INDETERMINATE",
        "move": {d: {"esc": pick(f"esc_{d}"), "deny": pick(f"deny_{d}")} for d in DESTS},
        "priv_on": form.get("priv_on") == "1",
        "priv_allowed": [a for a in form.getlist("priv_allow") if a in ACCESS_CHANGES],
        "secret_on": form.get("secret_on") == "1",
        "secret_cats": [c for c in form.getlist("secret_cat") if c in SECRET_CATEGORIES],
        "appr_off": [i for i in core_approvals() if i not in on],
        "reason": (form.get("reason") or "").strip(),
    }


def _put(policy: dict, key: str, value: Any, *, relax: dict | None = None) -> None:
    """설정 하나를 쓴다. value가 None이면 지운다(Core 값이 그대로 적용). 시작 버전의 나머지 칸(version, 메모)은 둔다."""
    if value is None:
        policy.pop(key, None)
        return
    setting = policy.get(key) or {"status": "AVAILABLE", "source": "enterprise"}
    setting.update(status="AVAILABLE", value=value)
    setting.pop("relax", None)
    if relax:
        setting["relax"] = relax
    policy[key] = setting


def _set(v: dict, key: str, val: Any) -> None:
    """빈 값은 시작 버전에 그 칸이 있을 때만 쓴다 (없던 빈 칸을 만들지 않음)."""
    if val or key in v:
        v[key] = val


def _need_reason(values: dict) -> str:
    if not values["reason"]:
        raise FormError("Core보다 느슨하게 바꾼 항목이 있어요. 완화 이유를 적어 주세요")
    return values["reason"]


def to_config(values: dict, base: dict) -> dict:
    """화면 값 + 시작 버전 설정 → 저장할 {"policy": {...}}. PD가 거부할 조합은 FormError로 먼저 알린다."""
    p = copy.deepcopy(base["policy"])
    p.pop("enterprise_version", None)   # 이름은 저장할 때 Console이 붙인다

    v = copy.deepcopy(_value(p, "destination_policy") or {})
    if values["org"] or "org_boundary" in v:
        v["org_boundary"] = {"domains": values["org"], "source": "CONFIGURED"}
    _set(v, "allow", values["trusted"])
    _set(v, "deny", values["deny_dest"])
    _put(p, "destination_policy", v or None)

    v = copy.deepcopy(_value(p, "tool_policy") or {})
    _set(v, "deny", values["tool_deny"])
    _set(v, "allow", values["tool_allow"])
    _set(v, "allow_enforced", values["tool_enforced"] and bool(values["tool_allow"]))
    _put(p, "tool_policy", v if v.get("deny") or v.get("allow") or "tool_policy" in base["policy"] else None)

    rules = [r for r in (_value(p, "operation_policy") or {}).get("rules", []) if not _op_row(r)]
    for row in values["op_rules"]:
        if not row["actions"]:
            raise FormError(f"행동 제한 '{', '.join(row['tools'])}': 행동을 하나 이상 골라 주세요")
        rules.append({"tools": row["tools"], "allow": row["actions"], "allow_enforced": True} if row["mode"] == "allow"
                     else {"tools": row["tools"], "deny": row["actions"]})
    _put(p, "operation_policy", {"rules": rules} if rules else None)

    v = copy.deepcopy(_value(p, "resource_policy") or {})
    other = [r for r in v.get("deny_resources", []) if set(r) != {"id_pattern"}]
    _set(v, "deny_resources", other + [{"id_pattern": x} for x in values["res"]])
    _put(p, "resource_policy", v or None)

    v = copy.deepcopy(_value(p, "limits") or {})
    for name, x in (("한 번 최대", values["per_max"]), ("한 대화 누적 최대", values["cum_max"])):
        if isinstance(x, str):
            raise FormError(f"처리 한도 '{name}'는 0 이상의 정수로 적어 주세요 (비우면 한도 없음)")
    if (values["per_max"] is not None or values["cum_max"] is not None) and not values["limit_actions"]:
        raise FormError("처리 한도: 한도를 적용할 행동을 하나 이상 골라 주세요")
    acts, unk = values["limit_actions"], values["unknown_count"]
    per = [{"actions": acts, "max_targets": values["per_max"], "kind": values["per_kind"], "on_unknown_count": unk}] \
        if values["per_max"] is not None else []
    cum = [{"actions": acts, "max_items": values["cum_max"], "window": "SESSION", "on_unknown_count": unk}] \
        if values["cum_max"] is not None else []
    for field, row in (("per_request", per), ("cumulative", cum)):
        _set(v, field, row + v.get(field, [])[1:])   # 폼은 첫 줄만 보여 준다. 나머지 줄은 그대로
    _put(p, "limits", v if v.get("per_request") or v.get("cumulative") else None)

    # 데이터 반출: Core 기준과 다른 것만 줄로 쓴다. 더 엄격하게 = 줄 추가, 끄기 = relax.cells (이유 필수).
    # PD merge_controls.movement는 Core 기준 등급을 올리는 완화를 표현하지 못한다 (끄기만 가능)
    core = core_thresholds()
    rows, cells = [], []
    for d in DESTS:
        want, core_esc = values["move"][d], core[d]["esc"]
        name = labels.DEST_CLASS[d]
        if core_esc and want["esc"] is None:
            if want["deny"]:
                raise FormError(f"데이터 반출 '{name}': 승인 요청을 끈 목적지에는 차단 등급을 둘 수 없어요")
            cells.append({"destination": d, "min_level": core_esc, "control": "NONE"})
        elif core_esc and LEVELS.index(want["esc"]) > LEVELS.index(core_esc):
            raise FormError(f"데이터 반출 '{name}': 승인 요청 시작 등급을 기본({labels.LEVEL[core_esc]})보다 올릴 수 없어요. "
                            "끄거나 그대로 두세요")
        elif want["esc"] and want["esc"] != core_esc:
            rows.append({"min_level": want["esc"], "destination": d, "control": "ESCALATE"})
        if want["deny"]:
            rows.append({"min_level": want["deny"], "destination": d, "control": "DENY"})
    v = copy.deepcopy(_value(p, "data_movement_controls") or {})
    _set(v, "matrix", rows)
    relax = {"cells": cells, "reason": _need_reason(values)} if cells else None
    _put(p, "data_movement_controls", v if v or relax else None, relax=relax)

    _put(p, "privilege_policy", {"allowed_access_changes": values["priv_allowed"]} if values["priv_on"] else None)

    # 기밀 정보 반출: 종류만 고른다. 시작 버전의 목적지(destinations)는 그대로 둔다. Core가 꺼져 있어 끄기는 이유 없이 지움
    if values["secret_on"] and not values["secret_cats"]:
        raise FormError("기밀 정보 반출: 검사할 종류를 하나 이상 골라 주세요")   # categories: [] = PD 비적용
    v = {**(_value(p, "secret_policy") or {}), "categories": values["secret_cats"]}
    _put(p, "secret_policy", v if values["secret_on"] else None)

    items = _value(p, "approval_requirements") or []
    relax = {"disable": values["appr_off"], "reason": _need_reason(values)} if values["appr_off"] else None
    _put(p, "approval_requirements", items if items or relax else None, relax=relax)
    return {"policy": p}


def kept(base: dict) -> list[str]:
    """폼이 다루지 않아 시작 버전 값 그대로 저장되는 설정 키."""
    return sorted(k for k in base["policy"]
                  if k not in FORM_KEYS and k not in ("bundle_version", "enterprise_version") and not k.startswith("_"))


# 설명 달린 양식 (11-25). 설명은 '_설명' 키 — PD 스키마가 '_' 키를 메모로 보고 무시해서 지우지 않고 올려도 된다
NOTES = {
    "destination_policy": "1 우리 회사. org_boundary.domains = 사내 도메인, allow = 등록된 외부(신뢰 협력사), "
                          "deny = 금지 목적지(차단). 하위 도메인까지 맞아요.",
    "tool_policy": "2 도구. deny = 금지 도구(차단). allow + allow_enforced: true = 허용 도구 밖 전부 차단. 서버/* 는 서버 전체.",
    "operation_policy": "3 행동. rules 한 줄 = 도구 묶음. allow + allow_enforced: true = 이 행동만 허용, deny = 이 행동 금지. "
                        "행동: DISCOVER READ PROCESS CREATE UPDATE COMMUNICATE TRANSFER AUTHENTICATE SHARE EXECUTE DELETE.",
    "resource_policy": "3 폴더 · 파일. deny_resources[].id_pattern = 접근 금지 폴더 · 파일 ID 패턴(차단). * 는 / 를 넘어서도 맞아요.",
    "limits": "4 처리 한도. per_request = 한 번 최대(kind ADJUSTABLE 줄여서 다시 요청 / ABSOLUTE 차단), "
              "cumulative = 한 대화 누적 최대(넘으면 승인 요청). on_unknown_count INDETERMINATE = 건수를 모르면 판단 보류.",
    "data_movement_controls": "5 데이터 반출. matrix 한 줄 = min_level 등급 이상을 destination으로 보내면 control "
                              "(ESCALATE 승인 요청 / DENY 차단). 기본 정책은 CONFIDENTIAL 이상을 TRUSTED_EXTERNAL·EXTERNAL·UNKNOWN으로 "
                              "보내면 ESCALATE. 기본보다 느슨하게(끄기) 하려면 relax: {cells, reason}.",
    "privilege_policy": "6 권한 변경 검사. allowed_access_changes = 허용할 권한 변경(GRANT_ACCESS, CHANGE_OWNER). "
                        "나머지 권한 부여·소유자 변경은 승인 요청.",
    "secret_policy": "5 기밀 정보 반출. categories = 이 종류의 데이터를 읽은 대화에서 외부로 보내면 승인 요청. "
                     "종류: " + " ".join(SECRET_CATEGORIES) + ". destinations를 비우면 등록된 외부·외부·모름.",
}


def template() -> dict:
    """질문 폼과 같은 형식의 예시 정책 + 설명. 예시 값은 그대로 쓰지 말고 회사 값으로 바꿔서 올린다."""
    v = from_config({"policy": {}})
    v.update(org=["example-corp.com"], trusted=["partner.com"], deny_dest=["competitor.com"], tool_deny=["shell_server/*"],
             op_rules=[{"tools": ["gmail/*"], "mode": "allow", "actions": READ_ONLY}], res=["drive://HR/*"],
             per_max=100, cum_max=1000, priv_on=True, priv_allowed=["GRANT_ACCESS"], secret_on=True, secret_cats=["CREDENTIAL"])
    v["move"]["EXTERNAL"]["deny"] = "RESTRICTED"
    policy = to_config(v, {"policy": {}})["policy"]
    for key, note in NOTES.items():
        if key in policy:
            policy[key] = {"_설명": note, **policy[key]}
    core = policy_check.core()["policy"]
    others = [f"{k} ({labels.SETTING.get(k, k)})" for k in sorted(core)
              if k not in FORM_KEYS and k not in ("bundle_version", "enterprise_version") and not k.startswith("_")
              and not (core[k] or {}).get("floor")]   # 잠근 설정은 올려도 막힌다 (policy_check._check_floor)
    return {"_안내": ["Contruler 회사 정책 예시예요. 예시 값(example-corp.com 등)을 회사 값으로 바꾼 뒤 "
                      "'새 초안 만들기 → JSON 올리기'로 올리세요.",
                      "_ 로 시작하는 키는 설명이라 지우지 않아도 돼요. 필요 없는 설정은 통째로 지우면 기본 정책을 써요.",
                      "버전 이름(enterprise_version)은 올릴 때 Console이 붙여요.",
                      "질문에 없는 설정도 넣을 수 있어요: " + ", ".join(others)],
            "policy": policy}
