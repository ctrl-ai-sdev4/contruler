# Metadata 직원별 분리 구현·검증 결과

작성일: 2026-11-08

## 구현 범위

코드 변경은 `C:\KISIA\CTRL+AI-Github\contruler\profile-management` 내부에 한정했다. 다른 모듈·Terraform·실제 Hermes Profile·Secret·기존 Outbox는 변경하지 않았으며, 실제 RDS에는 migration을 적용하지 않았다. Notion 페이지도 수정하지 않았다.

### Hermes / Metadata Module

- 공통 함수 `ctrlai_identity.load_ctrlai_identity()`로 현재 Profile의 기업·직원·설치 ID를 읽음.
- Metadata 이벤트에 identity를 추가하고 Delivery 1.1 사용.
- Outbox에 최초 identity 유지. 실행 중 직원 변경과 이전 Outbox의 소유 재지정 거부.
- ACK의 identity·발행자·epoch·이벤트·출처·순번과 공급 연결 UUID 확인.
- 로컬 JSON reference receiver도 소유별로 분리. 기존 1.0 offline fixture 경로는 유지.

### Capability Server / PostgreSQL

- `--identity-scoped` 모드 추가. 기존 CLI 모드를 보존하고 새 전송을 옛 저장 경로에 섞지 않음.
- 연결별 UUID와 소유 범위, 발행자·epoch를 저장.
- 연결별 행 잠금으로 등록·중복 처리·순번·Catalogue 관계·ACK를 하나의 트랜잭션으로 저장.
- 동일 내용의 Snapshot·Catalogue·Profile은 재사용하고 기존 digest/ID 형식 유지.
- 현재 ACTIVE는 연결 관계로 관리. 다른 직원의 연결 종료·빈 목록에 영향받지 않음.
- active/resolve/batch/Catalogue pin/Profile version/state 조회에 소유 범위 적용. 공용 Profile fallback 없음.
- FAILED/REVOKED 내용의 재활성화·pin 조회 거부.

## DB 파일

- `Static Capability Server/migrations/006_identity_scoped_push.sql`: 새 테이블 3개와 제약·인덱스. 기존 행 삭제·소유자 일괄 배정 없음.
- `Static Capability Server/migrations/006_verify_readonly.sql`: 적용 후 확인용 SELECT.

추가 테이블: `metadata_source_connections`, `metadata_push_state_v2`, `metadata_connection_catalogues`.

## 테스트 결과

| 범위 | 결과 |
| --- | --- |
| Capability Server 전체 회귀 | 144개 통과 |
| 최종 검토 후 scoped PostgreSQL/HTTP 테스트 | 13개 통과. 위 전체 회귀와 중복된 테스트 포함이며 합산하지 않음 |
| Metadata Module 전체 | 18개 통과 |
| Hermes Metadata / identity 통합 | 22개 통과 |
| 신규 서버·identity 코드의 대상 Ruff 검사 | 통과 |
| Python 구문 파싱 및 CLI 새 옵션 확인 | 통과 |

PostgreSQL 17.11을 작업용 디렉터리에서 localhost 전용으로 실행했다. 테스트마다 별도 disposable DB를 사용하고 종료 시 DB 프로세스를 중지했다. 운영 DSN·RDS 설정으로 테스트 DB를 생성하거나 초기화하지 않았다.

확인한 주요 상황:

- 다른 직원 / 다른 기업 / 같은 직원의 다른 설치 구분.
- 같은 MCP·같은 내장 Tool 출처와 동일 내용의 Catalogue 공유 시 상태 분리.
- 한쪽 DISCONNECTED·빈 목록·재연결이 다른 쪽에 영향을 주지 않음.
- 다른 소유자의 Catalogue/Profile ID와 공급 연결 UUID를 이용한 조회가 fallback하지 않음.
- 독립 서버 인스턴스의 동시 중복 전송, 같은 연결 소유권 경쟁, 다른 연결의 동시 등록.
- 재시작 후 같은 ACK 복구, 같은 이벤트 ID의 내용 변경 충돌, 오래된 순번 거부.
- 저장 실패 시 신규 연결·상태·내용·Catalogue 관계·ACK 전체 rollback.
- migration 재실행 및 기존 공용 Push 상태·소유 미지정 Catalogue 보존.
- 실제 Module → HTTP → Capability Server → PostgreSQL → ACK 경로.

## 검사 한계

Hermes의 `scripts/run_tests.sh`는 이 실행 환경의 MSYS named-object 권한 오류로 시작하지 못했다. 동일한 파일별 subprocess runner인 `scripts/run_tests_parallel.py`를 비밀값 없는 환경·임시 Profile·UTC로 실행해 22개를 검증했다. bare pytest로 우회하지 않았다.

Hermes 전체 `scripts/check`도 시도했지만 Git 루트 접근/merge-base 조회 실패와 기존 번들 Python runtime의 `/tmp` 문자열 검사 등으로 완료 통과하지 못했다. 따라서 전체 Hermes CI 통과라고 보고하지 않는다. 대상 코드 Ruff 검사와 기능 테스트 결과를 구분한다.

실제 MCP·모델 API를 연결한 Hermes 운영 시연과 AWS Fargate 검증은 수행하지 않았다. 설치된 모든 Hermes 의존성의 전체 테스트가 아니라 변경된 Metadata/identity 경로에 대한 검증이다.

## 다음 적용 순서

1. 대상 DB와 기존 데이터·Outbox 백업 범위를 확인.
2. DB 운영자가 migration 006을 별도 적용하고 앱 계정의 새 테이블 권한 설정.
3. 새 소유 ID·발행자 설정과 기존 Outbox 전환 절차를 준비.
4. 서버를 `--identity-scoped`로 실행하고 새 전체 Snapshot으로 공급 시작.
5. profile-management 밖의 담당자가 Adapter/Guard의 identity 전달·조회 응답 검증·캐시 키를 새 계약에 연결.

자세한 설정·API 예시는 `docs/Metadata_직원별_분리_v1.4.md`를 참고한다.
