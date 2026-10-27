# Catalogue / Profile Schema 1.1 구현 결과

작업 루트: `C:\Users\ehguq\OneDrive\바탕 화면\CTRL+AI-Github\contruler\profile-management\Static Capability Server`

현재 Git HEAD: `dohyup-dev` (`.git/HEAD` 읽기로 확인). Git status는 parent 디렉터리 chdir 권한 제한으로 확인하지 못했다. Branch 전환/reset/commit은 하지 않았고, 수정 직전에 저장한 코드 baseline과 실제 파일을 비교했다.

```text
Actual RDS migration applied: NO
RDS schema verified directly by Codex: NO
```

실제 RDS 연결/SQL/credential 탐색은 하지 않았다. DB 정보는 사용자가 제공한 참고 상태로 취급했다. 모든 실제 SQL 검증은 localhost:55473의 격리 PostgreSQL 17에서 수행했고 종료 후 서버를 중지했다.

## A. 수정 전 분석과 적용 기준

기존 구조에는 Local Metadata Loader/Normalizer, Origin-aware Identity, full classify_corpus, Snapshot/Catalogue/Profile 단일 transaction, 저장 후 binding 재검증, P8/P9/P3, digest 보존이 이미 있었다. 분류기 핵심/8축 Evidence/config fingerprint/Canonical Helper/DB 연결/환경변수 로더는 재사용했다.

불일치: Catalogue도 Profile Schema 1.0을 사용했고 metadata_hash에 raw JSON이 들어갔다. normalized_metadata는 tools 배열로만 저장됐다. normalizer_version/snapshot_schema_version이 없었고, catalogue_id를 현재 ACTIVE와 비교해 과거 pin을 거부했다. Batch 최상위 pin도 없었다. Legacy가 fixture 전용 설정으로 떨어져 있어 운영 기본 서비스에서 기존 1.0 요청을 명시적으로 선택할 수 없었다. P8/P9에 1.1의 snapshot/version/integrity 필드가 부족했다.

우선순위는 첨부 최종 1.1 요청 → 추가 협의 → API v0.2 → DB v0.3 → 구현으로 적용했다. 두 Notion 문서는 연결 계정에서 읽었다. 지정된 `ARSF_Static_Profile_Server_Collaboration_History_2026-10-27.md`는 현재 작업 트리에서 찾지 못했다. 따라서 별도 협의 내용을 추정하지 않고 첨부 요청의 명시된 최종 계약을 따랐다.

참고: [API v0.2](https://app.notion.com/p/02b28143a1268383bed68121534baab6), [DB v0.3](https://app.notion.com/p/67028143a12683deaef7016dfd489d8b).

## B. 변경 파일

아래 경로는 위 작업 루트 기준이다.

- `capability_server/profiles.py`
  - 이유: Legacy와 Catalogue가 같은 Schema 1.0을 사용하던 문제.
  - 변경: LEGACY_PROFILE_SCHEMA_VERSION=1.0, CATALOGUE_PROFILE_SCHEMA_VERSION=1.1. 기존 PROFILE_SCHEMA_VERSION alias/build_record 계산은 유지. Catalogue Builder에 1.1/binding/integrity null 필드 적용, 1.1 검증 필수화.
- `capability_server/metadata_normalizer.py`
  - 이유: raw JSON까지 해시하고 version 메타데이터가 없었음.
  - 변경: Complete Normalized Snapshot을 별도 필드로 생성, 두 version 기본값 1.0, hash에서 raw/normalizer version 제외, tools 정렬 및 raw 손실 없는 보존 유지.
- `capability_server/catalogue.py`
  - 이유: 1.1 Catalogue 생성/검증/idempotency와 lifecycle 보완.
  - 변경: normalized snapshot 기반 전체 분류/검증, normalizer version을 Catalogue idempotency에 포함, INACTIVE 상태 추가. 전체 성공 또는 전체 실패 유지.
- `capability_server/models.py`
  - 이유: Batch에 exact pin 전달 불가.
  - 변경: Batch 최상위 catalogue_id/snapshot_id 선택 필드 및 검증. 기존 Legacy request envelope 유지.
- `capability_server/catalogue_service.py`
  - 이유: 현재 ACTIVE 비교 방식의 잘못된 pin 및 1.0 운영 호환 미비.
  - 변경: 명시 버전 선택, exact get_catalogue, INACTIVE pin 허용, 실패 시 fallback 금지, Batch 전체 동일 Catalogue, P8/P9 1.1 응답, 상태/검증 오류 분리.
- `capability_server/service.py`
  - 이유: 두 모드를 동일 서버에서 제공하고 Batch 공통 처리를 재사용.
  - 변경: Legacy service를 Catalogue service에 연결, 기존 batch item 처리를 공통 helper로 추출, pin 전달. Legacy 생성/분류 알고리즘은 유지.
- `capability_server/settings.py`, `capability_server/__main__.py`
  - 이유: Legacy/Catalogue JSON 파일이 섞이지 않도록 분리.
  - 변경: 별도 legacy_repository_path와 CLI 옵션. 기본 Catalogue JSON 경로를 data/capability_catalogues.json으로 변경하고 Legacy는 기존 data/static_capability_profiles.json 유지. fixture 파일 alias 거부.
- `capability_server/postgres_repository.py`
  - 이유: 1.1 integrity mapping 및 신규 Catalogue 행이 Legacy 최신 조회에 섞이는 문제.
  - 변경: 1.1 key_id/signature null 필드 round-trip, 저장된 integrity_digest 반환. Legacy lookup은 schema=1.0 및 catalogue_id 미연결 행만 선택. to_jsonb(p) 조건으로 catalogue 컬럼이 없는 이전 테이블에서도 기존 Legacy 조회를 지원.
- `capability_server/postgres_catalogue_repository.py`
  - 이유: normalized full object/version 저장 및 1.1 조회/검증.
  - 변경: Snapshot JSONB 전체와 두 version 저장/복원, profile row/digest validation, 새 ACTIVE 성공 시 이전 INACTIVE, deterministic Python Tool name 정렬. DB 장애와 content validation 구분. 단일 transaction/Source lock/실제 row 재검증 유지.
- `capability_server/catalogue_repository.py`
  - 이유: JSON fixture도 같은 1.1 lifecycle/조회 semantics 필요.
  - 변경: 1.1 ACTIVE 선택, 이전 INACTIVE 보존, failed/revoked 상태를 정상 Catalogue로 검증/노출하지 않도록 구분, 기존 atomic replace 유지.
- `capability_server/errors.py`
  - 이유: Catalogue 상태/Tool 없음/저장소 장애/검증 실패 구분.
  - 변경: CATALOGUE_NOT_READY, CATALOGUE_REVOKED, TOOL_NOT_FOUND, PROFILE_STORE_UNAVAILABLE, VALIDATION_ERROR. 기존 Legacy envelope/code는 유지.
- `scripts/export_catalogue_fixtures.py`
  - 이유: ARSF 독립 소비 검증용 실제 1.1 Golden fixture.
  - 변경: 기존 3개 Hermes 예시 갱신, MCP/Hermes complete P8와 대표 raw/normalized/{profile,integrity} 생성. 전체 123/83 Tool을 실제 분류하며 값 수동 작성 없음.
- `tests/test_catalogues.py`, `tests/test_catalogue_http.py`
  - 이유: 이전 prototype Catalogue 계약을 최종 1.1에 맞게 검증.
  - 변경: Schema 1.1, normalized hash, INACTIVE, 새 P8 shape, 같은 서버 Legacy 요청, Batch Source 혼합 거부. 이전 MCP 분류 결과 비교 유지.
- `tests/test_postgres_catalogues.py`
  - 이유: migration 004, Legacy/1.1 공존, DB digest 및 pin 실검증.
  - 변경: 두 migration 반복 실행, nullable 신규 컬럼, full JSONB, 저장 digest 일치, 기존 1.0 HIT, INACTIVE/REVOKED pin, 부분 실패/누락/동시성 검증.
- `tests/test_schema11_contract.py`
  - 이유: 최종 계약의 독립적 회귀 기준.
  - 변경: 14개 테스트. Raw/배열 순서 불변 hash, version별 영향, exact/Batch pin, no fallback, 모든 Golden Profile의 ID/version/digest 재계산, 변경 전 1.0 출력 완전 일치.
- `tests/fixtures/hermes_catalogue_contract.json`, `tests/fixtures/contracts/`
  - 이유: ARSF 공동 소비 fixture.
  - 변경: 실제 Builder 1.1 출력 및 full snapshot. Legacy 1.0 Golden은 수정 전 코드 baseline에서 고정 발급 시각으로 생성해 별도 보존.
- `migrations/004_catalogue_1_1_contract.sql`, `migrations/004_verify_readonly.sql`
  - 이유: 실제 사용자가 검토/적용할 재현 가능한 DB 변경과 확인.
  - 변경: nullable normalized_metadata/normalizer_version/snapshot_schema_version/catalogue_version 보장. 기존 데이터 rewrite 없음.
- `README.md`, `docs/catalogue-profile-schema-1.1.md`, `docs/snapshot-catalogues-v3.md`
  - 이유: Legacy MISS와 Catalogue MISS 설명이 섞여 있던 문서 정리.
  - 변경: 모드별 동작·CLI·API·migration·테스트를 명확히 구분. v0.3 설명은 과거 기록으로 표시.

`api.py`의 기존 route dispatcher, `metadata.py`, `repository.py`, `classifier.py`, bundled Static Classifier, DB 설정/환경변수 loader, migration 003의 기존 SQL과 72개 Legacy 회귀 테스트 기대값은 변경하지 않았다.

## C. Schema 및 명시적 Mode 선택

| 경로 | Schema | 선택 |
|---|---|---|
| Legacy MCP | 1.0 | supported=[1.0], catalogue/snapshot pin 없음 |
| Catalogue MCP | 1.1 | supported에 1.1 포함 |
| Hermes built-in | 1.1 | supported에 1.1 포함 |
| Exact Catalogue | 1.1 | catalogue_id 지정 및 supported에 1.1 포함 |

둘 다 지원하면 1.1을 선택한다. 1.1 실패 후 1.0 fallback은 없다. 운영 rollback은 client 전체 mode를 명시적으로 1.0으로 전환한다. 기존 1.0 Row/발급시각/metadata hash/Profile ID/version/digest는 수정하지 않는다. Legacy HIT는 Catalogue가 활성화돼도 원래 행을 반환한다.

Legacy envelope는 기존 request_id/tool/client 그대로이며 1.1 pin만 선택적으로 추가됐다. 1.0 Legacy Builder 및 1.0 integrity의 기존 세 필드는 유지했다. 1.1에서는 key_id/signature null을 명시한다.

## D. 정확한 Hash / ID 계산

Canonical helper: `capability_server/profiles.py:16` digest. JSON ensure_ascii=False, sort_keys=True, separators=(',',':'), allow_nan=False → UTF-8 → SHA-256 → sha256:lowercase hex. RFC 8785라고 부르지 않는다.

- tool_schema_hash: `profiles.py:21` schema_hash. `{inputSchema: 값 또는 null, outputSchema: 값 또는 null}`. 기존 snake_case alias도 유지. 1.0/1.1 동일.
- metadata_hash: `metadata_normalizer.py:57` normalize. 정확히 아래 Complete Normalized Snapshot 전체. Raw 표현/Tool 원본 순서 차이/normalizer version만 바뀌면 동일. 실제 normalized description/Schema/Source/snapshot schema version이 바뀌면 변경.

```json
{
  "snapshot_schema_version": "1.0",
  "source": {"tool_origin":"HERMES_BUILTIN","agent_id":"hermes","agent_version":"0.22.2"},
  "tools": []
}
```

MCP Source는 tool_origin/mcp_server_id/mcp_server_version이다. 미확보 MCP version은 null. built-in normalized Source에는 mcp_server_id를 끼워 넣지 않지만, Profile Tool Identity에는 mcp_server_id=null을 보존한다. tools는 name 오름차순, Schema 내부 배열은 정렬하지 않는다. 제공되지 않은 설명/annotation/Schema를 만들어 넣지 않는다.

- normalizer_version=1.0은 별도 저장하고 metadata_hash에서 제외한다. snapshot_schema_version=1.0은 normalized 객체 안에 있어 metadata_hash에 포함한다.
- Snapshot ID: snap- + digest({metadata_hash,normalizer_version})의 hex. 동일 normalized 입력/normalizer 버전이면 같은 Snapshot을 재사용한다. Raw-only 재전송 시 최초 수락한 raw JSON을 수정하지 않는다.
- Catalogue ID/version: `catalogue.py:24` prepare_catalogue. Source + metadata_hash + normalizer_version + classifier name/version + profile_schema_version의 digest. cat- 접두사로 ID를 만든다. 동일 입력을 재분류할 수는 있지만 저장/활성화 중복은 막는다. 과거 Catalogue 재전송은 자동 재활성화하지 않는다.
- MCP profile_id: `profiles.py:50` build_record. cap- + digest([mcp_server_id,tool_name])의 hex. 1.1에서도 동일.
- Built-in profile_id: `profiles.py:135` build_catalogue_record. cap- + digest([HERMES_BUILTIN,agent_id,tool_name])의 hex.
- 1.1 profile_version: 같은 Builder에서 다음 7개 필드의 객체만 해시.

```python
{k: profile[k] for k in (
  'profile_schema_version','tool','snapshot_id','catalogue_id',
  'metadata_hash','classifier','core_result'
)}
```

issued_at/expires_at/integrity는 version 입력에서 제외한다. Legacy 1.0 version 계산은 그대로다.

- profile_digest: digest(profile)이며 integrity는 포함하지 않는다. issued_at/expires_at은 Profile 본문이므로 digest에는 포함된다.
- `postgres_repository.py:56` row_to_record는 integrity_digest/algorithm/key_id/signature를 DB 행에서 복원한다. 검증을 위해 digest를 재계산하지만, 응답에는 DB에 저장된 integrity_digest를 반환한다.

## E. DB migration 및 기존 데이터 영향

새 파일: `migrations/004_catalogue_1_1_contract.sql`.

보장 컬럼: metadata_snapshots.normalized_metadata JSONB, normalizer_version TEXT, snapshot_schema_version TEXT; capability_catalogues.catalogue_version TEXT. 모두 IF NOT EXISTS이고 nullable이다. 기존 Snapshot/Legacy 행을 임의로 채우거나 1.1로 rewrite하지 않는다. Profile snapshot_id/catalogue_id의 NULL도 유지 가능하다. 새 1.1 발급은 Application Validation이 반드시 binding/normalizer/snapshot version을 요구한다.

004는 Index/Constraint를 새로 대량 추가하지 않는다. 003의 source_key는 Source당 ACTIVE 하나를 보장하는 unique index에 사용한다. tool_count/profile_count는 정상 Metadata 수와 실제 저장 Profile 수를 비교하고 P8/P9에 전체 범위를 표시하기 위해 유지한다. 기존 origin별 index/FK/불변 PK도 재사용한다.

DB SQL은 실제 RDS에 자동 실행되지 않는다. 현재 RDS의 타입/수동 constraint 상태는 직접 확인하지 않았다. 특히 status가 수동 enum/check라면 INACTIVE를 허용하는지 preflight 결과를 확인해야 한다. 알 수 없는 운영 constraint를 코드가 자동 삭제/변경하지 않는다.

## F. 사용자의 실제 DB 적용 순서

1. 사용자가 backup 및 기존 DDL/constraint를 검토한다.
2. `migrations/003_preflight_readonly.sql` 실행 결과와 003/004를 비교한다.
3. 003의 필수 확장이 아직 없으면 003을 먼저 적용한다. 이미 적용됐다면 004로 진행한다. 003은 재실행 가능하지만 운영 적용 전 검토는 필요하다.
4. 004를 적용한다.
5. 새 서버를 배포하고 기존 1.0 HIT를 먼저 확인한다.
6. 두 local JSON을 importer로 등록한다. 전체 성공 후에만 1.1 ACTIVE가 생긴다.
7. P9 → P8 → ARSF 독립 검증 후 client mode를 1.1로 명시 전환한다.

```powershell
# 사용자가 검토한 연결 설정에서 실행. 비밀번호를 명령문에 넣지 않는다.
psql -v ON_ERROR_STOP=1 -f migrations/003_preflight_readonly.sql
# 003 미적용일 때
psql -v ON_ERROR_STOP=1 -f migrations/003_snapshot_catalogues.sql
psql -v ON_ERROR_STOP=1 -f migrations/004_catalogue_1_1_contract.sql
psql -v ON_ERROR_STOP=1 -f migrations/004_verify_readonly.sql
```

추가 확인:

```sql
\d public.metadata_snapshots
\d public.capability_catalogues
\d public.static_capability_profiles
SELECT profile_schema_version,(catalogue_id IS NULL) AS legacy_unbound,count(*)
FROM public.static_capability_profiles GROUP BY 1,2;
```

Actual RDS migration applied: **NO**. RDS schema verified directly by Codex: **NO**.

## G. Catalogue Exact Pin

`catalogue_service.py:39` _resolve는 catalogue_id가 있으면 repository.get_catalogue(id)를 직접 조회한다. 없으면 get_active(Source)를 사용한다. 현재 ACTIVE와 pin을 비교해 거부하지 않는다. Source/Tool Identity 및 선택적 snapshot_id는 선택된 Catalogue와 비교한다.

검증 결과: cat-A ACTIVE → cat-B ACTIVE / cat-A INACTIVE → cat-A exact resolve 성공. 실제 PostgreSQL에서도 성공했다. REVOKED는 410, FAILED/READY/CLASSIFYING는 CATALOGUE_NOT_READY, 없는 ID는 CATALOGUE_NOT_FOUND. 실패 후 Legacy service 호출이 없음을 검증했다.

## H. Batch Pin

최상위 catalogue_id/snapshot_id를 모든 item request에 전달한다. 명시 pin은 Batch 시작에 한 번 조회해 cache한다. pin 없는 1.1 Batch도 첫 유효 Source의 ACTIVE를 고정한다. 다른 Source는 SNAPSHOT_MISMATCH로 거부하며 두 Catalogue를 한 Batch 성공 결과에 섞지 않는다. 여러 Source는 별도 Batch를 사용한다. Legacy 1.0 Batch의 기존 동작은 유지한다.

검증 결과: Batch 도중 cat-B가 ACTIVE가 되어도 모든 성공 결과의 catalogue_id/snapshot_id는 cat-A였다. 같은 pinned Catalogue 조회는 한 번이었다.

```json
{"request_id":"batch-1.1","catalogue_id":"cat-...","profile_schema_versions_supported":["1.1"],"tools":[{"tool_origin":"HERMES_BUILTIN","agent_id":"hermes","tool_name":"terminal"}]}
```

## I. P8 / P9 / 오류

P9: GET /v1/capability-profiles/catalogues/active.

Query: tool_origin=MCP&mcp_server_id=google_workspace 또는 tool_origin=HERMES_BUILTIN&agent_id=hermes. provider_id/origin 별칭을 사용하지 않는다.

P9 응답: catalogue_id/version, snapshot_id, source/tool_origin, metadata_hash, normalizer_version/snapshot_schema_version, classifier name/version, profile_schema_version=1.1, status=ACTIVE, activated_at, tool_count/profile_count, active=true.

P8: GET /v1/capability-profiles/catalogues/{catalogue_id}. pagination 없이 전체 응답.

```json
{
  "status":"CATALOGUE_FOUND",
  "catalogue":{"catalogue_id":"cat-...","status":"ACTIVE","profile_schema_version":"1.1"},
  "snapshot":{
    "snapshot_id":"snap-...","snapshot_schema_version":"1.0","normalizer_version":"1.0",
    "source":{},"metadata_hash":"sha256:...","tools":[]
  },
  "profiles":[{
    "profile":{},
    "integrity":{"digest_algorithm":"SHA-256","profile_digest":"sha256:...","signature_status":"NOT_CONFIGURED","key_id":null,"signature":null}
  }]
}
```

snapshotにはraw JSONを混ぜない。metadata_hash再計算はsnapshot_schema_version/source/toolsの3キーで行う。Profile配列も名前順。同じProfileをP1/P2/P8で返した場合、本文/発行digestは一致する。rawはDBのraw_metadataに保存する。

| 상황 | HTTP / code |
|---|---|
| Identity 형식 오류 | 422 INVALID_TOOL_IDENTITY |
| ACTIVE 1.1 없음 | 428 METADATA_REQUIRED |
| 미공개/FAILED/CLASSIFYING/READY | 409 CATALOGUE_NOT_READY |
| Catalogue 내 Tool 없음 | 404 TOOL_NOT_FOUND |
| 지정한 pin ID 없음 | 404 CATALOGUE_NOT_FOUND |
| Source/Snapshot binding 불일치 | 409 SNAPSHOT_MISMATCH |
| Schema hash 불일치 | 409 SCHEMA_MISMATCH |
| REVOKED | 410 CATALOGUE_REVOKED |
| Profile 만료 | 410 PROFILE_EXPIRED |
| Catalogue DB 장애 | 503 PROFILE_STORE_UNAVAILABLE |
| 본문/digest/binding 검증 실패 | 422 VALIDATION_ERROR |

위 오류는 기존 error envelope(request_id/status/error.code/message/retryable)를 사용한다. Legacy 1.0의 기존 PROFILE_NOT_FOUND/PROFILE_SERVICE_UNAVAILABLE 동작은 유지한다. SAFE Profile로 대체하지 않는다. 전자서명은 구현하지 않았으며 null signature와 NOT_CONFIGURED를 반환한다.

## J. Golden Fixture

- `tests/fixtures/contracts/catalogues/google_workspace.catalogue-1.1.json`: MCP 전체 123개 P8.
- `tests/fixtures/contracts/catalogues/hermes_builtin.catalogue-1.1.json`: Hermes 전체 83개 P8.
- `tests/fixtures/contracts/mcp/send_gmail_message.raw.json`, `.normalized.json`, `.profile-1.1.json`.
- `tests/fixtures/contracts/hermes/annotate_preview.raw.json`, `.normalized.json`, `.profile-1.1.json`.
- 같은 Hermes 디렉터리의 terminal/web_search 대표 fixture.
- `tests/fixtures/hermes_catalogue_contract.json`: 3개 대표 Hermes 원본→정규화→8축 Profile→저장 행→P1 예시 및 전체 normalized snapshot.
- `tests/fixtures/contracts/legacy/profiles-1.0.json`: 수정 전 Builder 출력으로 만든 Legacy 기준. 고정 issued_at에서 기존 1.0 record 전체와 정확히 일치한다.

재생성:

```powershell
python -B scripts/export_catalogue_fixtures.py --output tests/fixtures/hermes_catalogue_contract.json
```

8축 값은 실제 classify_corpus(all_tools) 결과다. 분류 근거가 없는 축을 사람이 채우지 않았고 DEFAULT/ASSUMED/DEFERRED/NO_EVIDENCE를 포함한 기존 Evidence 모델을 보존했다. Hermes Registry는 개발/계약 fixture이며 실제 운영 가용 Registry의 영구 원본이 아니다.

## K. 테스트 결과

```text
전체 Test: 118
Passed: 118
Failed: 0
Errors: 0
Skipped: 0
Elapsed: 47.452 seconds
```

| 파일/범주 | 통과 |
|---|---:|
| test_server: 기존 Legacy P1/HTTP/해시/발급/오류 | 40 |
| test_batch: 기존 Legacy 123 Tool/P2/동시성 | 14 |
| test_independence: standalone/분류기 manifest/참조 격리 | 6 |
| test_postgres_repository: 기존 Legacy row/config 회귀 | 12 |
| test_catalogues: 정규화/hash/전체분류/원자성/123개 결과 | 17 |
| test_catalogue_http: 1.1 P8/P9/P3/모드/오류 | 5 |
| test_schema11_contract: exact/Batch pin/Golden/1.0 불변 | 14 |
| test_postgres_catalogues: 실제 PostgreSQL/migration/Legacy 공존/전체 206개 | 10 |

기존 Legacy 회귀 72개 모두 유지. 추가로 변경 전 Builder의 고정 Golden 3개를 본문/ID/Schema hash/metadata hash/version/digest까지 완전 비교했다. 1.1 Golden의 MCP 123개/Hermes 83개 모든 Profile에 대해 ARSF가 재계산할 5개 hash/ID/version binding을 확인했다.

실제 SQL에서는 MCP 123개와 Hermes 83개 전체 Catalogue를 등록하고 모든 Profile의 P8 본문/저장 digest/binding round-trip까지 확인했다. 기존 Legacy 1개를 포함한 총 207행이 보존됐다.

실제 SQL 검증은 migration 003+004 최초/재실행, 수동 생성된 기존 세 테이블에서의 추가 컬럼, nullable Legacy binding 보존, 1.1 JSONB/행 저장, 저장 digest와 P8 일치, Profile INSERT 오류/조용한 행 누락의 전체 rollback, 이전 ACTIVE 보존, INACTIVE exact pin, REVOKED 거부, 동일 입력 동시 등록을 포함한다.

실행 명령:

```powershell
python -B -m unittest discover -s tests -v
```

DB 없이 실행하면 실제 PostgreSQL 10개만 skip한다. 전체 118개 실행은 localhost trust 인증의 별도 test cluster(user=capability_test)를 시작하고 CAPABILITY_TEST_PG_PORT를 지정한다. 테스트는 .env를 읽지 않으며 test마다 임의 이름의 별도 DB를 생성한다. RDS 연결 문자열을 전달하는 옵션은 없다.

```powershell
# 기존 데이터가 없는 별도 테스트 디렉터리/포트를 사용한다.
initdb -D work/pg-contract-test -U capability_test -A trust --no-locale -E UTF8
pg_ctl -D work/pg-contract-test -l work/pg-contract-test.log -o '-h 127.0.0.1 -p 55473' start
$env:CAPABILITY_TEST_PG_PORT = '55473'
try { python -B -m unittest discover -s tests -v }
finally { pg_ctl -D work/pg-contract-test stop -m fast; Remove-Item Env:CAPABILITY_TEST_PG_PORT }
```

이번 실행은 기존 Documents/Codex/work/python-deps의 requirements 의존성을 PYTHONPATH로 사용했다. 일반 환경은 requirements.txt 설치 후 실행하면 된다. 로그: `test_artifacts/schema11-unittest-postgres.log`.

## L. 남은 TODO / 범위

Hermes actual Registry/MCP 수집 및 Push 모듈, P7 운영 연결, P10 실제 Source status, Service Authentication/mTLS, Signature/Key rotation, ARSF actual 1.1 integration, Actual RDS migration, Shared RDS integration test, ECS/Fargate/Terraform는 이번 범위 밖이다. 연결 해제를 Tool 삭제로 처리하는 구현도 추가하지 않았다. revocation 운영 API를 구현한 것은 아니며 저장된 lifecycle 상태에 따른 조회 거부를 검증했다.

Static Capability Server는 Runtime Decision/Enforcement 값을 만들지 않으며 ARSF 내부 코드는 수정하지 않았다.


## 실제 Golden 식별값

google_workspace

```json
{
  "catalogue_id": "cat-1335994942a29a4f62a59f0e34e270afdf8264825ce856484bdd00c0a47a0fb0",
  "snapshot_id": "snap-d62a00c4118ab608d9848cbc18fb3d03110c186acf3096c827b5d637084f7dff",
  "metadata_hash": "sha256:ec5127a945917a300339414c0fddef08ba6bbc6ea407daecbde23077a91557a1",
  "normalizer_version": "1.0",
  "profile_schema_version": "1.1",
  "tool_count": 123
}
```

hermes_builtin

```json
{
  "catalogue_id": "cat-a2102263fd1dee951adc86e8aae2e2573a95bbe305d05794970229954162b97e",
  "snapshot_id": "snap-057ef499bdae5a0daa445871b3e9d8ce54f9fe48ee0d5a3c441c2fcc57692289",
  "metadata_hash": "sha256:afeacdf2e5a25b7344f590f5c50056f827f231724880d3339e9fda56e0b828ff",
  "normalizer_version": "1.0",
  "profile_schema_version": "1.1",
  "tool_count": 83
}
```

