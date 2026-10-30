# CTRL+AI Static Capability Profile Server

한 서버에서 검증된 Legacy MCP Profile Schema 1.0과 Snapshot/Catalogue Profile Schema 1.1을 명시적으로 선택한다. MCP 123개와 Hermes built-in 개발 fixture 83개를 지원하며, 기존 분류기와 8축 Evidence 계산은 유지한다.

## 요청 모드

| 요청 | 경로 |
|---|---|
| MCP, supported=["1.0"], pin 없음 | 기존 Legacy 조회/생성. 기존 Profile Shape·해시·ID·버전·digest 유지 |
| supported에 "1.1" 포함 | Catalogue 1.1. 1.0도 함께 지원하더라도 1.1 선택 |
| catalogue_id 지정 | 정확히 해당 1.1 Catalogue 사용. 현재 ACTIVE와 비교해 대체하지 않음 |
| Catalogue 조회 실패 | 명시 오류. Legacy 자동 fallback 없음 |

Legacy 1.0의 MISS는 기존 로컬 MCP JSON → 전체 분류 → 요청 Profile 저장 동작을 유지한다. Catalogue 1.1 Runtime은 MISS에서 파일 로드/분류를 하지 않는다. 1.1은 사전에 Source 전체를 로컬 importer로 등록한다. built-in은 1.1 전용이며 mcp_server_id=null이다.

## 설치와 DB 없는 테스트

```powershell
python -m pip install -r requirements.txt
python -B -m unittest discover -s tests -v
```

실제 PostgreSQL 테스트는 CAPABILITY_TEST_PG_PORT가 없으면 skip이다. localhost 전용 격리 cluster에서 실행하는 방법은 아래 1.1 문서를 참고한다. 공유 RDS는 테스트 대상으로 사용하지 않는다.

## 로컬 JSON으로 Catalogue 등록

```powershell
python -B scripts/import_catalogue.py --metadata google_workspace_tools.json --tool-origin MCP --source-id google_workspace --fixture-repository work/catalogues-1.1.json
python -B scripts/import_catalogue.py --metadata Hermes_v0.22.2_Builtin_Tool_Registry.json --tool-origin HERMES_BUILTIN --source-id hermes --fixture-repository work/catalogues-1.1.json
python -B -m capability_server --port 8000 --fixture-repository work/catalogues-1.1.json --legacy-fixture-repository work/legacy-profiles-1.0.json
```

두 JSON 저장소는 별도 파일이다. format_version=2 Legacy 파일을 Catalogue 저장소로 사용하거나 덮어쓰지 않는다. JSON 저장소는 단일 프로세스 테스트용이다. 여러 등록 프로세스의 동시성은 PostgreSQL이 보장한다. `--legacy-fixture`는 예전 독립 배포 회귀 테스트를 위한 Legacy 전용 옵션이다. 일반 서버에서는 위 요청 버전으로 두 모드를 선택한다.

Hermes 파일은 source-code default registrations 기반 개발/계약 fixture다. 운영 시점 Registry를 대신하는 영구 원본이 아니다. 실제 Hermes 수집/Push는 이번 범위 밖이다.

## API

| Method | Route | 역할 |
|---|---|---|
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

서버는 DDL/초기화를 실행하지 않는다. 사용자 검토 후 migration 003(미적용 시) → 004 순으로 수동 적용하고 두 Source를 import한다. 원래 Legacy MCP 행은 그대로 조회 가능하다. 실제 RDS DDL/constraint는 직접 확인하지 않았으므로 preflight SQL과 비교해야 한다.

```powershell
# 검토한 DB 설정에서 사용자가 실행. 아래 명령은 자동 실행되지 않는다.
psql -v ON_ERROR_STOP=1 -f migrations/003_preflight_readonly.sql
psql -v ON_ERROR_STOP=1 -f migrations/003_snapshot_catalogues.sql
psql -v ON_ERROR_STOP=1 -f migrations/004_catalogue_1_1_contract.sql
psql -v ON_ERROR_STOP=1 -f migrations/004_verify_readonly.sql
```

상세 변경 파일·정확한 해시 입력·DB 적용 안내·테스트 결과는 [Catalogue/Profile Schema 1.1](docs/catalogue-profile-schema-1.1.md)을 참고한다. [이전 v0.3 설명](docs/snapshot-catalogues-v3.md)은 과거 구현 기록이며 현재 1.1 계약을 대체하지 않는다.

## Golden fixture

```powershell
python -B scripts/export_catalogue_fixtures.py --output tests/fixtures/hermes_catalogue_contract.json
```

`tests/fixtures/contracts/catalogues/`에 MCP/Hermes 전체 P8 응답, `mcp/`와 `hermes/`에 원본/정규화/{profile,integrity} 대표 fixture를 생성한다. `legacy/profiles-1.0.json`은 변경 전 Builder에서 고정 시각으로 생성한 회귀 기준이며 exporter가 덮어쓰지 않는다.

P7/P10 실제 Hermes 연결, 운영 인증/mTLS, 전자서명/Key rotation, ARSF 내부 구현, ECS/Terraform, 실제 RDS migration은 이번 범위 밖이다.
