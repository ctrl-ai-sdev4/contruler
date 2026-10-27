> 과거 v0.3 구현 기록입니다. 현재 계약과 해시/Pin/버전 규칙은 [Schema 1.1](catalogue-profile-schema-1.1.md)을 따릅니다.

# Static Capability Snapshot/Catalogue 구현 안내

이번 변경은 로컬에 이미 있는 JSON을 등록하는 범위다. Hermes 수집/Push, P7, P10, 인증, 서명, 배포는 구현하지 않았다.

설계 근거:
- [API v0.2](https://app.notion.com/p/02b28143a1268383bed68121534baab6)
- [DB v0.3](https://app.notion.com/p/67028143a12683deaef7016dfd489d8b)

두 문서는 2026-10-27에 확인했다. DB 문서는 실제 테이블이 하나였던 시점을 설명하지만, 요청에서는 세 테이블이 이미 있다고 명시했다. 따라서 migration은 Snapshot/Catalogue 테이블의 존재와 부재를 모두 허용하며 기존 데이터를 보존한다. 실제 공유 RDS의 현재 DDL은 이번 작업에서 조회하지 않았다. 적용 전 `migrations/003_preflight_readonly.sql` 결과와 migration을 비교해야 한다. 테스트는 별도 localhost PostgreSQL 17에서 수행한다.

## 기존 코드 분석과 재사용

기존 service는 전체 corpus를 분류하되 요청된 Tool 하나만 저장했고, DB HIT에서 기존 불변 기록을 반환했다. Identity/DB lookup은 MCP server와 tool 이름만 사용했다. metadata loader는 MCP 형식을 읽고, PostgreSQL adapter는 origin/agent/catalogue 필드가 있으면 무손실 변환을 보장할 수 없어 거부했다.

분류기 알고리즘, config, 8축과 belief/evidence, Profile digest 함수, DB 설정 및 dotenv loader는 그대로 사용한다. built-in은 schema.name/description/parameters를 name/description/inputSchema로 변환한 뒤 동일 classify_corpus를 호출한다. core_result의 `server`는 분류기 내부의 일반 Source 문맥으로 agent_id를 사용한다. DB/API의 mcp_server_id로 전용하지 않는다.

기존 fixture 기반 회귀 테스트는 Settings(catalogue_mode=False) 및 숨겨진 `--legacy-fixture`로 원래 동작을 명시적으로 검증한다. 운영 기본값은 catalogue_mode=True이다. 기존 테스트의 단건 MISS/저장 개수/발급값 기대는 유지했다. 새 경로의 테스트는 실제 123개 MCP corpus와 83개 Hermes corpus를 별도로 검증한다.

## 변경 파일

- capability_server/models.py: ToolOrigin, agent Identity, origin별 필드 검증, 선택적 snapshot_id/catalogue_id 요청 binding. tool_origin 없는 기존 요청은 MCP로 해석.
- capability_server/metadata_normalizer.py: 엄격 JSON 로드, 중복 이름/충돌 버전/잘못된 Schema 거부, raw 보존, Source 버전 정규화, canonical snapshot/hash.
- capability_server/catalogue.py: 전체 classify_corpus, 결과 개수/이름/Source/Schema/hash/classifier binding 검증, Catalogue 상태 및 로컬 importer.
- capability_server/profiles.py: 기존 envelope/8축/digest 재사용, Snapshot/Catalogue binding, built-in ID, agent version 검증.
- capability_server/postgres_repository.py: 기존 MCP 행 변환을 유지하면서 새 origin/agent/snapshot/catalogue 필드를 무손실 round-trip.
- capability_server/catalogue_repository.py: 별도 format_version=3 JSON fixture 저장소, 파일 전체 atomic replace, 이전 버전 보존.
- capability_server/postgres_catalogue_repository.py: Snapshot/Catalogue/Profile 단일 transaction, Source advisory lock, 실제 저장 행 재검증 후 ACTIVE, idempotency 및 역사 조회.
- capability_server/catalogue_service.py: ACTIVE Catalogue 전용 resolve, 단일 batch에서 Source별 Catalogue 고정, 특정 binding 검증, Catalogue/Version 조회. Runtime 분류 없음.
- capability_server/service.py, settings.py, __main__.py: 운영 기본값을 Catalogue service로 전환. 기존 fixture 검증 경로 유지.
- capability_server/api.py: P8/P9/P3 GET 및 기존 P1/P2 유지. P7/P10 POST 미제공.
- capability_server/errors.py: INVALID_METADATA, METADATA_REQUIRED, CATALOGUE_NOT_FOUND, SNAPSHOT_MISMATCH 추가. DB 장애는 기존 503/REPOSITORY_ERROR 유지.
- scripts/import_catalogue.py: 로컬 JSON 전체 등록 CLI.
- scripts/export_catalogue_fixtures.py: 전체 83개 corpus를 사용해 공동 fixture 생성.
- scripts/verify_standalone.py: 기존 독립 배포 검증에서 legacy fixture 모드를 명시.
- tests/test_server.py: 기존 MCP 테스트에 legacy fixture 모드 명시. 기존 기대값 유지.
- tests/test_catalogues.py: 정규화/hash/identity/전체 분류/원자성/버전/기존 123개 결과 비교/공동 fixture.
- tests/test_catalogue_http.py: 실제 loopback HTTP에서 MCP/built-in/P8/P9/P3/batch/binding/오류 검증.
- tests/test_postgres_catalogues.py: opt-in localhost 전용 실제 PostgreSQL transaction/누락 검출/동시성/기존 행 보존 검증.
- tests/fixtures/hermes_catalogue_contract.json: terminal, web_search, annotate_preview의 원본→정규화→8축 Profile→저장 행→resolve 공동 fixture와 완전한 전체 Metadata.
- migrations/003_snapshot_catalogues.sql: 비파괴, 재실행 가능한 migration.
- migrations/003_preflight_readonly.sql: 현재 DDL/constraint/index 확인용 읽기 전용 SQL.

## 실행 흐름

JSON → Normalize → Canonical Snapshot/Hash → classify_corpus(전체) → 전체 Profile 검증 → BEGIN → Snapshot → Catalogue READY → 전체 Profile INSERT → 저장 행 count/identity/hash/classifier 재검증 → 이전 ACTIVE를 READY로 보존 → 새 ACTIVE → COMMIT → Runtime Resolve.

실패하면 transaction 전체 ROLLBACK. 로컬 importer 등록 전에 resolve를 호출하면 METADATA_REQUIRED가 반환된다. resolve는 로컬 파일을 다시 읽거나 누락 Tool을 분류하지 않는다.

```powershell
python -m pip install -r requirements.txt
# 공유 RDS 적용은 별도 검토 후 수동 실행. 서버는 migration/초기화를 자동 실행하지 않는다.
# psql ... -v ON_ERROR_STOP=1 -f migrations/003_snapshot_catalogues.sql
python -B scripts/import_catalogue.py --metadata google_workspace_tools.json --tool-origin MCP --source-id google_workspace
python -B scripts/import_catalogue.py --metadata Hermes_v0.22.2_Builtin_Tool_Registry.json --tool-origin HERMES_BUILTIN --source-id hermes
python -B -m capability_server --host 127.0.0.1 --port 8000
```

MCP 버전을 신뢰 가능한 Source에서 확보했을 때만 --source-version을 사용한다. 미확보 시 NULL. Hermes는 source.version의 맨 앞 v 하나를 제거하여 agent_version으로 쓴다. 명시 버전과 JSON 버전이 충돌하면 거부한다.

DB 없이 확인하려면 두 import 명령과 서버 명령 모두 동일한 새 `--fixture-repository work/catalogues.json` 경로를 지정한다. 기존 format_version=2 Profile JSON을 덮어쓰지 않는다. JSON 저장소는 단일 프로세스 테스트용이다. 여러 프로세스의 동시 등록은 PostgreSQL을 사용한다.

## Identity, Version, Hash 계약

MCP 논리키는 (MCP, mcp_server_id, tool_name), built-in은 (HERMES_BUILTIN, agent_id, tool_name)이다. MCP의 기존 cap-hash([server,name]) ID는 유지한다. built-in ID는 cap-hash([HERMES_BUILTIN,agent_id,name])로 분리한다. 모든 built-in의 mcp_server_id는 null이다. Hermes 버전은 agent_id에 섞지 않는다.

metadata_hash의 정확한 객체 범위는 P8 응답의 `metadata` 전체다:

```json
{"source": {}, "tools": [], "raw_metadata": {}}
```

source는 정규화된 origin/Source ID/Source version이고, tools는 name 오름차순(Unicode code point)으로 정렬한 분류 입력이다. raw_metadata는 입력 JSON 전체이며 원래 배열 순서를 보존한다. 따라서 **원본 tools 배열 순서의 변경도 snapshot 변경**으로 취급한다. 객체 키 순서와 공백은 해시에 영향을 주지 않는다. 없는 description/Schema/annotation은 삽입하지 않는다. 제공된 null description/Schema는 잘못된 Metadata로 거부한다. Source의 미확보 MCP version과 built-in mcp_server_id는 명시 null이다. MCP의 기존 scope/annotation/extension 증거는 보존한다. built-in handler/toolset/requires_env 같은 실행 등록 정보는 raw_metadata에 보존하고 분류 근거로 임의 변환하지 않는다.

```python
json.dumps(data, ensure_ascii=False, sort_keys=True,
           separators=(',', ':'), allow_nan=False).encode('utf-8')
```

위 바이트의 SHA-256에 sha256: 접두사를 붙인다. 외부 제공 hash는 신뢰하지 않는다.

tool_schema_hash는 기존 함수 그대로 `{inputSchema: 입력 Schema 또는 null, outputSchema: 출력 Schema 또는 null}` 객체를 해시한다. Schema hash에 description/name/annotation은 포함되지 않는다. 이 정보의 변경은 metadata_hash로 구분한다.

기존 legacy fixture 경로의 metadata_hash=digest(corpus) 계산은 유지된다. **새 Catalogue 경로의 해시 범위는 다르므로 ARSF는 P8의 metadata 전체를 해시해야 한다.** 단순 Tool 배열만 해시한 기존 캐시를 새 Catalogue 검증에 혼용하지 않는다.

Catalogue ID/version은 Source + metadata_hash + classifier name/version + Profile schema version에서 결정한다. Classifier version에는 bundled Python/config fingerprint가 이미 포함된다. Profile version에는 기존 content binding 외 snapshot_id/catalogue_id를 포함한다. Profile digest는 기존대로 Profile 전체를 해시하며 issued_at도 포함한다. 동일 등록은 기존 Catalogue/발급시각/digest를 반환한다. 과거 Catalogue를 재전송해도 자동 재활성화하지 않는다. 분류는 transaction 밖에서 다시 수행할 수 있으나 중복 저장은 하지 않는다.

새 Metadata/Source version/classifier/config/Profile schema는 새 Catalogue/Profile version을 만든다. 기존 Profile/Metadata는 수정하지 않는다. 이전 Catalogue는 READY(검증 완료된 비활성 기록)로 보존한다. ACTIVE만 Runtime 대상이다. 삭제된 Tool은 최신 ACTIVE에서 404이며 과거 P3/P8에는 남는다. 연결 해제 신호는 이번 범위에 없으며 JSON 부재나 실패를 삭제로 해석하지 않는다. expires_at은 현재 null, 저장된 만료값이 있으면 410이며 자동 재분류하지 않는다.

## API 예시

기존 MCP 요청을 그대로 받는다:

```json
{"request_id":"mcp-1","tool":{"mcp_server_id":"google_workspace","tool_name":"send_gmail_message"},"client":{"profile_schema_versions_supported":["1.0"]}}
```

built-in:

```json
{"request_id":"builtin-1","tool":{"tool_origin":"HERMES_BUILTIN","mcp_server_id":null,"agent_id":"hermes","agent_version":"0.22.2","tool_name":"terminal"},"client":{"profile_schema_versions_supported":["1.0"]}}
```

1. GET /v1/capability-profiles/catalogues/active?tool_origin=HERMES_BUILTIN&agent_id=hermes
2. GET /v1/capability-profiles/catalogues/{catalogue_id}: raw/normalized Metadata 전체, 모든 Profile, snapshot/catalogue/version/hash/count 반환.
3. ARSF가 metadata_hash, Profile digest, 전체 count/identity/classifier binding을 검증한다.
4. POST resolve 최상위 snapshot_id/catalogue_id를 선택적으로 지정해 최신 ACTIVE와 정확히 일치하도록 요구할 수 있다. 다른 버전이면 409 SNAPSHOT_MISMATCH. 처리 중 새 ACTIVE가 생겨도 반환값은 조회한 한 Catalogue 전체에 묶인다.
5. 과거 정확한 기록은 GET /v1/capability-profiles/{profile_id}/versions/{profile_version} 또는 P8을 사용한다. 과거 기록을 Runtime의 현재값으로 선택하지 않는다.

성공 응답은 기존 request_id/status/source/profile/integrity 외 catalogue_id/snapshot_id를 포함한다. profile 자체에도 snapshot_id/catalogue_id가 있어 digest로 binding된다. 구체적인 실제 8축/저장 행/요청/응답은 공동 fixture를 참고한다.

| 상황 | HTTP / 코드 |
|---|---|
| Source에 ACTIVE Catalogue 없음 | 428 METADATA_REQUIRED, cause_code=METADATA_NOT_AVAILABLE |
| 현재 Catalogue에 Tool 없음 | 404 PROFILE_NOT_FOUND |
| Catalogue ID 없음 | 404 CATALOGUE_NOT_FOUND |
| 요청 snapshot/catalogue 불일치 | 409 SNAPSHOT_MISMATCH |
| 요청 Tool Schema 불일치 | 409 SCHEMA_MISMATCH |
| Identity 형식/Origin 혼합 오류 | 422 INVALID_TOOL_IDENTITY |
| 로컬 Metadata 검증 실패 | 422 INVALID_METADATA (CLI는 실패, 저장 없음) |
| Profile 만료 | 410 PROFILE_EXPIRED |
| PostgreSQL 장애 | 503 PROFILE_SERVICE_UNAVAILABLE, cause_code=REPOSITORY_ERROR |

DB_ERROR/VALIDATION_ERROR는 위 기존 오류 envelope의 cause/code로 구분하며 새 성공값이나 SAFE로 바꾸지 않는다. 최초 등록 중에는 commit 전까지 428, 기존 Catalogue 교체 중에는 이전 ACTIVE를 반환한다. 부분 CLASSIFYING 자료는 공개하지 않는다. 현재 로컬 동기 importer이므로 별도 등록 작업 상태 API는 없다.

ARSF 캐시의 운영 TTL/변경 알림은 이번 범위에서 구현하지 않는다. 현재 최신 버전이 필요한 평가마다 P9를 확인하고 Catalogue ID가 바뀌면 P8을 다시 읽는 방식으로 구버전 혼용을 막을 수 있다. TTL만으로 즉시 변경 탐지를 보장하지는 않는다. 정확한 전체 snapshot을 보유하기 전 Runtime 평가를 시작하지 않는다.

## DB 변경과 적용/복귀

metadata_snapshots: 원본 JSONB, 새 normalized_metadata JSONB와 Origin/Source/version/hash. capability_catalogues: catalogue_version, source_key, tool_count/profile_count 추가. Profile: tool_origin, agent_id/version, snapshot_id, catalogue_id 추가 및 mcp_server_id NULL 허용. 기존 MCP 행의 NULL tool_origin만 MCP로 보완한다. 기존 Profile/발급값/ID/버전은 그대로 남는다. 수동 생성된 과거 Catalogue의 빈 version/count는 임의 추정하지 않는다.

Index: origin+MCP+tool, origin+agent+tool, catalogue_id, Catalogue 내 origin-aware Tool 고유 키, Source별 ACTIVE 고유 키(source_key가 있는 새 기록). 기존 Schema hash/PK/index는 유지한다. PK(profile_id,profile_version)도 유지한다. FK와 NOT VALID check는 기존 행을 지우지 않고 새 쓰기에 적용된다. 새 ACTIVE는 version/source_key/count 완전성을 요구한다. 실제 행의 identity/hash/classifier 전체 검증은 활성화 전 transaction에서 수행한다.

적용 순서: preflight 읽기 전용 확인 → DDL/기존 constraint 검토 및 backup → SQL 수동 적용 → 새 앱 배포 → 두 Source 로컬 import → P8/P9/resolve 검증. SQL은 두 번 적용해도 성공함을 격리 DB에서 확인한다. 실제 RDS의 타입/constraint가 다르면 사전 조정이 필요하다. Runtime은 DDL을 수행하지 않는다.

복귀: importer를 중지하고 v3를 이해하는 직전 앱으로 복귀한다. additive DB 컬럼/기록은 남긴다. v3 기록이 발급된 DB에 v0.2 단건 전용 바이너리를 바로 연결하는 복귀는 지원하지 않는다. 그 바이너리는 binding 컬럼을 읽지 못한다. 기존 MCP 클라이언트 요청은 새 앱에서도 지원하므로 client rollback 때문에 DB를 되돌릴 필요는 없다. 과거 Catalogue 재활성화 운영 명령과 destructive down migration은 제공하지 않는다.

## 공동 fixture / 검증

```powershell
python -B scripts/export_catalogue_fixtures.py --output tests/fixtures/hermes_catalogue_contract.json
python -B -m unittest discover -s tests -v
```

공동 fixture의 실제 core_result와 evidence를 손대지 않았다. 기존 분류기의 DEFAULT/ASSUMED, DEFERRED, NO_EVIDENCE도 그대로 남는다. 값이 없는 축에 임의 확정값을 넣지 않는다. 전체 corpus suppression/namespace 추론은 계속 전체 Source 단위다. fixture의 Registry는 첨부 파일의 source-code default registrations이며 실제 실행 환경의 가용 Registry를 나타내지 않는다.

실제 PostgreSQL 검증은 별도 localhost 테스트 cluster(user=capability_test)를 시작한 후 CAPABILITY_TEST_PG_PORT를 지정해 실행한다. 테스트는 .env를 읽지 않으며 test마다 임의 이름의 새 DB만 생성한다. 공유 RDS에는 적용하지 않는다. 포트를 지정하지 않으면 DB integration test 6개는 skip이다.

## 남은 TODO

P7 Metadata Supply HTTP, P10 Source status, Hermes runtime Registry/MCP Client/전송 모듈, 운영 Service Authentication/TLS termination, Profile Signature/Key rotation, 캐시 변경 알림/운영 freshness 정책, 명시적 Catalogue revoke/reactivate 운영 기능, AWS ECS/Terraform. 이 안내는 API v0.2 전체 운영 완료 선언이 아니다.


## 최종 실행 결과 (2026-10-27)

작업 루트: C:\Users\ehguq\OneDrive\바탕 화면\CTRL+AI-Github\contruler\profile-management\Static Capability Server

```powershell
# localhost의 격리 PostgreSQL cluster를 실행한 상태에서
$env:CAPABILITY_TEST_PG_PORT = '55473'
python -B -m unittest discover -s tests -v
```

통과 100 / 실패 0 / 오류 0 / skip 0 (53.331초).
기존 회귀 테스트 72개, 새 Snapshot/Catalogue 단위 테스트 17개, 새 HTTP 테스트 5개, 실제 PostgreSQL 테스트 6개다. 실제 DB 테스트는 test마다 별도 Database를 생성하며 기존 MCP 행 보존, 수동 생성된 세 테이블에서의 migration 재실행, 전체 저장, NULL built-in Identity, 중간 오류 rollback, 조용한 행 누락 검출, 동일 Source 동시 등록, 이전 기록과 최신 ACTIVE 선택을 검증했다.

테스트 로그: test_artifacts/v3-unittest-postgres.log. 분류기 SOURCE_MANIFEST의 모든 파일 hash가 유지됨을 기존 테스트로 검증했다. MCP 123개 전체 결과를 원래 입력 corpus의 분류 결과와 대조했고, 기존 고정 fixture 3개도 일치한다.

테스트 의존성은 이번 작업의 Documents/Codex 작업 폴더에 설치해 PYTHONPATH로 사용했다. 실제 배포 환경에서는 requirements.txt를 설치하면 된다. 테스트 완료 후 격리 PostgreSQL process를 종료했다. 공유 RDS에 migration이나 테스트 데이터를 적용하지 않았고 현재 실제 DDL도 조회하지 않았다. 따라서 RDS 적용 전 preflight 결과와 기존 타입/constraint 검토는 남아 있다.
