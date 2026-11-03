# Changelog

Adapter의 제품 코드·문서·회귀 테스트 변경과 생성·수정·삭제 이유를 기록합니다. 실행 로그, 개인 환경 설정, 설치 사본 및 일회성 산출물 자체는 포함하지 않습니다. 과거 항목은 당시 동작과 검증 범위를 기록하며, 후속 변경은 최신 항목을 따릅니다.

## Unreleased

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
