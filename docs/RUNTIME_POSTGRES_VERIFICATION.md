# Runtime PostgreSQL 이관 검증 결과

검증일: 2026-11-11. AWS 배포 시험이 아니라, 로컬 Core와 기존 RDS·Capability Docker·OPA HTTP를 연결한 검증이다.

## 1. 정식 DB 적용

- 데이터베이스: 기존 `staticcapability`.
- 새 schema: `ctrlai_runtime`.
- Migration 001 적용 완료. 마이그레이션 기록 1건과 업무 테이블 4개 생성.
- 기존 Capability 테이블 7개의 행 수는 적용 전후 동일.
- 정식 Runtime 업무 테이블은 초기 0건. 검증 데이터는 별도 임시 schema에서만 생성·제거.
- 정식 DB를 지정한 Core 시작 전 검사 통과: backend `postgres`, session registry `POSTGRESQL`, PD `READY`.
- Git·기존 Secret 파일·Capability 테이블·기존 실행 중인 Core와 Hermes는 변경하지 않음.

## 2. 실제 PostgreSQL 검증 — 16개 통과

`execution-evaluation/tests/test_postgres_runtime.py`. 임시 schema에서 13개 기본 시험과 3개 추가 시험을 수행했다.

1. 허용하지 않은 객체 타입 복원 거부, tuple·set·복합 키 보존.
2. 별도 Store에서 동일 요청은 같은 평가 ID, 변경된 본문은 충돌.
3. 별도 Engine에서 pending 복원 후 결과 반영·다음 평가 순번 유지.
4. 동시 중복 결과가 한 번만 반영되고 같은 ACK 반환.
5. 결과 저장 중 오류 시 snapshot·상태 버전·접수 기록·이력 원복.
6. 세션 snapshot이 없어도 완료된 결과의 ACK 재전송 가능.
7. 같은 session 문자열의 다른 직원·기기가 독립적으로 처리됨.
8. 지원하지 않는 코드 버전 snapshot 복원 거부.
9. content evidence 비밀키를 평문으로 저장하지 않고 해당 모드 시작 거부.
10. 재시도에서 처음 수락한 ACTIVE pin을 교체하지 않음.
11. PD Service 재생성 후 같은 Decision ID 반환 및 이전 DENY 조회.
12. PD 완료 전 중단 후 최초 판정 시각·정책 context 재사용.
13. RESOLVING_PROFILE 중단 작업을 복구하며 기존 pin 사용.
14. 동일 세션의 동시 PRE는 하나의 pending만 확정.
15. 계산 후 DB 연결을 잃으면 미커밋 ALLOW를 반환하지 않음.
16. 동일 Migration 001 재실행은 중복 적용하지 않음.

## 3. 실제 Core 프로세스 두 개 — 8개 시나리오 통과

`execution-evaluation/scripts/verify_runtime_postgres.py`. 시험용 포트 8241·8242를 사용했고 두 프로세스는 같은 임시 Runtime schema를 사용했다. Capability 18000·OPA 8181의 기존 서버에 연결했다.

| 시나리오 | 결과 |
|---|---|
| 독립적인 Core 두 개 시작 | PostgreSQL backend·PD 준비 확인 |
| PRE 접수 직후 한 Core 강제 종료 | 다른 Core가 미완료 평가를 이어받아 PEI 생성 |
| 다른 Core에서 실제 PD→OPA→EN 호출 | 정상 READY·ALLOW 결과 |
| Core 재시작 후 결과 콜백 재전송 | 기존과 동일한 ACK |
| Core 재시작 후 control 조회 | 기존과 동일한 최종 응답 |
| 두 Core에 동일 PRE 동시 전송 | 하나의 평가 ID·동일 세션 generation |
| 두 Core에 동일 결과 동시 전송 | 순번은 한 번만 증가 |
| DB 확인 | 호출 이력 2건·PD/EN 완료 기록 2건 |

외부 Notion Tool 자체는 실행하지 않았다. 콜백은 `NOT_EXECUTED`를 명시했다. 시험 프로세스와 임시 schema는 종료 시 정리했다.

## 4. 기존 동작 회귀 검사

- 기존 P3·identity 시험: 62개 통과.
- 설정·연속성·control·PD/EN 연결·Catalogue 시험: 286개 통과, 외부 조건이 필요한 14개 skip.
- PD identity·OPA HTTP 단위 시험: 17개 통과, 외부 조건이 필요한 3개 skip.
- 추가 API·D1·P2·PD 로더 시험군: 최초 108개 통과·22개 skip. 발견한 4건 중 readiness 응답 호환·진단 경로 구분자·하위 프로세스 UTF-8 문제 3건은 수정 또는 환경 지정 후 개별 재검증 통과.
- 남은 1건은 Windows 심볼릭 링크 생성 권한 부족(WinError 1314)으로 미검증. DB 상태 관리 실패로 분류하지 않았으며, 모든 시험이 통과했다고 주장하지 않음.

Windows에서도 PD 모듈 진단 경로가 `adapter/__init__.py`처럼 동일하게 나오도록 정규화했다. 메모리 모드의 기존 `/readyz` 응답 구조는 유지하고 PostgreSQL 모드에서만 backend 진단 필드를 추가했다.

## 5. 다음 실행 단계

DB와 코드는 준비되었지만 기존 메모리 세션이 자동으로 DB에 옮겨진 것은 아니다. 진행 중 Tool 호출을 정리한 후 기존 Core를 종료하고 PostgreSQL 모드로 재시작한다. Hermes는 새 대화·새 session ID로 시작한다.

실행 명령과 현재 지원 제한은 [Runtime DB 실행 안내](RUNTIME_POSTGRES_MIGRATION.md)를 따른다. content evidence 키 보존, 서로 다른 코드 버전 간 rolling deployment, 대규모 부하·RDS 장애 전환 시험은 완료 범위에 포함하지 않는다.

## 6. 실제 Hermes 재시작 시험 및 control 타임아웃 보완

같은 Hermes 세션에서 두 호출이 ALLOW·EXECUTED로 기록되고 상태 순번이 0→1→2로 이어지는 것을 확인했다. 같은 코드로 Core를 재시작한 후 세 번째 호출에서도 기존 상태를 복원했고 PD·EN은 ALLOW·READY를 생성했다.

다만 Adapter 로그에서 control 조회가 약 5초 뒤 `response_timeout`으로 실패했다. 실제 Tool은 실행되지 않았고, 결과 콜백은 NOT_EXECUTED로 저장됐다. 상태 순번 3은 세 번째 시도이며, 세 번째 실행 사실을 누적했다는 의미가 아니다.

원인 후보 경로를 코드로 확인하고 잠금을 유지한 Profile worker를 이용해 재현했다. 기존 PostgreSQL control 조회는 PEI 준비 전에도 세션 잠금을 기다렸다. 수집 중에는 잠금 없이 PENDING을 반환하도록 수정해 Adapter가 전체 조회 기한 안에서 계속 polling할 수 있게 했다. PEI 준비 이후 판정·DB 잠금·최종 응답 커밋 규칙은 유지했다.

- 수정 전 새 회귀 시험: 잠금 대기로 timeout 발생 재현.
- 수정 후 pending 조회·이전 DENY·판정 시각 복구·연결 유실 시험: 4개 통과.
- 실제 독립 Core 두 개, 강제 종료·재시작·중복 콜백 등 8개 시나리오 재검증 통과.
- DB migration·기존 Runtime/Capability 데이터·Adapter의 socket timeout 설정은 변경하지 않음.
- 수정된 코드로 전환하면 기존 엄격한 build 지문 검사가 적용되므로 Core 재시작 후 새 Hermes 대화를 사용해야 함. 기존 세션의 지문을 DB에서 강제로 바꾸지 않음.
