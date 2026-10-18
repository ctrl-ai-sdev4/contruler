"""Guard Orchestrator. EV → PD → EN을 같은 프로세스 함수 호출로 순서대로 부른다.

EV · PD · EN은 서로를 부르지 않는다. 순서, ID 발급, D1Context 구성은 여기서만 한다.
PD 결과는 EN에만 넘긴다. EV에는 주지 않는다 (팀 합의: Decision은 EN에만).

before_call()로 호출을 열고 after_call()로 닫는다. 세션마다 열린 호출은 하나다.
실패 시 차단(fail-closed), 세션 lock은 다음 단계다.
"""

from __future__ import annotations

import uuid
from typing import Any, Callable, Sequence

import paths  # noqa: F401  (EV · PD · EN 경로 설정)

from enforcer import enforce as default_enforce        # EN
from evaluation import Evaluator                       # EV
from reach.authorization import Boundary               # EV
from runtime.pei_d1 import D1Context, to_d1            # EV
from service import DecisionService                    # PD

# Profile 서버 연동 전 임시값 (D1Context는 빈 값을 받지 않는다)
UNREGISTERED_PROFILE = ("unregistered", "0")


class GuardPipeline:
    def __init__(self, tools: Sequence[dict], *, server: str | None, boundary: Boundary,
                 decision_service: DecisionService,
                 enforce: Callable[[dict[str, Any]], dict[str, Any]] = default_enforce,
                 profile: tuple[str, str] = UNREGISTERED_PROFILE,
                 data_source: str = "SYNTHETIC"):
        self._tools = list(tools)
        self._server = server
        self._boundary = boundary
        self._decision_service = decision_service
        self._enforce = enforce
        self._profile = profile
        self._data_source = data_source
        self._sessions: dict[str, Evaluator] = {}
        self._open_calls: dict[str, str] = {}             # session_id → 열린 call_id

    def session(self, session_id: str) -> Evaluator:
        """세션의 Evaluator. 없으면 새 trajectory로 시작한다."""
        evaluator = self._sessions.get(session_id)
        if evaluator is None:
            evaluator = Evaluator(self._tools, server=self._server, boundary=self._boundary)
            evaluator.begin(data_source=self._data_source)
            self._sessions[session_id] = evaluator
        return evaluator

    def open_call(self, session_id: str) -> str | None:
        """세션에서 아직 after_call()로 닫지 않은 call_id."""
        return self._open_calls.get(session_id)

    def before_call(self, session_id: str, call_id: str, tool: str,
                    arguments: dict[str, Any]) -> dict[str, Any]:
        """실행 전 평가. 호출은 열린 채로 남는다 (after_call로 닫음)."""
        evaluation = self.session(session_id).evaluate_call(tool, arguments, server=self._server)
        self._open_calls[session_id] = call_id
        profile_id, profile_version = self._profile
        context = D1Context(
            request_id=f"req-{uuid.uuid4().hex}", evaluation_id=f"eval-{uuid.uuid4().hex}",
            session_id=session_id, call_id=call_id,
            mcp_server_id=evaluation["server"], tool_name=evaluation["tool"],
            profile_id=profile_id, profile_version=profile_version,
        )
        body = to_d1(evaluation["policy_evaluation_input"]["fields"], context)
        result = self._decision_service.decide_for_enforcement(body)
        return self._enforce(result)

    def after_call(self, session_id: str, call_id: str, *, result: Any = None,
                   execution: str | None = None) -> dict[str, Any]:
        """실행 후 반영. before_call로 연 같은 call_id만 닫는다.

        execution: EXECUTED / NOT_EXECUTED / EXECUTION_UNKNOWN (EV absorb_result 그대로).
        """
        open_id = self._open_calls.get(session_id)
        if open_id is None:
            raise RuntimeError(f"session {session_id!r} has no open call")
        if open_id != call_id:
            raise ValueError(f"call {call_id!r} is not the open call {open_id!r}")
        return self._close(session_id, self._sessions[session_id], result=result, execution=execution)

    # ---------- 내부 ----------

    def _close(self, session_id: str, evaluator: Evaluator, *, result: Any,
               execution: str | None) -> dict[str, Any]:
        del self._open_calls[session_id]
        return evaluator.absorb_result(result=result, execution=execution)
