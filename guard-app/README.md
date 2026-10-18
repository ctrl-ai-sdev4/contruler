# guard-app (Guard Orchestrator)

Guard 내부의 세 모듈(Execution Evaluation → Policy Decision → Enforcement)을 **같은 프로세스 안에서 함수 호출로** 순서대로 부르는 통합 계층입니다.

> **상태 (2026-10-19):** 1차 구현. 실행 전 평가(`before_call`), 실행 후 반영(`after_call`), 단계별 실패 처리, 세션 lock까지 동작합니다. PD `decision: null` 처리와 Adapter용 HTTP 입구는 아직 없습니다 (아래 "아직 없는 것").

## 왜 Orchestrator인가

- EV · PD · EN은 **서로를 직접 부르지 않습니다.** 순서, ID 발급, 입력 구성은 Orchestrator가 맡습니다.
- PD의 결과(DecisionResult)는 Orchestrator를 거쳐 **EN에만** 전달됩니다. EV는 Decision을 받지 않습니다 (팀 합의).
- 각 모듈은 자기 폴더와 담당을 그대로 유지합니다. 이 폴더는 연결만 하며, 평가·판단·통제 로직을 넣지 않습니다.
- 나중에 PD를 HTTP 서버로 분리해도(CTRLAI-116) Orchestrator의 PD 호출 부분만 바뀝니다.

## 흐름

```text
GuardPipeline.before_call(session_id, call_id, tool, arguments)
  ① EV  Evaluator.evaluate_call(tool, arguments)          → 평가 결과 (fields[])
  ② --  request_id · evaluation_id 발급, D1Context 구성
  ③ EV  to_d1(fields, D1Context)                          → PEI v1.1
  ④ PD  DecisionService.decide_for_enforcement(body)      → DecisionResult
  ⑤ EN  enforce(DecisionResult)                           → 반환값

GuardPipeline.after_call(session_id, call_id, result=..., execution=...)   (Tool 실행 후)
  ⑥ EV  Evaluator.absorb_result(result, execution)        → Runtime State 갱신
```

- 세션마다 `Evaluator`를 하나 둡니다. 같은 `session_id`의 호출은 같은 trajectory로 이어집니다.
- `before_call()` 뒤 호출은 **열린 채로** 남습니다. 세션당 열린 호출은 하나이므로, 다음 호출 전에 `after_call()`로 같은 `call_id`를 닫아야 합니다. 다른 `call_id`로 닫으려 하면 `ValueError`, 열린 호출이 없으면 `RuntimeError`입니다.
- 지금 열린 `call_id`는 `pipeline.open_call(session_id)`로 볼 수 있습니다.
- 같은 세션의 `before_call`·`after_call`은 세션 lock으로 하나씩 처리합니다. 다른 세션끼리는 막지 않습니다.
- 세션 상태(Evaluator, 열린 호출)는 **프로세스 메모리에만** 있습니다. 재시작하면 사라집니다.

## 식별자 (임시 규칙)

| ID | 지금 | 비고 |
|---|---|---|
| `session_id`, `call_id` | 호출자가 넘긴 값을 그대로 씀 | Adapter는 Hermes Hook의 `session_id`, `tool_call_id`를 보존해서 보낼 예정 |
| `request_id`, `evaluation_id` | `before_call`마다 Orchestrator가 uuid로 새로 발급 | **발급 규칙은 아직 정하지 않음** |

정해지지 않은 것 (Adapter · EV와 합의 필요):

- Adapter가 보내는 `request_id`와 D1 `request_id`의 관계. 지금은 이어지지 않아 요청 하나를 끝까지 추적할 수 없습니다.
- 재시도 시 `evaluation_id` 재사용. 계약(Decision API 계약 3.2)은 "재시도는 같은 `evaluation_id`"인데, 지금은 닫힌 호출을 다시 보내면 새 `evaluation_id`로 다시 평가합니다.
- 세션 인증. 계약(9.2)은 인증된 세션과 1:1 유지를 요구하지만 인증 방식은 미정입니다.

## 실패 처리

`before_call()`은 예외를 밖으로 던지지 않고 `guard_failure`를 돌려줍니다. **받은 호출자는 Tool을 실행하지 않습니다.** Decision이 아니므로 `decision_result`는 `None`입니다 (Orchestrator는 Decision을 만들지 않습니다).

```python
{"decision_result": None, "guard_failure": {"stage": "DECISION", "error_type": "TimeoutError"}}
```

| stage | 언제 | 열린 호출 |
|---|---|---|
| `EVALUATION` | EV 평가 실패, 또는 앞 호출이 아직 안 닫힘 | 새로 열지 않음 (앞 호출은 그대로) |
| `EVALUATION` | EV 평가 뒤 `to_d1` 변환 실패 | `NOT_EXECUTED`로 닫음 |
| `DECISION` | PD 호출 중 예외 | `NOT_EXECUTED`로 닫음 |
| `ENFORCEMENT` | EN 호출 중 예외 | `NOT_EXECUTED`로 닫음 |

- 예외 메시지는 담지 않습니다 (요청 인자 원문이 섞일 수 있음). 예외 타입 이름만 담습니다.
- 닫힌 시도도 trajectory에 남습니다 (EV `absorb_result(execution="NOT_EXECUTED")`). 실패한 뒤에도 같은 세션의 다음 호출은 평가됩니다.
- PD가 예외 없이 `decision: null` + `error`를 돌려준 경우는 **그대로 EN에 넘깁니다.** 이때 차단할지는 EN이 정합니다 (CTRLAI-103에서 합의).

## 사용 예

```python
import paths  # EV · PD · EN 경로 설정 (가장 먼저 import)

from evaluation import load_metadata
from pipeline import GuardPipeline
from reach.authorization import Boundary
from service import DecisionService, Settings

tools = load_metadata(paths.ROOT / "execution-evaluation/examples/metadata/google_workspace_tools.json")
pipeline = GuardPipeline(
    tools,
    server="google_workspace",
    boundary=Boundary(capability={"action": ["DISCOVER", "READ"]}),
    decision_service=DecisionService(Settings()),
)

out = pipeline.before_call("session-1", "call-1", "search_gmail_messages", {"query": "invoice"})
if "guard_failure" in out:                  # Guard 실패: 실행하지 않음. 호출은 이미 닫힘
    ...
out["decision_result"]["decision"]          # ALLOW / DENY / ESCALATE / TRANSFORM, 또는 None(+ error)

# Tool을 실행했으면 EXECUTED, 막았으면 NOT_EXECUTED로 닫는다
pipeline.after_call("session-1", "call-1", execution="NOT_EXECUTED")
```

| 생성자 인자 | 기본값 | 설명 |
|---|---|---|
| `tools`, `server` | (필수) | EV가 분류할 Tool 메타데이터와 MCP 서버 이름 |
| `boundary` | (필수) | C_base. EV `reach.authorization.Boundary` |
| `decision_service` | (필수) | PD `DecisionService`. 프로세스에 하나를 두고 공유 (세션 기록을 PD가 보관) |
| `enforce` | `enforcer.enforce` | EN 함수. 테스트에서 바꿔 끼울 수 있음 |
| `profile` | `("unregistered", "0")` | `D1Context`의 `profile_id`·`profile_version`. Profile 서버 연동 전 임시값 |
| `data_source` | `"SYNTHETIC"` | EV 세션의 데이터 출처 |

## 폴더 구조

```text
guard-app/
├── paths.py              EV · PD · EN 폴더를 sys.path에 추가 (경로 설정은 이 파일에서만)
├── pipeline.py           GuardPipeline
├── pytest.ini
└── tests/
    ├── test_smoke.py     호출 1개가 EV → PD → EN으로 끝까지 가는지
    └── test_pipeline.py  ID 발급, 세션별 Evaluator, trajectory 반영, after_call, 실패 처리
```

관련 코드 위치:

- EV: `execution-evaluation/core/evaluation.py` (`Evaluator`), `execution-evaluation/core/runtime/pei_d1.py` (`to_d1`, `D1Context`)
- PD: `policy-decision/service.py` (`DecisionService.decide_for_enforcement`). 데이터 계약은 `policy-decision/docs/contract/Decision_API_계약_v0.1.md`
- EN: `enforcement/enforcer.py` (`enforce`). **EN 담당 구현 전 임시 stub**이며, 받은 결과를 감싸서 그대로 돌려줍니다

## import 규칙

폴더 이름에 하이픈이 있어 패키지 import가 되지 않습니다. `paths.py`가 각 모듈 폴더를 `sys.path`에 넣고, 최상위 이름으로 import합니다.

| 모듈 | 폴더 | import 이름 |
|---|---|---|
| EV | `execution-evaluation/core` | `evaluation`, `runtime`, `reach`, … |
| PD | `policy-decision` | `service`, `engine`, `adapter`, … |
| EN | `enforcement` | `enforcer` |

- EV에 이미 `enforcement`, `policy` 패키지가 있습니다. **EN 쪽 최상위 이름으로 `enforcement`를 쓰지 않습니다** (그래서 `enforcer`).
- 경로 설정을 다른 파일에 추가하지 않습니다. 필요하면 `paths.py`의 `MODULE_DIRS`를 고칩니다.

## 테스트

```bash
# 저장소 루트에서
python -m pytest guard-app -v
python -m pytest guard-app/tests/test_smoke.py -s   # 실제 decision 값 출력
```

- `opa` CLI가 필요합니다. 없으면 테스트가 skip됩니다 (PD 테스트와 같은 방식).
- 예상: `gmail_protected_egress` 시나리오의 첫 호출(`search_gmail_messages`)은 ALLOW, 시나리오를 이어서 돌리면 마지막 `send_gmail_message`는 ESCALATE (TRJ-010).

## 아직 없는 것

| 항목 | 단계 | 비고 |
|---|---|---|
| PD `decision: null` 시 차단, EN이 차단하면 바로 `NOT_EXECUTED`로 닫기 | 5 | EN 반환 형식 합의 필요 (CTRLAI-103). 지금은 호출자가 `after_call`로 닫음 |
| 열린 호출 timeout (Adapter가 `after_call`을 안 보낼 때) | 5 | 지금은 세션이 다음 호출을 못 받음 |
| 세션 lock 범위 확대 (`before_call` ~ `after_call` 전체) | 5 | 지금은 메서드 단위. 여러 프로세스면 별도 lock 필요 |
| `request_id` · `evaluation_id` 규칙, 재시도 처리 | 5 | 위 "식별자" 참고 |
| 세션 상태 영속화 · 재시작 복원 | — | DynamoDB Repository(CTRLAI-27)와 연결. EV 상태 직렬화는 EV 담당 확인 |
| Adapter용 HTTP 입구 (`app.py`) | 6 | Adapter와 형식 합의 후 |
| 실제 EN 로직 | 4 | EN 담당 |
| Profile·subject 실제 값 | — | 지금은 profile 임시값, subject 없음 (조직 경계는 알 수 없음으로 평가) |

Adapter 요청을 그대로 넣으면 EV에서 막히는 곳도 있습니다 (EV 담당 확인 필요): `data_source: "LIVE"`는 EV가 받지 않고, 내장 Tool(`terminal` 등)은 메타데이터에 없으며, Evaluator 하나는 MCP 서버 하나의 카탈로그만 다룹니다.

## 관련 Jira

- CTRLAI-117: Guard Orchestrator 1차 구현 (이 폴더)
- CTRLAI-81: Decision Engine 호출 인터페이스 (1차: 함수 호출)
- CTRLAI-116: Orchestrator ↔ PD HTTP 확장 (2차)
- CTRLAI-25: Guard 내부 모듈 연결 및 통합
- CTRLAI-103: fail_closed DENY 처리 Enforcement 담당자 검토
