# Static Capability Server v1.3

갱신일: 2026-11-06 · Metadata 출처 자동 등록

## 1. 역할

Hermes에서 받은 Tool Metadata를 정규화·분류하고 Snapshot·Catalogue·Static Capability Profile을 PostgreSQL에 저장해 Guard에 제공한다. Tool 실행, Runtime State 갱신, 최종 Policy Decision은 담당하지 않는다.

v1.3은 설명 문서의 버전이다. Profile Schema 1.0/1.1, Snapshot Schema 1.0, Push Delivery Schema 1.0과 기존 Hash·Digest 규칙을 바꾸지 않았다. Push 입력 `normalizer_version=prototype-1`도 유지한다.

## 2. 자동 등록 구조

```text
Hermes: MCP 전체 목록 수집
 → Module: Outbox·순번·HTTP 전송
 → Server: Token·이벤트·발행자·epoch 검사
 → DB 잠금 안에서 새 출처 소유 기록 생성
 → 중복·순번 확인 → 정규화·분류·Catalogue/Profile 생성
 → 출처 등록·데이터·완료 응답 함께 Commit
```

MCP별 수동 출처 등록을 없앴다. 기존 출처별 등록 모드는 계속 사용할 수 있다. Token과 발행자 최초 설정은 남는다.

## 3. 서버 설정

```json
{
  "mode": "auto",
  "publishers": {
    "hermes-local-test": {"publisher_epoch": "local-test-epoch-1"}
  }
}
```

```powershell
python -B -m capability_server --port 8000 --push-config docs/push-publishers.example.json
```

`--push-config`가 있어야 Push API가 켜진다. `push-registrations.example.json`은 이전 출처별 수동 모드 예제이며 자동 모드와 다르다. 서버 DB 설정과 `CAPABILITY_PUSH_TOKEN`은 기존과 같이 준비한다.

## 4. API

| Method | Endpoint | 기능 |
| --- | --- | --- |
| POST | `/v1/tool-metadata/snapshots` | 전체 Metadata 접수. 자동 모드는 첫 유효 이벤트에서 출처 등록 |
| POST | `/v1/tool-metadata/source-status` | 실패·연결 해제 상태 접수 |
| GET | `/v1/tool-metadata/state` | 인증된 수신 이력·상태·자동 소유 등록 진단 |
| POST | `/v1/capability-profiles/resolve` | 단일 Profile 조회 |
| POST | `/v1/capability-profiles/batch-resolve` | 복수 Profile 조회 |
| GET | `/v1/capability-profiles/catalogues/active` | 출처별 ACTIVE Catalogue 탐색 |
| GET | `/v1/capability-profiles/catalogues/{catalogue_id}` | 고정 Catalogue 전체 조회 |
| GET | `/v1/capability-profiles/{profile_id}/versions/{profile_version}` | 불변 Profile Version 조회 |
| GET | `/healthz`, `/readyz` | 생존·준비 상태 |

자동 등록 전용 HTTP API를 추가한 것이 아니라 기존 Push 요청에서 등록을 함께 처리한다. 과거 제안 P7/P10 URL의 Alias를 추가한 것도 아니다. State 진단 응답은 Metadata를 포함하므로 운영 공개 화면처럼 노출하지 않는다.

## 5. DB 저장

| 저장소 | 내용 |
| --- | --- |
| `metadata_snapshots` | 원본·정규화 Metadata |
| `capability_catalogues` | 전체 목록과 분류 결과의 버전·현재 제공 상태 |
| `static_capability_profiles` | Tool별 Profile |
| `metadata_push_state` | 이벤트·중복 응답·순번·출처 상태와 신규 `registrations` 영역 |

자동 소유 기록 예시:

```json
{
  "registrations": {
    "[\"MCP\",\"example_mcp\"]": {
      "publisher_id": "hermes-local-test",
      "publisher_epoch": "local-test-epoch-1"
    }
  }
}
```

이 영역은 기존 JSONB 행 안에 추가하므로 migration 006은 필요 없다. 새 설치에는 기존 migration 003·004·005가 필요하다. 서버는 런타임에 DDL을 실행하지 않는다.

DB 행의 `FOR UPDATE` 잠금 안에서 등록과 수신을 처리한다. 같은 이벤트를 두 Task가 받으면 기존 ACK를 재사용한다. 다른 발행자가 같은 출처를 먼저 등록하려고 경합하면 한 쪽만 성공한다. 분류·DB 저장이 실패하면 소유 등록도 되돌린다.

## 6. 기존 데이터와 상태 처리

- 기존 수신 이력이 있는 출처는 기록에서 소유 발행자와 epoch를 확인한다. 자동 모드로 바꿔도 다른 발행자가 가져갈 수 없다.
- 재시작마다 epoch·순번을 초기화하지 않는다. 기존 완료 이벤트 재전송은 기존 응답을 유지한다.
- 첫 이벤트가 실패·해제 상태여도 출처 등록은 가능하지만 유효한 전체 목록 전에는 제공하지 않는다.
- 정상 빈 목록·연결 해제는 ACTIVE를 해제하고 과거 Profile은 보존한다. 동일한 유효 내용으로 재연결하면 기존 Catalogue를 재활성화한다.
- 기존 `mcp_sources` 별칭은 유지할 수 있다. 삭제해 출처 이름을 바꾸면 이전 출처 정리와 진행 중 이벤트 이관이 필요하다.
- 기존 HELD 이벤트를 자동 해제하거나 사용자 Outbox를 수정하는 기능은 추가하지 않았다.

## 7. 오류

| 코드 | 의미 |
| --- | --- |
| `PUSH_UNAUTHORIZED` 401 | Token 불일치 |
| `SOURCE_FORBIDDEN` 403 | 수동 모드에서 미등록 출처 |
| `PUBLISHER_FORBIDDEN` 403 | 자동 모드에서 허용하지 않은 발행자 |
| `EPOCH_CONFLICT` 409 | 설정 또는 저장된 출처 epoch 불일치 |
| `SOURCE_OWNER_CONFLICT` 409 | 다른 발행자가 소유한 출처 |
| `EVENT_ID_CONFLICT` 409 | 같은 이벤트 ID의 다른 본문 |
| `STALE_EVENT` 409 | 이미 처리한 순번 이하의 새 이벤트 |

Module은 영구 오류를 HELD 등으로 관리하며 오류를 완료 ACK로 취급하지 않는다.

## 8. 범위와 검증

자동 등록은 **같은 출처를 여러 직원의 독립 출처로 나누는 기능은 아니다.** 현재 식별은 MCP 이름 또는 내장 agent ID 기준이다. 여러 발행자가 같은 출처를 사용하면 합치지 않고 충돌로 거부한다. 공용 Token과 본문 publisher ID는 기업·직원 인증을 대신하지 않는다.

서버 테스트 132개를 로컬 PostgreSQL 17 포함 실행해 통과했다. 자동 최초 등록·동시 요청·다른 소유자 경합·중복·재시작·rollback 및 기존 API 회귀를 확인했다. 운영 RDS와 AWS 배포는 변경하지 않았다. 수신 이력을 하나의 JSONB 행으로 직렬화하는 구조의 대규모 운영 최적화는 후속이다.
