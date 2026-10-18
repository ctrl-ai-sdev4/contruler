"""EN 담당 구현 전 임시 stub.

guard-app 연결 테스트용이다. 실제 통제 로직은 없다.
"""

from __future__ import annotations

from typing import Any


def enforce(result: dict[str, Any]) -> dict[str, Any]:
    """받은 DecisionResult를 감싸서 그대로 돌려준다. 실행 허용·차단 판단은 하지 않는다."""
    return {"decision_result": result}
