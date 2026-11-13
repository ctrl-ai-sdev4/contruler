# main 기준 모듈별 변경 상세

- 기준일: 2026-11-12
- 대상: 현재 contruler 통합 작업 코드
- 비교 기준: 보관 중인 로컬 main 사본 `6bd5d12f`. Hermes 패치는 `7258aa61`의 hermes_ChangeDoc을 참고했다.
- 원격 main에 아래 변경이 모두 반영되었다는 의미는 아니다. 이번 작성에서는 Git 병합·코드 수정·DB 변경을 하지 않았다.
- DB 설명은 [DB 구성·상태 이관 상세](DB_STRUCTURE_AND_STATE_MIGRATION_DETAILS.md), 실행은 [로컬 설정 안내](LOCAL_CLONE_SETUP.md) 참고.

## 1. 전체 변경 방향

```text
Hermes → Metadata Module → Capability Server → Metadata / Catalogue / Profile DB

Hermes → Adapter → Core Runtime API → 직원·기기의 Profile 조회
 → EV → PD → OPA HTTP → EN → Adapter 실행/차단
 → 결과 보고 → Runtime State·이력·ACK DB 저장

Runtime DB → projection worker → Console용 audit DB → Admin Console
Admin Console → 기업 정책 버전 등록·명시적 적용 → 새 PD context에서 선택
```

| 구분 | 내용 |
|---|---|
| main에서 가져온 기능 | 내장 Tool 통제, 다중 출처 세션, Catalogue 검증 보강, 영수증, 설치 점검 |
| 우리 쪽에서 추가한 기능 | Metadata 수집·Push·자동 출처 등록, 직원·기기별 공급·조회 |
| 통합하면서 보완한 기능 | identity 전달, Runtime/PD/Console DB 저장·복구, OPA HTTP, 기업 정책 DB 적용, main의 다중 출처 상태 DB 복원 |

main 기능을 그대로 가져온 부분과 우리가 추가로 작성한 부분을 구분해야 한다. 특히 EV의 평가 기준이나 PD 규칙 우선순위를 임의로 새로 정의한 작업은 아니다.

## 2. Hermes 본체

### Metadata 공급 연결

Hermes가 확보한 내장 Tool·MCP Metadata를 Module로 전달하도록 소스를 수정했다. 서버가 Hermes에 반복 조회하는 구조가 아니다.

| 시점 | 구현한 동작 |
|---|---|
| 내장 Tool 등록·Runtime 초기화 | 내장 Tool Metadata 전체 공급 |
| MCP 최초 연결·재연결 | 전체 페이지 수집·검증 후 Snapshot 공급 |
| MCP 목록 변경 | 캐시 무효화 후 새 전체 목록 공급 |
| 목록 갱신 실패 | COLLECTION_FAILED 상태 전달 |
| 연결 종료 | DISCONNECTED 상태 전달 |
| Module 활성화 | 프로세스에 보관한 유효 수집 결과 재공급 |

- 모델용 이름·스키마 변환 전에 확보한 Metadata를 사용한다.
- 불완전한 목록·수집 실패·정상적인 빈 목록을 구분한다.
- `mcp_sources`는 필수 대상 목록이 아닌 선택적 별칭이다. 미등록 MCP도 연결 설정 이름으로 자동 공급한다.
- 현재 Profile의 identity를 `ctrlai_identity.load_ctrlai_identity()`로 읽는다.
- Config의 module_dir에서 Module을 로드하고 Profile별 Outbox·소유자를 유지한다.

주요 코드: `model_tools.py`, `tools/registry.py`, `tools/metadata_push.py`, `tools/mcp_tool_metadata.py`, `tools/mcp_tool_server_run.py`, `ctrlai_identity.py`.

### main의 사전 검사 예외 차단 패치

| 파일·함수 | 반영 내용 |
|---|---|
| model_tools.py / _pre_dispatch_guards | 디스패처 예외 시 block_message를 설정해 기존 차단 반환 경로 사용 |
| agent/tool_executor.py / _pre_tool_block | 예외를 허용처럼 처리하지 않고 차단 메시지와 원래 인자 반환 |
| agent/agent_runtime_helpers.py / _pre_tool_block_message | 같은 예외 차단 규칙 적용 |

파일 전체를 덮어쓰지 않고 예외 분기만 반영해 Metadata 변경을 유지했다. 정상 훅의 허용·차단·수정 인자 전달은 기존대로다. **이 패치는 사용자 승인 UI·승인 후 재개 기능 추가가 아니다.**

기준 코드: [model_tools.py](../Hermes_0.22.2/hermes-agent/model_tools.py).

## 3. Adapter

### main 기능 반영

- 실제 Hermes Registry에 등록된 내장 Tool인지 확인하고 Handler 실행 게이트를 적용한다.
- ctrlai_builtin_agent_id 설정 시 내장 Tool PRE에 origin=built_in과 agent_id를 넣는다.
- 내장 Tool도 MCP와 같은 control 조회·실행 관찰·결과 정산 경로를 사용한다.
- 모델 인자로 내장/MCP 여부나 출처를 바꾸지 못하도록 Registry 관찰을 기준으로 한다.
- 로컬 영수증에 호출 ID·판정·Handler 진입·실행 여부·ACK를 기록한다. 인자·반환 본문·토큰은 제외한다.
- 설치 점검 및 호출별·세션별 영수증 조회 도구를 반영했다.

### 우리 기능 유지·결합

- ctrlai_use_profile_identity 활성화 시 공통 함수에서 회사·직원·기기 ID를 읽고 context.identity에 전달한다.
- MCP와 내장 Tool은 같은 소유자·세션 generation을 사용한다.
- SESSION_STATE_MISSING / SESSION_STATE_INCONSISTENT / SESSION_CLOSED도 연속성 거부로 처리한다. 새 S(0)으로 몰래 재시작하지 않는다.
- 설치 점검은 Metadata 수정이 포함된 Hermes도 알려진 해시로 구분한다. 임의 편집 파일을 전부 허용하는 방식은 아니다.

설정이 없으면 내장 Tool은 기존처럼 PRE 없이 차단한다. Registry를 거치지 않는 agent-loop·provider 기능까지 통제 완료한 것은 아니다. 로컬 영수증은 큐·파일 오류로 누락될 수 있는 보조 기록이다.

주요 코드: [guard_control.py](../adapter/hermes_plugin/ctrlai_adapter/guard_control.py), pre_intake.py, request.py, owner_identity.py, hermes_registry.py, guard_loop.py, receipts.py.

## 4. Execution Evaluation / Core Runtime

### EV: main에서 반영한 내용

- 하나의 세션에서 여러 출처의 Tool을 평가한다.
- 출처별 Catalogue·Profile·corpus suppression을 구분한다. 같은 Tool 이름만으로 다른 출처의 Profile을 대신 사용하지 않는다.
- 이전 호출의 반환 민감도·보유 데이터·trajectory를 다음 출처 평가에 연결한다.
- Catalogue 1.1·내장 Tool 검증 및 진단 기능을 반영했다.

이 부분의 evaluation.py, runtime/gateway.py, runtime/session.py, runtime/pei_d1.py 변경은 main 내용이다.

### Runtime: 우리 DB 통합

| 영역 | 비교한 main | 현재 PostgreSQL 모드 |
|---|---|---|
| 세션 상태 | 메모리 Evaluator·Session | 잠금 안에서 DB snapshot 복원·평가·저장 |
| 접수·평가 상태 | 메모리 EvaluationStore | runtime_evaluations 저장 |
| 중복 접수 | 프로세스 내부 구분 | 소유자별 세션+call_id, 요청 지문 검사 |
| 결과 정산 | 메모리 State·ACK | State·이력·ACK를 같은 트랜잭션에 기록 |
| 미완료 작업 | 프로세스 작업에 의존 | DB의 미완료 상태를 worker가 복구 |
| 세션 분리 | session_id 중심 | 회사+직원+기기+session_id |

같은 세션은 이전 호출의 정산 전에 다음 호출이 상태를 앞질러 평가하지 않도록 제한한다. 다른 직원의 같은 세션 문자열은 별개다.

### 초기화·유실 처리

- INITIALIZING: Metadata 준비 전 아직 S(0)을 만들지 않은 신규 세션.
- ACTIVE: 생성된 상태를 이어가는 세션.
- CLOSED: 종료·거부된 세션. 임의 재개 금지.
- 명시적인 Metadata 미준비 응답만 기본 15초·1초 간격·최대 16회 범위에서 기다린다. 기한·시도 횟수는 DB에 남긴다.
- ACTIVE 상태 누락·generation 불일치·코드/codec 불일치는 새 상태로 덮지 않고 실패한다.
- DB 접속 오류를 상태 없음이나 ALLOW로 처리하지 않는다.

### 최신 main 상태의 DB 복원

Gateway의 출처별 Catalogue·억제 정보, 세션의 source pins와 multi_source 설정을 snapshot에 저장한다. codec은 **2**이며 신규 세션의 snapshot_version도 명시한다. 이전 형식·다른 build를 자동 변환하지 않으므로 교체 후 새 Hermes 세션으로 시험한다.

S(t)→S(t+1)는 프롬프트 하나가 아니라 **세션 안의 Tool 호출·시도 정산**에 따른 전이다. 차단 호출도 NOT_EXECUTED 이력으로 index가 증가할 수 있지만 실행 결과를 보유 데이터로 누적한 것은 아니다.

주요 코드: [engine.py](../execution-evaluation/core/runtime_api/engine.py), postgres_engine.py, postgres_store.py, postgres_jobs.py, session_lifecycle.py, state_codec.py.

## 5. Policy & Decision / OPA

### HTTP 평가 경로

기존 실행 파일 기반 opa eval 경로를 유지하면서 DECISION_OPA_URL이 있으면 HTTP를 호출하도록 추가했다.

- OPA 공식 이미지에 저장소 Rego를 로드하고 동일한 규칙인지 확인한다.
- 평가 입력과 그 context의 정책을 요청 단위로 전달한다. 기업 정책을 OPA 전역 데이터에 계속 덮어쓰지 않는다.
- HTTP 실패·규칙 불일치·잘못된 응답은 평가 불가로 처리한다. 정상 ALLOW 또는 정책 DENY로 꾸미지 않는다.
- PD의 규칙 결합·우선순위를 새로 만든 변경은 아니다.

### 판정·정책 DB 연결

- policy_evaluation_input.identity와 소유자별 history 키를 추가했다.
- 최초 판정 전에 평가 시각·외부 context·적용 정책 버전·정책 사본을 DB에 고정한다.
- 재시도는 당시 context·정책을 재사용한다. 최신 정책으로 과거 판정을 재계산하지 않는다.
- 이전 판정 이력을 소유자별로 DB에서 읽고 새 이력을 저장한다.
- ARSF_POLICY_BACKEND=postgres이면 기업의 최신 적용 기록을 선택한다. 초안 등록만으로 적용되지 않는다.
- 적용 기록이 없는 기업의 Core-only 정책은 의도된 동작이다. DB 읽기·검증 실패를 Core-only fallback으로 숨기지는 않는다.

주요 코드: [service.py](../policy-decision/service.py), engine.py, opa_client.py, opa_http.py, adapter/pei.py, adapter/owner_identity.py, runtime_api/postgres_decisions.py, runtime_api/postgres_policy.py.

## 6. Enforcement

**enforcement/ctrlai_enforcement.py 본체는 비교한 main과 동일하다.** 변경은 EN 결과를 저장·조회하고 Adapter 결과 정산과 연결하는 부분이다.

| 판정 | 지시 / 처리 |
|---|---|
| ALLOW | CONTINUE, 실제 Handler 진입 관찰 |
| DENY | BLOCK, NOT_EXECUTED 정산 |
| ESCALATE | REQUEST_USER_DECISION. 현재 MCP 승인·재개 미지원 경로는 실행하지 않음 |
| TRANSFORM | REQUEST_REVISION. 모든 Tool의 수정 후 자동 재개까지 완성됐다는 의미는 아님 |

ALLOW는 실행 성공이 아니다. 실제 실행 여부는 결과 보고에서 확정한다.

## 7. Metadata Module

비교한 main 사본에는 없는 공급 모듈을 추가했다.

- 이벤트 ID·출처별 순번·수집 시각과 identity를 유지한다.
- 전송 전에 Profile의 Outbox JSON에 저장한다.
- HTTP Push·Bearer 인증·ACK 검증·실패 재시도·재시작 후 미완료 전송 복구를 수행한다.
- 이벤트·출처·순번·소유자에 맞는 ACK인지 확인한다.
- 토큰은 Outbox에 저장하지 않고 전송 시 Profile Secret에서 읽는다.
- 기존 Outbox의 소유자 변경과 같은 Profile의 중복 점유를 소유자 검사·Lock으로 제한한다.

Module 자체는 DB 저장소가 아니다. 수집은 Hermes, 분류·Profile DB 저장은 Capability, 미전송 보존은 Module의 역할이다.

주요 코드: [metadata_bridge](../profile-management/Metadata%20Module%20for%20Hermes/metadata_bridge)의 bridge.py, storage.py, publisher.py, owner.py, identity.py.

## 8. Static Capability Server

- Snapshot·연결 상태 Push를 수신하고 DB 저장과 연결했다.
- 허용 publisher/epoch 확인 후 새 출처를 자동 등록한다. MCP별 수동 등록 의존을 줄였다.
- 회사+직원+기기+tool_origin+source_id를 source_connection_id로 연결한다.
- 연결·순번·이벤트·Metadata·Catalogue·Profile·ACK를 트랜잭션으로 처리한다.
- scoped 방식은 연결 행에 Lock을 건다. 모든 사용자가 전역 JSON 상태 한 행을 공유하는 이전 방식과 구분한다.
- 같은 불변 Catalogue 내용은 재사용할 수 있지만 ACTIVE 연결은 직원·기기별로 분리한다.
- 한 직원의 DISCONNECTED가 다른 직원의 ACTIVE 연결을 내리지 않도록 했다.
- Core 조회에는 identity 필터를 적용하고 소유자 없는 전역 fallback을 하지 않는다.

기존 비소유 데이터에 직원 ID를 임의로 채우거나 이전 테이블을 삭제하지 않았다.

주요 코드: [postgres_scoped_push.py](../profile-management/Static%20Capability%20Server/capability_server/postgres_scoped_push.py), scoped_service.py, scoped_repository.py, push_registration.py, identity.py, Migration 005·006.

## 9. Admin Console

비교한 main Console은 JSON/fixture 기반이다. 별도 feat/admin-console 브랜치의 담당자 DB 작업과 현재 우리 DB 구현도 구분한다.

| 항목 | 현재 통합 변경 |
|---|---|
| 조회 원본 | Runtime에서 projection worker가 만든 audit DB |
| 회사 제한 | 서버 company_id로 목록·상세·다운로드 제한 |
| 세션 구분 | 회사·직원·기기·session_id를 포함한 session_ref |
| 실행 여부 | 판정과 별도로 EXECUTED / NOT_EXECUTED / EXECUTION_UNKNOWN 표시 |
| 정책 관리 | 기업별 불변 버전·적용 이력 DB |
| DB 장애 | fixture로 바꾸지 않고 조회 불가 표시 |

### Runtime → Console 변환

저장된 PD 결과를 사용하며 OPA를 다시 실행하지 않는다. 원본 인자·반환 본문 전체 대신 선택한 관측 대상 ID·목적지·규칙·정책 정보 등을 요약한다. 빠진 근거는 PARTIAL·미수집으로 남긴다.

판정은 audit.decisions에 불변 행으로 남기고 나중의 실행 상태는 runtime_status에 갱신한다. worker가 꺼져도 Runtime 원본은 남으며 재실행 시 반영한다.

### 화면·정책 적용

- Overview 기본 카드·차트 배치는 main 기반이다.
- 적용 확인을 MATCH / MISMATCH / WAITING / UNVERIFIED / NO_TARGET으로 구분했다.
- 적용 전 과거 판정·이전 정책으로 고정된 context를 현재 정책 불일치로 계산하지 않는다.
- 실제 회사 ID·직원/기기·Runtime 상태 메뉴·DB 안내를 추가했다.
- 초안 등록은 검증·버전 저장까지다. 적용은 별도 명시적 작업이다.
- 적용·되돌리기는 회사별 Lock과 expected_apply_id로 동시 변경을 검사한다. 되돌리기도 새 적용 이력을 추가한다.
- 정책 적용 폼 겹침과 CSS 캐시 갱신을 보완했다.

임시 단일 관리자 로그인은 유지한다. Config ID·회사 필터가 인증·직원 계정 DB·완성된 다중 기업 관리 UI를 대신하지 않는다. 로그인 실패 제한 등 일부 보조 상태는 메모리에 남는다.

주요 코드: [postgres_repository.py](../admin-console/console/postgres_repository.py), database.py, projection.py, store.py, app.py, templates/overview.html, templates/policy.html, templates/base.html, static/app.css.

## 10. 영수증·실행·검증 범위

서버 영수증 API는 main에서 가져왔고 DB의 저장된 control을 읽도록 보완했다. 재시작 후에도 판정·정산을 조회하며 조회 자체는 PD·OPA를 실행하지 않는다. 인자·반환 원문·보유 식별값을 포함하지 않는다. Adapter 로컬 영수증과는 다른 증빙이다.

실행 문서는 별도 Hermes PM 환경, 토큰 생성·Config 병합·Profile 설치·OPA 연결을 정리했다. 직원 ID 예시는 도협 emp-001, 은영 emp-002, 범규 emp-003, 소요 emp-004다.

기존 검증 기록: Adapter 691개, Hermes 예외/Metadata 24개, EV·Runtime 분할 회귀 1,138개 통과. 임시 PostgreSQL 저장·복구·다중 출처·영수증과 새 Core 이미지의 ALLOW/DENY·중복 처리·재시작·혼합 출처도 검증했다. 범위가 겹치므로 전체 제품 테스트 수로 합산하지 않는다. 이번 문서 작성에서 테스트를 새로 실행한 것은 아니다.

남은 제한: MCP 승인·재개, 일부 agent-loop Tool 통제, 완전한 직원 인증·권한 관리, 장기 보존·정리 운영, 새 PC fresh clone 전체 검증.
