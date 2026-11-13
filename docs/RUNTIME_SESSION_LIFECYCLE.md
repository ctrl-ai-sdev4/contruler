# Runtime 세션 초기화·연속성 처리 보완

작성일: 2026-11-11. 설계 문서 「Runtime State 초기화 및 연속성 오류 처리 방안」을 반영한 구현 기록.

## 1. 해결한 문제

이전에는 접수 시 연결값을 받은 뒤 Metadata 준비 실패로 첫 State가 생성되지 않으면, 다음 호출을 기존 State 유실로 판단했다. 이제 세션의 INITIALIZING·ACTIVE·CLOSED를 명시적으로 구분한다.

| 상황 | 현재 처리 |
|---|---|
| 첫 평가 전 Metadata 준비 실패 | 세션은 INITIALIZING 유지. 실패 요청은 그대로 보존 |
| 같은 연결값의 다음 새 호출 | 이력과 모순되지 않는 INITIALIZING이면 최초 상태 생성 가능 |
| 최초 State 생성 성공 | State·pending·PEI·ACTIVE 전환을 단일 트랜잭션으로 확정 |
| ACTIVE인데 snapshot 없음 | SESSION_STATE_MISSING. 초기화 금지 |
| INITIALIZING인데 완료 평가·실행·PD 이력이 있음 | SESSION_STATE_INCONSISTENT. 초기화 금지 |
| 없는 세션을 기존 epoch로 이어서 요청 | 실패 접수 기록과 CLOSED 표식 보존. S(0) 생성·epoch 재연결 금지 |
| 코드·snapshot 형식 불일치 | STATE_SNAPSHOT_UNSUPPORTED. 빈 상태로 대체하지 않음 |
| DB 접속·저장 오류 | STATE_STORE_UNAVAILABLE. 정상 빈 이력으로 취급하지 않음 |
| 종료한 세션의 새 호출 | SESSION_CLOSED. 보관된 완료 요청·ACK의 동일 재전송은 유지 |

`close_session()`은 신뢰된 코드에서 호출하는 내부 메서드이며, 새로운 공개 HTTP 종료 API를 만든 것은 아니다. 미완료 pending이 있으면 종료를 거부한다.

State의 의미는 변경하지 않았다. 세션 안에서 Tool 결과·실행 여부를 반영하는 S(t)→S(t+1) 규칙은 기존 코드 그대로다.

## 2. Metadata 준비 대기

Capability의 기존 P9 응답이 **HTTP 428 + METADATA_REQUIRED + METADATA_NOT_AVAILABLE**인 경우에만 준비 대기 대상으로 분류한다. Catalogue 철회, P8 부재, 소유자 불일치, 잘못된 Profile에는 이 대기를 적용하지 않는다.

- 대기 중 요청은 RESOLVING_PROFILE이며 control 조회에는 PENDING을 반환.
- 재시도 시각·횟수·마감 시각은 DB에 보존. 다른 worker·Task도 같은 값을 준수.
- worker가 종료돼도 처음부터 대기 시간을 새로 늘리지 않음.
- 준비 완료 후 수락한 Catalogue를 고정하고 원래 평가를 진행.
- 기한·횟수 초과 시 METADATA_WAIT_TIMEOUT(retryable=true)으로 해당 요청 확정.
- 실패한 동일 요청을 다시 실행하지 않음. 사용자가 지시한 다음 새 호출은 새 call_id로 처리.

| 환경변수 | 기본값 | 허용 범위 |
|---|---|---|
| ARSF_METADATA_WAIT_SECONDS | 15초 | 0.1~20초 |
| ARSF_METADATA_RETRY_SECONDS | 1초 | 0.1~5초 |
| ARSF_METADATA_MAX_ATTEMPTS | 16회 | 1~100회 |

실제 종료 조건은 시간·횟수 중 먼저 도달하는 쪽이다. 이 값은 Metadata 준비 대기 예산이며 Profile 수집·PD 처리 시간은 별도다. Adapter의 전체 control 기한과 여유를 맞춰 설정한다. 대기 중 Tool 실행을 허용하지 않는다.

## 3. Migration 002

파일: `execution-evaluation/migrations/002_session_lifecycle.sql`.

- 세션: lifecycle, initialized_at, closed_at 및 일관성 제약 추가.
- 평가: supply_deadline_at, supply_next_attempt_at, supply_wait_attempts 추가.
- 기존 payload·generation·state_version·평가·호출 이력·판정은 변경하지 않음.
- 기존 세션 중 snapshot이 있으면 ACTIVE로 분류.
- snapshot이 없고 version=0이며 완료 평가·호출·PD 기록이 없는 경우만 INITIALIZING.
- 모순되는 기존 행은 초기화 가능으로 바꾸지 않고 ACTIVE 상태 유실로 취급.
- Migration 001은 수정하지 않음. 실행기는 001→002 순서와 체크섬 검증을 지원.

정식 DB 적용 결과: Migration 001·002 확인 완료. 기존 상태·연결값·평가·호출·판정 값의 적용 전후 해시 동일. 세션은 ACTIVE 1개, INITIALIZING 1개로 분류됨(적용 당시 기준).

## 4. Adapter와 배포 범위

Adapter는 Metadata 준비 실패를 영구 연속성 상실로 표시하지 않는다. 기존 동작을 회귀 검사했다. 명확한 SESSION_STATE_MISSING·SESSION_STATE_INCONSISTENT·SESSION_CLOSED는 영구적인 세션 거부로 구분하도록 코드 목록을 보완했다.

저장소의 Adapter와 실제 Hermes 프로필에 설치된 `ctrlai_adapter/pre_intake.py`에 반영했다. Config·토큰은 변경하지 않았다. 기존 설치 파일은 Codex 작업 폴더의 `work/session-lifecycle/pre_intake.before.py`에 백업했다.

**Capability Server API·이미지·정책·기존 Capability DB는 변경하지 않았다.** 이미지 재빌드는 필요 없다. Core와 Hermes를 재시작해야 수정 코드가 적용된다.

이미 Adapter가 영구 차단한 세션의 차단 기록은 자동 해제하지 않는다. 코드 지문이 달라진 ACTIVE 세션도 임의 재연결하지 않는다. 적용 후 첫 검증은 새 Hermes 세션으로 시작하며 실제 session_id 변경을 확인한다.

## 5. 검증

- PostgreSQL 초기화·대기·상태 유실·중복·복원 시험: 33개 통과.
- 기존 Core의 Catalogue·연속성·identity 회귀 시험: 38개 통과.
- Adapter: 147개 및 하위 검사 124개 통과.
- 실제 독립 Core 두 개의 종료·재시작·중복 요청 시나리오: 8개 통과.
- Metadata 늦은 준비·worker 교체 후 재개·재시도 간격 준수·최초 상태 저장 실패의 전체 원복 확인.
- 테스트용 무작위 schema와 시험 프로세스는 정리. 정식 DB 검증 데이터로 Tool을 실행하지 않음.

Windows의 연결 거부 소요 시간 때문에 기존 횟수 검사 1건이 시간 예산에 먼저 도달했다. 해당 시험은 transport의 connect_failed를 주입하도록 바꿔 OS 지연과 재시도 횟수 계약을 분리했다. 업무 코드의 재시도 횟수·기한은 바꾸지 않았다.

## 6. 적용 후 실행

1. 진행 중 Tool 호출이 없을 때 Hermes와 Core 정상 종료.
2. 기존 명령으로 Core를 PostgreSQL 모드에서 재시작.
3. `/readyz`의 `state_backend=postgres`, `runtime_schema_version=2` 확인.
4. Hermes를 켜고 새 대화 시작. 실제 session_id가 이전 값과 다른지 확인.
5. notion-get-self를 한 번 호출하고 DB의 ALLOW·EXECUTED·RESULT_RECORDED 확인.

Metadata가 아직 준비되지 않았으면 자동으로 정해진 시간 동안 기다린다. 기한을 넘으면 실패 사유를 표시하고, 준비 후 다음 새 호출이 동일 세션에서 최초 State를 만들 수 있다.

마이그레이션 확인 명령:

```powershell
Set-Location -LiteralPath 'C:\KISIA\CTRL+AI-Github\contruler\execution-evaluation\core'
& $python -B -X utf8 -m runtime_api.migrate `
    --env-file 'C:\KISIA\CTRL+AI-Github\Docker\Static Capability Server\.env' --check
```
