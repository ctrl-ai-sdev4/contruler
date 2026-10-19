# 1차 서버 테스트 요구사항 / P2 Batch Resolve

기준: [Static Capability Profile Server API Requirements v0.1](https://app.notion.com/p/71328143a1268229935501712fa49933), 특히 CPS-REQ-01~08, P1/P2, 실패 처리 및 완료 조건.

이 단계는 서버 측 HTTP 계약과 재현 가능한 테스트를 제공한다. 실제 Core의 수신·캐시·평가 코드는 상대측이 구현/검증한다. 서버 측 테스트 통과를 실제 Core 통합 테스트 통과로 표시하지 않는다. P2는 문서상 권장이다. P1 반복 호출로도 사전 로딩할 수 있다.

## 요구사항과 검증 책임

| ID | 우선순위 | 요구사항 | 합격 기준 / 검증 책임 |
|---|---|---|---|
| TEST-01 | 연동 완료에 필수 | 실제 Core Contract Integration | 상대 Core가 HTTP 응답의 Identity, 8축, Evidence, Version, integrity를 검증하고 사용. 상대측 체크리스트로 검증 |
| TEST-02 | 필수 | 전체 123 Tool HTTP 응답 | 실제 loopback P2로 전체 123개 반환, 별도 직접 분류 결과와 원본/Evidence 일치. 대표 3개는 기존 고정 fixture도 대조. P1 123회 및 재요청과 Profile/Digest 일치 |
| TEST-03 | 필수 | 실패를 정상 Profile로 바꾸지 않음 | 미존재/DB 오류/만료/Schema 불일치에서 Profile 미반환. Core의 Timeout·실패 후 평가 중단은 상대측 검증 |
| TEST-04 | 권장, 이번 구현 포함 | P2 Batch Resolve | 입력마다 결과 1개, 순서/중복 유지, 항목별 부분 실패, batch 내 전체 분류 최대 1회 |
| TEST-05 | 권장, 정책 확정 | Snapshot/분류기 변경 | 저장된 Profile은 자동 갱신하지 않음. 요청 Schema 불일치는 409. 변경된 Snapshot은 이후 MISS에 적용 |
| TEST-06 | 권장 | 성능/동시성 | 아래 로컬 임시 저장소 예산 내 처리. P1/P2 동시 요청의 같은 Tool은 동일 Profile/발급 시각/Digest 유지 |

## P2 요청

```http
POST /v1/capability-profiles/batch-resolve
Content-Type: application/json
```

```json
{
  "request_id": "batch-001",
  "tools": [
    {"mcp_server_id": "google_workspace", "tool_name": "search_gmail_messages"},
    {"mcp_server_id": "google_workspace", "tool_name": "unknown_tool"}
  ],
  "profile_schema_versions_supported": ["1.0"]
}
```

- `profile_schema_versions_supported`는 P2에서 최상위 필드다. P1의 `client` 객체와 혼동하지 않는다.
- Tool Identity의 선택 필드 `tool_schema_hash`, `mcp_server_version`은 P1과 동일하게 검증한다.
- `tools`는 1~256개. 중복 입력도 허용하고 입력 순서대로 결과를 반환한다.
- JSON 본문 상한은 기존과 동일한 1 MiB. 123개 원본 Metadata가 아니라 Tool Identity 목록을 보낸다.
- 서버가 모든 Tool을 자동 나열하는 discovery API는 아니다. 전체 조회 시 호출자가 Metadata의 전체 Identity 목록을 넣는다.

## P2 응답과 오류 범위

정상적인 Batch envelope를 처리하면 HTTP 200과 `request_id`, `results`를 반환한다. 개별 Tool의 실패는 해당 항목에만 기록한다. 전체 항목이 실패해도 처리된 Batch의 HTTP 상태는 200이다. HTTP 200만 보고 모든 Profile이 유효하다고 판단하면 안 된다.

각 결과:

| 필드 | 내용 |
|---|---|
| `index` | 0부터 시작하는 입력 위치. 중복 요청도 식별 가능 |
| `tool` | 입력한 Tool Identity 그대로. 잘못된 비객체 입력도 그대로 반환하므로 실패 시 파싱 주의 |
| `request_id` | Batch correlation ID |
| `http_status` | 해당 항목을 단독 요청했을 때에 해당하는 상태 코드 |
| `status` | `PROFILE_FOUND` 또는 오류 코드 |
| 성공 시 `profile`, `integrity`, `source` | P1과 동일. `source`는 `generated` 또는 `repository` |
| 실패 시 `error` | `code`, `message`, `retryable`, 선택적 `cause_code`/`reason_code`. Profile/integrity 없음 |

오류 예:

```json
{
  "index": 1,
  "tool": {"mcp_server_id": "google_workspace", "tool_name": "unknown_tool"},
  "http_status": 404,
  "request_id": "batch-001",
  "status": "PROFILE_NOT_FOUND",
  "error": {"code": "PROFILE_NOT_FOUND", "message": "The requested tool is not present in the metadata snapshot.", "retryable": false}
}
```

Batch 전체 오류는 잘못된 JSON/envelope/개수 400, 지원하지 않는 Profile Schema 422, 본문 과대 413, Content-Type 오류 415 등이다. 이때 전체 요청은 Profile 생성 전에 거부한다.

항목별 오류는 Identity 필수 필드 누락 400, Identity 값 오류 422, 미존재 404, Schema 불일치 409, 만료 410, Repository/Metadata/Classifier 장애 503, 예기치 못한 처리 오류 500이다. 예기치 못한 오류의 내부 예외 내용은 응답으로 노출하지 않는다.

Batch는 전체 원자적 트랜잭션이 아니다. 앞 항목이 저장된 후 뒤 항목이 실패할 수 있으며 정상 항목을 롤백하지 않는다. 실패 항목을 재요청할 수 있다. 이미 저장된 항목은 같은 Profile/Digest를 반환한다. 클라이언트 연결이 끊기거나 Timeout이 나도 서버 작업이 취소되거나 저장이 롤백된다는 보장은 없다.

## 산정·저장·갱신 정책

1. Repository HIT는 저장된 immutable Profile을 그대로 반환한다. Schema/서버 버전 binding과 만료 검사는 P1/P2 모두 동일하다.
2. MISS의 첫 필요 시 전체 Metadata Snapshot을 한 번 읽고, 전체 Corpus 분류를 한 번 수행한다. 같은 Batch의 다른 MISS는 그 결과를 재사용한다. 요청된 Tool만 저장한다.
3. Snapshot 로드/분류 장애도 요청 내 재사용하여 실패 항목마다 같은 분류를 반복하지 않는다. Repository HIT는 이 장애가 있어도 독립적으로 반환 가능하다.
4. 이 재사용은 Batch 요청 범위에 한정한다. 다음 요청의 MISS는 Metadata/Classifier를 새로 읽는다. P1의 기존 동작은 유지한다.
5. 기존 Profile이 있는 상태에서 Metadata/규칙을 바꿔도 기존 Profile을 자동 재분류/덮어쓰기하지 않는다. 새 Schema Hash를 보내면 409이며, Hash를 보내지 않으면 기존 Profile이 반환된다. 따라서 상대측은 실제 Tool의 Schema Hash를 보내야 한다.
6. 고정 Snapshot 테스트에서는 새 버전 시험마다 별도 임시 저장소를 사용한다. 실제 RDS의 삭제/초기화를 테스트 절차에 포함하지 않는다. 운영용 새 버전 발급/과거 버전 조회/폐기는 후속 관리 기능이다.
7. Batch에 기존 HIT와 새 MISS가 섞이면 서로 다른 `metadata_hash`/Classifier Version의 Profile이 포함될 수 있다. Batch 전체가 하나의 Snapshot 버전이라는 보장은 없다. 동일 Snapshot 시험은 비어 있는 임시 저장소로 시작한다.

## 재현 가능한 실행 및 성능 기준

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -B scripts\verify_phase1.py
```

`verify_phase1.py`는 임시 JSON 저장소와 실제 localhost HTTP 서버로 테스트한다. 실제 RDS 접속/데이터 변경, MCP Tool 실행, 메일 발송은 수행하지 않는다. 결과는 `test_artifacts/phase1_contract_report.json`에 저장한다. Core 연동 상태는 `PENDING_PARTNER_VALIDATION`로 분리한다.

초기 로컬 테스트 예산(운영 SLA/RDS latency 보장 아님):

| 측정 | 기본 상한 |
|---|---|
| 123 Tool 최초 P2 분류/저장/반환 | 60초 |
| 123 Tool 저장 후 P2 조회 | 30초 |
| 전체 123 Tool P1 순차 HIT 합계 | 60초 |
| P2 3개 + P1 1개 동시 요청 완료 | 30초 |

측정은 HTTP 요청/응답 JSON 처리를 포함한다. 테스트 fixture 준비 시간은 제외한다. `--cold-budget`, `--warm-budget`, `--p1-total-budget`, `--concurrent-budget`로 환경에 맞게 명시적으로 변경할 수 있다. 현재 요청들은 서비스 잠금으로 직렬 처리하므로 RDS에서 큰 Batch가 P1/readyz 지연에 미치는 영향은 별도 부하 검증 대상이다. 운영 Timeout은 이 로컬 수치가 아니라 실제 DB/네트워크 측정에 맞춰 확정한다.

## 상대 Core 인수 체크리스트

- [ ] P1은 `client.profile_schema_versions_supported`, P2는 최상위 `profile_schema_versions_supported`로 요청한다.
- [ ] Tool 목록은 Adapter/MCP Metadata에서 확보하고 256개 이하로 나눠 P2에 전달한다.
- [ ] `results` 개수·index·Identity를 요청과 대조하고 각 항목의 status를 독립적으로 확인한다.
- [ ] 성공 항목의 Tool Identity, 실제 Schema Hash, 지원 Schema Version, 만료 및 integrity를 검증한 후 캐시에 넣는다.
- [ ] 8축의 value/Evidence/state를 그대로 유지한다. 원본 분류 entry가 필요하면 `profile.core_result`를 사용한다.
- [ ] 미존재/503/만료/409/Timeout/손상 응답을 SAFE나 정상 Evaluation으로 대체하지 않는다. 실패한 Tool의 정상 평가를 시작하지 않는다.
- [ ] Batch의 정상 항목은 보존한다. 실패 항목은 `retryable`과 제한된 재시도 정책에 따라 처리한다.
- [ ] 평가 시 사용한 `profile_id`, `profile_version`, Digest, request_id를 추적 가능하게 보존한다.
- [ ] 현재 `signature_status=NOT_CONFIGURED`는 unsigned 테스트 모드다. SHA-256 일치만으로 발급자 서명이 검증됐다고 기록하지 않는다. 상대 Core의 테스트 허용 정책을 명시한다.
- [ ] 최종 실제 Core 연동 테스트 결과를 별도 기록한다. 이 서버의 테스트 보고서로 대체하지 않는다.
