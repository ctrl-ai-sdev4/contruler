"""Guard 내부 모듈 경로 설정. 경로는 이 파일 한 곳에서만 정한다.

폴더 이름에 하이픈이 있어 패키지 import가 안 되므로, 각 모듈 폴더를 sys.path에 넣고
최상위 이름으로 import한다 (EV: evaluation, runtime ... / PD: service, engine ... / EN: enforcer).
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

MODULE_DIRS = (
    ROOT / "execution-evaluation" / "core",
    ROOT / "policy-decision",
    ROOT / "enforcement",
)

for _path in MODULE_DIRS:
    if str(_path) not in sys.path:
        sys.path.append(str(_path))
