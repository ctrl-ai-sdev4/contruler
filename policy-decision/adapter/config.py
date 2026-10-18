"""Core Policy Bundle과 Enterprise Configuration 결합 (입력 명세 6.3절).

- deny 목록: 항상 합집합
- 강제 allow 목록: 둘 다 강제면 교집합, 한쪽만 강제면 그쪽
- Core floor 항목의 나머지 값: Core 유지 (기업이 완화 불가)
- floor가 아닌 나머지 값: Enterprise 값으로 대체

프로토타입 범위: 위 규칙을 키 단위로 적용한다. "더 엄격한 쪽" 비교(한도는 작은 값 등)는
한도·통제표 Rule을 구현할 때 추가한다.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

META_KEYS = ("bundle_version", "enterprise_version")


def load(path: Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text())


def _union(a: list, b: list) -> list:
    return a + [x for x in b if x not in a]


def _merge_value(core: dict, ent: dict, core_floor: bool) -> dict:
    out = copy.deepcopy(core)
    for key, val in ent.items():
        if key in ("deny", "allow", "allow_enforced"):
            continue
        if not core_floor or key not in core:
            out[key] = copy.deepcopy(val)
    out["deny"] = _union(core.get("deny", []), ent.get("deny", []))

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


def _merge_setting(core: dict | None, ent: dict | None) -> dict | None:
    if ent is None:
        return core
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
    if isinstance(cv, dict) and isinstance(ev, dict):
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
    ep = enterprise["policy"]
    out: dict[str, Any] = {k: cp.get(k) for k in META_KEYS}
    out["enterprise_version"] = ep.get("enterprise_version")
    for key in sorted((set(cp) | set(ep)) - set(META_KEYS)):
        out[key] = _merge_setting(cp.get(key), ep.get(key))
    return {"policy": out}
