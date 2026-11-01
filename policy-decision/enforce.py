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

반환은 {pd_result, en_result}. PD 평가는 한 번이다.
  en_result  Adapter 응답에 쓰는 EN 결과
  pd_result  이번 DecisionResult. 감사·기록용 서버 내부 값이다. Adapter·에이전트에 내보내지 않고,
             값으로 분기하거나 EV 평가 입력에 넣지 않는다 (계약 9.2)
실패는 예외로 나가고 ALLOW/DENY로 바꾸지 않는다. 호출자는 예외가 나면 Tool을 실행하지 않는다.
  DecisionUnavailable (EN PDDecisionError 상속)  PD가 Decision을 못 만듦 (ID가 빠진 입력 오류 포함). PD의 error.code·retryable을 담는다
  DecisionLinkError (EN)                          정상 Decision의 ID 누락·불일치, EN 입력 형식 오류
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

from service import DecisionService, _ids

EN_PATH = Path(__file__).resolve().parents[1] / "enforcement" / "ctrlai_enforcement.py"


def _load_en():
    """EN을 이 저장소의 파일 경로로 로드한다 (폴더가 패키지가 아니라서).

    같은 이름의 다른 사본이 이미 로드돼 있으면 조용히 재사용하지 않고 거부한다.
    """
    mod = sys.modules.get("ctrlai_enforcement")
    if mod is None:
        spec = importlib.util.spec_from_file_location("ctrlai_enforcement", EN_PATH)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["ctrlai_enforcement"] = mod
        try:
            spec.loader.exec_module(mod)
        except BaseException:
            del sys.modules["ctrlai_enforcement"]
            raise
    elif Path(mod.__file__).resolve() != EN_PATH:
        raise ImportError(f"다른 ctrlai_enforcement가 이미 로드됨: {mod.__file__} (기대: {EN_PATH})")
    return mod


_en = _load_en()
PDDecisionError = _en.PDDecisionError
build_allow_deny_result = _en.build_allow_deny_result

# 그 밖(PD error의 decision None 등)은 build_allow_deny_result가 EN 예외로 처리한다
BUILDERS = {"ESCALATE": _en.build_escalate_adapter_result, "TRANSFORM": _en.build_transform_adapter_result}


class DecisionUnavailable(PDDecisionError):
    """PD가 Decision을 만들지 못함 (decision: null, 계약 6절). 정상 DENY가 아니다.

    code·retryable·ID는 이번 PD 결과의 값 그대로다. 없으면 None이고 만들어 넣지 않는다
    (retryable None = 미제공, False와 다름). 이전 성공 결과로 채우지 않는다.
    pd_result의 error.message는 내부 예외 문자열일 수 있다. 외부 응답에는 code·retryable만 쓴다.
    """

    def __init__(self, pd_result: dict[str, Any]):
        error = pd_result.get("error") or {}      # PD는 decision None이면 항상 error를 넣는다 (계약 6.2)
        self.pd_result = pd_result
        self.code = error.get("code")
        self.retryable = error.get("retryable")
        self.request_id = pd_result.get("request_id")
        self.evaluation_id = pd_result.get("evaluation_id")
        self.decision_id = pd_result.get("decision_id")
        super().__init__(f"PD could not produce a policy decision ({self.code})")


def decide_and_enforce(service: DecisionService, body: Any) -> dict[str, Any]:
    """D1 본문 → PD → EN. 반환: {"pd_result": 이번 DecisionResult, "en_result": 그것으로 만든 EN 결과}.

    pd_result는 이번 평가 결과다 (같은 evaluation_id 재시도면 그때 저장한 결과, 계약 7.3).
    (session_id, call_id)의 최근 결과를 찾아 붙이지 않는다. 둘 다 호출자 사본이라 고쳐도 PD 기록은 그대로다.
    """
    result = service.decide_for_enforcement(body)
    if result.get("decision") is None:
        # EN보다 먼저 본다. EN은 ID 검사를 먼저 해서, ID가 빠진 입력 오류의 원래 code를 버린다.
        # 실패는 실행 허가가 아니고 ID는 같은 본문에서 읽으므로 EN 연결 검사를 건너뛰어도 된다
        raise DecisionUnavailable(result)
    # 잘못된 본문도 KeyError가 아니라 EN DecisionLinkError로 나간다 (없는 ID는 None)
    ids = _ids(body)
    original_call = {k: ids[k] for k in ("request_id", "session_id", "call_id")}
    build = BUILDERS.get(result["decision"], build_allow_deny_result)
    return {"pd_result": result, "en_result": build(original_call=original_call, pd_response=result)}
