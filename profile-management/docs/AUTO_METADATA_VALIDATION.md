# 자동 Metadata 공급 검증 기록

검증일: 2026-11-06

## 결과

| 영역 | 실행 | 결과 |
| --- | --- | --- |
| Hermes 수집·Registry | `test_metadata_push.py`, `test_mcp_list_pagination.py`, `test_registry.py` | 63개 통과 |
| Metadata Module | `python -B -m unittest discover -s tests -v` | 14개 통과 |
| Capability Server | `python -B -m unittest discover -s tests -v` + 로컬 PostgreSQL | 132개 통과, PostgreSQL 테스트 skip 없음 |
| 자동 모드 PostgreSQL 최종 확인 | `python -B -m unittest discover -s tests -p test_postgres_push.py -v` | 7개 통과. 자동 모드 실제 Module·HTTP·DB 연결 포함 |
| Hermes 수정 파일 Ruff | `tools/metadata_push.py`, `tests/tools/test_metadata_push.py` | 통과 |
| 실행 스크립트 | PowerShell Parser로 `start_push_test.ps1` 구문 검사 | 통과 |

서버 132개와 PostgreSQL 최종 확인 7개는 일부 같은 테스트를 다시 실행한 결과다. 합산해 서로 다른 139개라고 표현하지 않는다.

## 주요 검증 내용

- `mcp_sources` 생략·빈 매핑 상태에서 새 MCP 수집·공급.
- 활성화 전에 수집한 미등록 MCP의 캐시 재공급.
- 기존 별칭 유지와 출처 ID 중복 방지.
- 등록되지 않은 두 MCP 출처를 실제 Module이 HTTP로 공급하고 Profile 조회.
- 발행자만 등록한 상태에서 내장 83개·MCP 123개 fixture를 HTTP로 공급하고 PostgreSQL 조회.
- 두 서버 인스턴스의 동시 최초 등록·동일 이벤트 재전송·재시작.
- 다른 발행자의 동일 출처 경합은 한 쪽만 수용.
- 분류·DB 저장 실패 시 소유 기록·데이터·ACK 함께 rollback.
- 기존 수동 모드 이벤트를 자동 모드로 전환할 때 소유자·epoch·순번 유지.

## 환경과 실행 제한

서버·Module은 Python 3.13, Hermes는 기존 PM 검증 환경의 Python 3.14를 사용했다. PostgreSQL 17은 작업 폴더 안의 임시 클러스터를 localhost에서만 실행했으며 점검 후 종료했다. 운영 RDS, 사용자 Config·Secret·Outbox는 변경하지 않았다.

Windows Git Bash 실행은 `NtCreateDirectoryObject / 0xC0000022`로 차단되어 Hermes의 정식 셸 래퍼를 실행하지 못했다. 대신 래퍼가 사용하는 `scripts/run_tests_parallel.py`로 파일별 격리 실행했고, 별도 임시 프로필·TEMP·Secret 없는 환경을 지정했다. bare pytest는 사용하지 않았다.

초기 실행은 기본 임시 폴더·로컬 소켓 접근 제한으로 실패했다. 작업 폴더 TEMP와 로컬 소켓 권한을 준비한 후 최종 검증은 통과했다. 테스트에서 의도적으로 Config 항목을 제거할 때는 Hermes의 `atomic_config_replace()`를 사용하도록 수정했다.

이번 결과는 외부 업무 MCP 인증, LLM 대화 전체 실행, Guard 전체 통합, 기업·직원·기기별 분리나 AWS 배포 성공을 증명하지 않는다. 실제 운영 전에는 해당 환경의 설정 반영과 검증이 별도로 필요하다.

## 변경된 실행 계약

- Hermes의 `mcp_sources`는 허용 목록에서 선택 별칭으로 변경. `{}`도 전체 연결 MCP 공급.
- 서버 새 설정 파일: `docs/push-publishers.example.json`.
- 기존 `push-registrations.example.json`은 수동 모드로 호환.
- 새 DB 테이블·추가 migration 없음. 기존 JSONB 안에 `registrations` 저장.
- 동일 출처의 다른 발행자는 충돌 거부. 아직 사용자별 별도 출처 조회 기능은 아님.
- 영구 오류로 HELD된 기존 Outbox를 자동 해제하지 않음.

실행 방법은 [설정 가이드](Hermes_Metadata_연동_설정_가이드.md), 현재 계약은 [v1.3](Static_Capability_Server_v1.3.md)를 기준으로 한다.
