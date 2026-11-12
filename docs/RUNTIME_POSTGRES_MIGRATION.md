# Runtime State PostgreSQL 이관·실행 안내

작성일: 2026-11-11. 기존 Capability DB와 Git 브랜치를 보존하면서 Core의 Runtime 저장 경로를 추가한 변경이다. Capability Migration 006 및 Catalogue/Profile schema 1.1과는 별개다.

**현재 적용 상태:** 정식 RDS에 Runtime Migration 001 적용·테이블 확인 완료. 실제 검증 결과와 미검증 항목은 [검증 기록](RUNTIME_POSTGRES_VERIFICATION.md) 참고. 실행 중인 기존 Core·Hermes는 자동 재시작하지 않았다.

**후속 보완:** Runtime Migration 002와 세션 초기화·Metadata 대기를 추가 적용했다. 최신 처리·설정·전환 방법은 [세션 초기화 보완](RUNTIME_SESSION_LIFECYCLE.md) 참고. 서버 시작 전 001·002 모두 필요하다.

## 1. 변경 내용

| 대상 | PostgreSQL 모드 동작 |
|---|---|
| Runtime State / Session / pending | 매 처리 시 DB snapshot을 복원하고 완료 시 저장. 프로세스 메모리는 작업 복사본 |
| 접수·PEI·D1·중복 요청 | 원래 요청 지문·평가 ID·평가 당시 근거를 DB에서 조회 |
| 실행 결과 콜백 | 상태·호출 이력·pending 해제·콜백 지문·원래 ACK를 단일 트랜잭션으로 커밋 |
| PD 판정·이전 DENY | 평가별 PD 결과와 비교 이력을 DB에 보존. 새 프로세스에서도 조회 |
| PD → EN | PD 확정 이후 중단되면 같은 PD 결과로 EN부터 재개. 최종 control 응답도 보존 |
| Catalogue 수집 작업 | DB의 미완료 평가를 주기적으로 확인. 끊긴 작업은 새 worker가 다시 수행 |
| Catalogue 선택 | 수락한 ACTIVE 응답을 DB에 고정하고 재시도 때 동일 Catalogue 사용 |
| 세션 epoch | 프로세스마다 새 값이 아닌 DB의 세션별 generation을 응답 |
| 로컬 registry 파일 | PostgreSQL 모드에서는 세션 원본으로 사용하지 않고 DB 세션 행으로 대체 |

핵심 구현은 `execution-evaluation/core/runtime_api/postgres_*.py`, `state_codec.py`, PD의 `service.py`다. 로컬 캐시·코드 로더·자원 제한용 잠금은 유지한다.

## 2. DB 구성

동일 PostgreSQL 데이터베이스 안의 별도 schema `ctrlai_runtime`에 다음 테이블을 생성한다.

| 테이블 | 역할 |
|---|---|
| `schema_migrations` | Runtime Migration 번호·체크섬 |
| `runtime_sessions` | 기업·직원·기기·세션, generation, 갱신 버전, 완전한 상태 snapshot |
| `runtime_evaluations` | 중복 키·요청·평가 상태·PEI·D1·Catalogue pin·결과 ACK |
| `runtime_call_history` | 확정된 실행·미실행·실행 불명 호출과 PRE 근거 |
| `runtime_decisions` | 고정 판정 context·정책 원본, PD 결과·비교 이력·EN/control 결과 |

Migration: `execution-evaluation/migrations/001_runtime_state.sql`. 기존 Capability 테이블에 대한 UPDATE·DELETE·ALTER는 없다. Runtime migration 실행기는 트랜잭션·마이그레이션 잠금·체크섬 검사를 사용하며, 적용한 같은 파일은 다시 실행해도 중복 적용하지 않는다. 서버 시작 시 마이그레이션을 자동 적용하지 않는다.

기업·직원·기기별 세션 키와 UNIQUE 제약으로 서로 다른 소유자의 데이터를 구분한다. 이 식별값은 인증을 대신하지 않는다.

## 3. DB 연결 설정

다음 중 하나로 공급한다. 비밀번호를 CLI 인자·소스·로그에 넣지 않는다.

1. `ARSF_DATABASE_URL` 환경변수.
2. `ARSF_DB_HOST/PORT/NAME/USER/PASSWORD/SSLMODE/SSLROOTCERT` 환경변수.
3. `ARSF_DB_ENV_FILE`로 지정한 로컬 dotenv 파일. 기존 `CAPABILITY_DB_*` 이름도 지원한다.

설정 우선순위는 프로세스 환경변수 > 지정한 파일이다. 지정 파일의 비밀값은 복사하거나 출력하지 않는다. TLS는 필수이며, 운영에서는 RDS CA와 `verify-full`을 설정한다. 현재 개발 설정의 `require`는 암호화 연결을 사용하지만 서버 인증서 이름 검증까지 제공하지 않는다.

실제 연결 확인 시 저장소의 `profile-management/Static Capability Server/.env`는 DB 인증에 실패했고, `C:\KISIA\CTRL+AI-Github\Docker\Static Capability Server\.env`는 정상 연결되었다. 기존 Secret 파일을 수정하지 않았으며 아래 명령은 확인된 파일을 명시한다.

## 4. 마이그레이션 적용·확인

현재 검증에 사용한 Python 경로다. 다른 환경을 사용하면 해당 Python에 `execution-evaluation/requirements.txt`의 의존성을 설치한다.

```powershell
$python = 'C:\Users\ehguq\Documents\Codex\2026-11-02\gus\work\merged-verify-env\Scripts\python.exe'
$dbEnv = 'C:\KISIA\CTRL+AI-Github\Docker\Static Capability Server\.env'
Set-Location -LiteralPath 'C:\KISIA\CTRL+AI-Github\contruler\execution-evaluation\core'

# 최초 적용. 이미 같은 버전이 있으면 ALREADY_APPLIED.
& $python -B -X utf8 -m runtime_api.migrate --env-file $dbEnv --apply

# 읽기 전용 상태·테이블 건수 확인.
& $python -B -X utf8 -m runtime_api.migrate --env-file $dbEnv --check
```

이관용 코드와 DB schema가 준비되어도 기존 메모리 모드 서버가 자동으로 바뀌지는 않는다.

## 5. 실제 로컬 전환 순서

1. 진행 중인 Tool 호출·결과 콜백을 정리하고 Hermes와 기존 Core를 정상 종료한다. 실행 여부를 모르는 호출을 임의로 재실행하지 않는다.
2. 아래 명령으로 Core를 PostgreSQL 모드에서 시작한다. Adapter와 동일한 control·result 토큰 환경변수는 기존처럼 설정되어 있어야 한다.
3. `/readyz`의 `state_backend`가 `postgres`인지 확인한다.
4. Hermes를 새 대화·새 session ID로 시작한다. 기존 메모리 세션은 자동 수입되지 않는다.
5. 기존 Metadata Push와 Capability Docker는 기존 주소·설정으로 계속 사용한다. Hermes의 DB 직접 연결은 필요 없다.

```powershell
$python = 'C:\Users\ehguq\Documents\Codex\2026-11-02\gus\work\merged-verify-env\Scripts\python.exe'
Set-Location -LiteralPath 'C:\KISIA\CTRL+AI-Github\contruler'

powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-local-guard.ps1 `
    -PythonExe $python `
    -StateBackend postgres `
    -DatabaseEnvFile 'C:\KISIA\CTRL+AI-Github\Docker\Static Capability Server\.env'
```

다른 PowerShell에서 확인한다.

```powershell
Invoke-RestMethod 'http://127.0.0.1:8200/readyz' | ConvertTo-Json -Depth 5
```

`state_backend: postgres`, `evaluation_store: READY`, `session_registry: POSTGRESQL`을 확인한다. OPA가 정상일 때 `decision_source: READY`가 된다. DB 장애 때 기존 결과를 추측하거나 빈 이력으로 평가하지 않고 조회·커밋을 실패시킨다. `/readyz`의 decision source 값은 기존처럼 별도 진단 항목이다.

직접 `python -m runtime_api`로 실행할 경우 `ARSF_STATE_BACKEND=postgres`와 DB 설정을 함께 지정한다. 환경변수 미설정 시 직접 실행의 기본값은 기존 테스트·호환을 위한 `memory`다. `start-local-guard.ps1`의 기본값은 `postgres`이며 필요 시 `-StateBackend memory`를 명시할 수 있다.

## 6. 동시 갱신·복구 방식

- 각 세션은 PostgreSQL connection 단위 advisory lock으로 순서를 보장한다. 다른 프로세스도 같은 세션이면 같은 잠금을 사용한다.
- 프로세스·연결이 종료되면 잠금은 DB에서 해제된다. 오래된 작업은 잠금을 가진 기존 연결에서만 커밋할 수 있으므로 끊긴 연결로 성공을 반환할 수 없다.
- 상태에는 version 비교도 적용한다. 중복 콜백은 기존 ACK만 반환하고 상태 순번·이력을 다시 추가하지 않는다.
- Profile·OPA HTTP 동안 세션 잠금은 유지하지만 SQL 트랜잭션은 열어 두지 않는다. 실제 PRE 계산·결과 상태 반영은 짧은 트랜잭션으로 수행한다.
- DB worker가 RECEIVED·RESOLVING_PROFILE·PROFILE_READY·EVALUATING만 재개한다. FAILED·PEI_READY·RESULT_RECORDED를 임의로 다시 실행하지 않는다.
- 최초 판정 시각·정책 JSON은 OPA 호출 전에 DB에 고정한다. PD 결과·이력을 함께 커밋하고, 그 뒤 EN/control 응답을 저장한다.

이 보장은 Guard 내부의 상태 중복 반영을 막는 것이다. 외부 Tool이 실제로 실행된 뒤 콜백이 오기 전 끊긴 경우의 복구는 Adapter·Tool의 계약이 필요하다. 서버가 실행 불명을 미실행으로 바꾸거나 외부 Tool을 자동 재실행하지 않는다.

## 7. 현재 지원 범위와 제한

- 실제 Guard의 `catalogue-1.1` 공급과 in-process PD/EN 경로를 지원한다. 구형 `resolve-1.0`은 PostgreSQL 모드에서 거부한다. PD 단독 개발 HTTP 서버는 자동으로 이 backend에 연결되지 않는다.
- content evidence의 세션 비밀키 보존은 구현하지 않았다. PostgreSQL 모드에서는 `ARSF_CONTENT_EVIDENCE=off`가 필수이며 켠 상태로 시작하면 거부한다.
- 상태는 명시적 JSON DTO이며 pickle·임의 클래스 import를 사용하지 않는다. 알 수 없는 필드·타입은 누락 저장 대신 거부한다.
- 최초 버전은 Core·PD·EN 코드 지문이 같은 프로세스 사이의 복원을 지원한다. 코드가 바뀐 미완료 세션은 조용히 새 알고리즘으로 처리하지 않고 거부한다. 서로 다른 버전의 rolling deployment 호환은 후속 작업이다.
- 상태 snapshot에는 복구에 필요한 사용 당시 Profile·설정과 누적 상태가 포함된다. 세션 전체 snapshot을 갱신하므로 데이터가 커질 때의 저장량·지연은 부하 검증이 필요하다.
- 평가 수·요청 바이트 한도는 DB 전체 기준으로 적용한다. 자동 보관 기간 삭제는 구현하지 않았다. 진행 중 세션·판정 이력·재전송 ACK를 임의 삭제하지 않는다.
- 원문 인자 및 처리 결과 일부가 DB에 남을 수 있다. Runtime schema 접근 권한·RDS 암호화·보관 기간을 운영 정책에 맞게 관리해야 한다.
- Rego는 모든 OPA에서 같은 버전으로 공급해야 한다. 정책 JSON snapshot 보존이 원격 OPA의 Rego 배포까지 자동화하는 것은 아니다.

## 8. 검증 방법

실제 RDS 검증은 임의 이름의 `ctrlai_runtime_test_*` schema를 만들고 해당 schema만 제거한다. 기존 Capability 테이블을 수정하지 않는다.

```powershell
Set-Location -LiteralPath 'C:\KISIA\CTRL+AI-Github\contruler\execution-evaluation'
$env:CTRLAI_TEST_DB_ENV_FILE = 'C:\KISIA\CTRL+AI-Github\Docker\Static Capability Server\.env'
& $python -B -X utf8 -m pytest -q tests/test_postgres_runtime.py

# Capability Docker 18000, OPA 8181이 켜져 있어야 한다.
# 시험용 Core 포트 8241·8242는 비어 있어야 한다.
& $python -B -X utf8 scripts/verify_runtime_postgres.py `
    --env-file $env:CTRLAI_TEST_DB_ENV_FILE `
    --output "$env:TEMP\runtime-postgres-verification.json"
```

프로세스 시험은 실제 Core 두 개와 PD·OPA·EN·Capability 조회를 사용하지만 외부 Tool은 실행하지 않는다. 결과 콜백은 NOT_EXECUTED로 명시한다. 시험 프로세스와 임시 schema는 종료 시 정리한다.

## 9. 되돌리기

코드 실행을 이전 메모리 모드로 바꿀 수 있지만, DB에 이어진 세션을 메모리 모드로 자동 복원하는 기능은 없다. 전환 시 새 세션을 사용한다. 새 Runtime schema는 기존 Capability와 분리되어 있으므로 즉시 삭제할 필요가 없다.

RDS 스냅샷 복원은 별도 DB 인스턴스를 만드는 작업이며, 전체 DB를 복원하면 백업 이후의 Capability 변경도 함께 되돌리는 효과가 있다. 코드 되돌림·Runtime schema 변경·전체 RDS 복원을 서로 구분한다.
