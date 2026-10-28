"""테스트 공통 설정.

- `@pytest.mark.opa`: opa 바이너리가 없으면 건너뛴다 (파일 전체는 `pytestmark = pytest.mark.opa`).
- 다른 Guard 모듈 import 경로: execution-evaluation(`runtime.pei_d1`), enforcement(`ctrlai_enforcement`).
  폴더 이름에 '-'가 있어 패키지로 못 쓰므로 sys.path에 넣는다 (guard-app/paths.py와 같은 방식).
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

GUARD_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(GUARD_ROOT / "execution-evaluation" / "core"))
sys.path.append(str(GUARD_ROOT / "enforcement"))

_skip_opa = pytest.mark.skip(reason="opa not installed")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    if shutil.which("opa") is not None:
        return
    for item in items:
        if item.get_closest_marker("opa") is not None:
            item.add_marker(_skip_opa)
