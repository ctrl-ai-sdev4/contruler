> **Metadata 1.4 안내** — 1.4 identity-scoped 모드를 추가했습니다. `migrations/006_identity_scoped_push.sql`은 별도 적용하고, `--push-config ... --identity-scoped`로 실행합니다. 일반 CLI의 기존 모드는 보존되며 새 1.1 이벤트는 scoped 모드에서만 받습니다. [설정·전환 안내](../docs/Metadata_직원별_분리_v1.4.md)

# CTRL+AI Static Capability Profile Server

Tool Metadata를 받아 분류하고, Capability Profile을 저장해 Guard에 제공한다. Legacy MCP Profile Schema 1.0과 Snapshot/Catalogue Profile Schema 1.1을 지원한다. MCP 123개·Hermes 내장 83개는 개발 fixture의 개수이며 실제 수집 개수는 환경에 따라 달라진다.

## 자동 등록 추가 (2026-11-06)

`docs/push-publishers.example.json`의 `mode: auto`에서는 허용 발행자와 epoch만 설정하면 새 출처를 자동 접수합니다. 소유 등록은 기존 `metadata_push_state` JSONB에 ACK·데이터와 함께 저장하며 추가 migration은 없습니다. 다른 발행자가 동일 출처를 덮어쓰면 409로 거부합니다. 기존 출처별 `push-registrations.example.json`은 수동 모드로 계속 호환됩니다. [v1.3·설정·검증 문서](../docs/README.md).

## 현재 연동 구조

```text
수정된 Hermes → Metadata Module → HTTP Push → Capability Server → PostgreSQL
                                                           ↓
                                                  Guard의 Profile 조회
```

Metadata Module은 같은 상위 폴더의 별도 패키지다. 서버가 Hermes를 실행하거나 Tool을 직접 호출하지 않는다. 전체 구성·Hermes 설정은 [상위 README](../README.md)를 참고한다.

- 실제 서버 기본 저장소는 PostgreSQL이다. `--fixture-repository`를 명시할 때만 JSON 시험 모드를 사용한다.
- Push를 켜려면 `--push-config`와 `CAPABILITY_PUSH_TOKEN`이 필요하다. 자동 모드는 등록 파일의 publisher/epoch와 Hermes 설정이 일치해야 한다. 기존 수동 모드는 Source 등록도 필요하다.
- Snapshot·Catalogue·Profile과 수신 완료 기록을 하나의 DB 트랜잭션으로 저장한다. 중복 응답과 순번 기록도 재시작 뒤 유지한다.
- 연결 해제·정상 빈 목록은 ACTIVE 제공 상태를 해제하고 과거 이력은 보존한다. 동일한 유효 내용으로 재연결하면 기존 Catalogue를 재활성화할 수 있다.
- 기업·직원·기기별 소유 구분과 AWS 배포는 별도 후속 작업이다.

## PostgreSQL + Push 실행

서버 폴더에서 실행한다. 의존성 설치, DB 설정, 필요한 migration 적용과 토큰 설정을 먼저 준비한다.

```powershell
python -m pip install -r requirements.txt
python -B -m capability_server --port 8000 --push-config docs/push-publishers.example.json
```

DB 설정은 서버 폴더의 `.env` 또는 프로세스 환경변수, Push 토큰은 서버 프로세스의 `CAPABILITY_PUSH_TOKEN`으로 공급한다. 서버는 시작 시 DDL을 자동 실행하지 않는다. Secret 실제 값은 저장소에 포함하지 않는다.

`start_push_test.ps1`은 `-ProfileDirectory`와 `-PushConfig`를 받으며 기본적으로 자동 등록 예제를 사용한다. 프로세스 토큰을 우선 사용하고 없으면 지정 프로필 `.env`에서 읽는다. 기본 bind는 `127.0.0.1`이므로 원격 배포 시 listen 주소·HTTPS·네트워크 접근 정책을 별도로 구성해야 한다.

## 요청 모드

| 요청 | 경로 |
|---|---|
| MCP, supported=["1.0"], pin 없음 | 기존 Legacy 조회/생성. 기존 Profile Shape·해시·ID·버전·digest 유지 |
| supported에 "1.1" 포함 | Catalogue 1.1. 1.0도 함께 지원하더라도 1.1 선택 |
| catalogue_id 지정 | 정확히 해당 1.1 Catalogue 사용. 현재 ACTIVE와 비교해 대체하지 않음 |
| Catalogue 조회 실패 | 명시 오류. Legacy 자동 fallback 없음 |

Legacy 1.0의 MISS는 기존 로컬 MCP JSON → 전체 분류 → 요청 Profile 저장 동작을 유지한다. Catalogue 1.1 Runtime은 MISS에서 파일 로드/분류를 하지 않는다. 1.1은 평가 요청 전에 Source 전체를 Push 또는 로컬 importer로 등록한다. built-in은 1.1 전용이며 mcp_server_id=null이다.

## 설치와 DB 없는 테스트

```powershell
python -m pip install -r requirements.txt
python -B -m unittest discover -s tests -v
```

아래 테스트 명령에는 PostgreSQL 연동 테스트도 포함되지만, CAPABILITY_TEST_PG_PORT가 없으면 해당 테스트는 skip이다. localhost 전용 격리 cluster에서 실행하는 방법은 아래 1.1 문서를 참고한다. 공유 RDS는 테스트 대상으로 사용하지 않는다.

## 로컬 JSON으로 Catalogue 등록

```powershell
python -B scripts/import_catalogue.py --metadata google_workspace_tools.json --tool-origin MCP --source-id google_workspace --fixture-repository work/catalogues-1.1.json
python -B scripts/import_catalogue.py --metadata Hermes_v0.22.2_Builtin_Tool_Registry.json --tool-origin HERMES_BUILTIN --source-id hermes --fixture-repository work/catalogues-1.1.json
python -B -m capability_server --port 8000 --fixture-repository work/catalogues-1.1.json --legacy-fixture-repository work/legacy-profiles-1.0.json
```

두 JSON 저장소는 별도 파일이다. format_version=2 Legacy 파일을 Catalogue 저장소로 사용하거나 덮어쓰지 않는다. JSON 저장소는 단일 프로세스 테스트용이다. 여러 등록 프로세스의 동시성은 PostgreSQL이 보장한다. `--legacy-fixture`는 예전 독립 배포 회귀 테스트를 위한 Legacy 전용 옵션이다. 일반 서버에서는 위 요청 버전으로 두 모드를 선택한다.

Hermes 파일은 source-code default registrations 기반 개발/계약 fixture다. 운영 시점 Registry를 대신하는 영구 원본이 아니다. 실제 Hermes 수집/Push는 별도 수신 경로로 구현되어 있다. fixture는 수집 시점의 실제 목록을 대신하지 않는다.

## API

| Method | Route | 역할 |
|---|---|---|
| POST | /v1/tool-metadata/snapshots | Push Tool 목록 접수 (`--push-config` 필요) |
| POST | /v1/tool-metadata/source-status | Push 출처 상태 접수 (`--push-config` 필요) |
| GET | /v1/tool-metadata/state | 인증된 Push 상태 조회 (`--push-config` 필요) |
| POST | /v1/capability-profiles/resolve | 요청 버전에 따른 Legacy 1.0 / Catalogue 1.1 조회 |
| POST | /v1/capability-profiles/batch-resolve | 항목별 결과. 1.1 Batch는 한 Catalogue를 고정 |
| GET | /v1/capability-profiles/catalogues/active | P9, Source별 ACTIVE 1.1 탐색 |
| GET | /v1/capability-profiles/catalogues/{catalogue_id} | P8, complete normalized snapshot + 전체 {profile,integrity} |
| GET | /v1/capability-profiles/{profile_id}/versions/{profile_version} | P3, 정확한 불변 Profile Version |
| GET | /healthz | 프로세스 생존 |
| GET | /readyz | Catalogue 저장소/Metadata Storage/Classifier 준비 상태, 분류 실행 없음 |

P9 예: `?tool_origin=MCP&mcp_server_id=google_workspace` 또는 `?tool_origin=HERMES_BUILTIN&agent_id=hermes`.

P8은 pagination 없이 `{status,catalogue,snapshot,profiles}`를 반환한다. metadata_hash 검증 대상은 snapshot에서 snapshot_schema_version/source/tools만 추출한 Complete Normalized Snapshot이다. snapshot_id, normalizer_version, raw_metadata, 발급/관측 시각은 metadata_hash에서 제외한다. Profile digest는 Profile 객체 전체의 기존 canonical SHA-256이다.

1.1 exact pin은 이전 INACTIVE Catalogue에도 성공한다. FAILED/READY/CLASSIFYING/REVOKED는 평가용으로 반환하지 않는다. Batch 최상위 catalogue_id를 지정하면 모든 항목이 같은 Catalogue를 사용한다. pin 없는 1.1 Batch도 첫 Source의 ACTIVE를 고정하며 다른 Source 항목은 거부한다. 여러 Source는 별도 Batch를 사용한다. 기존 Legacy 1.0 Batch 동작은 유지한다.

```powershell
$active = Invoke-RestMethod 'http://127.0.0.1:8000/v1/capability-profiles/catalogues/active?tool_origin=HERMES_BUILTIN&agent_id=hermes'
$catalogue = Invoke-RestMethod "http://127.0.0.1:8000/v1/capability-profiles/catalogues/$($active.catalogue_id)"
$body = @{
  request_id = 'test-1.1'
  catalogue_id = $active.catalogue_id
  tool = @{ tool_origin='HERMES_BUILTIN'; mcp_server_id=$null; agent_id='hermes'; tool_name='terminal' }
  client = @{ profile_schema_versions_supported=@('1.1') }
} | ConvertTo-Json -Depth 10
Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/v1/capability-profiles/resolve' -ContentType 'application/json; charset=utf-8' -Body $body
```

## PostgreSQL

기존 DB 연결/환경변수 로더를 사용한다. 프로젝트 루트의 명시적 .env와 프로세스 환경변수를 읽으며 비밀번호 값은 로그/repr에 출력하지 않는다. 설정 이름: CAPABILITY_DB_HOST, CAPABILITY_DB_PORT, CAPABILITY_DB_NAME, CAPABILITY_DB_USER, CAPABILITY_DB_PASSWORD, CAPABILITY_DB_SSLMODE. 운영 연결은 SSL require/verify-ca/verify-full만 허용한다.

서버는 DDL/초기화를 실행하지 않는다. 새 배포는 기존 스키마를 먼저 확인한 뒤 미적용 migration 003 → 004 → 005 순으로 검토·적용한다. 이미 적용된 DB에 무작정 재실행하지 않는다. Source는 Push 또는 importer로 등록한다. 원래 Legacy MCP 행은 유지한다. 기존 RDS 점검·적용 기록은 docs/POSTGRES_PUSH.md를 참고하되, 새 환경의 적용 상태를 대신 보장하지는 않는다.

```powershell
# 검토한 DB 설정에서 사용자가 실행. 아래 명령은 자동 실행되지 않는다.
psql -v ON_ERROR_STOP=1 -f migrations/003_preflight_readonly.sql
psql -v ON_ERROR_STOP=1 -f migrations/003_snapshot_catalogues.sql
psql -v ON_ERROR_STOP=1 -f migrations/004_catalogue_1_1_contract.sql
psql -v ON_ERROR_STOP=1 -f migrations/004_verify_readonly.sql
psql -v ON_ERROR_STOP=1 -f migrations/005_postgres_push.sql
```

상세 변경 파일·정확한 해시 입력·DB 적용 안내·테스트 결과는 [Catalogue/Profile Schema 1.1](docs/catalogue-profile-schema-1.1.md)을 참고한다. [이전 v0.3 설명](docs/snapshot-catalogues-v3.md)은 과거 구현 기록이며 현재 1.1 계약을 대체하지 않는다.

## Golden fixture

```powershell
python -B scripts/export_catalogue_fixtures.py --output tests/fixtures/hermes_catalogue_contract.json
```

`tests/fixtures/contracts/catalogues/`에 MCP/Hermes 전체 P8 응답, `mcp/`와 `hermes/`에 원본/정규화/{profile,integrity} 대표 fixture를 생성한다. `legacy/profiles-1.0.json`은 변경 전 Builder에서 고정 시각으로 생성한 회귀 기준이며 exporter가 덮어쓰지 않는다.

기존 통합 점검은 테스트용 MCP 서버와 실제 Hermes 수집 코드·Module·HTTP·PostgreSQL 경로를 대상으로 했다. 외부 업무 MCP 인증·LLM 전체 실행, Guard 전체 통제, 운영 mTLS·전자서명·Key rotation 및 ECS/Terraform 배포 완료를 뜻하지 않는다. 이번 자동 등록 변경은 격리된 localhost PostgreSQL을 포함해 서버 테스트 132개를 실행해 통과했다. 운영 RDS는 변경하지 않았다.


## Push 저장과 검증 문서

`public.metadata_push_state`(migration 005)에 수신 이벤트·순번·완료 응답을 저장한다. 동일 이벤트 재전송은 기존 ACK를 반환하고, 이벤트 충돌·순번 역행은 거부한다. 데이터 저장에 실패하면 ACK도 함께 되돌리며 JSON으로 자동 전환하지 않는다.

현재 수신 기록은 하나의 JSONB 행으로 직렬화하므로 다중 프로세스의 중복 처리를 보호하지만, 대규모 운영에서는 이벤트 테이블 분리와 보관 기간 설계가 필요하다. Module의 로컬 Outbox는 발신 재시도용이며 이 서버 DB와 역할이 다르다.

| 문서 | 내용 |
| --- | --- |
| [API 계약](docs/API_CONTRACT.md) | 요청·응답 계약 |
| [Catalogue/Profile 1.1](docs/catalogue-profile-schema-1.1.md) | 불변 Catalogue·Profile 버전과 조회 규칙 |
| [PostgreSQL Push](docs/POSTGRES_PUSH.md) | DB 저장·동시성·기존 적용 및 검증 기록 |
| [전체 흐름 점검](docs/FULL_PIPELINE_TEST.md) | Hermes → Module → HTTP → PostgreSQL 점검 기록 |

과거 문서에 있는 개인 절대 경로는 현재 저장소 위치로 바꿔 사용한다. 기존 테스트 통과 수는 해당 시점의 기록이며 이번 문서 변경으로 재검증한 수치가 아니다.
