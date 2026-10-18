# guard-app (Guard Orchestrator)

Guard 내부의 세 모듈(Execution Evaluation → Policy Decision → Enforcement)을 **같은 프로세스 안에서 함수 호출로** 순서대로 부르는 통합 계층입니다.

> **상태 (2026-10-18):** 1차 구현. 실행 전 평가(`before_call`)까지 동작합니다. 실행 후 반영, 세션 lock, 실패 시 차단(fail-closed), Adapter용 HTTP 입구는 아직 없습니다 (아래 "아직 없는 것").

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

(Tool 실행 후)  Evaluator.absorb_result(result, execution)  → Runtime State 갱신
```

- 세션마다 `Evaluator`를 하나 둡니다. 같은 `session_id`의 호출은 같은 trajectory로 이어집니다.
- `before_call()` 뒤 호출은 **열린 채로** 남습니다. Evaluator는 세션당 열린 호출을 하나만 허용하므로, 다음 호출 전에 반드시 닫아야 합니다. 지금은 호출자가 `pipeline.session(session_id).absorb_result(...)`로 닫습니다 (after_call 추가 예정).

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
out["decision_result"]["decision"]          # ALLOW / DENY / ESCALATE / TRANSFORM, 또는 None(+ error)

# Tool을 실행했으면 EXECUTED, 막았으면 NOT_EXECUTED로 닫는다
pipeline.session("session-1").absorb_result(execution="NOT_EXECUTED")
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
    └── test_pipeline.py  ID 발급, 세션별 Evaluator, 시나리오 trajectory 반영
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
| `after_call()`: 실행 결과 반영, 차단 시 바로 `NOT_EXECUTED`로 닫기 | 5 | 지금은 호출자가 `session()`으로 닫음 |
| 실패 시 차단 (PD 예외, `decision: null`, EN 오류) | 5 | 지금은 예외가 나면 호출이 열린 채 남아 같은 세션이 막힐 수 있음 |
| 세션 lock (같은 세션 요청 직렬화) | 5 | 범위 논의 중 |
| Adapter용 HTTP 입구 (`app.py`) | 6 | Adapter와 형식 합의 후 |
| 실제 EN 로직 | 4 | EN 담당 |
| Profile·subject 실제 값 | — | 지금은 profile 임시값, subject 없음 (조직 경계는 알 수 없음으로 평가) |

Adapter 요청을 그대로 넣으면 EV에서 막히는 곳도 있습니다 (EV 담당 확인 필요): `data_source: "LIVE"`는 EV가 받지 않고, 내장 Tool(`terminal` 등)은 메타데이터에 없으며, Evaluator 하나는 MCP 서버 하나의 카탈로그만 다룹니다.

## 관련 Jira

- CTRLAI-117: Guard Orchestrator 1차 구현 (이 폴더)
- CTRLAI-81: Decision Engine 호출 인터페이스 (1차: 함수 호출)
- CTRLAI-116: Orchestrator ↔ PD HTTP 확장 (2차)
- CTRLAI-25: Guard 내부 모듈 연결 및 통합
