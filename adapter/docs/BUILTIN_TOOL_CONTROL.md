# Hermes 내장 Tool 통제 (guard_control, 2026-11-12)

Hermes 내장 Tool(`read_file`, `write_file`, `terminal`, `web_search` 등)을 MCP Tool과 같은 guard loop로 통제합니다. 모델이 내장 Tool을 고르면 Adapter가 실행 전에 Contruler(ARSF)로 보내고, 검증된 ALLOW/CONTINUE일 때만 원래 Handler를 한 번 실행합니다. 그 결과는 원래 호출 ID·평가 ID로 정산되어 같은 세션의 다음 평가(MCP 호출 포함)에 이어집니다.

이 문서는 설정, 식별 규칙, 호출 경로, M3 시험 overlay와의 차이, 시험을 다룹니다.

## 1. 설정

`ctrlai_execution_mode: guard_control`과 guard loop(`ctrlai_result_token`)가 켜져 있어야 합니다. 그 위에 다음을 더합니다.

| Plugin 설정 | 값 | 기본 |
| --- | --- | --- |
| `ctrlai_builtin_agent_id` | SPS에 등록된 Hermes 내장 Tool 출처(`HERMES_BUILTIN`)의 agent id. 공백 없는 인쇄 가능 ASCII, 1..128자 | 없음 = 내장 Tool은 이전처럼 전송 없이 차단 |
| `ctrlai_builtin_tools` | 선택. 통제할 내장 Tool 이름 목록(1..512개, 중복·`mcp__` 이름 불가). 단계적 적용용 | 없음 = Adapter가 식별할 수 있는 모든 내장 Tool |

- `ctrlai_builtin_tools`만 있거나, 값이 잘못됐거나, result token이 없으면 router 생성이 거부됩니다. 이때 Adapter는 모든 Tool을 막는 콜백을 유지합니다(fail closed).
- 목록을 주면 목록 밖 내장 Tool은 전송 없이 차단됩니다. 목록은 제품 고정 목록이 아니라 운영자가 고르는 범위입니다.

### `agent_id`는 어디서 오는가

- 값은 **Contruler 운영자**가 알려 줍니다. 팀원 PC에서 만들거나 고르는 값이 아닙니다.
- 이 값은 SPS(RDS)의 `HERMES_BUILTIN` 출처 agent id입니다. Contruler 서버의 `ARSF_BUILTIN_AGENT_ID`와 **같은 값**이어야 합니다. 다르면 EV가 SPS를 부르지 않고 FAILED로 처리하므로 Tool은 실행되지 않습니다(서버에 값이 없으면 `UNSUPPORTED_TOOL_ORIGIN`).
- M3 시험 배포에서 쓴 값은 `hermes-local-agent`입니다. 배포 서버의 현재 값은 운영자 확인 대상입니다.
- 한 세션에서 내장 Tool과 MCP를 섞어 쓰려면 서버에 `ARSF_MULTI_SOURCE_SESSIONS=on`이 필요합니다(EV `docs/MULTI_SOURCE_SESSIONS.md`).

팀원 Hermes `config.yaml` 예시(토큰은 운영자에게 받은 값, 여기에는 적지 않음):

```yaml
plugins:
  ctrlai_adapter:
    ctrlai_execution_mode: guard_control
    ctrlai_arsf_url: <운영자가 알려 준 Contruler URL>
    ctrlai_control_token: <운영자에게 받은 값>
    ctrlai_result_token: <운영자에게 받은 값>
    ctrlai_builtin_agent_id: <운영자가 알려 준 HERMES_BUILTIN agent id>
    # ctrlai_builtin_tools: [read_file]      # 선택: 처음에는 한두 개만 통제할 때
```

## 2. 출처 식별 규칙

출처는 **Registry 이름과 Registry entry로만** 정합니다. 모델이 보낸 인자(`origin`, `mcp_server_id`, `agent_id`, `tool_name` 같은 키)는 PRE의 `arguments`로만 전달되고 출처를 바꾸지 못합니다.

| Tool | PRE의 `tool` | 식별 |
| --- | --- | --- |
| 내장 | `{"origin":"built_in","tool_name":<이름>,"agent_id":<설정값>}` | `hermes_registry.observe_builtin_identity` |
| MCP | `{"origin":"mcp","mcp_server_id":<서버>,"tool_name":<원래 이름>}` (변경 없음) | `observe_registered_mcp_identity` |

같은 이름(`read_file`과 `mcp__srv__read_file`)은 Registry 이름이 다르므로 섞이지 않습니다. EV는 프로필을 `(출처, Tool 이름)`으로 찾습니다.

내장 Tool로 인정하는 조건(`hermes_registry._builtin_reference_of`). 하나라도 어긋나면 PRE를 보내지 않고 차단합니다.

1. 이름이 `[A-Za-z0-9][A-Za-z0-9_.-]{0,127}`이고 `mcp__`로 시작하지 않음
2. agent-runtime Tool이 아님: Hermes가 Registry Handler가 아니라 agent loop나 provider 객체로 실행하는 Tool(`todo_list`, `memory`, `clarify`, `delegate_task`, `session_search` 등 `AGENT_RUNTIME_TOOL_NAMES`). 적재된 Hermes 표(`INLINE_TOOL_EXECUTORS`, `_AGENT_LOOP_TOOLS`, `AGENT_RUNTIME_POST_HOOK_TOOL_NAMES`)는 import 없이 읽어 이름을 더하기만 함
3. 이 Registry의 `ToolEntry`이고 이름이 같으며, 동기(sync)이고, toolset이 비어 있지 않고 `mcp-`로 시작하지 않음
4. Handler(또는 이 Adapter의 probe 안 원본)가 일반 함수(lambda 포함)
5. 그 함수를 정의한 모듈이 적재된 `tools.*` 모듈(`tools.registry` 제외)이고, 함수 globals가 그 모듈 namespace, 모듈의 `registry`가 같은 Registry 객체, 모듈 파일이 `tools/registry.py`와 같은 Hermes `tools/` 디렉터리 아래
6. `terminal`, `read_file`은 추가로 정해진 모듈 함수(`tools.terminal_tool._handle_terminal`, `tools.file_tools._handle_read_file`)
7. **처음 확인한 Handler를 (scope, 이름)에 고정**합니다. 나중에 다른 함수로 바뀌면 `handler_changed`로 거부합니다. Plugin unload가 고정을 지웁니다

Plugin이 등록한 Tool, 다른 디렉터리의 모듈, 바뀐 Handler는 내장 Tool이 아니므로 전송 없이 차단됩니다.

## 3. 호출 경로 (Hermes d923a5eb)

### 3.1 공통 앞부분

1. 모델이 Tool을 고름 → `agent/tool_executor._dispatch_authorized_once` → `_pre_tool_block` → `hermes_cli.plugins._dispatch_pre_tool_call_hooks`(`pre_tool_call`)
2. Adapter `guard_control.make_control_router`의 `control_router`
   - 매 Hook마다 `guard_registered_mcp_entries()`, 그리고 내장 통제가 켜져 있으면 `guard_registered_builtin_entries(목록 또는 None)`가 해당 entry의 Handler를 `HandlerProbe`로 감쌉니다.
   - 이름으로 분기: `mcp__…` → MCP, 통제 대상 내장 이름 → 내장, 그 밖 → 전송 없이 차단
3. `run_guard_control(registry_name, …, builtin_agent_id=None|agent_id)`
   - `LinkTable.admit`: 세션 순서. 앞 호출이 미정산이면 다음 PRE를 보내지 않음
   - PRE: MCP는 `pre_intake.intake_mcp_call`, 내장은 `intake_builtin_call`. 둘 다 `_send_intake`(연속성 `session_start`/`state_epoch`, 예약, 전송, 재전송)
   - `read_control`: `/control` 조회와 검증
   - ALLOW/CONTINUE일 때만 gate: MCP는 `handler_gate(observe_registered_mcp_identity(…))`, 내장은 `builtin_handler_gate(observe_builtin_identity(…))`. 그 뒤 `LinkTable.permitted`가 일회성 permit 발급
   - 그 밖(DENY, ESCALATE, TRANSFORM, FAILED, PENDING 시한 초과, 구조 오류, 전송 실패)은 `blocked` → Hook이 block 반환

### 3.2 실행

- 내장 Registry Tool: `model_tools.handle_function_call(…, skip_pre_tool_call_hook=True)` → `_execute_tool` → `registry.dispatch` → entry.handler(`HandlerProbe`) → `LinkTable.authorize_entry`가 permit 확인 → 원래 Handler 1회
- MCP Tool: 같은 경로, Handler만 MCP 쪽
- agent-runtime Tool(`memory` 등): Registry Handler를 지나지 않음. 그래서 Adapter는 이것들을 내장 통제 대상으로 인정하지 않고 Hook에서 차단합니다(이전 guard_control 동작과 같음)
- Hook을 건너뛴 dispatch(다른 Plugin의 `ctx.dispatch_tool` → `registry.dispatch`)는 permit이 없으므로 probe가 `ExecutionNotPermitted`로 거부합니다

### 3.3 정산

`post_tool_call` → `_on_post_tool_call` → `LinkTable.on_post` → `_decide` → `_prepare_callback` → `drive`가 `/v1/runtime/evaluations/{evaluation_id}/result`로 보내고 `_check_ack`가 응답의 호출 ID·평가 ID를 대조합니다.

- 실행: `EXECUTED` / `HANDLER_ENTRY_AND_EXIT_OBSERVED`
- 차단: `NOT_EXECUTED` / `ADAPTER_PRE_BLOCK`
- 같은 호출의 POST가 다시 와도 새로 보내지 않습니다. 응답을 잃으면 같은 bytes로 다시 보내고, ARSF는 같은 기록을 돌려줍니다(이력 1회)
- 다음 PRE는 앞 호출의 ACK 뒤에만 나갑니다. 그래서 내장 → MCP(또는 MCP → 내장) 순서에서 둘째 평가가 첫 호출의 정산을 포함합니다(EV 쪽 `S(t)` 이어짐은 EV 시험이 확인)

## 4. 제품 동작과 M3 시험 전용 동작

| 항목 | 제품(이번 반영) | M3 overlay에만 있던 것 (옮기지 않음) |
| --- | --- | --- |
| 통제 대상 | 식별 규칙을 통과한 모든 Registry 내장 Tool. 선택 목록으로 좁힘 | `read_file`(+`terminal`)만 허용하는 고정 목록 |
| 경로 제한 | 없음(Contruler 정책이 판단) | `ctrlai_builtin_read_paths`: 승인된 합성 파일 한 경로만 |
| 접속 정보 | 운영자 설정 | 시험 포트·토큰, 시험 서버 URL |
| 식별 | 모듈 위치·globals·Registry 동일성·Handler 고정 | `BUILTIN_SPECS` 두 이름만 |
| 실행 게이트·정산 | MCP와 같은 `HandlerProbe`·permit·`/result` | 같음 |

이전 제품 변경(2026-11-07 실행 게이트, 2026-11-08 취소, 2026-11-09 loop 없는 경로)은 그대로입니다.

## 5. 바뀌는 동작

- `ctrlai_builtin_agent_id`를 설정하지 않으면 바뀌는 것이 없습니다.
- 설정하면 내장 Handler가 probe로 감싸집니다. Hook을 거치지 않은 내장 Tool 실행(다른 Plugin의 직접 dispatch)은 거부됩니다.
- agent-runtime Tool(`memory`, `todo_list`, `clarify`, `delegate_task` 등)과 Plugin Tool은 guard_control에서 계속 차단됩니다.
- `pre_intake`, `policy`, `allow_hook` 모드는 변경이 없습니다. `request.py`는 내장 요청에 선택 `agent_id`를 허용하는 것만 바뀌었습니다.

## 6. 시험

| 파일 | 실행 | 내용 |
| --- | --- | --- |
| `tests/test_builtin_control_units.py` (27) | pytest | 요청 형태, 설정 검증, router 분기(목록/전체/없음, MCP 불변, 인자가 출처를 못 바꿈), 일반 식별(두 번째 내장, lambda, 다른 모듈·Plugin·디렉터리·globals 거부, 등록 형태 거부, agent-runtime 거부, Handler 고정과 unload), 전체 감싸기, 연결 거부 시 차단 |
| `tests/test_builtin_control_hermes_dispatch.py` (20) | `python3 -I -S -B <file> -v` (`CTRLAI_HERMES_SOURCE_ROOT`) | 실제 Hermes dispatch 경계에서 Handler 진입 횟수와 정산 상태 확인 |

dispatch 시험이 확인하는 경우:

| 경우 | Handler 진입 | 정산 |
| --- | --- | --- |
| ALLOW | 1 | EXECUTED / HANDLER_ENTRY_AND_EXIT_OBSERVED, ACKED, `/result` 1회 |
| DENY, ESCALATE | 0 | NOT_EXECUTED / ADAPTER_PRE_BLOCK, ACKED |
| 프로필 없음(`TOOL_NOT_IN_METADATA`), `EVALUATION_ERROR`, 읽을 수 없는 FAILED | 0 | NOT_EXECUTED |
| Contruler가 PRE에 응답하지 않음 | 0 | 접수 불확실(`RECEIPT_UNRESOLVED`). 같은 세션 다음 호출은 자기 PRE를 보내지 않고 차단 |
| 같은 POST 반복, ACK 유실 후 재전송 | 1 | `/result` 기록 1개 |
| 내장 → MCP, 보류된 내장 → MCP, MCP → 내장 | 각 1 또는 0 | 첫 호출 ACK가 둘째 호출의 통제 조회보다 먼저, 둘째 PRE가 같은 `state_epoch` |
| 동명 MCP Tool, 인자로 출처 위조 | — | PRE `tool`이 Registry 기준 |
| 바뀐 Handler, Plugin Tool, agent-runtime 이름, 목록 밖 내장 | 0 | PRE 없음 |
| Hook 없는 직접 dispatch | 0 | 거부 |
