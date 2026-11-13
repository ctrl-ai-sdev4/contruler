# Core main 기능·Runtime DB 통합

- 기준일: 2026-11-12
- 대상: `C:\KISIA\CTRL+AI-Github\contruler`
- main 참고: `6bd5d12f`까지의 EV·Runtime 변경. Hermes 패치·Adapter 통합 후속 작업.
- 소스·테스트·실행 스크립트·문서만 변경. Git 병합·커밋·Push, 운영 RDS 수정, 기존 서비스 재시작, Docker 이미지 재빌드 미실행.

## 무엇을 반영했나

| 기능 | 통합 내용 |
|---|---|
| 다중 출처 세션 | Notion·Google Workspace·Hermes 내장 Tool 등 출처별 Profile과 Catalogue를 고정하면서 하나의 세션 상태 S(t)를 연결 |
| 내장 Tool 공급 | 허용된 agent ID에 대해서만 `HERMES_BUILTIN` Catalogue 조회. Adapter·Metadata와 같은 출처 ID 사용 |
| Catalogue 검증 | main의 1.1 출처·프로필 검증 보강 및 진단 테스트 반영 |
| 서버 영수증 | 인증된 `GET /v1/runtime/evaluations/{evaluation_id}/receipt`에서 평가 근거·PD·EN·결과 정산 요약 조회 |
| Runtime DB | 다중 출처 Profile·억제 정보·Catalogue pin을 세션 스냅샷에 함께 저장·복원 |

기존 회사·직원·기기 ID 전달, 사용자별 세션 키, Metadata 대기·복구, DB 트랜잭션·동시 처리, 적용 기업 정책 고정, OPA HTTP 호출을 유지했다. 새 출처 공급에도 소유자 쿼리와 응답 소유자·연결 검증을 적용하며 Cache는 소유자·출처·origin별로 구분한다.

## 서버 영수증은 어떻게 동작하나

- `/control`과 같은 Control Bearer 토큰으로 인증한 뒤 평가 ID를 조회한다.
- 이미 저장된 판정을 조회한다. 영수증 조회 자체가 PD·OPA·EN을 다시 실행하지 않는다.
- PostgreSQL 모드에서는 Evaluation과 저장된 Control 결과를 DB에서 읽는다. 서버 객체를 다시 만들어도 판정·정산 내역 조회 가능.
- 회사·직원·기기 ID, 도구·출처, Profile 참조, 평가 전 누적 상태 요약, 판정·규칙, 실행 지시, 실행 여부·ACK index를 제공한다.
- Tool 인자·실제 반환 본문·보유 식별값·목적지 주소는 출력하지 않는다.
- 판정을 아직 요청하지 않았다면 `not_read`, 정산 전이면 settlement가 없는 것으로 표시한다. 상태가 미완료인 것을 정상 완료로 꾸미지 않는다.
- Control 토큰은 신뢰된 내부 접근용이다. 이번 작업에서 직원별 로그인·토큰 발급 체계를 새로 구현한 것은 아니다.

## DB 변경과 기존 세션

**새 테이블·컬럼·SQL Migration은 추가하지 않았다.** 기존 Runtime Migration 001·002와 `runtime_sessions.payload` JSONB를 사용한다.

- State codec 버전: **1 → 2**. DB SQL Migration 번호와는 별개다.
- Gateway에 여러 출처의 Catalogue·Profile·억제 정보를 저장하고, 세션에 출처별 pin과 다중 출처 설정을 함께 저장한다.
- 신규 세션은 `snapshot_version=2`로 생성한다. 예전 SQL의 기본값에 의존하지 않는다.
- pin이 누락되거나 저장 정보가 서로 맞지 않으면 복원을 거부한다. 상태를 빈 S(0)으로 바꾸지 않는다.
- 이전 형식·다른 코드 build의 세션을 자동 변환하지 않는다. 기존 데이터·이력은 유지하며 호환되지 않는 연속 요청은 `STATE_SNAPSHOT_UNSUPPORTED` 등으로 거부한다.
- 같은 코드·설정으로 실행된 다른 엔진은 출처별 Profile과 동일한 누적 상태를 복원한다. 다중 출처 설정이 달라져도 기존 상태를 조용히 다른 방식으로 이어가지 않는다.

적용 전에 진행 중인 호출을 마무리하고, 새 Core를 실행한 뒤 **새 Hermes 세션**으로 테스트한다. 기존 세션 행이나 DB 이력을 삭제해서 해결하지 않는다.

## 실행 설정

Core 자체의 기본값은 다중 출처 기능 꺼짐이다. 이 저장소의 `scripts/start-local-guard.ps1`은 로컬 통합용으로 다중 출처를 기본 `on`으로 전달한다.

```powershell
# 기존 DB 모드 실행 명령에 추가할 수 있는 옵션
-MultiSourceSessions on
-BuiltinAgentId "hermes-local-agent"
```

위 agent ID는 예시다. 실제 Metadata 공급의 내장 Tool `agent_id`와 일치해야 한다. 내장 Tool을 아직 활성화하지 않으면 `-BuiltinAgentId`는 생략한다.

직접 환경변수를 사용할 경우:

```powershell
$env:ARSF_MULTI_SOURCE_SESSIONS = "on"
$env:ARSF_BUILTIN_AGENT_ID = "hermes-local-agent"
```

Adapter에도 실제 Profile의 기존 설정 아래 `ctrlai_builtin_agent_id`를 같은 값으로 지정해야 한다. 기존 `ctrlai_use_profile_identity: true`, 회사·직원·기기 ID, Control/Result 토큰과 Metadata 설정은 유지한다. 이번 작업은 실제 Profile을 수정하지 않았다. 선택적으로 `ctrlai_builtin_tools`로 단계적 적용 범위를 좁힐 수 있다.

설정 없이 내장 Tool을 허용하거나 ACTIVE Profile이 없는 Tool을 통과시키지 않는다. 에이전트 루프 전용 Tool 등 Adapter가 실행 게이트를 적용할 수 없는 경로까지 지원한 것은 아니다.

## 현재 실행 중인 환경과 구분

- 수정한 것은 위 저장소의 Core 소스다. 현재 실행 중인 Docker Core는 이 변경을 자동으로 읽지 않는다.
- Docker로 시험하려면 외부 `Docker/Core`의 소스 준비 절차를 다시 수행하고 Core 이미지를 재빌드해야 한다. 이번 작업에서 실행하지 않았다.
- 이번 변경은 OPA 엔진·Rego 변경이 아니므로 OPA 정책 규칙 자체를 바꾸거나 Capability Server 이미지를 새로 만들 필요는 없다.
- 로컬 Python으로 시험하려면 기존 8200 포트의 Core와 중복 실행하지 않도록 관리해야 한다. 이 작업에서는 기존 서버를 중지하지 않았다.
- 서버 영수증과 Adapter의 로컬 영수증은 별개다. 로컬 기록은 큐·디스크 오류로 누락될 수 있어 DB 기록의 대체물이 아니다.

## 검증

운영 RDS·실제 MCP 대신 임시 Profile Server와 별도의 TLS localhost PostgreSQL을 사용한다. PostgreSQL 검사 후 해당 임시 서버를 종료한다.

- 기존 PostgreSQL 회귀 검사 37개 통과: 상태 복원·중복 정산·트랜잭션 되돌림·초기화·Metadata 대기·판정 복구 포함.
- 최종 추가 PostgreSQL 검사 6개 통과: 다중 출처·내장 Tool 혼합 상태 복원, 재시작 후 영수증 조회, 직원·기기 분리, 이전 형식 및 손상된 pin 거부.
- 내장 Tool 소유자 공급 검사 포함 소유자 HTTP 검사 5개 통과. P9·P8의 회사·직원·기기 전달과 직원별 Cache 분리를 확인.
- PostgreSQL 백엔드 전환 시 `multi_source` 옵션이 유지되는 최종 배선 검사 1개 통과.

- EV·Runtime 전체 회귀 검사는 두 구간으로 수행: 중복을 제외한 1138개 통과, 75개 건너뜀. 건너뜀에는 실DB 설정 없는 기본 실행, 별도 환경·OPA 요구 검사 및 Windows 심볼릭 링크 권한 검사가 포함됨. DB 관련 검사는 위의 별도 임시 PostgreSQL 실행으로 확인.
