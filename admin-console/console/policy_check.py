"""정책 초안 검증. PD가 등록·배포 때 쓰는 검사(adapter.config.load + inspect_policy)를 그대로 부른다.

검사 규칙을 Console에 복사하지 않는다 (두 벌이 되면 어긋남). PD와 이어지는 곳은 이 파일 하나다.
PD 패키지 이름 `adapter`는 저장소 루트의 Hermes adapter/와 겹쳐서, 파일 경로로 `pd_adapter`라는 이름을 붙여 불러온다.
"""

from __future__ import annotations

import copy
import importlib
import importlib.util
import sys
import tempfile
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import Any

PD_ROOT = Path(__file__).resolve().parents[2] / "policy-decision"
CORE = PD_ROOT / "data" / "core-0.1.0.json"
MAX_BYTES = 256 * 1024   # 지금 기업 설정은 1KB 남짓. 큰 파일로 서버를 붙잡지 못하게


class PolicyError(ValueError):
    """초안을 저장하지 않는 이유. 메시지는 화면에 그대로 보인다."""


@cache
def _pd_config() -> ModuleType:
    adapter = PD_ROOT / "adapter"
    spec = importlib.util.spec_from_file_location("pd_adapter", adapter / "__init__.py",
                                                  submodule_search_locations=[str(adapter)])
    package = importlib.util.module_from_spec(spec)
    sys.modules["pd_adapter"] = package   # 상대 import(from . import merge_controls)가 이 이름으로 찾는다
    spec.loader.exec_module(package)
    return importlib.import_module("pd_adapter.config")


@cache
def _core_file() -> dict[str, Any]:
    return _pd_config().load(CORE)   # Core는 배포 때만 바뀌고, 배포하면 서버가 다시 켜진다


def core() -> dict[str, Any]:
    """Core 설정. 파일은 한 번만 읽고, 받는 쪽이 바꿔도 캐시가 오염되지 않게 복사본을 준다."""
    return copy.deepcopy(_core_file())


def check(raw: bytes, *, enterprise_version: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """올린 파일을 검사해 (저장할 설정, 검사 보고서)를 돌려준다. 통과하지 못하면 PolicyError.

    enterprise_version은 Console이 정한 이름으로 덮어쓴다 (사용자가 고르면 이름이 겹칠 수 있음).
    """
    if len(raw) > MAX_BYTES:
        raise PolicyError(f"파일이 너무 큽니다 (최대 {MAX_BYTES // 1024}KB)")
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        raise PolicyError("UTF-8 JSON 파일이 아닙니다") from None
    pd = _pd_config()
    # PD load는 경로를 받는다: 중복 키·NaN 거부를 그대로 쓰려고 임시 파일에 한 번 쓴다
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "enterprise.json"
        path.write_bytes(raw)
        try:
            config = pd.load(path)
        except ValueError as exc:   # JSONDecodeError 포함
            raise PolicyError(str(exc)) from None
    if not isinstance(config, dict) or not isinstance(config.get("policy"), dict):
        raise PolicyError('{"policy": {...}} 모양의 JSON 객체여야 합니다')
    config["policy"]["enterprise_version"] = enterprise_version
    try:
        report = pd.inspect_policy(core(), config)
    except ValueError as exc:   # 스키마 위반(PolicyValidationError)·결합 규칙 위반 모두 ValueError
        raise PolicyError(str(exc)) from None
    _check_floor(config)
    report.pop("effective_policy", None)
    return config, report


def _check_floor(config: dict[str, Any]) -> None:
    """Core가 잠근(floor) 설정의 Core 칸을 다른 값으로 적으면 막는다. PD는 그 값을 알리지 않고 버린다 (PD ADR-065).
    Core 값 그대로이거나 Core에 없는 칸을 더하는 건 둔다."""
    from console import labels   # labels가 이 모듈의 경로를 쓴다
    for key, base in core()["policy"].items():
        if not (isinstance(base, dict) and base.get("floor")):
            continue
        want, have = (config["policy"].get(key) or {}).get("value"), base.get("value")
        if not isinstance(want, dict) or not isinstance(have, dict):
            continue
        if any(k in want and want[k] != v for k, v in have.items() if not k.startswith("_")):
            raise PolicyError(f"'{labels.SETTING.get(key, key)}'은(는) 기본 정책이 잠근 항목이라 바꿀 수 없어요. "
                              "이 설정을 지우고 올려 주세요")


def effective(config: dict[str, Any]) -> dict[str, Any]:
    """Core와 합친 실제 적용 설정 (DE가 쓰는 값). 저장된 설정은 이미 검사를 통과했다."""
    return _pd_config().merge(core(), config)["policy"]
