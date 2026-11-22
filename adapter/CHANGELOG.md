# Changelog

Adapter의 제품 코드·문서·회귀 테스트 변경과 생성·수정·삭제 이유를 기록합니다. 실행 로그, 개인 환경 설정, 설치 사본 및 일회성 산출물 자체는 포함하지 않습니다. 과거 항목은 당시 동작과 검증 범위를 기록하며, 후속 변경은 최신 항목을 따릅니다.

## Unreleased

### 2026-11-22 — TRANSFORM 리뷰 보완: UTF-8 검증과 시험 명확화

- `guard_control.py`: `_transform_ok`가 기존 `policy_transport._validate_transform`을 재사용. 비어 있거나 UTF-8로 인코딩할 수 없는 instruction 및 중첩 문자열을 기존 `structure` 오류로 거부. policy 코드는 변경하지 않음.
- `test_guard_control.py`: 정상 유니코드 원문 전달과 단독 surrogate·중첩 문자열 거부를 검증.
- 미추적 `test_guard_transform_agent.py`: 기존 느슨한 call ID 시험을 Hermes의 `original_d2` 정규화/독립 PRE와 Adapter 직접 중복 거부로 분리. 빈 instruction·단독 surrogate 미전달 및 정상 유니코드 전달 시험을 추가해 12개로 보강. 별도 실행이 필요하다는 모듈 SkipTest는 유지.
- `README.md`: stdlib 단위시험과 Hermes 의존성이 있는 Python의 별도 프로세스 시험을 필수 절차로 명시. 기존 Adapter CI/실행 단계가 없음을 확인했으며 새 인프라는 추가하지 않음.
- 실행 게이트·LinkTable·Permit·POST/ACK·기존 Guard loop 실패 시험은 변경하지 않음.
- 검증: Agent 12 PASS, control 35 PASS, policy transport 68 PASS, ESCALATE dispatch 56 PASS. Guard loop 전체 시험은 현재와 변경 전 HEAD archive 모두 동일한 7 failure·4 skip으로 재현. 일반 Agent discovery는 모듈 1 SKIP이며 별도 Agent 실행 결과와 구분.

### 2026-11-22 — guard_control TRANSFORM 수정 지시 연결

- `allow_hook.py`: policy의 검증된 TRANSFORM 차단 응답을 `_revision_block`으로 공유. 기존 policy의 wire 검증은 유지.
- `guard_control.py`: 검증·보관된 TRANSFORM을 `revision_requested`로 기록하고 같은 instruction 응답을 반환. 원본에는 Permit을 발급하지 않고 기존 NOT_EXECUTED·POST·ACK 정산을 사용. 새 Tool Call의 PRE와 허가는 별개이며 Hermes 코어·API 계약 변경 없음.
- 기존 control·Hermes dispatch·loop 시험에서 미지원 문구 기대값을 실제 instruction 전달 검증으로 갱신. 새 `test_guard_transform_agent.py`는 실제 AIAgent 대화 루프와 합성 모델/ARSF/Handler로 수정·ALLOW/DENY·반복·중단·변조·ACK 실패·게이트를 검증.
- 실제 LLM·AWS·실제 정책 서버 E2E는 미실행. `test_guard_loop_hermes_dispatch.py` 전체 시험의 기존 Handler 교체 기대값 및 연쇄 audit 실패(7 failure 보고, 4 skip)는 변경 전 HEAD archive에서도 동일 재현. 보안 통제·해당 시험을 완화하거나 제외하지 않음.


### 2026-11-12 b — 팀원 설치 안내, 설치 점검, 호출별·세션 영수증

#### 이유

팀원이 평소 `hermes chat`을 쓴 뒤 "이 세션이 실제로 통제됐는지"를 스스로 확인할 수단이 없었습니다. 실행 근거(SPS 프로필, 직전 상태, PD 규칙, EN 지시, 정산)는 시험 관측기에만 있었습니다. 설치 안내도 저장소 밖 문서와 개발자 경로에 의존했습니다.

#### 변경 파일과 동작

- 새 `hermes_plugin/ctrlai_adapter/receipts.py`: `ctrlai_receipt_dir` 설정 시 guard loop가 정산한 호출마다 `<세션>.jsonl`에 한 줄(세션·호출·요청·평가 ID, Registry 이름, PRE의 출처, 통제 결과·결정·지시, Handler 진입·종료, POST 상태, 실행·미실행, 정산 상태·ACK). 인자·결과·토큰·주소는 쓰지 않습니다. 쓰기는 데몬 스레드 하나가 하며, 큐가 차거나 I/O 오류면 그 줄만 버리고 셉니다(호출 경로를 막지 않음). 파일 0600, 폴더 0700.
- 수정 `guard_loop.py`: `LinkTable(receipt_sink=)`. `_settle`이 ACKED·NOT_REQUIRED·FAILED에서 sink를 부름(sink는 복사·enqueue만, I/O 없음). sink 예외는 `receipt_errors`로 세고 무시.
- 수정 `guard_control.py`: `make_control_router(receipt_dir=)`. loop가 없거나 경로가 잘못되면 router 거부(다른 설정과 같은 fail closed).
- 수정 `__init__.py`: guard_control에서 `ctrlai_receipt_dir`를 읽음. unload가 영수증 큐를 비우고 스레드를 멈춤.
- 새 `tools/ctrlai_receipt.py`: 로컬 영수증과 ARSF `GET /v1/runtime/evaluations/{id}/receipt`(EV 같은 날 추가, control 토큰)를 `evaluation_id`로 잇고, 각 호출이 다음 평가의 `state.trajectory`에 남긴 행(미실행 이력 / 반환 민감도)을 보여 줌. 서버 영수증은 세션 옆 `.server.json`(0600)에 캐시. 토큰은 출력·저장하지 않음.
- 새 `tools/ctrlai_install_check.py`: 읽기 전용 설치 점검(Hermes 홈·프로필, 소스 커밋, 패치 3개 ORIGINAL/PATCHED/OTHER, 설치 파일 = 저장소, 활성화, 설정, MCP 이름 = SPS source id, `/healthz`·`/readyz`).
- 새 `docs/TEAM_INSTALL.md`(공식 진입점), `docs/TEAM_ACCEPTANCE_TEST.md`. README 맨 위에 진입점 연결, 설정 표·파일 목록·시험 표 갱신.
- 새 시험 `tests/test_receipts.py`(8), `tests/test_receipt_tool.py`(5), `tests/test_install_check.py`(5). 수정 `tests/test_guard_control.py`(읽는 설정 키 1개 추가).

#### 영향 모드·호환성

- `ctrlai_receipt_dir`가 없으면 동작·파일 쓰기가 없습니다(기존 dispatch 하네스의 쓰기 금지 시험 그대로).
- `pre_intake`, `policy`, `allow_hook`은 변경 없음.

#### 검증

- 클라우드 Python 3.13: 새 시험 18개 통과. 전체 수치는 이번 차례 보고에 기록.
- 실제 HTTP 결합(REPRODUCED, 클라우드): 실제 EV 앱(uvicorn, 합성 SPS·합성 Decision source·실제 EN) + Adapter LinkTable·PRE·control 읽기 + 영수증 도구로 3호출 세션(ALLOW→DENY→ALLOW)을 만들어, 호출별 PD 규칙·EN 지시·Handler 진입·ACK와 "미실행 이력 전달" 줄을 확인.
- 미검증: 실제 `hermes chat`에서의 영수증(팀원 인수 시험).

### 2026-11-12 — Hermes 내장 Tool 통제(guard_control): 일반 식별, 실행 게이트, 정산

#### 이유

guard_control은 native MCP만 보냈고 내장 Tool(`read_file` 등)은 전송 없이 막았습니다. 팀원 배포 목표는 모델이 고른 내장 Tool도 실행 전에 Contruler가 판단하고, 그 정산이 같은 세션의 다음 평가(MCP 포함)로 이어지는 것입니다. M3 시험 overlay가 이 경로를 `read_file` 한 개와 합성 파일 경로로 확인했고, 이번에 고정 목록·경로 제한·시험 접속 정보 없이 제품에 옮겼습니다. EV 쪽 다중 출처 세션은 d887fdf2입니다.

#### 변경 파일과 동작

- 수정 `hermes_plugin/ctrlai_adapter/hermes_registry.py`
  - 새 `observe_builtin_identity`, `builtin_handler_gate`, `guard_registered_builtin_entries(names=None)`, `_builtin_reference_of`, `_pin`, `agent_runtime_tool_names`.
  - 내장 Tool은 Registry entry로만 식별합니다. 조건: Handler(또는 이 모듈의 probe 안 원본)가 같은 Hermes `tools/` 디렉터리의 적재된 `tools.*` 모듈 함수이고, globals가 그 모듈, 모듈의 `registry`가 같은 Registry. 처음 본 Handler를 (scope, 이름)에 고정하고 바뀌면 거부합니다.
  - agent loop·provider가 실행하는 Tool(`memory`, `todo_list`, `clarify`, `delegate_task` 등)과 Plugin Tool은 제외합니다.
  - `uninstall_handler_probes`가 고정도 지웁니다. 기존 `observe_loaded_builtin_identity`(allow_hook)는 이 모듈의 probe를 원본 대신 받아들입니다.
- 수정 `hermes_plugin/ctrlai_adapter/guard_control.py`
  - `make_control_router(builtin_agent_id=, builtin_tools=)`, `_builtin_settings`. loop 필요, 잘못된 설정은 router 거부(모든 Tool 차단 콜백 유지).
  - router: `mcp__`가 아닌 통제 대상 이름 → `run_guard_control(builtin_agent_id=…)`. 그 밖의 내장 이름은 이전처럼 전송 없이 차단. 매 Hook에서 `guard_registered_builtin_entries`.
  - `run_guard_control`: 내장은 `intake_builtin_call`과 `builtin_handler_gate`. 순서·통제 조회·permit·정산은 MCP와 같은 코드.
- 수정 `hermes_plugin/ctrlai_adapter/pre_intake.py`: `intake_builtin_call`. MCP와 내장이 공유하는 `_send_intake`로 연속성·예약·전송을 묶음(MCP 경로 동작은 기존 시험으로 확인).
- 수정 `hermes_plugin/ctrlai_adapter/request.py`: 내장 요청의 선택 `agent_id`.
- 수정 `hermes_plugin/ctrlai_adapter/__init__.py`: `ctrlai_builtin_agent_id`, `ctrlai_builtin_tools`를 guard_control에서만 읽음.
- 새 `docs/BUILTIN_TOOL_CONTROL.md`: 설정, `agent_id` 출처, 식별 규칙, 호출 경로, M3 시험 전용 동작과의 구분.
- 새 `tests/test_builtin_control_units.py`(27), `tests/test_builtin_control_hermes_dispatch.py`(20, 단독 실행). 수정 `tests/test_guard_control.py`(읽는 설정 키 2개).
- README: guard_control 설정 표, 파일 목록, 시험 명령, 문제 해결 행.

#### 영향 모드·호환성

- `ctrlai_builtin_agent_id`가 없으면 동작이 같습니다.
- 켜면 내장 Handler가 probe로 감싸집니다. 다른 Plugin이 Hook 없이 직접 dispatch한 내장 Tool은 실행되지 않습니다.
- `pre_intake`, `policy`, `allow_hook`은 변경이 없습니다.
- 서버: `ARSF_BUILTIN_AGENT_ID`가 같은 값이어야 하고, 내장·MCP를 한 세션에 섞으려면 `ARSF_MULTI_SOURCE_SESSIONS=on`.

#### 검증

- 클라우드 Python 3.13 전체 adapter pytest: 반영 전 628 passed / 121 skipped → 반영 후 655 passed / 141 skipped(새 27 통과, 단독 실행 파일 20은 pytest에서 skip).
- 단독 Hermes dispatch(d923a5eb 소스): 새 `test_builtin_control_hermes_dispatch` 20 OK. `test_guard_loop_hermes_dispatch` 15 OK(skip 4), `test_guard_control_hermes_dispatch` 16 OK(skip 5), `test_execution_guard_hermes_dispatch` 33 OK — 반영 전과 같음. `test_allow_hermes_dispatch`는 3.13에서 반영 전후 같은 29 실패(2026-11-09 항목의 3.14와 같은 시험 guard 원인으로 보임, 3.12 확인 대상).
- 미검증: Ubuntu1 Python 3.12, 실제 `hermes chat`(실제 LLM·실제 Contruler)에서의 내장 Tool 통제.

### 2026-11-09 — 취소 확인의 loop 없는 경로: Tool 경로에서 모듈 import 제거(guard_control)

#### 원인

2026-11-08 변경이 `guard_control.run_guard_control`의 loop 없는 경로(result token 없음)에 `from .guard_loop import hermes_thread_stop_requested`를 넣었습니다. 이 경로는 원래 `guard_loop`를 적재하지 않습니다. 그래서 검증된 ALLOW마다 Tool 경로에서 모듈 import와 파일 읽기가 일어났습니다.

- Hermes 원본 dispatch 하네스 `tests/test_guard_control_hermes_dispatch.py`(시험 I/O guard: 예상하지 않은 import 금지)가 이를 잡았습니다. Python 3.12에서 수정 전 HEAD는 16 OK, 2026-11-08 트리는 12 실패(`unexpected import: ctrlai_adapter.guard_loop`)였습니다.
- 2026-11-08 비교에서는 이 실패가 보이지 않았습니다. 그때 Python 3.14로 실행했고, 이 시험 파일은 3.14에서 수정 전부터 실패했기 때문입니다(`uuid.uuid4()`가 `/dev/urandom`을 열어 시험 guard에 거부됨). 그래서 같은 실패 목록에 묻혔습니다. **2026-11-08 항목의 "실패 ID가 같으므로 회귀 없음"은 이 회귀를 놓친 판단이었습니다.**

#### 변경 파일과 동작

- 수정 `hermes_plugin/ctrlai_adapter/guard_control.py`
  - 새 `_thread_stop_requested()`: `sys.modules`의 `tools.interrupt.is_interrupted()`만 읽습니다(import·파일 읽기 없음). True일 때만 중지로 봅니다.
  - loop 없는 ALLOW 경로가 이 함수를 씁니다. 동작(중지 비트가 켜져 있으면 `cancelled`로 차단)은 같고, `guard_loop` import만 없앴습니다.
  - `import sys` 추가.
- 수정 `tests/test_guard_loop_cancellation.py`: `LoopLessStopBitTests` 2개 추가. True만 중지로 인정하는지, Hermes 모듈이 없으면 import하지 않는지 확인합니다.

#### 영향 모드·호환성

- `guard_control` loop 없는 경로만 바뀝니다.
- loop 경로(result token 있음, 배포 후보가 쓰는 구성), `policy`·`legacy`·`pre_intake`는 변경이 없습니다.
- Ubuntu1 취소 키트(`guard_cancel_late_exec_20261108`, loop 경로)가 시험한 코드와 다른 곳은 이 함수와 그 호출부뿐입니다.

#### 검증

- Python 3.12 `test_guard_control_hermes_dispatch` 16 OK(skipped 5). 같은 조건에서 `test_allow_hermes_dispatch`, `test_guard_loop_hermes_dispatch`, `test_execution_guard_hermes_dispatch`도 OK.
- 단위 `test_guard_loop`·`test_guard_control`·`test_pre_intake`·`test_guard_loop_cancellation`(16) OK.
- 전체 adapter 시험(3.12·3.14)과 취소 경계 시험은 `guard_cancel_deploy_candidate_20261109/TEST_RESULTS.md`에 있습니다.
- 미검증: Ubuntu1에서 이 버전으로 다시 한 취소 하네스(loop 경로 코드는 같음), 실제 설치본, 실제 LLM.

### 2026-11-08 — 사용자 취소 뒤 늦은 Tool 실행(c12) 차단: 취소 표지·실행 게이트 선형화 지점, 취소된 호출의 EV 정산(c14)

#### 원인(c12·c14)

Hermes d923a5eb(v0.22.2)는 사용자가 실행을 멈추면 두 가지를 합니다. (a) `AIAgent.interrupt()`가 Tool worker thread에 중지 비트를 세웁니다(`tools.interrupt.is_interrupted()`). (b) 순차 실행기 `_poll_sequential_future`가 3초 유예 뒤 worker를 버리고 POST `cancelled`(`error_type=tool_interrupted`, 기한 초과는 `timeout`)를 보냅니다. 버려진 worker는 daemon thread로 계속 실행되어 뒤늦게 Adapter PRE Hook에 도착하고, ALLOW를 받아 Handler를 실행할 수 있었습니다. 기존 Adapter는 이 POST를 기록이 없는 호출의 POST로 버렸고(`post_unlinked`), 취소를 실행 허가와 연결하지 않았습니다.

- 수정 전 작업 환경 재현(`guard_cancel_late_exec_20261108/raw/out_final_before`): 모델은 "cancelled"를 받았는데 MCP 서버가 실행되고 EV에 EXECUTED가 기록됨(K1 dispatch, K2 앞선 Hook, K3 세션 순서 대기, K10 이중 취소, K11).
- K6(ALLOW 뒤, Handler 전 취소): POST가 허가를 회수한 뒤 늦은 dispatch가 게이트 거부로 세션을 막음(`GATE_PERMIT_REVOKED`). callback은 READY로 남아 전달되지 않고 EV는 PEI_READY, 다음 호출 c2도 차단됨(c14).

#### 변경 파일과 동작

- 수정 `hermes_plugin/ctrlai_adapter/guard_loop.py`
  - 새 `hermes_thread_stop_requested()`: `sys.modules`의 `tools.interrupt.is_interrupted()`만 읽습니다(새 import·파일 접근 없음). True/False, 모듈이 없으면 None(그때는 POST 증거만 씀).
  - `LinkRecord`에 `cancel_reason`·`cancel_at`. `LinkTable`에 `stop_requested`(주입 가능), 상한 있는 취소 표지 `_abandoned`(`MAX_ABANDONED_MARKS=4096`), 계수 `post_before_pre`·`cancelled_before_pre`·`cancelled_before_entry`·`late_dispatch_after_abandon`. 증거용 `cancel_view(session)`, PRE Hook용 `cancellation(record)`.
  - 모든 규칙은 정확한 `(session_id, call_id)` 기준입니다. Tool 이름·순서(FIFO)로 짝짓지 않고, 다른 세션·다른 호출에 영향을 주지 않습니다.
  - `on_post`: 기록이 없는 호출의 POST `cancelled`/`timeout`은 버리지 않고 취소 표지를 남깁니다. 기록이 있으면 `cancel_reason`(POST_CANCELLED/POST_TIMEOUT, 두 값은 구분 유지)을 기록합니다. Adapter가 이미 차단한 호출에 대한 취소 POST(Handler 진입 없음)는 모순 anomaly로 세션을 막지 않습니다.
  - `admit`: 취소 표지가 있는 호출, 또는 기록이 없는 상태에서 이 thread의 중지 비트가 켜진 호출은 `cancelled_before_pre`로 거절합니다. PRE를 보내지 않으므로 evaluation·callback이 생기지 않습니다.
  - `permitted`: 취소가 확인된 호출에는 허가를 만들지 않습니다(`PermitRefused("CANCELLED")`). 취소 뒤 읽힌 ALLOW는 허가가 되지 않습니다.
  - `authorize_entry`(**선형화 지점**): 다른 검사를 모두 통과한 뒤, 허가를 소비하는 같은 lock 안에서 중지 비트를 읽습니다. 중지가 먼저면 `CANCELLED_BEFORE_ENTRY`로 Handler를 부르지 않습니다. 소비가 먼저면 Handler가 실행되고 probe 관측대로 기록합니다. 취소 POST로 회수된(소비 안 된) 허가에 버려진 worker가 늦게 도착하면 `LATE_DISPATCH_AFTER_ABANDON`으로 거부합니다. 이 두 거부는 세션을 막지 않고(anomaly 기록·허가 회수·정산), 다른 게이트 거부는 기존처럼 세션을 막습니다.
  - `_decide`: 근거 `ADAPTER_PRE_BLOCK_CANCELLED:<이유>`, `HANDLER_DISPATCH_REFUSED:<이유>`. 발급됐지만 소비되지 않은 허가를 취소 POST가 회수했고 Handler 진입이 없으면 즉시 NOT_EXECUTED(`PERMIT_REVOKED_UNCONSUMED_AT_POST_CANCELLED|TIMEOUT`). 이미 진입한 Handler는 NOT_EXECUTED로 바꾸지 않습니다(EXECUTED, 결과 유실 `POST_STATUS_CANCELLED`).
- 수정 `hermes_plugin/ctrlai_adapter/guard_control.py`
  - `CONTROL_CANCELLED = "cancelled"`. `read_control(..., cancelled=None)`은 매 control 읽기 전에 취소를 묻고, 취소면 더 읽지 않고 `cancelled`로 끝냅니다.
  - `run_guard_control`(loop 켜짐): 세션 admit 뒤 PRE 전송 전, control PENDING 대기 중, 허가 발급 시 취소를 확인합니다. 취소면 `cancelled`로 차단합니다(NOT_EXECUTED).
  - loop 꺼짐(result token 없음): 검증된 ALLOW를 반환하기 직전에 중지 비트만 1회 확인합니다.
- 새 `tests/test_guard_loop_cancellation.py`(14개): PRE 전 취소 표지(세션·호출 분리, cancelled/timeout 구분, 중복 POST, 상한, 세션 순서 대기 중 취소), 허가 전후 중지, 게이트 선형화(중지 먼저/진입 먼저), 회수된 허가와 늦은 dispatch, 취소 callback 재시도와 다음 admit에서의 ACK, 비취소 POST는 여전히 세션 차단, 세션 간 허가 독립, `read_control` 취소.

#### 보장 범위와 남는 제한

- **보장(작업 환경 검증):** Handler 진입 전에 취소가 확정된 호출은 뒤늦은 ALLOW나 버려진 worker 때문에 실행되지 않습니다. 확정 신호는 POST `cancelled`/`timeout`, 또는 게이트에서 읽은 중지 비트입니다. 취소된 호출의 허가는 그 호출에만 묶여 있고 회수되므로 다른 호출·세션에 재사용되지 않습니다.
- **이미 진입한 Handler:** 강제로 멈추지 않습니다. 실제 관측(probe enter/exit)대로 EXECUTED로 정산하고, 결과가 모델에 전달되지 않았음을 `result_loss`로 남깁니다.
- **Hermes 제한(패치 불필요 판단, `HERMES_PATCH_REVIEW.md`):** d923a5eb의 `pre_tool_call` callback은 helper daemon thread에서 실행되므로 PRE Hook 안에서는 Tool worker의 중지 비트가 보이지 않습니다. 그래서 중지 후 3초 유예 안에는 PRE 전송·ALLOW 읽기가 일어날 수 있습니다. 그 경우에도 게이트(Tool worker thread)가 중지 비트를 읽어 Handler를 막고, EV는 NOT_EXECUTED가 됩니다. 이 보장은 감싼 native MCP entry를 거치는 Handler에 한정됩니다(2026-11-07 게이트와 같은 범위).
- 취소 표지는 프로세스 메모리에만 있습니다(재시작 뒤 유지되지 않음). 같은 프로세스의 버려진 worker는 재시작에서 함께 끝납니다.
- EV·PD·EN·SPS 코드는 바꾸지 않았습니다.

#### 영향 모드·호환성

- `guard_control` + result token(loop): 위 규칙 전체가 적용됩니다.
- `guard_control`, loop 꺼짐: ALLOW 반환 직전 중지 비트 1회 확인만 추가됩니다.
- `policy`·`legacy`·`pre_intake`: 코드 경로 변경이 없습니다(LinkTable을 쓰지 않음).
- 취소가 없는 호출의 동작·기록·callback 본문은 변경이 없습니다(K0, K15, 기존 테스트 결과 동일). `LinkRecord.view()`에 `cancel_reason`·`cancel_at`(식별자·상태만, 인자·결과 없음)이 추가되고 계수 4개가 추가됐습니다. callback 본문 형식은 같습니다.
- `LinkTable(..., stop_requested=...)`는 선택 인자이며, 기본값은 Hermes의 중지 비트입니다.

#### 검증

- 단위: `test_guard_loop`(66), `test_guard_control`(34), `test_pre_intake`(40), `test_guard_loop_cancellation`(14) OK. `test_guard_loop_hermes_dispatch`, `test_execution_guard_hermes_dispatch` OK.
- 전체 adapter 테스트: 수정 전(HEAD)과 수정 후의 실패 ID 287개가 동일합니다. 모두 수정 전부터 있던 실패이며 회귀는 없습니다(`raw/suite_head`·`raw/suite_work`).
- 실제 AIAgent + 실제 EV/PD/EN + 격리 SPS + 합성 MCP 경계 시험 16건(`raw/out_final_before`·`out_final_after`):
  - 수정 후 K1·K2·K3·K10·K11·K12는 PRE·평가가 없고 서버 실행 0입니다.
  - K4·K4L·K5·K6·K9a는 NOT_EXECUTED이며 ACK됐습니다.
  - K7·K8·K9b(진입 먼저)는 EXECUTED이며 ACK됐습니다.
  - 모든 경우에 같은 세션의 다음 호출 c2가 정상 실행됐고, c1 ACK가 c2 PRE보다 먼저였습니다. K15(순차 15회)는 15회 모두 EXECUTED·ACK이고 순서도 유지됐습니다.
- **미검증:** Ubuntu1 실제 설치본, 실제 LLM(OpenRouter), 업무 Tool, 프로세스 재시작 중 취소, 병렬 Tool 실행기(이번 범위는 순차 실행기).

### 2026-11-07 — Hermes 실행 경계 X1/X1_B 보호: Handler probe를 실행 게이트로(일회성 실행 허가), 모든 native MCP entry 감싸기

#### 원인(X1/X1_B)

Hermes d923a5eb(v0.22.2)의 `pre_tool_call` 처리 중 **dispatcher 자체가 예외를 내면 fail-open**입니다. `model_tools._pre_dispatch_guards`(783–786행: `except Exception: logger.debug(...)` 뒤 `block_message`가 None으로 남아 dispatch 진행)와 `agent/tool_executor._pre_tool_block`(671–684행: `except Exception: return None, ref.args` — "Hook failures never block")은 Adapter Hook이 차단을 반환했어도 그 결과를 버리고 원본 Handler를 호출합니다. 개별 callback의 예외·timeout은 Hermes가 fail-closed(`plugins_dispatch.invoke_hook`의 policy block directive)로 처리하므로, 문제는 callback 바깥(결과 해석·dispatcher)에서 난 예외입니다. 기존 Adapter는 Handler probe가 관측만 해서 X1에서 c1(차단된 호출)과 c2(후속 호출) 모두 Handler가 실행됐습니다(Ubuntu1 `20261106T050049Z` c10 X1/X1_B NOTE: `c2_handler 1`, 작업 환경 재현: 수정 전 경계 시험 c1·c2 Handler 1).

#### 변경 파일과 동작

- 수정 `hermes_plugin/ctrlai_adapter/hermes_registry.py`
  - **probe 역할 변경(관측 → 실행 게이트)**: `HandlerProbe.__call__`이 원본 Handler를 부르기 **전에** 실행 게이트(`set_execution_gate`로 등록된 guard loop의 `LinkTable.authorize_entry`)에 묻습니다. 허가가 있으면 검사된 인자 사본으로 원본을 **정확히 1회** 호출(반환·예외 그대로), 없으면 원본을 부르지 않고 `ExecutionNotPermitted`(Exception 하위, 메시지는 이유 코드만)를 던집니다. Hermes `registry.dispatch`가 이를 일반 Tool 오류 JSON으로 바꿉니다(재시도·다른 실행 경로 없음 확인). 게이트가 없거나(미설정·unload) 게이트 조회가 실패하면 거부합니다. 비동기 entry도 거부는 동기적으로(코루틴 생성 전) 합니다.
  - 새 `guard_registered_mcp_entries()`: 현재 scope의 모든 native MCP entry(toolset `mcp-*`)를 감쌉니다(신원 검증 없이 감싸되 허가는 신원 검증된 entry에만 발급되므로 미검증 entry는 항상 거부). 제거된 wrapper 감지(`removed_detected`)·등록 해제된 entry 정리. 새 `handler_gate(identity)`(검증된 entry의 wrapper 반환; 허가가 이 객체에 묶임), `install_handler_probe`는 호환용으로 유지. 새 `canonical_arguments()`: 정확한 JSON 형식만 허용(`request._json_value` 규칙: tuple·하위 클래스·NaN·순환·비문자열 키 거부, 256 KiB 상한), 1·1.0·true를 구분, 원본을 바꾸지 않고 분리된 사본과 정렬된 정규 바이트를 반환. `gate_stats()`.
- 수정 `hermes_plugin/ctrlai_adapter/guard_loop.py`
  - **일회성 실행 허가**: `permitted(record, intake, gate=, deadline_at=)`가 검증된 ALLOW/CONTINUE에서만 허가 1개를 레코드에 발급. 묶는 값: (session_id, call_id) 레코드·request_id·evaluation_id(IntakeRecord), `gate`(검증된 registry entry의 wrapper = Tool identity), **EV가 평가한 인자**(저장된 PRE 바이트의 `arguments` 정규 바이트), 세션의 state_epoch(binding). 발급 거부(`PermitRefused`): Hook deadline 경과, 해당 호출의 POST 이미 수신, 세션 차단·continuity lost, 레코드 이미 결정, ids·epoch 불일치, 인자 미지원.
  - 새 `authorize_entry(ids, gate, args)`(Handler 스레드, 메모리만): LinkTable 잠금 아래 원자적으로 1회 소비. 조건: 레코드 열림(실행 미결정·Handler 미진입·POST 전·callback 미작성), 세션 비차단·continuity 유지·같은 epoch, 같은 wrapper, 인자 정규 바이트 일치. 그 밖(레코드 없음 = PRE 없는 dispatch, Adapter가 차단한 호출, 소비·폐기된 허가, 다른 Tool, 다른 인자, ids 불명, unload)은 거부: 허가 폐기, 세션 차단(`GATE_<이유>`), anomaly `HANDLER_DISPATCH_REFUSED_<이유>`.
  - 정산: 허가된 호출의 dispatch가 거부되면 `NOT_EXECUTED`(`HANDLER_DISPATCH_REFUSED_BY_GATE`; 거부된 dispatch는 Handler에 들어가지 않았고 허가가 폐기돼 이후에도 못 들어감). 차단된 호출(X1)의 dispatch가 거부되면 기존 `NOT_EXECUTED`가 참이므로 **전달**(이전에는 POST 모순으로 FAILED 보류). POST가 진입 전에 오면 허가 폐기(`POST_BEFORE_ENTRY`), 실행 결정·정산 시 폐기. 레코드 view에 `permit_state/reason/issued_at/consumed_at/epoch`, `gate_refusals`, `gate_last_reason`(인자·wrapper는 view·로그 제외); 카운터 `permits_issued/consumed/revoked`, `gate_refused`, `probe_refused`.
- 수정 `hermes_plugin/ctrlai_adapter/guard_control.py`: loop 사용 시 ALLOW/CONTINUE에서 `handler_gate()`로 wrapper를 얻고 `links.permitted(..., gate=, deadline_at=)`가 성공해야만 continue(None). 허가 발급 실패는 새 차단 사유 `loop_execution_permit_refused`. 모든 Hook 시작 시 `guard_registered_mcp_entries()`.
- 수정 `hermes_plugin/ctrlai_adapter/__init__.py`(`_register_loop`): 등록 시 게이트 설치 + 전체 MCP entry 감싸기, POST sink로도 감싸기, unload 시 게이트 먼저 해제 → 원본 복원 → LinkTable 종료.
- 새 `tests/test_execution_guard_hermes_dispatch.py`(Hermes 소스 dispatch 경계 시험 33건, shape B는 Hermes의 실제 `_pre_tool_block` 함수를 원본 바이트로 컴파일; Handler 진입은 시험이 직접 셈).
- 수정 `tests/test_guard_loop.py`(probe 시험 3건을 게이트 설치 기준으로 갱신, 거부·정규 인자 시험 2건, `ExecutionPermitTests` 7건), `tests/test_guard_loop_hermes_dispatch.py`(PRE 없는 dispatch는 이제 Handler에 들어가지 않음: 기대값 2→1, 세션 차단), `tests/test_guard_control.py`(probe 설치 stub을 `handler_gate` stub으로).

#### 해결한 경로(작업 환경 검증)

guard_control + loop(`ctrlai_result_token`), Hermes d923a5eb(v0.22.2), native MCP entry(sync): X1(shape A: `_pre_dispatch_guards`)·X1_B(shape B: `_pre_tool_block`)에서 차단된 호출과 후속 호출의 Handler 0, Hook 결과 해석 중 예외(`_resolve_block_from_details`), Hook이 건너뛰어진 dispatch(감싼 뒤의 Tool), 정산된 호출 재dispatch, 같은 호출 동시 dispatch(최대 1회), 인자 변경(같은 dict 변경·다른 Plugin `modify`), 다른 Tool·다른 세션·continuity 손실·늦은 ALLOW(T1: Hermes POST가 먼저 오면 허가 미발급), unload 뒤 남은 wrapper, Plugin 재등록·MCP 재등록(다음 Hook이 다시 감쌈). 정상 ALLOW는 Handler 1회·결과·예외 전달·callback·상태 계산 유지(양성 대조 포함).

#### 미지원(Adapter만으로 보장 불가 — `HERMES_PATCH_PROPOSAL.md`)

- Adapter가 마지막으로 실행된(Hook·POST) 뒤 등록·재등록되었거나 wrapper가 제거된 Tool이, Hook callback이 한 번도 실행되지 않은 dispatcher 실패(callback 이전 예외)로 바로 dispatch되는 경우: 감싸기 전이라 Handler 실행(LIMIT 시험 3건).
- built-in Tool(guard_control은 Hook에서 항상 차단): 게이트는 native MCP entry만 감쌉니다. dispatcher fail-open이면 built-in Handler 실행(LIMIT).
- Hook과 dispatch 사이 MCP 재등록(새 entry는 다음 Hook 전까지 미게이트, 기존 `test_an_unobserved_execution_is_unknown` 경로), 감싸기 전 얻은 원본 handler 객체 직접 호출, 같은 프로세스의 임의 코드 변경: 보장 범위 밖.
- T1(Hook timeout 뒤 Hermes 반환 폐기)·R1(ACK 뒤 실행 증거 보고 계약) 전체 해결이 아님: 게이트 경로로 들어오는 늦은 dispatch는 막지만 R1의 계약 문제는 그대로.

#### 영향 모드·호환성

guard_control + loop만 게이트 사용. loop 없는 guard_control, policy·legacy·pre_intake·G3: 코드 경로 변경 없음(X1 보호 없음). 설정 키·Hook 등록 목록·`/result`·`/control` 계약·EV·PD·EN·SPS 변경 없음. 동작 변경: loop 모드에서 PRE 없이(Hook 생략) dispatch된 MCP 호출은 이제 실행되지 않고 Hermes 오류(`ExecutionNotPermitted`)가 되며 그 세션은 차단됩니다. Hermes가 게이트 거부를 Handler 예외로 `logger.exception`(traceback 포함)합니다.

#### 검증

- 작업 환경: Adapter 전체 discovery, 경계 시험 33건(수정 전 트리에서 X1·X1_B·Hook 생략 등 실패로 재현), 키트 `xb` 단계(경계 시험 + 실제 체인 8사례), c10 X1/X1_B NOTE → 필수 PASS, 4단계 C10 NOTE → 필수 PASS, 전체 회귀. 상세 `guard_execution_boundary_20261107/TEST_RESULTS.md`.
- Ubuntu1 미실행(실행 대기). 실제 Hermes 설치본·Plugin 배포·실제 LLM·Gmail·AWS 미검증.
- **Ubuntu1 확정(2026-11-07 대조 추가)**: Ubuntu1 실행 `20261107T074134Z`(사전 점검 `20261107T074113Z`)를 `summary.json`·`run.log`·`raw/` 판정 파일·proxy 기록·ARSF 로그·부하 기록(`raw/ubuntu1_load_20261107T074126Z.txt`)으로 대조해 확정 — 필수 635 PASS(PASS 640 / NOTE 10), FAIL·NOT_RUN·NOT_MEASURED 0, 종료 코드 0, EV 714, Adapter 전체 discovery 722 OK(skip 110), xb 48 PASS·NOTE 5(경계 시험 33건 OK, 실제 체인 8사례), c10 51 PASS·NOTE 3(X1·X1_B 필수 PASS), faults 120, e6 75, cb 107, 재시작 34, PD 448/0. xb LIMIT 5건(08b·23b·27b·B built-in·24 원본 직접 호출)은 Handler 1로 재현된 한계(NOTE)이며 보호 PASS가 아닙니다. 부하 기록은 실행 시간 전체를 덮습니다. 범위는 Hermes 소스 dispatch·합성 Handler·격리 SPS fixture이며 실제 설치본 전체 loop·LLM·Gmail·AWS 검증이 아닙니다. 위 "Ubuntu1 미실행" 문구는 당시 기록으로 남깁니다. 상세: `hermes_fail_closed_patch_20261107/UBUNTU1_XB_RECHECK_RESULT.md`.
- 후속(2026-11-07, Adapter 코드 변경 없음): 위 "미지원" 중 dispatcher 실패 형태(등록·재등록 직후 Tool, wrapper 제거, built-in)는 Adapter가 아니라 Hermes 쪽 최소 패치(`pre_tool_call` dispatcher 예외 시 Tool 미실행, 3개 함수)로 다룹니다. 패치는 이 Adapter 배포와 **별개**이며 실제 설치본에는 적용하지 않았습니다(격리 사본 검증만). 감싸기 전 원본 handler 객체 직접 호출·Hook 생략 플래그(`skip_pre_tool_call_hook`)로 감싸지 않은 Tool을 부르는 같은 프로세스 코드·T1·R1은 패치 후에도 남는 한계입니다. 상세: `hermes_fail_closed_patch_20261107/HERMES_PATCH_REVIEW.md`, `PATCH_VERIFICATION_RESULTS.md`.
- **Ubuntu1 확정(Hermes 패치 격리 검증, 2026-11-07 대조 추가)**: 실행 `20261107T130517Z`(사전 점검 `20261107T130505Z`, 부하 기록 `raw/ubuntu1_load_20261107T130514Z.txt`) — 필수 708 PASS(PASS 713 / NOTE 15), FAIL·NOT_RUN·NOT_MEASURED 0, 종료 코드 0, hp 원본 33·패치 33 PASS(원본 PASS는 수정 전 fail-open 재현이고 보호가 아님, 패치 PASS는 격리 사본에서 dispatcher 예외 차단과 정상 경로 보존), 설치본 HEAD `d923a5eb`·세 대상 파일 원본·비교 대상 18,678개 파일 실행 전후 동일, 격리 사본 삭제, PD 450/0. 실제 설치본에는 적용하지 않았습니다. NOT_MEASURED 0은 필수 항목 기준이며 비동기 취소·Hook 생략·원본 Handler 직접 호출·실제 LLM은 검증 범위 밖입니다. Adapter 코드 변경 없음(이 줄은 검증 기록). 상세: `guard_real_agent_deployment_prep_20261107/UBUNTU1_HP_RECHECK_RESULT.md`, 실제 Agent 경로 조사와 시험 배포 판정: 같은 폴더 `AGENT_CALL_PATH_REVIEW.md`·`DEPLOYMENT_READINESS.md`.

### 2026-11-06 — callback 재시도 소진(A2b) 및 실패 처리 개선: 재시도 정책(수명·횟수·next_retry_at), 오류 분류, 전송 소유권

#### 원인(A2b)

`guard_loop.LinkTable.drive`가 한 번의 구동(POST Hook 예산 5초) 안에서 전송 실패마다 즉시 재전송(간격 0.05→1초)하고, 그 **횟수**가 `max_attempts`(8)에 닿으면 `FAILED(RETRY_EXHAUSTED)`로 영구 실패시켜 세션을 차단했습니다. 연결 거부처럼 즉시 실패하는 장애에서는 8회가 약 3.6초 만에 소진되어(Ubuntu1 `20261106T021218Z` faults A2b: 8전송, 간격 0.07·0.11·0.21·0.41·0.81·1.0·1.0초, 전부 EV 도달 전 차단) 이후 서버가 회복해도 다음 PRE가 정산을 이어갈 수 없었습니다(EV PEI_READY pending, c2 `loop_session_blocked`, 실행된 결과 유실).

#### 변경 파일과 동작

- 수정 `hermes_plugin/ctrlai_adapter/guard_loop.py`
  - 재시도 정책(모듈 상수 `RETRY_INITIAL_SECONDS=0.2`, `RETRY_MAX_SECONDS=10.0`, `RETRYABLE_HTTP={408,429,500,502,503,504}`, `SEND_LOG_ENTRIES=32`): 일시 실패 뒤 `next_retry_at = 전송 종료 + 0.2×2^(n−1)`(최대 10초, jitter 없음, monotonic). 구동(POST Hook의 `callback_deadline`, 다음 PRE Hook의 남은 deadline)은 `next_retry_at`까지 예산 안에서 기다렸다가 보내고, 예산 밖이면 **보내지 않고 횟수를 세지 않은 채** `RETRYABLE`로 둡니다. 구동 예산 소진은 실패가 아닙니다.
  - 전체 상한: `LoopSettings.max_attempts` 기본 8→**48**(실제 `_exchange` 호출만 셈)과 새 `LoopSettings.callback_lifetime` 기본 **600초**(본문이 READY가 된 `ready_at`부터; 10~3600초 검증; 설정 키 없음, 코드 기본값). 초과 시 `FAILED(RETRY_EXHAUSTED / RETRY_LIFETIME_EXHAUSTED)` → 세션 차단. 후속 PRE가 와도 초기화되지 않습니다.
  - 오류 분류(`_classify`): 408·429·500·502·504 → 일시(`HTTP_<n>`); 401·403 → `AUTH_<n>`(기존); 409 `PEI_NOT_READY` 일시·`EVALUATION_FAILED` NOT_REQUIRED(기존); 404(`EVALUATION_NOT_FOUND`, EV 재시작 가능성)·409 `STATE_CONFLICT`/`IDENTITY_MISMATCH`·503(`RESULT_ENDPOINT_DISABLED`: 설정 문제, 4단계 B4 기존 기대)·400 등 그 밖의 4xx → 영구 `HTTP_<n>_<code>`. 본문을 JSON으로 읽을 수 없는 응답(200 포함, 잘림·손상)은 전송 오류로 일시(`TRANSPORT_RESPONSE_STRUCTURE`, 4단계 B3 기존 기대); **200인데 JSON은 읽히지만 ACK 검사(9키·ID·실행 상태·순번·result_present) 실패 → 영구 `ACK_INVALID`**(200을 성공으로 보지 않음). Retry-After 미지원(헤더를 읽지 않음).
  - 전송 소유권·늦은 응답: `sending` 플래그 1명 소유(기존)에 더해, 전송 결과를 적용하기 전에 레코드가 이미 정산(`ACKED`/`NOT_REQUIRED`/`FAILED`)됐으면 덮어쓰지 않음(`send_seq`로 전송 식별). ACKED는 되돌리지 않음.
  - `admit()`: 앞 호출의 `next_retry_at`이 이 Hook의 예산 밖이면 기다리지 않고 즉시 `session_order_timeout`(앞 callback은 `RETRYABLE`·횟수·수명 그대로). `/control` 재조회·Handler 재실행 없음.
  - 증거 필드: `LinkRecord.ready_at`, `next_retry_at`, `last_send_started_at/ended_at`, `last_error`, `send_log`(최근 32회: seq·시작·종료·결과·이유·http), `send_seq`; 카운터 `retry_waits`, `lifetime_exhausted`. 로그는 상태·이유·전송 수·횟수·evaluation_id·execution만.
  - 예상 밖 예외: 기존대로 `RETRYABLE(INTERRUPTED)`(형식 이름만 로그), `next_retry_at`을 0.2초 뒤로.
- 수정 `tests/test_guard_loop.py`: `FakeResultArsf`에 `status:<http>:<code>`·`not_json`·`missing_field` 스크립트; 새 `CallbackRetryPolicyTests` 9건(주입 시계: backoff·구동 예산 종료 시 RETRYABLE, next_retry_at 전 구동은 무전송, 전체 횟수·수명 상한, 후속 PRE가 초기화하지 않음, 최종/일시 상태 분류표, ACK 유실 replay, 늦은 결과가 정산을 덮어쓰지 않음; 실제 시계: 연결 거부 뒤 다음 PRE 회복).
- README `README.md`: 문제 해결 표에 `RETRYABLE / loop_session_order_timeout` 행 1개.

#### 보존·동일성

callback 본문은 `_prepare_callback`에서 한 번 직렬화되어 동결(바이트·callback request_id). 모든 재전송은 같은 바이트(evaluation_id·session_id·call_id·execution·result; `null`과 `""` 구분). EV는 같은 본문을 replay(상태 불변), 다른 본문을 409로 답하며 반영은 1회입니다. 결과·연결 기록을 지워 차단을 우회하지 않습니다.

#### background·영속·재시작

background 재전송 worker 없음(후속 POST/PRE가 구동). 영속 저장 없음: unload는 레코드를 버리고(`unsent_at_unload` 집계) EV는 pending 유지; EV 재시작 뒤 같은 callback은 404로 영구 실패(세션 차단, 새 평가·새 S(0)에 반영하지 않음). E6 접수 복구 정책(`recover`)은 바꾸지 않았습니다.

#### 영향 모드·호환성

guard_control+loop만. policy/legacy/pre_intake·Hook 등록·설정 키·`/result` 계약·PD·EN·SPS: 변경 없음. 기존 `max_attempts` 기본값 변경(8→48)은 `loop` 키워드로만 주어지는 내부 설정입니다.

#### 검증(작업 환경)

- 단위: `test_guard_loop` 57, `test_guard_control` 34 OK.
- 실제 HTTP 경계(fault proxy, Hermes 원본 dispatch, 실제 EV·PD·OPA·EN, ARSF R 실제 재시작): 새 키트 `cb` 단계(`tools/cb_harness.py` 23사례 + `tools/cb_restart.py` 2사례 = 요구 시험 1–29·31–33; 30(T1)은 c10 단계 기존 경로)와 4단계 A2b(이제 필수 PASS). 수정 전 트리에서는 FAIL(재현), 수정 후 PASS. 상세 `guard_callback_retry_20261106/TEST_RESULTS.md`.
- 미실행: 실제 Hermes 설치본·Plugin 배포·실제 LLM·Gmail·AWS DB, 실제 Hermes Hook timeout 관측. 작업 환경 검증 완료, Ubuntu1 대기.
- **Ubuntu1 확정(2026-11-07 대조 추가)**: Ubuntu1 실행 `20261106T050049Z`(사전 점검 `20261106T050035Z`)를 `summary.json`·`run.log`·`raw/` 판정 파일·proxy 기록·ARSF 로그로 대조해 확정 — 필수 577 PASS(PASS 582 / NOTE 8), FAIL·NOT_RUN·NOT_MEASURED 0, 종료 코드 0, cb 107 PASS·NOTE 0, 4단계 A2b 5개 필수 PASS(같은 callback 바이트 6회 전송·EV 반영 1회·ACK 뒤 다음 PRE), E6 75, C10 45, 재시작 34, PD 436/0. 범위는 Hermes 소스 dispatch·합성 Handler·격리 SPS fixture이며 실제 설치본 전체 loop·LLM·Gmail·AWS 검증이 아닙니다. 위 "Ubuntu1 대기" 문구는 당시 기록으로 남깁니다. 정정: 이 항목 첫 줄의 `RETRYABLE_HTTP` 목록에 적힌 503은 오기이며, 코드와 같은 항목의 분류 문단대로 `RETRYABLE_HTTP={408,429,500,502,504}`(503은 영구)입니다. 상세: `guard_execution_boundary_20261107/UBUNTU1_CALLBACK_RECHECK_RESULT.md`.

### 2026-11-06 — PRE 접수 응답 유실 복구(E6): 원본 PRE 재전송으로 같은 평가 회수, unresolved 정산, 다음 PRE 순서

#### 원인(E6)

PRE가 EV에 도달해 평가가 만들어졌지만 202 접수 응답이 Adapter에 오지 않으면(연결 종료·응답 timeout 등), Adapter는 `evaluation_id`를 모르는 채 차단했고, guard loop는 그 호출을 `NOT_REQUIRED(NO_EVALUATION)`로 정산해 세션을 비웠습니다. EV에는 그 호출이 pending으로 남아 같은 세션의 다음 PRE는 `session_start` 선언으로 `SESSION_CONTINUITY_REQUIRED`(그 전에는 `SESSION_BUSY`)에 막혀 세션이 진행되지 못했습니다(4단계 E6 NOTE).

#### 변경 파일과 동작

- 수정 `hermes_plugin/ctrlai_adapter/pre_intake.py`
  - `IntakeRecord`에 `transport_stage`(마지막 전송 실패 단계)와 `receipt_uncertain`(어느 한 전송이라도 EV가 저장했을 수 있음: `send_failed`·`response_timeout`·`response_lost`, 202 본문 거부(`response_structure`·`id_mismatch`), HTTP 500/502/504) 추가(`view()`에 포함). `connect_failed`와 명시 거부(4xx·503)는 "미접수"로 둡니다.
  - `send_pre_request(..., timeout=)`: 소켓 timeout을 호출자가 남은 예산으로 제한할 수 있음. 재전송은 항상 `record.payload`(최초 직렬화 바이트) 그대로: request_id·session_id·call_id·tool·arguments·`context.continuity`가 동일하고, `_check_receipt`가 이미 아는 evaluation_id와 다른 응답을 `id_mismatch`로 거부합니다. 새 request_id·새 session_start·새 state_epoch는 만들지 않습니다.
  - 새 `receipt_retry_class(record)`: `retry`(전송 실패·500/502/504) / `permanent`(id_mismatch, 4xx·503 등 명시 거부) / None(접수 있음).
  - 새 `resend_pre_request(endpoint, bindings, record, timeout=)`: 원본 바이트 재전송 + 첫 전송과 같은 연속성 규칙(`_apply_continuity`: 한 번 bind, 거부·다른 epoch면 lost, 재바인딩 없음). 세션이 이미 lost면 보내지 않음.
- 수정 `hermes_plugin/ctrlai_adapter/guard_control.py`
  - **Hook 안 즉시 복구**: 첫 전송이 `retry` 분류로 끝나면 같은 전체 deadline 안에서 최대 3회 재전송(`_RECEIPT_RESENDS`, 간격 0.1→0.2→0.4초, 소켓 timeout = 남은 예산). 회수되면 기존 흐름(control 읽기 → ALLOW/CONTINUE일 때만 probe 설치 뒤 1회 실행 허가; RESULT_RECORDED면 `already_settled` 차단). deadline은 재전송으로 늘어나지 않습니다. 명시 거부·id 불일치는 재전송하지 않습니다.
  - `make_control_router`: `LinkTable(..., bindings=store.bindings)` — 복구가 같은 IntakeStore의 세션 바인딩을 씁니다. 모드·설정 키·Hook 등록은 그대로.
- 수정 `hermes_plugin/ctrlai_adapter/guard_loop.py`
  - callback 상태 `RECEIPT_UNRESOLVED` 추가: 차단된 호출(`permitted=False`, `NOT_EXECUTED`)인데 `evaluation_id`가 없고 `receipt_uncertain`이면 `NOT_REQUIRED` 대신 이 상태로 두고 세션의 `_open`을 유지합니다. 같은 조건에서 `permanent` 분류(id 불일치, 불명 전송 뒤 명시 거부)면 즉시 `FAILED(RECEIPT_ID_MISMATCH / RECEIPT_REJECTED_HTTP_<n>)`로 세션 차단(EV의 pending 여부를 확정할 수 없으므로 진행하지 않음).
  - `LinkRecord`에 `intake`(원본 바이트를 가진 IntakeRecord; view 제외), `receipt_uncertain`, `receipt_attempts`; `LinkTable.bindings`; 카운터 `receipt_unresolved`·`receipt_resends`·`receipt_recovered`; `LoopSettings.max_receipt_resends`(기본 12, 호출당 전체 상한); `RECEIPT_RESENDS_PER_DRIVE = 3`(구동 Hook당).
  - 새 `recover(record, deadline_at)`: `drive`와 같은 `sending` 잠금(세션당 동시 1회). 구동 Hook의 남은 deadline 안에서 원본 재전송 ≤ 3회(간격 0.1→…≤1초). 결과: 접수(`accepted`, status가 FAILED·RESULT_RECORDED 아님) → `bind_intake` 뒤 기존 `_prepare_callback`으로 NOT_EXECUTED callback 생성(`result: null`) → 기존 `drive`로 `/result` 전송·ACK; RESULT_RECORDED → `NOT_REQUIRED(EVALUATION_ALREADY_SETTLED)`; 202 FAILED(그 밖) → `NOT_REQUIRED(EVALUATION_FAILED_AT_RECEIPT)`; continuity 거부·epoch 불일치 → 세션 lost + `FAILED(RECEIPT_CONTINUITY_LOST)`; 명시 거부·id 불일치 → `FAILED(RECEIPT_REJECTED_HTTP_<n> / RECEIPT_ID_MISMATCH)`; 전송 실패 반복 → `RECEIPT_UNRESOLVED` 유지; 전체 상한 초과 → `FAILED(RECEIPT_RETRY_EXHAUSTED)`. 복구 중 Handler 진입이 관측된 호출은 NOT_EXECUTED로 정산하지 않고 `FAILED(EXECUTION_CONTRADICTED_BY_HANDLER_ENTRY)`(기존 모순 규칙). `/control`은 읽지 않고 `permitted`를 바꾸지 않으므로 늦은 ALLOW는 어디에도 쓰이지 않습니다.
  - `admit()`: 앞 호출이 `RECEIPT_UNRESOLVED`면 **그 Hook이 한 번** `recover`를 구동하고, 여전히 미회수면 deadline을 기다리지 않고 `session_unresolved`로 거부(아무것도 보내지 않음). 다른 세션은 영향 없음. `_decide`의 꼬리를 `_prepare_callback`으로 분리(동작 동일; 복구 뒤 재사용).
  - 복구는 (1) 같은 Hook의 남은 deadline, (2) 같은 세션의 다음 PRE Hook에서만 실행됩니다. **백그라운드 복구는 없습니다**: 후속 요청이 없으면 EV의 pending과 Adapter의 `RECEIPT_UNRESOLVED`는 그대로 남고, unload 시 기존처럼 버려집니다(`unsent_at_unload`).
- 수정 `tests/test_guard_control.py`(`FakeArsf`: `drop_receipts`·`drop_before`·`502` 모드; 새 `ReceiptRecoveryTests` 6건), `tests/test_guard_loop.py`(`FakeResultArsf`에 멱등 PRE 재전송 응답; 새 `ReceiptRecoveryTests` 9건).
- EV(`execution-evaluation`)는 바꾸지 않았습니다: 멱등 replay(같은 (session_id, call_id)+같은 본문 → 원본 레코드, continuity 검사 이전에 처리), `/result`가 PEI_READY면 `/control` 읽기 없이 반영되는 기존 계약으로 충분했습니다. API·OpenAPI 변경 없음.

#### 재시작 시 지원 범위

- EV 재시작(접수 뒤 응답 유실, 복구 전): 재전송된 원본은 새 세대에서 새 평가가 되려 하고, `state_epoch` 원본은 `SESSION_CONTINUITY_LOST`, `session_start` 원본은 영속 registry가 알면 `LOST` → 세션 lost 차단(새 S(0) 평가 없음). registry가 꺼진 EV에서 `session_start` 원본은 기존 문서화된 한계대로 보호되지 않습니다(이번에 바꾸지 않음).
- Adapter 재시작(복구 전): 레코드가 없으므로 복구를 추정하지 않음. 다음 PRE는 session_start 선언 → `SESSION_CONTINUITY_REQUIRED` → lost. 둘 다 재시작: registry → `LOST`. 재시작을 넘는 복구 저장소는 만들지 않았습니다.

#### 영향을 받는 모드와 호환성

- guard_control(+loop): 위 동작. loop 없이 guard_control만 쓰면 Hook 안 즉시 복구만 적용됩니다(정산·순서는 loop 기능).
- policy/legacy/pre_intake 모드: 변경 없음(`__init__.py` 무변경). Hook 등록·설정 키·callback 계약(`/result` 5필드, 같은 바이트·같은 request_id 재전송)·PD·EN·SPS 계약: 변경 없음.
- 기존 보호 유지: ALLOW만 실행, DENY·ESCALATE·TRANSFORM 미실행, C10(정산된 호출 재실행 금지·모순 보류), continuity·registry·epoch 재바인딩 금지.

#### 검증(작업 환경)

- 단위: `test_guard_loop` 48, `test_guard_control` 34, `test_pre_intake` 40, `test_pre_intake_handoff` 4, `test_request` 26 OK.
- 실제 HTTP 경계(fault proxy, Hermes 원본 dispatch, 합성 Handler, 실제 EV·PD·OPA·EN, ARSF R 실제 재시작): 새 키트 `e6` 단계(`tools/e6_harness.py` 16사례 = 요구 시험 1–19·22, `tools/e6_restart.py` 20·21a·21b)와 4단계 E6(이제 필수 PASS). 수정 전 트리에서는 같은 사례가 FAIL(재현), 수정 후 PASS. 상세는 `guard_pre_receipt_recovery_20261106/TEST_RESULTS.md`.
- 미실행: 실제 Hermes 설치본·Plugin 배포·실제 LLM·Gmail·AWS DB. 작업 환경 검증 완료, Ubuntu1 대기.
- Ubuntu1 확정(2026-11-06 02:12Z, 실행 `20261106T021218Z`, `guard_pre_receipt_recovery_20261106/kit`): PASS, 필수 465, PASS 470 / NOTE 9 / FAIL 0, EV 714, Adapter discovery 671 OK, e6 판정 75 PASS·NOTE 0, 4단계 E6 필수 PASS, 실제 ARSF R 재시작 e6 2회 + restart 4회, PD 387/0(median 0.234 / p95 0.340 / max 0.843초). 범위: Hermes 소스 dispatch·합성 Handler·실제 SPS 코드와 격리 fixture — 실제 LLM·설치본 전체 loop·Gmail·AWS 검증이 아님. 제한 그대로: background 복구 아님(후속 PRE가 구동), registry 비활성 EV의 재시작+최초 PRE 재전송 보호 한계, A2b·T1·X1 미해결(A2b는 다음 항목에서 해결). 대조 문서: `guard_callback_retry_20261106/UBUNTU1_E6_RECHECK_RESULT.md`.

### 2026-11-06 — 원격 기준선(`ef5e4798`)의 Adapter 시험 실패 4건 해결(policy/legacy 모드 차단 문구 통일, Hermes 원본 dispatch 시험 대역 갱신)

#### 변경 파일과 이유

- 수정 `hermes_plugin/ctrlai_adapter/__init__.py`(`_on_allow_pre_tool_call`의 예외 처리, `_on_router_block`, `_make_policy_router.policy_router`의 예외 처리 — 정적 차단 문구 3곳)
  - 이전 증상: `test_mcp_allow_hook.test_mcp_helper_import_and_observation_failures_block` 실패. `allow_hook` import 실패나 관측(`adapter_entry`) 실패 때 이 모듈의 정적 fallback은 `CTRL+AI policy check did not permit continuation.`을 돌려줬고, 같은 Hook의 정책 DENY 차단은 `allow_hook._BLOCK_MESSAGE` = `CONTRULER policy check did not permit continuation.`(원격 CTRLAI-47이 명칭 정리로 바꿈)이었습니다. 원격은 `allow_hook.py`와 README·`test_allow_hook.py`만 새 명칭으로 바꾸고 `__init__.py`의 fallback 문구와 `test_mcp_allow_hook.py`의 기대값(`allow._BLOCK_MESSAGE`)은 두어, 같은 Hook 결과(block)의 문구가 경로에 따라 달라졌습니다.
  - 원인 분류: 제품 결함(문구 불일치). fallback의 주석이 말하는 "helper 실패를 드러내지 않고 차단"이 지켜지지 않았습니다 — 문구가 다르면 모델/사용자가 "정책 거부"와 "helper 실패"를 문구로 구분할 수 있습니다.
  - 변경과 최종 동작: 세 곳의 정적 문구를 `CONTRULER policy check did not permit continuation.`로 맞췄습니다(`allow_hook._BLOCK_MESSAGE`와 같은 바이트; import 없이 쓰는 literal은 그대로 유지해 helper import 실패 때도 돌아감). 반환 구조(`{"action": "block", "message": …}`)·차단 조건·예외 처리 범위는 바뀌지 않았습니다.
- 수정 `README.md`("병합 전 독립 시험 기록" 절의 "미해결" 한 문장에 2026-11-06 해결 사실만 덧붙임; 시험 로그·작업 일지 추가 없음)
- 수정 `tests/test_allow_hook.py`(정적 차단 기대값 3곳), `tests/test_policy_router.py`(`BLOCK` 상수)
  - 이유: 위 fallback 문구의 기대값을 새 문구로 맞춤. 검사 조건(import 실패·관측 실패·helper 예외 → 정적 block, 전송 없음)은 그대로입니다.
- 수정 `tests/test_allow_hermes_dispatch.py`(`AllowHermesDispatchTests` 3개 시험)
  - 이전 증상: `test_escalate_synthetic_once_blocks_before_tool_execution`(`1 != 0`: 입력 callback 0회), `test_escalate_real_host_wait_uses_approval_key_and_closes_after_once`(`[(5.0, 0.0, [], 0)] != []`), `test_escalate_acquires_current_thread_classic_callback_and_still_blocks`(`'NOT run' not found in 'CONTRULER: Allow once may run this Tool after validation.'`).
  - 원인 분류: 시험 결함 2종. (1) 원격 CTRLAI-47이 넣은 시험 대역 `lambda result, ids: original_poc(result, ids, input_callback=…)`가 원격 CTRLAI-48이 바꾼 제품 호출 `_terminal_escalate_poc(result, expected_ids, tool_name=…, arguments=…)`의 keyword를 받지 못해 `TypeError`를 내고, 제품(`_run_builtin_allow`)이 그 예외를 삼켜 fail-closed 차단했습니다(입력 callback 미호출). 제품은 계약대로 차단한 것이며 결함이 아닙니다. (2) CTRLAI-48이 CLI 안내문(`_INPUT_POC_NOTICE`)을 `… Tool will NOT run (even after once).`에서 `CONTRULER: Allow once may run this Tool after validation.`(README "policy ESCALATE" 절)로 바꿨는데 두 시험의 `assertIn('NOT run', …)`이 옛 문구를 기대했습니다.
  - 변경과 최종 동작: 대역을 `lambda result, ids, **kw: original_poc(…, **kw)`로 바꿔 제품이 넘기는 keyword를 그대로 전달하고, 옛 문구 기대 2곳을 README의 현재 안내문 literal과 같은지 확인하는 검사로 바꿨습니다(`_INPUT_POC_NOTICE` 동일성 검사는 그대로). 시험이 확인하는 보호(입력 `once`라도 resume wrapper가 없으면 원본 Tool 미실행·차단, 승인 캐시·기본 승인 게이트 미사용, Host approval key로 대기 집계·종료, 원본 Handler 0회)는 바뀌지 않았습니다. 돌연변이 확인: `once`가 wrapper 없이 계속되게 제품을 고치면 세 시험이 `… entered execution`으로 실패합니다.

#### 영향을 받는 모드와 호환성

- policy·legacy 모드: Hook이 돌려주는 정적 차단 문구만 바뀜(차단 여부·구조 불변). 정책 DENY 문구와 같은 문자열이 되었습니다.
- guard_control 모드: 변경 없음(`guard_control.py`의 `CTRL+AI guard control: Tool not executed …` 문구·`/control` 해석·callback·ACK·C10·연속성 처리 그대로). ESCALATE·TRANSFORM은 guard_control에서 여전히 미지원 → 원본 Tool 미실행.
- Hook 등록 횟수, 미들웨어, probe, PD·EN 호출 경로: 변경 없음. EV·PD·EN·SPS 코드: 변경 없음.

#### 검증(작업 환경, 사용자 PC 트리와 바이트 단위로 같은 격리 사본)

- 수정 전: 순수 `ef5e4798`과 통합 트리 모두 같은 4건 실패 재현. 수정 후: 4건 모두 통과, `test_mcp_allow_hook`·`test_allow_hook`·`test_policy_router`·`test_allow_hermes_dispatch`(standalone, HTTP 클래스 포함) OK.
- Adapter 전체 discovery, Hermes 원본 dispatch 하네스 5종, 통합 키트(실제 PD·OPA·EN in-process, 15회·장애·C10·재시작): 결과는 작업 폴더 `adapter_upstream_failures_followup_20261106/TEST_RESULTS.md`. 키트는 이 4건을 더 이상 NOTE로 허용하지 않고 정상 통과를 필수로 요구합니다.
- 미실행: 실제 Hermes 설치본·Plugin 배포·실제 LLM·Gmail·AWS DB. 작업 환경 검증 완료, Ubuntu1 대기.
- Ubuntu1 확정(2026-11-05 17:13Z, 실행 `20261105T171307Z`, `adapter_upstream_failures_followup_20261106/kit`): PASS, 필수 384, PASS 389 / NOTE 10 / FAIL 0, EV 714 passed, Adapter discovery 656 OK(skipped 77)·allow-dispatch 68 OK — 해결된 4개 시험 실행·통과 확인, 기존 실패 NOTE 없음. PD 357건 실패 0(median 0.236 / p95 0.331 / max 0.427초). Hermes 소스 dispatch·합성 Handler·실제 SPS 코드와 격리 fixture 범위이며 실제 설치본 전체 loop·LLM·Gmail·AWS 검증이 아님. 대조 문서: `guard_pre_receipt_recovery_20261106/UBUNTU1_ADAPTER_FOLLOWUP_RESULT.md`.

### 2026-11-05 — origin/main `ef5e4798` 통합(fast-forward 뒤 로컬 작업 재적용; 제품 동작 변경 없음)

#### 변경 파일과 이유

- 병합 `hermes_plugin/ctrlai_adapter/__init__.py`
  - 이유: origin/main이 policy 모드에 built-in Tool(terminal/read_file) ESCALATE resume(`terminal_resume.TerminalResume` 미들웨어, CTRLAI-48)과 read_file 처리를 더했고, 로컬에는 guard_control 모드의 loop 연결(POST sink, `_register_loop`, `ctrlai_result_token`)이 있었습니다. `git stash apply`가 자동 병합했고 사람이 `register()` 전체를 확인했습니다.
  - 보존한 동작: `_POST_SINKS`·`_on_post_tool_call`(sink 호출, 예외 종류 로그), `_register_loop`(probe·sink 등록과 unload 해제), guard_control 분기 전부. 원격 동작(policy 분기의 미들웨어 등록, `_make_policy_router(port, terminal_resume)`, `_on_allow_pre_tool_call`의 read_file)도 그대로입니다. 두 모드는 `ctrlai_execution_mode`로 배타적이라 Hook·wrapper·callback이 중복되지 않습니다(`pre_tool_call`·`post_tool_call` 등록 각 1회).
- 병합 `hermes_plugin/ctrlai_adapter/hermes_registry.py`
  - 이유: 원격이 built-in 식별 관측(`BUILTIN_SPECS`, `observe_loaded_builtin_identity`)을 더했고, 로컬에는 MCP Handler probe(`HandlerProbe`, probe 투과 식별)가 있었습니다. import 줄 하나가 충돌해 두 줄을 모두 유지(`import threading` + `MappingProxyType`)했습니다. 나머지는 서로 다른 위치라 자동 병합.
  - 보존한 동작: `_mcp_handler_names`의 probe 투과, probe 설치·해제·sink 전부. 원격의 built-in 식별도 그대로.
- 그 밖의 로컬 Adapter 파일(`guard_control.py`, `guard_loop.py`, `pre_intake.py`, `request.py`, 시험)은 바이트 단위로 통합 전과 같습니다. 원격 파일(`allow_hook.py`, `policy_transport.py`, `terminal_resume.py`, 시험·README)은 원격 그대로이며 로컬 수정을 더하지 않았습니다.

#### 호환성

- 설정·Hook 계약·callback·control 해석·연속성 선언은 바뀌지 않았습니다. 원격의 차단 문구(`CONTRULER policy check …`)는 legacy/policy 모드 전용이며 guard_control 모드의 문구는 그대로입니다.
- 원격이 안고 온 Adapter 시험 실패 4건(`adapter/README.md` "기존 4 FAIL": `test_mcp_helper_import_and_observation_failures_block`, `test_escalate_*` 3건)은 순수 `ef5e4798`에서도 같은 4건이 실패하며 로컬 변경과 무관합니다. 수정하지 않았습니다(다른 담당자 영역).

#### 검증

- 작업 환경: Adapter 전체 discovery 656건(원격 573 + 로컬 83) 중 실패는 위 기존 1건뿐, Hermes 원본 dispatch 하네스(`test_allow_hermes_dispatch.py`는 기존 3건 외 실패 없음), EV 전체 1141 passed, 키트 전체 실행(`guard_merge_preserve_20261105/kit`). 상세는 그 폴더의 `TEST_RESULTS.md`.
- 사용자 Ubuntu1 실행은 대기 중입니다.

### 2026-11-05 — EV 재시작 뒤 세션 연속성 보호(세션 바인딩, 연속성 선언, 연속성 상실 차단)

#### 변경 파일과 이유

- 수정 `hermes_plugin/ctrlai_adapter/request.py`(`build_request`, `_payload`, 새 `_continuity`)
  - 이유: ARSF(EV)는 세션 S(t)를 프로세스 메모리에만 두므로, EV가 재시작하면 같은 `session_id`의 다음 PRE를 **새 세션 S(0)** 으로 평가했습니다(4단계 R2, Ubuntu1 `20261105T083818Z`에서도 재현). Adapter의 PRE에는 이 세션이 어느 서버 상태에 묶여 있는지를 말하는 값이 없었습니다.
  - 동작: `build_request(..., continuity=...)`(선택 키워드)가 `context.continuity`를 넣습니다. `{"session_start": True}`(이 프로세스가 아는 상태가 없는 세션의 첫 호출) 또는 `{"state_epoch": "<EV가 접수 응답에 준 세대>"}`(이후 호출) 두 모양만 받습니다(정확히 한 키, `session_start`는 JSON `true`만, `state_epoch`는 공백 없는 인쇄 가능 ASCII 1~128자). 생략하면 이전과 같은 M-0.3 본문입니다(legacy·policy·pre_intake 외 수신기 계약은 바뀌지 않음).
- 수정 `hermes_plugin/ctrlai_adapter/pre_intake.py`
  - 새 `SessionBindings`(`IntakeStore.bindings`): `session_id → (state_epoch, lost)`. 상한 4096, 오래된 것부터 퇴거(퇴거된 세션은 다음에 `session_start`를 선언하고 EV가 거부함: 안전 쪽).
  - `intake_mcp_call`: 바인딩이 `lost`면 **아무것도 보내지 않고** `continuity_lost`로 차단. 바인딩이 없으면 `session_start`, 있으면 `state_epoch`를 선언해 보냄. 접수 뒤 `_apply_continuity`: (1) 처음 시작한 세션은 FAILED가 아닌 접수에서 **한 번만** 묶음, (2) 접수 FAILED이고 코드가 `SESSION_CONTINUITY_LOST`/`SESSION_CONTINUITY_REQUIRED`면 `lost` 표시 + `continuity_lost`, (3) 묶인 세대와 다른 세대의 응답은 받아들여졌더라도 따르지 않음(`EPOCH_MISMATCH`로 `lost`). 바인딩을 새 세대로 바꾸는 코드는 없습니다.
  - `_input_hash`: `context.continuity`를 제외합니다. 연속성 선언은 호출의 입력이 아니라 처음 보낼 때의 바인딩 상태이므로, 같은 호출의 재전송은 **원본 바이트**(원래 선언)를 다시 보냅니다(`record.continuity`에 처음 선언을 둠).
  - `_check_receipt`: 접수 응답은 기존 6개 키 + `state_epoch`(필수), 상태가 `FAILED`일 때만 `failure {code, retryable}`. 그 밖의 모양은 `response_structure`(→ `transport_failed`, 차단). `IntakeRecord`에 `continuity`·`receipt_epoch`를 두고 `failure_code`를 접수에서 채웁니다.
- 수정 `hermes_plugin/ctrlai_adapter/guard_control.py`: `CONTROL_CONTINUITY_LOST`(= `intake_continuity_lost`) 전용 차단 문구. "서버가 이 세션이 묶인 상태를 들고 있지 않아 연속성을 확인할 수 없음, **복구되지 않음**, 세션은 차단 유지, 새 세션은 명시적으로 시작해야 함"을 말합니다. 그 밖의 제어 흐름은 그대로(연속성 차단은 control을 읽지 않음).
- 수정 `tests/test_request.py`(`test_t08b_continuity_is_optional_exact_and_validated`), `tests/test_pre_intake.py`(가짜 ARSF가 접수 시 연속성을 판정하도록 바꿈 + `ContinuityTests` 8건: 첫 호출 시작 선언·이후 세대 선언, 재전송은 원래 선언, EV 재시작 뒤 거부·미전송·새 세션 정상, Adapter 재시작 뒤 거부(재개 없음), 다른 세대의 수락 응답 불이행, 세대 없는 응답·정상 상태의 failure 거부, 다른 이유의 FAILED는 바인딩 없음, 바인딩 한 번·영구 lost·상한), `tests/test_guard_control.py`(가짜 ARSF 접수 판정 + `/result` ACK + 3건: EV 재시작 뒤 control 읽기 없이 차단·새 세션 정상, Adapter 재시작 뒤 차단, loop 모드에서 거부 호출은 NOT_EXECUTED·callback 불필요), `tests/test_guard_control_hermes_dispatch.py`(가짜 ARSF 접수 판정), `tests/test_pre_intake_handoff.py`(접수에 `state_epoch`).

#### 호환성

- **EV 계약 변경(2026-11-05 EV 변경과 함께 배포해야 함)**: PRE `context.continuity` 필수, 접수 응답 `state_epoch` 필수·`failure` 선택. 구 Adapter + 새 EV: 구 Adapter의 PRE에 `continuity`가 없어 400 → `intake_rejected` → 모든 MCP 호출 차단(실행 없음). 새 Adapter + 구 EV: 구 EV가 `continuity`를 400으로 거부 → `intake_rejected` → 모든 MCP 호출 차단. 어느 쪽도 조용히 보호가 빠지지 않습니다(크게 드러남).
- 설정 추가 없음. Hook 계약·callback 본문·ACK 검사·재시도·세션 순서·control 해석은 바뀌지 않았습니다.
- Adapter 재시작(언로드·재등록) 뒤 기존 세션은 **재개하지 않고 명시적으로 차단**합니다(EV가 `SESSION_CONTINUITY_REQUIRED`로 거부, Adapter가 `continuity_lost`). 새 세션은 Hermes의 새 `session_id`입니다. `lost`를 푸는 API는 없습니다.
- 새 라벨: `intake_continuity_lost`(차단 메시지 `control=intake_continuity_lost` / pre_intake 모드 `intake=continuity_lost`). `IntakeRecord.view()`에 `continuity`·`receipt_epoch`가 늘었습니다. 개인 정보·인자·토큰은 들어 있지 않습니다.
- pre_intake 모드(항상 차단)도 같은 intake 경로라 같은 선언을 보냅니다.

#### 검증

- `test_request.py`, `test_pre_intake.py` 40건, `test_guard_control.py` 28건, `test_guard_loop.py`, Adapter 전체 discovery **488건 OK**(skipped 61), Hermes 원본 dispatch 하네스 5종 OK(작업 환경).
- 실제 EV 프로세스 재시작(TERM·재기동, 신원 확인) 하네스(`restart_harness.py`, 실제 라우터·LinkTable·EV·PD·OPA·EN, Handler 사건은 주입): 수정 전 R2·A1·B1·X1 모두 S(0) 평가·Handler 실행(FAIL), 수정 후 모두 거부(PASS 32/32). 구 Adapter + 새 EV, 새 Adapter + 구 EV 모두 `intake_rejected`로 차단.
- 사용자 Ubuntu1 실행은 대기 중입니다(`C:\googleWorkSpace\guard_loop_restart_protection_20261105\kit`).

#### 남은 제한

- ALLOW를 읽은 뒤 Handler가 시작되기 전·실행 중·callback 전에 EV가 재시작하면 실행 자체는 되돌릴 수 없습니다. callback은 404로 실패해 세션이 차단되고, 새 EV는 그 실행을 모릅니다(결과를 다시 넣지 않음).
- EV의 영속 세션 등록부(`ARSF_SESSION_REGISTRY_PATH`)가 꺼져 있으면 EV와 Adapter가 **둘 다** 재시작한 경우 기존 세션의 `session_start`가 받아들여집니다. Adapter 쪽에서는 알 수 없고, EV readyz가 `session_registry: DISABLED`로 드러냅니다.
- 바인딩 상한(4096) 초과로 퇴거된 세션은 다음 호출에서 거부됩니다(가용성, 안전 쪽).

### 2026-11-05 — 확정된 평가의 재사용 금지, 차단 뒤 실행 증거와 모순되는 NOT_EXECUTED 보류(C10 검토)

#### 변경 파일과 이유

- 수정 `hermes_plugin/ctrlai_adapter/guard_control.py`(`run_guard_control`, `OUTCOME_ALREADY_SETTLED`)
  - 이유: 같은 (session_id, tool_call_id)가 다시 dispatch될 때, LinkTable이 그 기록을 이미 지웠고(정산된 기록은 `max_records` 초과 시 오래된 순으로 삭제) IntakeStore에는 처음 PRE 바이트가 남아 있으면, 같은 바이트를 다시 보내 ARSF가 **결과가 이미 기록된**(`RESULT_RECORDED`) 평가를 돌려주고, 그 평가의 저장된 ALLOW를 읽어 **Handler를 한 번 더 실행**했습니다. Hermes 원본 dispatch(두 경로 모두)로 재현(C10 검토 사례 D2·D2_B). 두 번째 callback은 ARSF가 409로 거부해 세션이 차단됐지만 Tool은 이미 두 번 실행된 뒤였습니다.
  - 동작: 접수 응답의 `status`가 `RESULT_RECORDED`이면 control을 읽지 않고 `intake_already_settled`로 차단합니다. 그 평가가 허용할 수 있는 한 번의 실행은 이미 정산됐으므로, 저장된 결과는 두 번째 실행의 허가가 아닙니다.
- 수정 `hermes_plugin/ctrlai_adapter/guard_loop.py`
  - `_decide`: 접수 상태가 `RESULT_RECORDED`인 기록은 callback 없이 `NOT_REQUIRED`(`EVALUATION_ALREADY_SETTLED`)로 정산합니다. ARSF에 보류된 것이 없고, 보내면 충돌만 납니다. 세션은 계속됩니다.
  - `_withhold`(새 함수)와 `on_post`·`on_probe`·`control_blocked`의 호출: 이 Adapter가 차단한 호출(실행 판정 NOT_EXECUTED)에 대해 **Tool이 실행됐거나 시작됐다는 증거**(차단이 아닌 POST, Handler 진입)가 그 callback 전송 전에 들어오면, NOT_EXECUTED callback을 보내지 않고 `FAILED`(`EXECUTION_CONTRADICTED_BY_POST` / `…_BY_HANDLER_ENTRY`)로 둡니다. ARSF는 그 호출을 보류 상태로 유지하고(사실에 맞음), 세션은 기존 이상 처리로 차단됩니다. 이미 ACK된 callback은 되돌리지 않습니다(이상 기록과 세션 차단만).
  - 이유: 이전에는 차단 시점에 만든 NOT_EXECUTED 본문을, 모순되는 POST가 도착한 뒤에도 그대로 보냈습니다(C10 검토 사례 X1: Hermes의 Hook dispatcher 내부 예외를 주입하면 두 경로 모두 fail-open으로 Handler를 실행함). 실제 지원 경로에서 재현되지는 않았지만, 실행 불가가 확정되기 전에 NOT_EXECUTED를 보내는 지점이라 고쳤습니다.
- 수정 `tests/test_guard_loop.py`: `ContradictionTests` 5건 추가(POST 모순 보류, 진입 모순 보류, 차단 결정 전 진입, ACK 뒤 늦은 증거는 되돌리지 않음, 재전송 접수 `RESULT_RECORDED` → NOT_REQUIRED). 수정 전 코드에서 4건 FAIL(되돌리지 않음은 전후 같음).
- 수정 `tests/test_guard_control.py`: `test_a_replayed_receipt_with_a_recorded_result_blocks_without_a_control_read` 추가. 수정 전 코드에서 ERROR(control을 읽고 continue).

#### 호환성

- 설정·Hook 계약·callback 본문·ACK 검사·재시도·세션 순서는 바뀌지 않았습니다.
- 새 차단 라벨 `control=intake_already_settled`, 새 callback 사유 `EVALUATION_ALREADY_SETTLED`, `EXECUTION_CONTRADICTED_BY_POST`, `EXECUTION_CONTRADICTED_BY_HANDLER_ENTRY`가 추가됐습니다(진단 문자열, 값은 없음).
- 정상 경로(ALLOW→실행, DENY→미실행, 중복 dispatch 거부, Hermes Hook 시간 초과)의 동작은 같습니다.

#### 검증

- `test_guard_loop.py` 39건, `test_guard_control.py` 25건, Adapter 전체 discovery 460건 OK, Hermes 원본 dispatch 하네스 5종 OK(작업 환경).
- C10 검토 하네스(실제 EV·PD·OPA·EN + Hermes 원본 dispatch, 두 경로): 수정 전 필수 45 중 5 FAIL(D2·D2_B 두 번 실행, X1·X1_B 모순 전송, 전체 Handler 2회), 수정 후 모두 PASS. 4단계 장애 키트 회귀는 `CHANGE_AND_TEST_RESULTS.md`(C10 검토 폴더)에 있습니다.
- 사용자 Ubuntu1 실행은 대기 중입니다(`C:\googleWorkSpace\guard_loop_c10_review_20261105\kit`).

#### 남은 제한

- ACK가 끝난 뒤 들어온 실행 증거는 ARSF 기록(NOT_EXECUTED)을 바꾸지 못합니다. 세션만 차단됩니다. ARSF에 모순을 알리는 계약이 없습니다.
- Hermes의 Hook dispatcher 자체가 예외를 내면 두 경로 모두 fail-open이라 Adapter의 반환값이 전혀 쓰이지 않습니다(세션 차단도 무시됨). Hermes 소스는 바꾸지 않았습니다.
- Hermes Hook 시간 초과(기본 30초) 뒤 버려진 Adapter worker가 늦게 끝내면 NOT_EXECUTED callback은 READY로 남아 같은 세션의 다음 PRE가 보낼 때까지 전달되지 않습니다(다음 작업 후보).
- 기록 보존 수(LinkTable 512, IntakeStore 256)의 차이에 기대는 구조는 그대로입니다. 이번 수정은 그 차이가 드러나도 두 번째 실행을 막습니다.

### 2026-11-04 — 결과 callback 경로의 예상 밖 예외 진단 로그(4단계 장애 검증)

#### 변경 파일과 이유

- 수정 `hermes_plugin/ctrlai_adapter/guard_loop.py`(`LinkTable.drive`)
  - 이유: 4단계 장애 검증에서 callback HTTP 교환 중 전송 오류가 아닌 예외가 나면 **로그가 하나도 남지 않음**을 Hermes 소스 dispatch로 재현했습니다(사례 X1). 기록은 `RETRYABLE`/`INTERRUPTED`로 남고 다음 PRE가 재전송해 정산되므로 안전 문제는 아니지만, 원인을 알 수 없었습니다.
  - 동작: 예외 **종류 이름만** 로그에 남깁니다(`callback interrupted by <type>, kept <state> evaluation=… execution=…`). 예외 문구·본문·토큰은 남기지 않습니다. 예외는 이전과 똑같이 호출자에게 전파되고, 기록 상태·재시도·상한은 바뀌지 않습니다.
- 수정 `hermes_plugin/ctrlai_adapter/__init__.py`(`_on_post_tool_call`)
  - 이유: POST Hook의 loop sink 예외를 `pass`로 삼켜 같은 이유로 흔적이 없었습니다.
  - 동작: 예외 종류 이름만 로그(`POST sink failed (<type>)`). Hermes에 돌려주는 값(None)과 Tool 결과 경로는 그대로입니다.
- 수정 `tests/test_guard_loop.py`: `UnexpectedExceptionTests` 2건 추가(예외 전파 유지, RETRYABLE 유지, 다음 PRE 재전송으로 1번 반영, 로그에 종류만 있고 문구 없음 / POST sink 실패 로그). 수정 전 코드에서는 2건 모두 FAIL, 수정 후 PASS.

#### 호환성

- 설정·Hook 계약·callback 본문·ACK 검사·재시도 횟수와 간격·세션 순서는 바뀌지 않았습니다. 로그 줄이 늘 뿐입니다.

#### 검증

- `test_guard_loop.py` 34건 통과(기존 32 + 새 2). Adapter 전체 discovery와 Hermes 소스 dispatch 하네스는 4단계 결과 문서(`CHANGE_AND_TEST_RESULTS.md`)에 적었습니다.
- 4단계 장애 사례(작업 환경, 실제 EV·PD·OPA·EN + Hermes 소스 dispatch + 시험용 프록시 주입)에서 수정 전에는 X1의 로그 검사 1건만 FAIL, 수정 후 모든 필수 검사 PASS.
- 사용자 Ubuntu1 실행은 대기 중입니다(작업 폴더 `C:\googleWorkSpace\guard_loop_stage4_faults_20261104`의 키트).

#### 바꾸지 않은 것과 남은 제한

- 빠르게 실패하는 연결 거부가 약 4초 이어지면 기본 설정(전송 기한 5초, 누적 8회)에서 한 번의 전송 안에 시도가 소진되어 `RETRY_EXHAUSTED`로 세션이 영구 차단됩니다. 안전 쪽 실패이지만 회복 경로(다음 PRE의 재전송)에 닿지 않습니다. 재시도 정책 변경은 담당 결정 사항이라 바꾸지 않았습니다.
- PRE의 202 응답이 유실되면 Adapter는 평가 ID를 몰라 정산할 수 없고, EV는 그 호출을 계속 보류해 세션의 다음 호출이 모두 `SESSION_BUSY`로 차단됩니다(회복 불가, 안전 쪽).
- 결과 연결 기록은 여전히 프로세스 메모리에만 있습니다. 언로드·재시작 뒤 복구는 없습니다.

### 2026-11-03 — 검증 상태 갱신: 최소 Guard loop 사용자 Ubuntu1 결과(코드 변경 없음)

이 항목은 **코드 변경이 아니라 검증 상태·설명의 후속 기록**입니다. 아래 "최소 Guard loop" 항목의 "사용자 Ubuntu1 실행(키트 준비, 사용자 실행 대기)" 문구는 작성 당시 상태로 그대로 둡니다.

#### 변경 파일과 이유

- 수정 `CHANGELOG.md`(이 항목 추가): 최소 Guard loop의 사용자 Ubuntu1 실행 결과와 남은 제한을 기능 설명 옆에 연결하기 위해 추가했습니다. 실행 대기로 남아 있던 상태를 후속 기록으로 갱신합니다. 제품 코드·시험·설정은 바뀌지 않았습니다.

#### 검증된 것

- 실행 ID `20261103T070038Z`, 사용자 Ubuntu1(WSL), Python 3.12.3, OPA 1.22.0, 지원 Hermes 소스 `d923a5eb`. 필수 검사 29개 모두 PASS.
- 검증 기준은 HEAD `907ac36`만이 아닙니다. 당시 미커밋 변경을 포함한 저장소 파일 543개(`.env` 제외)의 manifest와 일치를 사전 점검에서 확인했습니다.
- 경로는 실제 EV·PD·OPA·EN, 격리 JSON fixture의 SPS, 저장소 Adapter, Hermes 소스 dispatch입니다. 다음 순서를 확인했습니다.
  - PRE
  - Handler 실행 관측(probe 진입·종료)
  - POST 연결
  - 결과 callback
  - EV ACK(`RESULT_RECORDED`)
  - 같은 세션의 다음 PRE
- 두 번째 평가의 CARRIES `["message-A"]`(출처는 첫 호출)와, 결과 반영 전후 첫 평가의 PEI/D1 본문 불변(응답 봉투 `status` 제외)을 확인했습니다.
- DENY·ESCALATE 뒤 다음 PRE, `""`와 `null` 결과 구분도 실제 체인에서 확인했습니다.
- 증빙 자료 위치는 작성자의 작업 폴더 `C:\googleWorkSpace\guard_loop_result_callback_20261103`입니다. 저장소를 받는 팀원의 실행 의존성이 아닙니다.

#### 검증되지 않은 것과 제한

- Handler는 합성 시험 Handler입니다. 실제 설치본 Plugin, Hermes LLM 대화, Gmail, AWS DB 검증이 아닙니다.
- 같은 세션 동시성 점검의 실행 이벤트는 fixture가 주입했습니다(router·순서·ARSF는 실제). 실제 Agent 동시 batch와 실제 Hook timeout은 실행하지 않았습니다.
- callback 재전송·응답 유실·충돌·인증 실패, TRANSFORM, 늦은 ALLOW는 단위·scripted 시험으로만 확인했습니다.
- 결과 연결 기록은 프로세스 메모리에만 있습니다. 재시작·unload 뒤 미전송 결과의 복구는 보장하지 않으며, 영속 저장은 구현하지 않았습니다.
- 당시 실행 키트는 서버 종료·임시 토큰 삭제를 수행만 하고 사후 확인 기록이 없었습니다. 오류 문자열 노출 검사도 없었습니다. 보완은 후속 키트에서 다룹니다.
- 첫 호출 쌍의 SEC-INV-04 결과는 `INDETERMINATE`입니다. 위반 여부를 확정할 수 없다는 뜻이며 "위반 아님"(`NOT_VIOLATED`)과 다릅니다.

### 2026-11-03 — 최소 Guard loop: 실행 관측·결과 callback·세션 순서(guard_control 모드)

PRE → 통제 결과 → Hermes 실행(또는 차단) → 실행 관측 → EV `/result` → ACK → 같은 세션의 다음 PRE를 한 호출 단위로 연결했습니다. `guard_control` 모드에 결과 쓰기 토큰(`ctrlai_result_token`)을 설정했을 때만 동작하며, 설정하지 않으면 이전 동작(callback 없음)과 같습니다.

#### 변경 파일과 이유

- 신규 `hermes_plugin/ctrlai_adapter/guard_loop.py`: 호출별 연결 기록(`LinkRecord`)·세션 순서·실행 상태 판정·결과 callback 송신을 맡는 `LinkTable`을 만들었습니다. 연결은 `(session_id, tool_call_id)` 정확 일치로만 하고, Tool 이름·POST 도착 순서·"가장 최근 PRE"로는 하지 않습니다.
- 수정 `hermes_plugin/ctrlai_adapter/hermes_registry.py`: Hermes는 Handler 진입 신호를 주지 않습니다(POST의 status는 결과 문자열에서 유도되고, 실행 middleware는 단락될 수 있고, `registry.dispatch`는 Handler 예외를 오류 JSON으로 바꿈). 그래서 확인된 native-MCP 항목 하나의 `entry.handler`를 관측 전용 `HandlerProbe`로 감쌉니다. 원본을 같은 인자로 정확히 한 번 호출하고 반환값·예외를 그대로 돌려주며, 원본의 signature를 그대로 보여 Hermes가 같은 kwargs를 넘기게 합니다. 어느 호출인지는 Hermes가 dispatch 동안 묶어 두는 `tools.approval_context`의 ContextVar(`_approval_session_id`, `_approval_tool_call_id`)에서 읽습니다. MCP 식별 검사는 이 모듈이 설치해 표에 기록한 probe만 원본으로 따라가 **원본에 같은 검사**를 합니다. 다른 감싸기는 이전처럼 `handler_mismatch`입니다. 재설치·중복 감싸기 방지, unload 시 원본 복원을 넣었습니다.
- 수정 `hermes_plugin/ctrlai_adapter/guard_control.py`: 결과 토큰이 있으면 PRE 전에 세션 순서 대기(전체 deadline 안), 모든 차단을 그 호출의 NOT_EXECUTED로 기록, ALLOW는 probe 설치에 성공했을 때만 계속하도록 했습니다(실패 시 `loop_observation_unavailable`로 차단). 새 차단 표지 `loop_*`(`loop_session_order_timeout`, `loop_session_blocked`, `loop_duplicate_call`, `loop_link_capacity`, `loop_unloaded`, `loop_invalid_ids`).
- 수정 `hermes_plugin/ctrlai_adapter/__init__.py`: POST Hook이 기존 관측 저장 뒤 loop sink에 같은 payload를 넘깁니다(sink 실패는 Hermes 동작을 바꾸지 않음). 설정 `ctrlai_result_token`, `ctrlai_result_deadline_seconds`, `ctrlai_unknown_settle_seconds`를 읽고, unload 때 sink 해제·probe 원복·기록 폐기를 합니다.
- 신규 `tests/test_guard_loop.py`: 가짜 loopback ARSF `/result`로 판정·callback·순서·용량·unload와 probe의 인자/반환/예외 보존을 검증합니다(32건).
- 신규 `tests/test_guard_loop_hermes_dispatch.py`: Hermes 소스 dispatch + Hermes 실제 `tools/approval_context.py`로 PRE·probe·POST·callback을 제품 코드 그대로 검증합니다. scripted 11건, 실제 ARSF 4건(환경 변수 필요).
- 수정 `tests/test_guard_control.py`: 등록 시 읽는 설정 목록에 새 세 키를 추가하고, 결과 토큰이 없으면 loop가 꺼짐(`links is None`)을 확인합니다. 기존 기대값 변경은 이것뿐입니다.

#### 실행 상태 판정(증거)

| 판정 | 근거 |
| --- | --- |
| `EXECUTED` | probe가 이 호출의 Handler 진입과 종료(반환 또는 예외)를 관측 |
| `NOT_EXECUTED` | 이 Adapter의 PRE Hook이 차단을 반환(Hermes `_pre_dispatch_guards`·`_dispatch_authorized_once`는 차단 시 dispatch 전에 반환), 또는 POST `blocked`이고 진입 관측 없음 |
| `EXECUTION_UNKNOWN` | POST ok/error인데 probe 관측 없음, 또는 POST timeout/cancelled이고 settle 시간까지 진입 없음 |
| 미결정(닫지 않음) | Handler가 진입했고 아직 종료하지 않음. 그동안 그 세션의 새 PRE는 막힙니다 |

결과는 EXECUTED일 때만 POST의 `result`를 Hermes가 준 값 그대로(str 또는 dict) 보냅니다. `""`는 실제 빈 결과입니다. 전달하지 못하면 `null`이고 이유를 기록합니다(`POST_NOT_RECEIVED`, `POST_STATUS_TIMEOUT`, `RESULT_TOO_LARGE`, `RESULT_NOT_SERIALIZABLE`, `RESULT_TOO_DEEP`, `RESULT_UNSUPPORTED_TYPE`, `RESULT_NOT_PROVIDED`). 잘라내거나 문자열로 바꾸지 않습니다.

#### 공개 계약·설정·호환성 영향

- EV `/result` 계약(5필드)은 그대로입니다. 새 HTTP 필드는 없습니다.
- 새 Plugin 설정 3개(위). `ctrlai_result_token`이 `ctrlai_control_token`과 같으면 설정 거부(거부 callback 등록, 실행 안 됨).
- loop가 켜진 경우 같은 `(session_id, tool_call_id)`의 두 번째 PRE는 차단합니다(`loop_duplicate_call`). loop가 꺼진 경우의 동일 요청 재전송 동작은 그대로입니다.
- MCP 항목의 `entry.handler`가 실행 중에는 probe 객체입니다. 이 Adapter의 식별 검사는 자신이 설치한 probe만 인정합니다. Hermes 자체 코드 중 MCP handler의 함수 동일성에 의존하는 다른 경로는 d923a5eb에서 찾지 못했습니다(정적 확인).

#### 검증 범위

- 작업 환경(클라우드, Python 3.13.16, Hermes d923a5eb 소스): Adapter 전체 discovery 452건 OK(skip 61), `test_guard_loop.py` 32건, `test_guard_control.py` 24건, loop dispatch scripted 15건 중 11건 실행·4건(실제 ARSF 전용) skip, 기존 guard_control dispatch·allow·HTTP DENY·MCP identity 하네스 OK.
- 작업 환경 실제 체인(SPS fixture + EV pd-inprocess-enforce + PD/OPA 1.22.0 + EN + HTTP): 실제 loop 4건 OK, 같은 세션 동시성·대기 상한·독립 세션 점검 PASS. 상세는 작업 폴더 `guard_loop_result_callback_20261103`의 보고서.
- 미검증: 실제 Hermes 설치본 Plugin, Agent의 동시 tool batch(`agent/tool_executor.py`) 경로, Gmail·LLM, Hermes hook timeout이 실제로 발생하는 경우, 사용자 Ubuntu1 실행(키트 준비, 사용자 실행 대기).

#### 남은 제한

- 기록은 프로세스 메모리에만 있습니다. 재시작·unload 시 미전송 결과는 사라지고(개수만 셈), ARSF의 그 평가는 pending으로 남아 같은 세션 다음 PRE는 ARSF에서 `SESSION_BUSY`로 실패합니다.
- 영구 실패(401/403, 형식 오류, 충돌, 재시도 소진)한 세션은 unload 전까지 막힙니다.
- POST 없이 Handler가 끝난 호출은 settle 시간 뒤 `EXECUTED` + `null`(`POST_NOT_RECEIVED`)로 보냅니다. 진입 없이 timeout된 호출을 UNKNOWN으로 보낸 뒤 늦게 진입하면 그 세션을 막습니다.
- PRE 전체 시간(세션 대기 + 접수 + 통제 조회)은 `ctrlai_control_deadline_seconds` 하나로 묶이며 Hermes `plugins.hook_callback_timeout`(기본 30초)보다 작아야 합니다. POST Hook의 callback 시간 `ctrlai_result_deadline_seconds`(기본 5초, 최대 20초)도 같습니다.

### 2026-11-03 — Git 공유 전 변경 파일 대조 및 누락 이력 보완

이 항목은 현재 HEAD `8b74b29` 대비 Adapter의 수정·신규 파일을 대조하여 누락된 설명을 보완한 기록입니다. 아래 기능을 모두 오늘 구현했다는 뜻이 아닙니다. 기존 2026-10-29·10-30·11-02 항목은 당시 이력으로 보존합니다.

#### 변경 파일별 생성·수정 이유

- 수정 `hermes_plugin/ctrlai_adapter/__init__.py`: PRE 접수 이후 최종 통제 결과까지 연결하기 위해 `guard_control` 등록 분기를 추가했습니다. 설정 오류 시 차단을 유지하고 기존 모드와 POST 관측 등록은 보존합니다.
- 수정 `hermes_plugin/ctrlai_adapter/pre_intake.py`: 기존 PRE 접수를 guard_control에서도 재사용하도록 분리하고, 같은 요청의 평가 ID와 통제 결과를 연결할 기록 필드를 추가했습니다. 응답 1.0에 맞춰 decision_id·message·transform·failure 등을 보관하며 자동 결과 callback은 추가하지 않았습니다.
- 신규 `hermes_plugin/ctrlai_adapter/guard_control.py`: HTTP 202를 실행 허가로 취급하지 않고 최종 `/control` 결과를 제한 시간 안에 조회·검증하기 위해 만들었습니다. 현재 계약은 응답 1.0이며 유효한 ALLOW/CONTINUE만 실행을 계속합니다.
- 수정 `README.md`: 새 모드의 사용 범위, 응답 1.0, 관련 코드·시험 목록과 실행 명령을 안내하기 위해 보완했습니다. 상세 실험 기록은 별도 문서로 분리합니다. 기존 시험 합계 표의 오래된 숫자는 현재 전체 통과 건수의 근거로 사용하지 않습니다.
- 수정 `HANDOFF.md`: ESCALATE·TRANSFORM 수신 구현을 승인·재개·수정 안내 워크플로 구현으로 오해하지 않도록, 수신·보관과 미구현 후속 작업을 구분하는 행을 추가했습니다.
- 신규 `docs/ARSF_PRE_INTAKE.md`: PRE 요청 형식·설정·202 접수 의미·재전송·실패·미해결 호출 제한을 README와 분리해 설명하기 위해 만들었습니다. 실제 설치본 PRE 접수 확인 기록과 Tool Search 브리지 주의사항도 포함합니다. 저장소 밖 자료 경로는 작성자의 과거 증빙 위치이며 실행 의존성이 아닙니다. 초기 요약과 후속 실환경 기록은 각각의 작성 시점·범위를 구분해 읽어야 합니다.
- 신규 `docs/HERMES_MCP_COMPATIBILITY.md`: MCP 원래 서버·Tool 이름 식별이 의존하는 Registry·handler 구조와 지원 버전, 비호환 버전, 소스 시험 재현법을 별도로 관리하기 위해 만들었습니다. 합성 handler만으로는 실제 Hermes 버전 차이를 발견하지 못했던 점을 설명합니다. 소스 호환성 시험과 실제 설치본 검증은 구분합니다.
- 신규 `tests/test_pre_intake.py`: 202 접수·동일 요청 재전송·입력 충돌·잘못된 응답·통신 실패와 Plugin 등록을 외부 Tool 실행 없이 검증하기 위해 만들었습니다. FakeContext는 현재 등록 경로의 POST·unload 연결도 수용합니다. 가짜 loopback ARSF 시험이며 실제 Hermes·SPS·callback loop 검증을 대신하지 않습니다.
- 신규 `tests/test_hermes_source_mcp_identity.py`: 실제 Hermes 소스의 등록 함수·handler 생성 함수를 사용해 MCP 식별 근거를 검증하기 위해 만들었습니다. 서버 이름·정규화된 Tool 이름·변조와 미등록 사례를 확인하고, 지원하지 않는 handler 형태는 명시적으로 실패시킵니다. 외부 MCP 서버나 실제 Tool을 실행하는 시험은 아닙니다.
- 신규 `tests/test_guard_control.py`: 통제 조회 설정·상태·ID·시간 제한·응답 1.0 구조와 네 Decision 처리를 가짜 서버로 회귀 검증하기 위해 만들었습니다. ALLOW 이외의 실행 방지와 payload 보존을 확인합니다.
- 신규 `tests/test_guard_control_hermes_dispatch.py`: 파서 통과만으로 실제 Hook의 실행 계속·차단이 입증되지 않으므로, Hermes 소스 dispatch에서 합성 Handler 도달 횟수와 인자 보존을 확인하기 위해 만들었습니다. scripted 서버 시험과 별도 설정이 필요한 실제 ARSF 시험을 구분합니다.
- 수정 `tests/test_allow_hermes_dispatch.py`: Python 3.12 표준 라이브러리의 없는 선택 모듈 탐색을 시험 격리 위반으로 오판하던 오류를 수정했습니다(상세는 11-02 항목). 또한 DENY 전용 서버를 쓰는 `HttpDenyHermesDispatchTests`가 상속한 ALLOW 시험을 그대로 실행해 생기던 모순을 제거했습니다. 해당 상속 메서드만 비활성화하며 ALLOW 검증 자체를 제품 코드에서 제거한 것이 아닙니다.
- 수정 `CHANGELOG.md`: 제품 코드뿐 아니라 문서·회귀 테스트도 기록하도록 머리말을 정정하고, 위 누락 파일·시험 수정 이유를 추가했습니다. 응답 버전 불일치의 영향은 guard_control 모드로 한정하고 과거 9키 계약에 후속 변경 안내를 추가했습니다.

#### 현재 검증과 남은 범위

- 이 대조 작업에서는 문서만 수정했으며 시험을 새로 실행하지 않았습니다. 기존 시험 결과는 각 날짜의 실행 환경과 범위를 따릅니다.
- `_wmi` 수정 후 작업 환경의 회귀 결과와 사용자 Ubuntu1의 재실행 결과는 별개입니다. 사용자 Ubuntu1 재검증 완료로 기록하지 않습니다.
- PD의 EN 공통 함수 전환과 EV 대응, 자동 결과 callback·세션 직렬화·연속 상태 계산, 승인·수정 워크플로 및 최신 Adapter 설치본 배포 완료를 주장하지 않습니다.
- 외부 로그·토큰·개인 설정·일회성 검증 키트는 이 변경 목록의 공유 파일에 포함하지 않습니다.

### 2026-11-02 — 시험: Hermes dispatch 하네스 import 제한이 Python 3.12의 `_wmi` 선택 탐색을 위반으로 처리하던 문제

이 항목은 시험 파일 변경입니다. 작업 지시(Adapter 안의 모든 파일 변경 기록)에 따라 기록합니다. 제품 코드(`hermes_plugin/`)는 바뀌지 않았습니다.

#### 왜 필요했는지

- 사용자 Ubuntu1(Python 3.12.3, Hermes d923a5eb)에서 `test_guard_control_hermes_dispatch.py`와 이를 쓰는 dispatch 점검이 모두 `setUpClass`에서 멈췄습니다. 오류는 `PermissionError: Isolated test forbids unexpected import: _wmi`입니다.
- 경로: Adapter `request.py`의 `from uuid import ...` → 표준 라이브러리 `uuid` → `platform` → `platform.py`의 `try: import _wmi` / `except ImportError` → 시험의 `SourceAllowlist.find_spec()`.
- 원인: Python 3.12의 `sys.stdlib_module_names`에는 Windows 전용 `_wmi`가 없습니다(3.13에는 있음). 그래서 이 탐색이 표준 라이브러리로 인정되지 않고 위반으로 처리됐습니다. 표준 라이브러리 자신이 실패를 예상하고 처리하는 import인데도 시험이 먼저 중단됐습니다.
- 그 결과 Handler 실행 여부를 측정하지 못했습니다. 이것은 "실행 0회"가 아니라 "측정 안 됨"입니다.

#### 변경 파일과 내용

- 수정 `tests/test_allow_hermes_dispatch.py`
  - `STDLIB_DIR`, `ABSENT_STDLIB_PROBES`, `absent_stdlib_probe()`를 추가했습니다.
  - `SourceAllowlist.find_spec()`은 아래 조건을 **모두** 만족하는 import에만 일반 import와 같은 `ModuleNotFoundError`를 냅니다. 그 이름은 `ABSENT_STDLIB_PROBES`에 남습니다.
    - 최상위 이름이다(하위 모듈 아님).
    - import를 시도한 코드가 이 인터프리터의 표준 라이브러리 파일이다. 이때 import 장치(frozen bootstrap, `importlib` 패키지)는 건너뛰고 판단하며, `site-packages`·`dist-packages`는 제외한다.
    - 그 모듈이 built-in, frozen, 표준 라이브러리 경로(`lib-dynload` 포함) 어디에도 없다.

#### 동작과 시험 방식의 변화

- 그대로 거부되는 것(`PermissionError`, `VIOLATIONS`에 기록):
  - 허용 목록 밖에 실제로 있는 모듈
  - Hermes·Adapter·시험 코드가 시도한 import(없는 모듈 포함, `importlib.import_module()` 경유 포함)
- 파일·디렉터리·소켓·프로세스·스레드 제한은 바뀌지 않았습니다.
- Python 3.13처럼 `_wmi`가 `sys.stdlib_module_names`에 있는 버전에서는 기존 분기를 그대로 탑니다.
- 정상 표준 라이브러리 import의 의미는 바뀌지 않습니다.

#### 호환성 영향

- 제품 코드, 공개 계약, README의 실행 방법은 바뀌지 않았습니다.
- 이 하네스를 쓰는 `tests/test_guard_control_hermes_dispatch.py`에도 같은 수정이 적용됩니다.

#### 검증 범위

- 작업 환경(클라우드)에서 확인했습니다.
  - Python 3.11.17, 3.12.3, 3.13.16
  - Hermes는 upstream에서 받은 d923a5eb(v0.22.2) 사본입니다. 사용자 Ubuntu1의 설치 사본이 아닙니다.
- 수정 전 3.12.3에서 Ubuntu1과 같은 `_wmi` 오류를 재현했습니다.
- 수정 후 결과:
  - `test_allow_hermes_dispatch.py`: 15건, skip 9
  - `HttpDenyHermesDispatchTests`: 9건, skip 5
  - `test_guard_control_hermes_dispatch.py`: 16건, skip 5. scripted 11건이 모두 실행됐습니다.
  - `test_hermes_source_mcp_identity.py`: 15건 통과
- 별도 점검(저장소 밖)에서 차단이 유지되는지 확인했습니다. 없는 외부 모듈, 시험 코드가 직접 import한 `_wmi`, 허용 목록 밖 Hermes 모듈은 모두 `PermissionError`였습니다.
- 사용자 Ubuntu1 재실행 결과는 아직 없습니다.

### 2026-11-02 — guard_control: ARSF 통제 응답 1.0 수용 (EN 정상 결과 4종)

#### 왜 필요했는지

- ARSF `/control`이 9키 응답(최상위 decision·directive·block_reason, ESCALATE·TRANSFORM은 BLOCK으로 표시)에서 `control_schema_version` "1.0" 응답으로 바뀌었습니다. Enforcement의 정상 결과(ALLOW/CONTINUE, DENY/BLOCK, ESCALATE/REQUEST_USER_DECISION + message, TRANSFORM/REQUEST_REVISION + transform)를 의미와 필드 그대로 `result`에 담습니다.
- 이 변경은 응답 계약의 **비호환 변경**이라 ARSF 서버와 Adapter 파서를 함께 바꿨습니다.

#### 변경 파일과 이유

- 수정 `hermes_plugin/ctrlai_adapter/guard_control.py`
  - 응답 본문 `{control_schema_version, evaluation_id, control_status, result, failure}`만 받습니다. 버전이 정확히 문자열 "1.0"이 아니면(이전 9키 응답 포함) `unsupported_version`으로 차단합니다.
  - PENDING은 `result`·`failure`가 모두 null, FAILED는 `failure`(`code`, boolean `retryable`, `stage`)만, READY는 `result`만 있어야 합니다. 어긋나면(PENDING에 ALLOW가 붙은 경우 등) `structure`로 차단합니다.
  - `result` 검증
    - 최상위 키가 정확해야 합니다. 공통 5개(`tool_call`, `decision_id`, `evaluation_id`, `decision`, `directive`)에 ESCALATE는 `message`, TRANSFORM은 `transform`이 붙고, 둘을 함께 담으면 거부합니다.
    - Decision–directive 조합 4개만 허용합니다.
    - `tool_call` 세 ID와 바깥·안쪽 `evaluation_id`가 이 호출의 PRE 기록과 같아야 하고, `decision_id`는 공백이 아닌 문자열이어야 합니다.
    - message: `title`은 비어 있지 않은 문자열, `risks`·`unchecked`는 비어 있지 않은 문자열의 배열이고 둘 다 비면 거부합니다.
    - transform: `operation`은 TARGETS_REDUCE, `target` 키는 필수이고 문자열 또는 null, `max`는 0 이상 정수(소수부 없는 실수 허용, bool 거부), `current`는 없음·null·0 이상 정수, `instruction`은 비어 있지 않은 문자열입니다.
    - 중첩 객체의 추가 필드는 그대로 보존합니다.
  - 처리
    - 유효한 ALLOW/CONTINUE만 계속(`None`)합니다.
    - DENY는 `deny`로 차단합니다.
    - ESCALATE는 `user_decision_unsupported`, TRANSFORM은 `revision_unsupported`로 차단합니다. 정상 결과로 받아 기록하지만 승인·수정 워크플로가 없다는 뜻입니다.
    - 형식 오류(`structure`), 버전 불일치(`unsupported_version`), 실패(`failed`)와는 라벨이 다릅니다.
  - ESCALATE·TRANSFORM 차단 메시지에는 승인 기능·수정 기능이 없어 원본을 실행하지 않았다는 사실만 씁니다. "승인 대기 중"이라고 쓰지 않고, PD의 message·instruction도 넣지 않습니다. Adapter는 원본 인자를 바꾸지 않고, 새 Tool Call을 만들지 않으며, NOT_EXECUTED callback도 만들지 않습니다.
  - 응답 크기 상한(16 KiB), 전체 deadline, 요청별 timeout, poll 간격, 늦은 ALLOW 미사용은 그대로입니다.
- 수정 `hermes_plugin/ctrlai_adapter/pre_intake.py`
  - `IntakeRecord`의 control 필드를 응답 1.0에 맞췄습니다.
    - 추가: `control_schema_version`, `control_decision_id`, `control_message`, `control_transform`, `control_failure`
    - 삭제: `control_block_reason`
  - decision·ID·message·transform·failure는 **검증을 통과한 응답에서만** 보관합니다. `control_view()`는 복사본을 돌려줍니다.
  - pre_intake 모드의 동작과 `view()`는 바뀌지 않았습니다.
- 수정 `README.md`, `HANDOFF.md`
  - guard_control 응답 1.0, ESCALATE·TRANSFORM 수용과 미구현 워크플로, 시험 수를 반영했습니다.
  - README의 "Adapter 합계" 행(329개·17개 파일)은 이번 변경 전부터 실제 파일 수와 달랐으며, 이번에 고치지 않았습니다.
- 수정 `tests/test_guard_control.py`, `tests/test_guard_control_hermes_dispatch.py`
  - 시험 대역 응답을 1.0 형식으로 바꿨습니다.
  - 다음 시험을 추가했습니다: ESCALATE·TRANSFORM 수용·보관·미실행, 인자 불변, 경계값, 상태/결과 불일치, message·transform 오류, 버전 불일치(이전 9키 응답 포함).

#### 호환성 영향

- 응답 계약: **비호환.**
  - 새 Adapter의 guard_control 모드는 이전 9키 ARSF 응답을 받으면 해당 호출을 차단합니다.
  - 이전 guard_control Adapter는 새 ARSF 응답을 받으면 키 불일치로 해당 호출을 차단합니다. 다른 모드 전체에 대한 설명은 아닙니다.
  - 어느 쪽이든 잘못된 허가는 없고, 실행이 막힙니다.
  - 이전 형식으로 되돌아가는 자동 fallback은 넣지 않았습니다.
- 배포·롤백
  - ARSF(EV) 서버와 Adapter Plugin 설치 사본을 함께 바꾸고, Hermes를 재시작합니다.
  - 되돌릴 때도 두 쪽을 함께 되돌립니다.
- 설정: 새 설정 키는 없습니다. 기존 `ctrlai_*` 설정은 그대로입니다.
- 다른 모드: legacy, policy, pre_intake, G3의 의미는 바뀌지 않았습니다.

#### 검증 범위

- Fake ARSF 단위 시험 `test_guard_control.py`
- Hermes 소스 dispatch 경계(합성 MCP Handler) `test_guard_control_hermes_dispatch.py`
- 실제 ARSF·실제 PD/OPA·실제 EN을 쓴 loopback dispatch(Decision 4종과 실패)
- 제외: 실제 Hermes 설치본, 실제 Plugin 배포, 실제 Gmail. 사용자 승인·재개와 Agent 수정 요청은 구현하지 않았습니다.

### 2026-10-30 — guard_control 모드 추가 (ARSF 최종 통제 결과 연결)

> 아래는 최초 도입 당시의 9키 응답 동작입니다. 현재 응답 계약은 2026-11-02 항목의 1.0 형식으로 변경되었습니다.

#### 왜 필요했는지

- `pre_intake`는 ARSF의 HTTP 202 접수를 검증한 뒤에도 항상 차단하고, `policy`는 개발 Receiver의 HTTP 200 결정 응답만 받습니다. 접수된 평가의 **최종 통제 결과**(Decision + Enforcement directive)를 Hermes 실행의 계속/차단으로 연결하는 경로가 없었습니다.
- ARSF(Contruler 과도기 프로세스)에 추가된 `GET /v1/runtime/evaluations/{evaluation_id}/control`(별도 Bearer 토큰)을 읽어, 검증된 ALLOW/CONTINUE일 때만 Hermes에 계속을 반환합니다.

#### 변경 파일과 이유

- 신규 `hermes_plugin/ctrlai_adapter/guard_control.py`
  - PRE 접수는 `pre_intake`의 요청 생성·`IntakeStore`·202 검증·동일 바이트 재전송을 그대로 사용합니다(`intake_mcp_call`).
  - 접수 뒤 보관한 `evaluation_id`로 통제 결과를 전체 deadline 안에서 반복 조회합니다(PENDING이면 간격을 두고 재조회). 조회에는 `ctrlai_control_token`을 Bearer로 보냅니다.
  - 계속(`None`) 조건은 하나뿐입니다: HTTP 200, 9개 키 정확 일치, `request_id`·`session_id`·`call_id`·`evaluation_id`가 보낸 값과 일치, `control_status=READY`, `decision=ALLOW`이면서 `directive=CONTINUE`. 그 외(DENY/BLOCK, ESCALATE·TRANSFORM/BLOCK, FAILED, deadline 내 PENDING, ID 불일치, 모순된 쌍, 여분·누락 키, 비200, 형식 오류, 통신 실패, 접수 실패)는 모두 `action: block`입니다.
  - 차단 메시지에는 outcome 라벨만 담고 ID·인자·토큰·서버 본문은 담지 않습니다. 통제 결과(상태·decision·directive·block_reason·outcome)는 `IntakeRecord`에 보관해 후속 단계(PRE↔POST 연결·결과 callback)가 쓸 수 있게 했습니다(`control_view()`).
- 수정 `hermes_plugin/ctrlai_adapter/pre_intake.py`
  - 접수 로직을 `intake_mcp_call()`로 분리(동작 불변; `run_mcp_intake`는 이를 호출한 뒤 항상 차단), `_exchange()`에 요청 헤더·호출별 timeout 인자 추가, `IntakeRecord`에 control 필드와 `control_view()` 추가. 기존 `view()`·상태 조회 helper는 그대로입니다.
- 수정 `hermes_plugin/ctrlai_adapter/__init__.py`
  - `register()`에 `guard_control` 분기 추가. 설정이 하나라도 거부되면 기존처럼 `_on_router_block`(항상 차단)을 등록합니다. legacy/policy/pre_intake/G3 분기는 바뀌지 않았습니다.

#### 실행 설정과 적용 조건

- `ctrlai_execution_mode`: 정확히 `guard_control`을 명시해야 선택됩니다. 기존 값의 동작은 그대로입니다.
- `ctrlai_arsf_url`, `ctrlai_arsf_timeout_seconds`: `pre_intake`와 같은 규칙(평문 HTTP는 loopback만, HTTPS는 시스템 CA 검증; 소켓 timeout 0.1~60초, 기본 5초).
- `ctrlai_control_token`: 필수. ARSF `ARSF_CONTROL_AUTH_TOKEN`과 같은 값(공백 없는 인쇄 가능 ASCII, 512자 이하). PEI 읽기 토큰·결과 보고 토큰은 Adapter가 보유하지 않으며 ARSF는 세 값이 같으면 기동을 거부합니다.
- `ctrlai_control_deadline_seconds`: 선택, 기본 10초, 0.5~60초. PRE 전송 직전부터 최종 결과 확인까지의 **전체** 상한입니다. Hermes Plugin의 Hook callback timeout보다 작아야 합니다(설치본 값은 Adapter가 읽지 못하므로 별도 확인).
- `ctrlai_control_poll_seconds`: 선택, 기본 0.25초, 0.05~5초, deadline보다 작아야 합니다. PENDING 사이의 대기 간격입니다.
- G3 시험 환경 변수 `CTRLAI_ADAPTER_G3_TEST_ENABLED`는 미설정 또는 `0`이어야 합니다.
- ARSF 쪽에서 통제 결과가 만들어지려면 ARSF에 Decision 공급자가 설정돼야 합니다. 설정되지 않은 운영 기본값에서는 모든 결과가 FAILED(`DECISION_SOURCE_UNCONFIGURED`)라 이 모드도 항상 차단합니다(기본 허용 없음).

#### 동작 범위와 제한

- 이 모드는 **실행 전 통제 연결**입니다. 실행 결과 callback(`/result`), POST FIFO 자동 소비, PRE↔POST 연결, 세션별 다음 PRE 직렬화는 포함하지 않습니다. 따라서 허용되어 실행된 호출도 ARSF에는 pending으로 남고, 같은 세션의 다음 호출은 ARSF가 `SESSION_BUSY`로 실패시켜 이 모드가 차단합니다(FAILED).
- deadline을 넘겨 차단한 뒤 늦게 도착한 ALLOW는 사용되지 않습니다. Adapter는 Tool을 직접 실행·재실행하지 않습니다.
- ESCALATE·TRANSFORM은 ARSF가 원래 Decision을 보존한 채 `directive: BLOCK`과 `block_reason`을 돌려주며 Adapter는 차단합니다. DENY로 바꾸어 표시하지 않습니다.
- 검증은 Hermes 소스 dispatch 경계(합성 Handler)와 실제 ARSF·실제 Enforcement 모듈·**합성 Decision 공급자**로 수행했습니다. 실제 Decision Engine 연결·실제 설치본 배포는 포함하지 않습니다.

### 2026-10-29 — ARSF PRE 접수 모드 추가

#### 변경 파일과 이유

- 신규 `hermes_plugin/ctrlai_adapter/pre_intake.py`
  - 기존 `policy` 모드는 HTTP 200의 최종 ALLOW/CONTINUE 응답을 요구하지만, ARSF PRE API는 HTTP 202 접수증을 반환합니다. 두 응답의 의미를 혼동하지 않고 ARSF에 Tool 호출 요청을 전달하기 위해 별도 `pre_intake` 모드를 추가했습니다.
  - Hermes Registry에서 확인한 MCP 서버 식별자와 원본 Tool 이름을 사용하고, 기존 `request.py`의 요청 생성·직렬화를 재사용합니다.
  - ARSF 응답의 request_id/session_id/call_id를 확인한 뒤 evaluation_id와 접수 상태를 메모리에 보관합니다. 접수, 평가 실패, HTTP 거부, 통신 실패, 입력 충돌 및 미전송을 구분합니다.
  - 같은 session_id/call_id와 같은 입력을 다시 받으면 최초 요청 바이트와 request_id를 재사용합니다. 다른 입력이면 전송하지 않고 충돌로 처리합니다.
  - 응답의 status_url을 따라가지 않습니다. 상태 조회 helper는 설정된 ARSF 주소와 검증된 evaluation_id를 사용하며, Hook 자체의 자동 polling은 구현하지 않았습니다.
- 수정 `hermes_plugin/ctrlai_adapter/__init__.py`
  - Plugin 등록 시 pre_intake 모드를 선택하고 ARSF 주소·시간 제한을 전달하는 분기를 추가했습니다. 기존 legacy/policy 모드의 계약은 유지합니다.

#### 실행 설정과 적용 조건

- 설정 위치: `plugins.entries.ctrlai_adapter.settings`.
- `ctrlai_execution_mode`: `pre_intake`를 명시해야 새 경로가 선택됩니다. 설정이 없으면 기존 legacy 모드입니다.
- `ctrlai_arsf_url`: 접속 가능한 ARSF 기본 주소. 평문 HTTP는 loopback에만 허용하며, 그 외 주소는 시스템 CA로 인증서를 검증하는 HTTPS를 사용합니다. 주소를 Tool 입력에서 받지 않습니다.
- `ctrlai_arsf_timeout_seconds`: 선택 항목, 기본 5초, 허용 범위 0.1~60초. 소켓 시간 제한이며 전체 평가 완료 대기 시간은 아닙니다.
- G3 시험 환경 변수 `CTRLAI_ADAPTER_G3_TEST_ENABLED`는 미설정 또는 `0`이어야 합니다.
- 기존 Adapter 패키지 전체와 plugin.yaml이 필요합니다. pre_intake.py만 독립 실행하거나 설치하는 방식은 지원하지 않습니다. 새 파일과 수정된 __init__.py를 함께 반영하고 실제 Hermes Plugin 설치 사본도 갱신한 뒤 Hermes를 재시작해야 합니다.
- ARSF와 Static Profile Server는 별도로 실행·설정해야 합니다. MCP source 식별자와 실제 Tool 정의에 대응하는 Catalogue가 서버에 준비돼 있어야 합니다. 저장소를 받는 것만으로 서비스·DB·MCP 연결 설정이 자동 생성되지는 않습니다.
- 추가한 Adapter 모듈은 Python 표준 라이브러리와 기존 패키지 모듈을 사용합니다. 실제 Hook은 Hermes 내부 Registry 구조에 의존합니다. 확인된 Hermes 기준은 v0.22.2, commit d923a5eb487a17c0a68801bba9ef0f56c81040a8이며 다른 버전의 호환성을 보장하지 않습니다.

#### 동작 범위와 제한

- pre_intake는 MCP PRE 접수용 개발 모드이며 Tool 실행을 항상 차단합니다. HTTP 202와 PEI_READY는 실행 허가가 아니며, 이 차단을 DE의 DENY 결정으로 표현하지 않습니다.
- built-in Tool은 이 모드에서 전송하지 않습니다. Hermes의 Tool Search 브리지(tool_search/tool_describe)도 차단 대상이므로, 이번 MCP 직접 호출 확인은 tools.tool_search.enabled를 "off"로 둔 조건입니다. 기본 브리지 경로 지원은 후속 작업입니다.
- 접수 기록은 프로세스 메모리에 최대 256건·요청 바이트 합 8 MiB로 보관합니다. 한도 초과 시 오래된 기록을 제거합니다. 제거 또는 Plugin 재시작 후 같은 호출을 다시 보내면 request_id가 바뀌어 ARSF에서 409로 거부될 수 있습니다.
- 최종 정책 결과 대기, DE·Enforcement 연결, 실행 결과 callback은 포함하지 않습니다. ARSF에서 미해결 PRE가 남아 있으면 같은 세션의 다음 호출은 SESSION_BUSY가 될 수 있습니다.
- 서비스 인증 토큰·mTLS는 구현하지 않았습니다. HTTPS 주소 설정 지원만으로 운영 배포 준비가 완료된 것은 아닙니다.
