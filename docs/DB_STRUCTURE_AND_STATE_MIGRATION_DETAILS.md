# DB 구성·상태 이관 상세

- 기준일: 2026-11-12
- 대상: 현재 contruler 통합 코드의 PostgreSQL 저장 구조
- 근거: Capability Migration 003~006, Runtime Migration 001·002, Console Migration 001, 실제 저장·조회 코드와 기존 검증 기록.
- 이번 작성에서는 DB에 새로 접속해 전체 내용을 조사하거나 DDL·데이터를 변경하지 않았다. 코드에 정의된 구조와 기존 적용 확인을 구분한다.
- 모듈별 변경은 [main 기준 변경 상세](MAIN_BASED_MODULE_CHANGE_DETAILS.md) 참고.

## 1. 무엇이 바뀌었나

서로 다른 목적의 데이터를 하나의 JSON 파일이나 프로세스 메모리로 처리하지 않고 저장 영역을 나눴다. 다음 요청·재시작 뒤에도 필요한 상태는 DB에 보존하고, 작업 복사본·조회 Cache·실행 중 Lock 객체는 메모리에 남긴다.

| 데이터 | 이전/기존 방식 | 현재 적용 방식 |
|---|---|---|
| Capability 내용 | 기존 Profile DB·Snapshot/Catalogue | 기존 구조 유지, 소유자별 연결 추가 |
| Metadata Push 처리 상태 | 파일 또는 전역 DB JSON 한 행 | 직원·기기·출처 연결별 DB JSON |
| Runtime State·pending 호출 | 프로세스의 Evaluator·Session | 버전 있는 JSONB snapshot |
| 접수·재시도·결과 ACK | 메모리 EvaluationStore | runtime_evaluations |
| 이전 판정·정책 사본 | PD 메모리 history/cache | runtime_decisions |
| Console 조회 | fixture·JSON | 실제 Runtime의 선별 요약을 audit에 투영 |
| 기업 정책·적용 이력 | JSON 파일 | policy의 불변 버전·적용 이력 |
| Metadata 미전송 Outbox | Profile 로컬 JSON | 로컬 유지. 서버 DB와 역할이 다름 |

**모든 메모리·JSON을 DB로 옮긴 것은 아니다.** 처음부터 DB였던 Capability Profile과 새로 이관한 Runtime 상태도 구분해야 한다.

## 2. 전체 DB 영역

기존 사용 DB 이름은 `staticcapability`다. 아래 네 영역은 한 PostgreSQL DB 안의 schema이며 서버 네 개를 뜻하지 않는다.

```text
staticcapability
├─ public                  Metadata 공급·정적 Profile
│  ├─ static_capability_profiles
│  ├─ metadata_snapshots
│  ├─ capability_catalogues
│  ├─ metadata_push_state             이전 방식 유지
│  ├─ metadata_source_connections
│  ├─ metadata_push_state_v2
│  └─ metadata_connection_catalogues
├─ ctrlai_runtime          실행 상태의 원본
│  ├─ runtime_sessions
│  ├─ runtime_evaluations
│  ├─ runtime_call_history
│  ├─ runtime_decisions
│  └─ schema_migrations
├─ audit                   Console용 요약
│  ├─ decisions
│  ├─ runtime_status
│  ├─ schema_migrations
│  └─ projection_backlog               view
└─ policy                  기업 정책
   ├─ enterprise_versions
   └─ policy_applies
```

현재 정의의 범위는 **업무·이력 테이블 17개와 view 1개**다. 함수·trigger·sequence·index까지 포함한 전체 DB 객체 수를 뜻하지 않는다. Console 요약은 Runtime 원본과 별도로 보관한다.

## 3. 데이터를 구분하는 ID

| 구분 | 키 / 범위 | 의미 |
|---|---|---|
| 사용자 소유 | company_id + user_id + device_id | 회사·직원·설치 구분. 인증 자체는 아님 |
| Metadata 출처 | tool_origin + source_id | MCP 서버 또는 Hermes 내장 agent |
| Metadata 연결 | 소유자 3개 + 출처 → source_connection_id | 같은 MCP를 쓰는 서로 다른 직원·기기를 구분 |
| 발행자 | publisher_id + publisher_epoch | 공급 주체와 세대. 직원 ID와 다른 개념 |
| Runtime 세션 | 소유자 3개 + session_id → session_key | 같은 세션 문자열도 다른 소유자면 다른 상태 |
| 호출 | session_key + call_id | 같은 세션의 중복 호출 구분 |
| 평가 | evaluation_id | 접수·PEI/D1·판정·정산을 연결 |
| 판정 | decision_id | 특정 정책 판단 결과 |
| Console 세션 | 소유자 3개 + session_id → session_ref | 화면 URL·집계에서 소유자가 섞이지 않도록 해시로 구분 |
| 정책 | company_id + version_no / apply_id | 기업 정책 버전과 적용 행 |

세션의 generation(state_epoch), state_version, snapshot_version은 각각 다른 값이다. generation은 세션 연속성, state_version은 DB 갱신 충돌 검사, snapshot_version은 저장 형식 구분에 사용한다.

## 4. Capability / public 구조

### 4.1 불변 Metadata·Profile 내용

| 테이블 | 주요 값 | 키·관계 |
|---|---|---|
| static_capability_profiles | profile_id/version, Tool·출처, schema hash, action/resource/data/scope/side_effect/privilege/egress/impact JSONB, core_result, classifier, 유효 시각·무결성 정보 | PK(profile_id,profile_version). snapshot_id·catalogue_id FK. Catalogue 안의 출처+Tool 중복 제한 |
| metadata_snapshots | 원본 Metadata, 정규화 Metadata, metadata_hash, origin, MCP 또는 agent ID/version, normalizer/schema version | PK(snapshot_id) |
| capability_catalogues | snapshot_id, catalogue_version, classifier/version, Profile schema, 상태, Tool/Profile 개수·활성 시각 | PK(catalogue_id), snapshot FK |

MCP 출처에는 mcp_server_id를, 내장 출처에는 agent_id를 사용한다. 기존 Legacy 행을 보존하기 위해 일부 확장 컬럼은 NULL을 허용하며 새 데이터의 공급 계약 검증과 구분한다.

### 4.2 직원·기기별 공급 연결

| 테이블 | 주요 값 | 키·제약 |
|---|---|---|
| metadata_source_connections | 소유자 3개, tool_origin, source_id, publisher ID/epoch, 생성·갱신 시각 | UUID PK. UNIQUE(회사,직원,기기,origin,source_id) |
| metadata_push_state_v2 | 연결별 이벤트 처리 결과·순번·Snapshot·ACK 등을 담는 state JSONB | 연결 ID가 PK이자 source_connections FK |
| metadata_connection_catalogues | 연결과 Catalogue 관계, ACTIVE/INACTIVE, 활성 시각 | PK(연결 ID,Catalogue ID). 두 테이블 FK. 연결당 ACTIVE 하나만 허용하는 부분 unique index |
| metadata_push_state | 이전 방식의 events/sources/snapshots JSONB | singleton=true인 전역 한 행. 현재 scoped 경로와 별도 |

**Catalogue 내용과 ACTIVE 연결을 분리했다.** 같은 내용은 여러 연결이 재사용할 수 있지만 직원 A의 연결 종료는 A의 바인딩만 INACTIVE로 바꾼다. B가 같은 Catalogue를 사용해도 B의 연결은 그대로다. 전체 내용의 REVOKED는 별도의 공통 무효화 개념이다.

### 4.3 Push 저장 트랜잭션

1. identity·이벤트·허용 publisher/epoch를 검증한다.
2. 소유자+출처의 연결 행을 생성하거나 기존 행을 찾는다.
3. 해당 연결을 SELECT FOR UPDATE로 잠근다. 다른 publisher나 epoch의 덮어쓰기는 거부한다.
4. 이벤트 ID·내용·출처 순번을 검사하고 Snapshot·Catalogue·Profile을 저장한다.
5. 그 연결의 ACTIVE 바인딩과 처리 상태·ACK를 같은 트랜잭션에 기록한다.
6. 커밋된 결과를 응답한다. 중간 실패는 전체 되돌림이다.

같은 연결 갱신은 직렬화하지만 다른 직원의 모든 요청을 전역 상태 한 행에서 처리하지 않는다. 기존 행에 직원 ID를 임의 배정하거나 이전 테이블을 삭제하지 않았다.

근거: [Migration 006](../profile-management/Static%20Capability%20Server/migrations/006_identity_scoped_push.sql), [postgres_scoped_push.py](../profile-management/Static%20Capability%20Server/capability_server/postgres_scoped_push.py), scoped_repository.py.

## 5. Runtime / ctrlai_runtime 구조

### 5.1 runtime_sessions — S(t)의 원본

| 컬럼 | 역할 |
|---|---|
| session_key | 소유자 3개+session_id를 표현한 PK |
| company_id / user_id / device_id / session_id | 조회·소유 구분. 네 컬럼 unique |
| generation | Adapter에 전달하는 state_epoch |
| state_version | 변경 때 증가. UPDATE의 이전 버전과 비교 |
| snapshot_version | 현재 신규 세션은 2 |
| payload JSONB | Evaluator·Gateway·Session 복원에 필요한 상태 |
| lifecycle / initialized_at / closed_at | INITIALIZING·ACTIVE·CLOSED와 전이 시각 |
| created_at / updated_at | 생성·최종 변경 시각 |

payload에는 build_id, C_base 설정 여부, claimed_source, 첫 출처·Catalogue key, pending call/evaluation, multi_source 설정, 출처별 pins, 직렬화한 Evaluator가 들어간다.

Evaluator snapshot은 단순 index만 저장하지 않는다.

- Session: index, 실행·시도 정보, 마지막 Tool·identity, RuntimeState, 마지막 step.
- RuntimeState: calls/trajectory, held identity·기록, capability 등 누적 평가 상태.
- Gateway: 제공받은 Profile·belief·Metadata 인덱스, 출처별 Catalogue·corpus suppression.
- Evaluator: 설정·boundary·평가 단계·pending 정보.

Lock·스레드·임의 Python 객체를 pickle로 저장하지 않는다. state_codec의 허용 타입·필드만 태그 있는 JSON으로 저장하고 객체 간 연결을 명시적으로 복원한다. 문서의 payload 설명은 의미 요약이며 실제 저장 JSON은 t/v 태그 형식이다.

### 5.2 runtime_evaluations — 접수·진행·재전송

- PK: evaluation_id, FK: session_key, UNIQUE(session_key,call_id).
- body_hash: 정렬한 키·정규화된 JSON으로 계산한 전체 요청 지문. request_id도 포함된다.
- payload: 검증 요청, 진행 단계, PEI/D1 context, Profile 참조, 실패, 결과 지문·ACK 등 EvaluationRecord.
- active_pin: 해당 평가에서 고정한 Catalogue binding. 재시도 때 최신 ACTIVE로 조용히 바꾸지 않는다.
- supply_deadline_at / supply_next_attempt_at / supply_wait_attempts: Metadata 대기·재시도 복구.
- status: RECEIVED → RESOLVING_PROFILE → PROFILE_READY → EVALUATING → PEI_READY → RESULT_RECORDED. 실패는 FAILED.

진행 단계가 끝나면 큰 Catalogue 작업 자료는 해제될 수 있다. 최종 Profile 참조·PEI/D1·결과 기록과 구분한다.

같은 세션/call_id와 같은 요청은 기존 평가를 반환한다. 내용이 다르면 충돌이다. JSON 키 순서·공백 차이와 달리 request_id 등을 바꾸면 지문도 달라질 수 있으므로 재전송은 최초 요청을 보존해야 한다.

### 5.3 runtime_call_history — 호출 정산

- evaluation_id PK/FK, session_key FK, UNIQUE(session_key,call_index).
- payload에 CallRecord를 보관한다.
- EXECUTED / NOT_EXECUTED / EXECUTION_UNKNOWN을 구분한다.
- State snapshot·결과 ACK와 같은 트랜잭션에 추가한다.

차단된 호출도 다음 index로 진행할 수 있다. 이는 시도를 기록한 것이며 실행된 데이터가 생겼다는 의미가 아니다.

### 5.4 runtime_decisions — 판정과 정책 고정

| 컬럼 | 보존하는 내용 |
|---|---|
| evaluation_id / session_key | 평가·소유자별 세션과 연결 |
| pei_hash | 평가 입력 지문 |
| context JSONB | 최초 평가 시각, 외부 context, 적용 정책 binding |
| policy_data JSONB | 당시 Core+Enterprise 정책 사본 |
| build_id | 계산 코드 버전 |
| pd_outcome JSONB | PD 결과·응답 |
| history_records JSONB | 다음 평가가 참고할 이전 Decision 이력 |
| control_payload JSONB | EN/control 최종 상태·지시·실패 정보 |

PD를 호출하기 **전**에 context·정책을 체크포인트로 저장한다. 계산 중 프로세스가 종료돼도 동일한 context로 재시도한다. PD 결과 저장 후 EN 처리 전 실패하면 저장된 PD 결과로 연결한다. DB의 history를 작업 메모리에 읽어 계산한 뒤 저장·정리하며 프로세스 history가 원본은 아니다.

### 5.5 실행 흐름과 동시 처리

```text
PRE 수신 → evaluation 저장 + 신규 세션 reservation
 → DB 작업 worker가 소유자별 세션 Lock 획득
 → Catalogue 고정·Profile 공급
 → State snapshot 복원 → EV → PEI/D1 저장
 → 정책/context 체크포인트 → PD/OPA → PD 결과 저장 → EN/control 저장
 → Adapter 실행 또는 차단
 → /result: State + call_history + 결과 ACK를 같은 트랜잭션으로 커밋
```

- 세션 키의 PostgreSQL advisory lock으로 프로세스 간 갱신을 조정한다. 로컬 Lock만으로 보호하지 않는다.
- 연결이 끊어지면 연결 소유 Lock이 해제된다. SQL 트랜잭션과 장시간 HTTP 호출의 구간은 구분한다.
- state_version 조건부 UPDATE로 이전 버전과 맞는지도 확인한다.
- 같은 세션에 pending 호출이 있으면 다음 호출은 SESSION_BUSY 등으로 제한한다.
- 같은 결과 재전송은 기존 ACK를 반환하고 이력을 두 번 추가하지 않는다. 다른 결과는 STATE_CONFLICT다.
- DB에 남은 미완료 단계는 worker가 다시 선택한다. ACTIVE pin·기한·이전 판정을 보존한다.

**DB 중복 저장 방지가 외부 Tool의 정확히 한 번 실행까지 보장하는 것은 아니다.** 실행 후 결과 전송 전에 클라이언트가 죽는 경우 등은 실행 불명·복구 경로와 함께 다뤄야 한다.

### 5.6 초기화·복원 규칙

| 상황 | 처리 |
|---|---|
| 완전히 신규이며 State 미생성 | INITIALIZING reservation, 유효 Profile 준비 후 초기화 |
| Metadata 명시적 미준비 | 기본 15초·1초 간격·최대 16회 안에서 대기. DB에 진행 정보 저장 |
| ACTIVE payload 유실 | SESSION_STATE_MISSING. 새 S(0) 금지 |
| 상태와 이력의 모순 | SESSION_STATE_INCONSISTENT |
| 알 수 없는 연속 세션 | 거부 기록·CLOSED. 임의 신규 세션 처리 금지 |
| 종료 세션 | SESSION_CLOSED |
| 다른 build·codec·다중 출처 설정 | STATE_SNAPSHOT_UNSUPPORTED 등으로 복원 거부 |
| DB 연결 실패 | state store unavailable. 빈 상태·ALLOW로 대체하지 않음 |

현재 codec 2는 다중 출처 pins·Catalogue·suppression까지 저장한다. 새 컬럼 없이 기존 JSONB를 확장했으며 신규 생성 때 snapshot_version=2를 명시한다. 이전 형식을 자동 변환하거나 기존 이력을 삭제하지 않는다.

근거: [Runtime SQL](../execution-evaluation/migrations/001_runtime_state.sql), [Lifecycle SQL](../execution-evaluation/migrations/002_session_lifecycle.sql), postgres_store.py, postgres_engine.py, postgres_decisions.py, postgres_jobs.py, state_codec.py.

## 6. 기업 정책 / policy 구조

### enterprise_versions

PK는 (company_id,version_no)다. config JSONB, SHA-256, 호환 Core version, 검증 결과, 등록자·메모·시각을 저장한다. 등록한 버전은 불변이다.

### policy_applies

id가 PK이며 (company_id,to_version)은 같은 기업의 enterprise_versions를 참조한다. 적용자·이유·시각을 저장한다. 최신 적용 id가 다음 새 PD context의 대상이다.

- 초안 등록은 새 버전 저장이다. 적용 기록 추가는 별도 작업이다.
- 회사별 advisory transaction lock과 expected_apply_id로 동시에 열린 관리자 화면의 충돌을 검사한다.
- 되돌리기는 과거 행 UPDATE가 아니라 이전 버전을 가리키는 새 적용 행 추가다.
- PD는 최신 적용을 한 번 선택해 runtime_decisions에 사본·apply_id를 고정한다.
- 적용 기록 없음은 Core-only 정책, 조회·무결성·호환성 검증 실패는 평가 불가다.

Core 기본 정책 JSON과 Rego 실행 규칙을 모두 DB로 옮긴 것은 아니다. DB에 저장한 Enterprise 정책과 기본 정책을 결합해 OPA 요청에 전달한다.

근거: [postgres_policy.py](../execution-evaluation/core/runtime_api/postgres_policy.py), [Console Repository](../admin-console/console/postgres_repository.py).

## 7. Console / audit 구조

| 객체 | 주요 값·역할 |
|---|---|
| decisions | decision_id PK, evaluation_id unique, 소유자·세션·호출 ID, Tool·출처, 판정·규칙·정책 버전·apply_id, summary JSONB |
| runtime_status | evaluation_id PK, 소유자·진행 단계·control 상태·실행 여부·실패 코드·원본 갱신 시각. 변경 가능 |
| projection_backlog view | 아직 반영되지 않았거나 원본이 갱신된 평가의 회사별 건수 |
| schema_migrations | Console Migration 번호·체크섬·적용 시각 |

projection worker는 Runtime record를 허용된 codec으로 읽고 PD·Runtime의 evaluation/session/call ID와 소유자가 같은지 검증한다. 저장된 PD 해석을 사용하며 OPA를 다시 호출하지 않는다.

- decisions는 최초 판정 행으로 고정하고 evaluation_id 중복 삽입을 막는다.
- 실행 결과가 나중에 오면 runtime_status를 upsert한다. 원본 갱신 시각보다 오래된 상태로 덮지 않는다.
- summary에는 선택한 관측 대상 ID·목적지·action·규칙별 결과·Profile·connection 참조 등이 들어갈 수 있다. 원본 요청·반환 본문 전체와는 다르다.
- 빠진 근거는 NULL·PARTIAL·NOT_PROVIDED로 남긴다. 미수집을 정상·0건으로 바꾸지 않는다.
- worker가 꺼지면 Console 반영은 늦어지지만 Runtime 원본은 남는다. 실패한 투영은 원본에서 다시 처리할 수 있다.
- Console은 회사 범위를 적용해 조회·다운로드한다. session_ref로 직원·기기가 같은 세션 문자열을 써도 분리한다.

SQL trigger가 audit.decisions, enterprise_versions, policy_applies의 UPDATE·DELETE를 막는다. 적용 확인은 과거 판정과 현재 적용 대상 판정을 구분해 Overview의 불필요한 버전 불일치를 줄인다.

직원 계정·인증 테이블을 새로 만든 것은 아니다. 임시 단일 관리자 로그인과 서버 회사 설정은 별도 제한이다.

근거: [Console Migration](../admin-console/migrations/001_console.sql), [projection.py](../admin-console/console/projection.py).

## 8. 주요 FK 관계와 논리 연결

```text
metadata_snapshots ← capability_catalogues ← static_capability_profiles
metadata_snapshots ← static_capability_profiles
metadata_source_connections ← metadata_push_state_v2
metadata_source_connections ← metadata_connection_catalogues → capability_catalogues

runtime_sessions ← runtime_evaluations ← runtime_call_history
runtime_sessions ← runtime_call_history
runtime_sessions ← runtime_decisions → runtime_evaluations

policy.enterprise_versions ← policy.policy_applies
```

위 화살표는 참조 관계를 설명한다. Runtime의 Profile·connection ID, audit의 evaluation_id, 판정의 policy_apply_id 등은 저장된 논리 참조도 포함하며 **모든 모듈 사이에 물리 FK가 걸린 것은 아니다.** Module 간 소유자·ID 일치는 저장 코드에서도 검증한다.

## 9. DB 밖에 남는 값

| 위치 | 남는 값 | 이유·한계 |
|---|---|---|
| Hermes Profile | 모델·MCP·identity Config와 Secret | 로컬 실행·연결 설정 |
| Metadata Module | Outbox JSON·소유자 Lock | 서버에 도착하지 않은 이벤트의 원본 |
| Adapter | 세션 binding·permit·Handler 관찰·로컬 영수증 큐/JSONL | 사용자 프로세스의 실제 실행 제어. 서버 DB와 별개 |
| Core 작업 메모리 | 복원한 Evaluator·현재 계산·Lock 객체 | DB 원본의 작업 복사본 |
| Capability/Core Cache | 불변 Catalogue·조회 결과 등 | 재생성 가능. 소유자·origin·출처 구분 필요 |
| PD 임시 파일 | 고정한 policy_data의 작업 JSON | DB에서 재구성 가능. 유일 원본이 아님 |
| 저장소·OPA | Core 정책 JSON·Rego·분류 설정 | 코드/규칙 배포 자료. Enterprise DB 정책과 구분 |
| Console | 요청 단위 Cache·로그인 실패 제한 | 영속 업무 상태와 다른 보조 상태 |

서버 영수증은 기존 Evaluation·Control·결과 기록을 조합한 조회이며 별도 영수증 DB 테이블을 추가하지 않았다. 조회 때문에 판정을 재실행하지 않는다.

## 10. Migration과 적용 구분

| 영역 | 파일·순서 | 변화 |
|---|---|---|
| Capability 기본 | 별도 db-bootstrap/001_base_profiles.sql | 기존 Profile 기본 테이블 |
| Capability | 003 → 004 | Snapshot·Catalogue·내장 출처·공급 계약 1.1 |
| Capability | 005 | 이전 Push 상태 저장 |
| Capability | 006 | 직원·기기별 연결·v2 상태·ACTIVE 바인딩 |
| Runtime | 001 → 002 | 상태·판정·이력·ACK, 세션 lifecycle·Metadata 재시도 |
| Console | 001_console.sql | audit·policy·투영 view·불변 제약 |
| 상태 codec | 1 → 2 | JSONB의 다중 출처 복원 형식. 새 SQL Migration 번호 아님 |

각 모듈의 001·006은 하나의 전체 순번이 아니다. Runtime·Console은 checksum 이력을 기록하고 이미 적용한 SQL의 임의 변경을 거부한다. Capability에는 같은 형태의 공통 checksum 이력 테이블이 없으므로 객체 구조·기존 적용 기록도 확인해야 한다.

기존 DB가 준비됐다면 재초기화하지 않는다. 새 빈 DB는 기본 Profile SQL → Capability 확장 → Runtime → Console 순서가 필요하다. 기본 Profile 생성 SQL은 현재 저장소 외부에 있어 **저장소만으로 새 DB 전체 bootstrap이 완결됐다고 설명하면 안 된다.** 이번 문서는 새 DB를 만드는 작업이 아니다.

DB 모드는 명시적으로 선택해야 한다. 현재 로컬 시작 스크립트는 StateBackend=postgres, PolicyBackend=postgres를 사용한다. Core/Capability 시작이 Migration을 자동 실행하지는 않는다.

자세한 파일·적용 순서는 [Migration 통합 안내](DB_MIGRATION_GUIDE.md) 참고.

## 11. 검증과 남은 운영 범위

기존에 임시 PostgreSQL로 소유자 분리·다중 출처/내장 Tool 복원·중복 접수·중복 결과·동시 요청·트랜잭션 되돌림·Metadata 대기·상태 유실 거부·정책 고정·영수증 재조회 등을 검증했다. 실제 이미지에서도 분리 test 스키마로 허용/차단·재시작·영수증·혼합 출처를 확인했다. 이번 문서 작성에서 재실행하거나 운영 데이터를 변경하지 않았다.

별도 후속 범위는 데이터 보존·정리 정책, 원본 인자/관측 식별정보 접근권한, DB 역할별 최소 권한, 대량 조회·집계 최적화, 완전한 직원 인증, 외부 Tool의 실행 불명 복구다. 백업·복원은 DDL만이 아니라 원본 데이터·적용 이력·관련 상태를 함께 보존해야 한다.
