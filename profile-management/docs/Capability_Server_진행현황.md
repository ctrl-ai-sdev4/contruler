> **Metadata 1.4 안내** — 1.4 추가: 소유 identity 전달, 공급 연결별 상태/ACK/Catalogue 저장·조회와 migration 006. 운영 DB 적용 및 외부 Guard 연결은 별도입니다. 아래 1.3 검증 이력과 구분합니다. [설정·전환 안내](Metadata_직원별_분리_v1.4.md)

# Capability Server 진행현황

갱신일: 2026-11-06

## 현재 상태

**Hermes → Metadata Module → Capability Server → PostgreSQL 공급 기능에 자동 출처 등록을 추가했다.** 연결된 MCP는 Metadata 공급 Config에 이름을 다시 적지 않아도 된다. 서버는 허용 발행자만 한 번 설정한다.

## 구현된 기능

| 영역 | 상태 |
| --- | --- |
| 내장/MCP Metadata 수집 연결 | 구현 |
| 연결·재연결·목록 변경 시 공급 | 구현 |
| 실패·연결 해제 상태 전달 | 구현 |
| 로컬 Outbox·재시도·재시작 복구 | 구현 |
| HTTP Metadata Push | 구현 |
| 출처 자동 등록 | 이번 추가. 자동 모드에서 MCP별 사전 등록 불필요 |
| 발행자·epoch·소유 충돌 확인 | 구현. 현재 공용 토큰은 직원별 인증을 대신하지 않음 |
| 정규화·Static 분류·Catalogue/Profile 생성 | 구현 |
| PostgreSQL 저장·재시작·동시 갱신 보호 | 구현 |
| Profile 1.0 / Catalogue Profile 1.1 조회 | 유지 |

## 기존 방식과 차이

기존에는 Hermes의 `mcp_sources`와 서버의 출처 등록 JSON을 둘 다 수정해야 했다. 이제 Hermes는 연결된 MCP 이름을 사용하고 서버는 첫 유효 이벤트에서 출처를 저장한다. 예전 별칭과 출처별 정적 등록 모드도 호환된다.

## 이번 확인 결과

| 검증 | 결과 |
| --- | --- |
| Hermes 관련 3개 테스트 파일 | 63개 통과 |
| Module | 14개 통과 |
| Server + 격리된 PostgreSQL 17 | 132개 통과 |
| Hermes 수정 파일 Ruff 검사 | 통과 |

서버 DB 검증은 작업용 로컬 PostgreSQL 클러스터에서 실행했고 종료했다. 운영 RDS에 테스트 데이터를 넣지 않았다. Hermes의 목록 응답 대역을 이용한 수집 테스트와 실제 Module·HTTP·로컬 DB 테스트이며, 외부 Google Workspace 또는 LLM 전체 실행을 새로 검증한 결과는 아니다.

## 적용 시 필요한 것

1. 수정된 저장소의 Hermes와 Module을 실행하도록 경로 확인.
2. Hermes Config에서 연동 활성화·서버 주소·발행자·epoch 설정. MCP 접속 설정은 유지.
3. 서버를 새 `push-publishers.example.json`으로 실행. 기존 출처별 파일로 시작하면 예전 수동 모드.
4. 양쪽 토큰을 맞추고 재시작. 기존 Outbox·epoch·별칭은 임의 초기화하지 않음.

## 남은 작업

- 기업·직원·기기별 출처 구분과 Guard 조회 연결. 현재 동일 출처의 다른 발행자는 충돌로 거부.
- 변경 알림이 없는 MCP의 주기적 최신성 확인과 강제 종료 시 출처 만료 처리.
- Outbox 보관·HELD 복구 운영 도구.
- 수신 이력 JSONB의 분리·보관 기간과 대규모 처리량 검증.
- Guard 최종 실행 통제·결과 보고 전체 연결, AWS 배포 검증.

코드 구현과 검증까지 수행했으며 실사용 설정·운영 DB 변경, Git 커밋·Push는 하지 않았다.
