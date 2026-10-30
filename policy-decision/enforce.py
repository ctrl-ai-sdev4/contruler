"""PD → EN 직접 연결 (같은 프로세스). Orchestrator 없이 PD가 결과를 EN에 바로 넘긴다.

decide_for_enforcement()의 DecisionResult를 원본 Call(request_id·session_id·call_id)과 함께
EN build_allow_deny_result()에 넣는다. ALLOW는 CONTINUE, DENY는 BLOCK.
ESCALATE·TRANSFORM(UnsupportedEnforcementDecision), PD 평가 불가(PDDecisionError), ID 불일치
(DecisionLinkError)는 EN 예외 그대로 나간다. 예외를 ALLOW/DENY로 바꾸지 않으므로
호출자는 예외가 나면 Tool을 실행하지 않는다.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1] / "enforcement"))   # 폴더명 '-' 때문에 sys.path (conftest.py와 같은 방식)

from ctrlai_enforcement import build_allow_deny_result  # noqa: E402  (EN)

from service import DecisionService  # noqa: E402


def decide_and_enforce(service: DecisionService, body: dict[str, Any]) -> dict[str, Any]:
    """D1 본문 → PD → EN. 반환: {tool_call, decision, directive}."""
    result = service.decide_for_enforcement(body)
    pei = body["policy_evaluation_input"]
    original_call = {"request_id": body["request_id"],
                     "session_id": pei["session_id"], "call_id": pei["call_id"]}
    return build_allow_deny_result(original_call=original_call, pd_response=result)
