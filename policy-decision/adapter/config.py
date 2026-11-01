"""Core Policy Bundle과 Enterprise Configuration 결합 (입력 명세 6.3절).

- deny 목록(`deny`, `deny_*`): 항상 합집합
- 강제 allow 목록: 둘 다 강제면 교집합, 한쪽만 강제면 그쪽
- id 목록(`[{id, ...}]`, 승인 요구·필수 근거): id 기준 합집합. Core 항목은 `relax.disable`로만 끔 (ADR-058)
- 통제표: 추가·강화, 완화는 reason을 가진 relax.cells로 명시
- 한도: 적용 범위가 같으면 작은 값, 다르면 모두 유지. 교체는 relax.replace
- Enterprise floor는 호환 입력일 뿐, 유효 Core floor로 승격하지 않음
- Core floor 항목의 나머지 값: Core 유지 (기업이 완화 불가)
- floor가 아닌 나머지 값: Enterprise 값으로 대체

형식 오류(모르는 설정 키, 모르는 status, Core id 재정의, 잘못된 relax)는 ValueError.
호출 쪽이 Enterprise 설정 LOAD_FAILED로 처리한다 (ADR-023).

값 단위의 깊은 검사(JSON Schema, adapter/validation.py)는 등록·배포 때 한다: merge(schema=True),
inspect_policy(), tools/validate_policy.py. PD 실행은 위의 가벼운 검사만 하므로 jsonschema가 필요 없다.

통제표의 Core 칸 floor를 지원한다. 어떤 기본 칸을 floor로 지정할지는 별도 정책 결정이다.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
from typing import Any

from . import merge_controls

META_KEYS = ("bundle_version", "enterprise_version")
STATUSES = ("AVAILABLE", "NOT_CONFIGURED", "LOAD_FAILED")


def load(path: Path) -> dict[str, Any]:
    def unique_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"중복 JSON 키: {key}")
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError(f"유효하지 않은 JSON 숫자: {value}")

    def finite_float(value):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError(f"유효하지 않은 JSON 숫자: {value}")
        return number

    return json.loads(Path(path).read_text(), object_pairs_hook=unique_keys,
                      parse_constant=invalid_constant, parse_float=finite_float)


def _union(a: list, b: list) -> list:
    return a + [x for x in b if x not in a]


def _is_deny(key: str) -> bool:
    return key == "deny" or key.startswith("deny_")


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
    core_ids = (key in ("approval_requirements", "required_evidence")
                and core is not None and core.get("status") == "AVAILABLE")
    if relax is not None and not (isinstance(relax, dict) and
                                  (core_ids or key in ("data_movement_controls", "limits"))):
        raise ValueError(f"{key}: unsupported relax")
    if core is None or core.get("status") != "AVAILABLE":
        if relax is not None:
            raise ValueError(f"{key}: relax requires AVAILABLE Core setting")
        return {k: copy.deepcopy(v) for k, v in ent.items() if k != "floor"}
    if ent.get("status") != "AVAILABLE":
        # LOAD_FAILED는 그대로 드러낸다. NOT_CONFIGURED는 Core를 유지한다.
        return ent if ent.get("status") == "LOAD_FAILED" else core
    merged = dict(core)
    merged["source"] = "merged"
    merged["version"] = f'{core.get("version")}+{ent.get("version")}'
    merged["floor"] = bool(core.get("floor"))
    cv, ev = core.get("value"), ent.get("value")
    if core_ids:
        if core.get("floor") and (relax or {}).get("disable"):
            raise ValueError(f"{key}: cannot disable Core floor")
        merged["value"] = _merge_id_list(key, cv, ev, relax or {})
    elif key == "data_movement_controls":
        merged["value"] = merge_controls.movement(cv, ev, relax or {}, floor=bool(core.get("floor")))
    elif key == "limits":
        merged["value"] = merge_controls.limits(cv, ev, relax or {}, floor=bool(core.get("floor")))
    elif isinstance(cv, dict) and isinstance(ev, dict):
        merged["value"] = _merge_value(cv, ev, bool(core.get("floor")))
    elif core.get("floor"):
        merged["value"] = copy.deepcopy(cv)
    else:
        merged["value"] = copy.deepcopy(ev)
    return merged


def merge(core: dict[str, Any], enterprise: dict[str, Any] | None, *,
          schema: bool = False) -> dict[str, Any]:
    """{"policy": {...}} 두 개를 받아 결합한 {"policy": {...}}를 돌려준다.

    schema=True면 원본과 결과를 JSON Schema로도 검사한다 (등록·배포 시점, jsonschema 필요).
    """
    if schema:
        from .validation import validate
    else:
        def validate(document: Any, *, role: str) -> None:
            pass
    validate(core, role="core")
    cp = {k: v for k, v in core["policy"].items() if not k.startswith("_")}
    if enterprise is None:
        result = {"policy": copy.deepcopy(cp)}
        validate(result, role="effective")
        return result
    validate(enterprise, role="enterprise")
    ep = {k: v for k, v in enterprise["policy"].items() if not k.startswith("_")}
    # 오타 난 키를 조용히 무시하면 관리자는 설정됐다고 믿는다
    if unknown := set(ep) - set(cp) - set(META_KEYS):
        raise ValueError(f"모르는 설정 키 {sorted(unknown)}")
    out: dict[str, Any] = {k: cp.get(k) for k in META_KEYS}
    out["enterprise_version"] = ep.get("enterprise_version")
    for key in sorted((set(cp) | set(ep)) - set(META_KEYS)):
        out[key] = _merge_setting(key, cp.get(key), ep.get(key))
    result = {"policy": out}
    validate(result, role="effective")
    return result


def inspect_policy(core: dict[str, Any], enterprise: dict[str, Any] | None) -> dict[str, Any]:
    """Preflight report only: no persistence, activation, OPA or Audit dependency."""
    effective = merge(core, enterprise, schema=True)
    for key, setting in effective["policy"].items():
        if isinstance(setting, dict) and setting.get("status") == "LOAD_FAILED":
            raise ValueError(f"policy.{key}.status: LOAD_FAILED")
    encoded = json.dumps(effective, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False, allow_nan=False).encode("utf-8")

    def control(setting):
        return {k: v for k, v in (setting or {}).items()
                if k not in ("source", "version") and not k.startswith("_")}

    changes = []
    for key, after in effective["policy"].items():
        if key in META_KEYS:
            continue
        before = core["policy"].get(key)
        # source/version provenance alone does not constitute a control change.
        if control(before) != control(after):
            changes.append({"path": f"policy.{key}", "before": before, "after": after})
    warnings = []
    relax_requests = []
    for key, setting in (enterprise or {}).get("policy", {}).items():
        if isinstance(setting, dict) and "floor" in setting:
            warnings.append(f"policy.{key}.floor: Enterprise floor does not establish a Core floor")
        if isinstance(setting, dict) and setting.get("relax"):
            relax_requests.append({"path": f"policy.{key}", **copy.deepcopy(setting["relax"])})
    movement = effective["policy"].get("data_movement_controls", {})
    if movement.get("status") == "AVAILABLE" and movement["value"]["matrix"] == []:
        warnings.append("policy.data_movement_controls.value.matrix: empty movement controls")
    return {"valid": True, "bundle_version": effective["policy"]["bundle_version"],
            "enterprise_version": effective["policy"].get("enterprise_version"),
            "policy_data_hash": "sha256:" + hashlib.sha256(encoded).hexdigest(),
            "changes": changes, "relax_requests": relax_requests,
            "warnings": warnings, "effective_policy": effective}
