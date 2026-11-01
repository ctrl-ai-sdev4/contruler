"""PD → EN 직접 연결 (같은 프로세스). Orchestrator 없이 PD가 결과를 EN에 바로 넘긴다.

decide_for_enforcement()의 DecisionResult를 원본 Call(request_id·session_id·call_id)과 함께
Decision에 맞는 EN builder에 넣는다 (EN CTRLAI-61·65·69, enforcement/README.md "PD→EN 기본 연결").
  ALLOW / DENY → build_allow_deny_result()          {tool_call, decision, directive: CONTINUE | BLOCK}
  ESCALATE     → build_escalate_adapter_result()    {tool_call, decision_id, evaluation_id, decision,
                                                     directive: REQUEST_USER_DECISION, message}
  TRANSFORM    → build_transform_adapter_result()   {tool_call, decision_id, evaluation_id, decision,
                                                     directive: REQUEST_REVISION, transform}
ESCALATE·TRANSFORM은 EN→Adapter 응답(6필드)이다. 원본 Call을 바로 실행하지 않는다.
shortcut: 결정별 builder 선택을 PD가 한다. EN 형식(임시 3·6필드 공존, EN README)이 바뀌면 여기도 고쳐야 한다.
  EN에 입구 함수가 생기면 그 함수 하나로 바꾼다 (EN 담당자에게 제안 예정).
PD 평가 불가(PDDecisionError), ID 불일치·누락(DecisionLinkError)은 EN 예외 그대로 나간다.
예외를 ALLOW/DENY로 바꾸지 않으므로 호출자는 예외가 나면 Tool을 실행하지 않는다.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1] / "enforcement"))   # 폴더명 '-' 때문에 sys.path (conftest.py와 같은 방식)

from ctrlai_enforcement import (  # noqa: E402  (EN)
    build_allow_deny_result,
    build_escalate_adapter_result,
    build_transform_adapter_result,
)

from service import DecisionService, _ids  # noqa: E402

# 그 밖(PD error의 decision None 등)은 build_allow_deny_result가 EN 예외로 처리한다
BUILDERS = {"ESCALATE": build_escalate_adapter_result, "TRANSFORM": build_transform_adapter_result}


def decide_and_enforce(service: DecisionService, body: Any) -> dict[str, Any]:
    """D1 본문 → PD → EN. 반환: Decision별 EN 결과 (모듈 docstring)."""
    result = service.decide_for_enforcement(body)
    # 잘못된 본문도 KeyError가 아니라 EN DecisionLinkError로 나간다 (없는 ID는 None)
    ids = _ids(body)
    original_call = {k: ids[k] for k in ("request_id", "session_id", "call_id")}
    build = BUILDERS.get(result.get("decision"), build_allow_deny_result)
    return build(original_call=original_call, pd_response=result)
