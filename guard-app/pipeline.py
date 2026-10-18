"""Guard Orchestrator. EV → PD → EN을 같은 프로세스 함수 호출로 순서대로 부른다.

EV · PD · EN은 서로를 부르지 않는다. 순서, ID 발급, D1Context 구성은 여기서만 한다.
PD 결과는 EN에만 넘긴다. EV에는 주지 않는다 (팀 합의: Decision은 EN에만).

1차 범위(CTRLAI-117): before_call()까지. 실행 후 반영(after_call), 세션 lock,
실패 시 차단(fail-closed)은 다음 단계다. 그때까지 열린 호출은 호출자가 session()으로 닫는다.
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

    def session(self, session_id: str) -> Evaluator:
        """세션의 Evaluator. 없으면 새 trajectory로 시작한다."""
        evaluator = self._sessions.get(session_id)
        if evaluator is None:
            evaluator = Evaluator(self._tools, server=self._server, boundary=self._boundary)
            evaluator.begin(data_source=self._data_source)
            self._sessions[session_id] = evaluator
        return evaluator

    def before_call(self, session_id: str, call_id: str, tool: str,
                    arguments: dict[str, Any]) -> dict[str, Any]:
        """실행 전 평가. 호출은 열린 채로 남는다 (실행 결과가 오면 absorb_result로 닫음)."""
        evaluation = self.session(session_id).evaluate_call(tool, arguments, server=self._server)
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
