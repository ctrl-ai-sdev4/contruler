"""Core Policy Bundle과 Enterprise Configuration 결합 (입력 명세 6.3절).

- deny 목록(`deny`, `deny_*`): 항상 합집합
- 강제 allow 목록: 둘 다 강제면 교집합, 한쪽만 강제면 그쪽
- id 목록(`[{id, ...}]`, 승인 요구·필수 근거): id 기준 합집합. Core 항목은 `relax.disable`로만 끔 (ADR-058)
- Core floor 항목의 나머지 값: Core 유지 (기업이 완화 불가)
- floor가 아닌 나머지 값: Enterprise 값으로 대체

형식 오류(모르는 설정 키, 모르는 status, Core id 재정의, 잘못된 relax)는 ValueError.
호출 쪽이 Enterprise 설정 LOAD_FAILED로 처리한다 (ADR-023).

프로토타입 범위: 위 규칙을 키 단위로 적용한다. "더 엄격한 쪽" 비교(한도는 작은 값, 통제표 칸)와
항목 단위 floor는 설정 구조 설계 v0 §4~7 결정 뒤에 추가한다.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

META_KEYS = ("bundle_version", "enterprise_version")
STATUSES = ("AVAILABLE", "NOT_CONFIGURED", "LOAD_FAILED")


def load(path: Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text())


def _union(a: list, b: list) -> list:
    return a + [x for x in b if x not in a]


def _is_deny(key: str) -> bool:
    return key == "deny" or key.startswith("deny_")


def _is_id_list(v: Any) -> bool:
    return isinstance(v, list) and bool(v) and all(isinstance(x, dict) and "id" in x for x in v)


def _merge_id_list(key: str, core: list, ent: Any, relax: dict) -> list:
    if not isinstance(ent, list) or not all(isinstance(x, dict) and "id" in x for x in ent):
        raise ValueError(f"{key}: value는 id가 있는 항목 목록이어야 함")
    core_ids = {x["id"] for x in core}
    if clash := core_ids & {x["id"] for x in ent}:
        raise ValueError(f"{key}: Core 항목 id 재정의 {sorted(clash)}. 끄려면 relax.disable")
    disable = relax.get("disable", [])
    if unknown := set(disable) - core_ids:
        raise ValueError(f"{key}: relax.disable에 없는 Core id {sorted(unknown)}")
    if floor := [x["id"] for x in core if x["id"] in disable and x.get("floor")]:
        raise ValueError(f"{key}: floor 항목은 끌 수 없음 {floor}")
    if disable and not relax.get("reason"):
        raise ValueError(f"{key}: relax.reason 필수")
    return [copy.deepcopy(x) for x in core if x["id"] not in disable] + copy.deepcopy(ent)


def _merge_value(core: dict, ent: dict, core_floor: bool) -> dict:
    out = copy.deepcopy(core)
    for key, val in ent.items():
        if _is_deny(key) or key in ("allow", "allow_enforced"):
            continue
        if not core_floor or key not in core:
            out[key] = copy.deepcopy(val)
    for key in sorted({k for k in (*core, *ent) if _is_deny(k)}):
        out[key] = _union(core.get(key, []), ent.get(key, []))
    # 목적지·도구처럼 allow가 있는 설정만. 다른 설정 value에 allow 키를 끼워 넣지 않는다
    if not any(k in core or k in ent for k in ("allow", "allow_enforced")):
        return out

    core_enf, ent_enf = core.get("allow_enforced", False), ent.get("allow_enforced", False)
    core_allow, ent_allow = core.get("allow", []), ent.get("allow", [])
    if core_enf and ent_enf:
        out["allow"] = [x for x in core_allow if x in ent_allow]
    elif core_enf:
        out["allow"] = core_allow
    elif ent_enf:
        out["allow"] = ent_allow
    else:
        out["allow"] = core_allow if core_floor else ent_allow
    out["allow_enforced"] = core_enf or ent_enf
    return out


def _merge_setting(key: str, core: dict | None, ent: dict | None) -> dict | None:
    if ent is None:
        return core
    if not isinstance(ent, dict) or ent.get("status") not in STATUSES:
        raise ValueError(f"{key}: status는 {'/'.join(STATUSES)} 중 하나여야 함")
    relax = ent.get("relax")
    core_ids = core is not None and core.get("status") == "AVAILABLE" and _is_id_list(core.get("value"))
    if relax is not None and not (isinstance(relax, dict) and core_ids):
        raise ValueError(f"{key}: relax는 Core id 목록 설정에서만 씀")
    if core is None or core.get("status") != "AVAILABLE":
        return ent
    if ent.get("status") != "AVAILABLE":
        # LOAD_FAILED는 그대로 드러낸다. NOT_CONFIGURED는 Core를 유지한다.
        return ent if ent.get("status") == "LOAD_FAILED" else core
    merged = dict(core)
    merged["source"] = "merged"
    merged["version"] = f'{core.get("version")}+{ent.get("version")}'
    merged["floor"] = bool(core.get("floor")) or bool(ent.get("floor"))
    cv, ev = core.get("value"), ent.get("value")
    if core_ids:
        merged["value"] = _merge_id_list(key, cv, ev, relax or {})
    elif isinstance(cv, dict) and isinstance(ev, dict):
        merged["value"] = _merge_value(cv, ev, bool(core.get("floor")))
    elif core.get("floor"):
        merged["value"] = copy.deepcopy(cv)
    else:
        merged["value"] = copy.deepcopy(ev)
    return merged


def merge(core: dict[str, Any], enterprise: dict[str, Any] | None) -> dict[str, Any]:
    """{"policy": {...}} 두 개를 받아 결합한 {"policy": {...}}를 돌려준다."""
    cp = core["policy"]
    if not enterprise:
        return {"policy": copy.deepcopy(cp)}
    ep = {k: v for k, v in enterprise["policy"].items() if not k.startswith("_")}
    # 오타 난 키를 조용히 무시하면 관리자는 설정됐다고 믿는다
    if unknown := set(ep) - set(cp) - set(META_KEYS):
        raise ValueError(f"모르는 설정 키 {sorted(unknown)}")
    out: dict[str, Any] = {k: cp.get(k) for k in META_KEYS}
    out["enterprise_version"] = ep.get("enterprise_version")
    for key in sorted((set(cp) | set(ep)) - set(META_KEYS)):
        out[key] = _merge_setting(key, cp.get(key), ep.get(key))
    return {"policy": out}
