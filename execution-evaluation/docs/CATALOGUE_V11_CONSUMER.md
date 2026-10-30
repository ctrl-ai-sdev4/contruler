# Catalogue / Profile Schema 1.1 Consumer (ARSF)

작성: 2026-10-27 · 대상 코드: `core/capability_supply/hashing_v11.py`, `catalogue_v11.py`,
`core/runtime_api/catalogue_supply.py`, `engine.py`(세션 키), `app.py`/`__main__.py`(모드 선택)

## 0. 현재 기능과 책임 (2026-10-29 확인)

이 문서는 배포할 Catalogue 1.1 소비기의 API 계약과 실행 조건을 설명한다. 별도 시험 도구·fixture·개인 실행 산출물을 서버 실행 의존성으로 요구하지 않는다.

- SPS의 실제 P9/P8 응답 형식을 수용하며, 서버가 발행한 Snapshot과 모든 Profile을 검증한 뒤 평가에 사용한다.
- 실제 Hermes v0.22.2 설치본 → Adapter pre_intake → 로컬 ARSF → 로컬 SPS·기존 AWS PostgreSQL → PEI/D1 단일 호출을 확인했다. D1 스키마 검증이 통과했고, 계측상 로컬 정적 분류·Legacy resolve 호출은 0회, Evaluator 입력은 서버 core_result와 일치했다.
- 해당 확인은 로컬 서비스와 AWS DB의 조합이다. 서비스의 AWS 배포, DE·Enforcement 연결 또는 결과 callback을 통한 전체 loop 완료가 아니다. Adapter는 시험 모드에서 Tool 실행을 차단했고 Tool Search는 off로 설정했다.
- SPS는 프로필을 생성한다. ARSF의 수신 검증기는 서버 응답을 검증할 뿐 프로필을 생성하거나 로컬 분류로 대체하지 않는다. 수신 검증은 실제 운영 경로에도 유지한다.
- **책임 분담(2026-10-29 리팩터링 반영):** 정적 프로필 **생성**은 SPS, 수신 **검증**(identity·origin·catalogue/snapshot 바인딩·`metadata_hash`·`tool_schema_hash`·profile id/version/digest·개수/중복/누락·만료·스키마)은 ARSF `capability_supply`, **동적 평가**는 ARSF Core(`evaluation`·`runtime`)가 맡는다. 검증된 entries는 `runtime.profiles.verified_profile_set(entries, source=SPS_CATALOGUE_1_1)`로 `ProfileSet`이 되어 Core에 들어가며, Core는 `ProfileSet` 없이는 생성되지 않는다(`ProfilesRequired`). 로컬 정적 분류는 `evaluation_dev.local_evaluator`/`profiler.local_dev.classify_locally`라는 개발·중간보고 전용 진입점에만 있고, Runtime API는 그 모듈을 import하지 않으며 저장소는 `LOCAL_DEV` 집합을 거부한다.

## 1. 선택 방법 (기본값은 1.0 그대로)

| 환경 변수 | 값 | 동작 |
| --- | --- | --- |
| `ARSF_PROFILE_SUPPLY_MODE` | 비움 또는 `resolve-1.0` | 기존 `ProfileSupplier`(1.0 단건 resolve). 코드 경로·출력 형상이 변경 전과 같다 |
| | `catalogue-1.1` | `CatalogueSupplier`(이 문서) |
| | 그 밖의 값 | 시작 거부(종료 코드 2), 메시지에 값은 출력하지 않음 |

`profile_server_url`, `ARSF_PROFILE_TIMEOUT_SECONDS`, `ARSF_SUPPLY_MAX_JOBS`, `ARSF_CATALOGUE_TTL_SECONDS`는 두 모드가 같이 쓴다.
`--print-config` 결과의 `profile_supply.mode`에 현재 모드가 표시된다.

## 2. 상태 흐름

```
POST /v1/runtime/evaluations (origin=mcp)   → 202 RECEIVED            (실행 허가 아님)
  RESOLVING_PROFILE
    GET /v1/capability-profiles/catalogues/active?tool_origin=MCP&mcp_server_id=<id>
        → verify_active: status=ACTIVE, profile_schema_version=1.1, source가 요청 서버
    catalogue_id 고정
    캐시(같은 catalogue_id + 같은 catalogue 수준 바인딩)  또는
    GET /v1/capability-profiles/catalogues/{catalogue_id}  → verify_catalogue (전체, 전부 아니면 실패)
    요청 Tool이 검증된 snapshot.tools에 있는지 확인 (없으면 TOOL_NOT_IN_METADATA)
  PROFILE_READY   (기록에는 ProfileSet(source=SPS_CATALOGUE_1_1), Evaluator에는 검증된 snapshot.tools 사본)
  EVALUATING → PEI_READY   (기존 엔진 그대로: Evaluator(tools=snapshot.tools, profiles=<ProfileSet 사본>))
  /pei, /d1, /result       (기존과 같음. /pei profile_ref에 catalogue_id·snapshot_id·profile_schema_version 추가)
```

- `built_in`은 1.1 모드에서도 `UNSUPPORTED_TOOL_ORIGIN`이며, 서버를 한 번도 호출하지 않는다.
- 로컬 `classify_tools`/`classify_tool`을 공급 성공이나 실패의 대체 경로로 호출하지 않는다. 호출할 코드 경로가 없다: `runtime/gateway.py`에 있던 `classified is None → classify_tools()` 폴백은 제거됐고, `runtime_api/`·`runtime/`·`capability_supply/`는 `profiler.classifier`를 import하지 않는다(격리 사본에서 분류기 import와 정적 전용 규칙 파일 읽기를 차단한 채 1.1·1.0 두 모드 모두 PEI_READY 도달을 확인).
- 1.1 실패를 1.0 resolve, 로컬 Profile 파일 또는 로컬 분류로 대신하지 않는다. 서버에서 검증한 Catalogue의 유효한 캐시만 재사용할 수 있다.

### 실패 코드 (1.1 모드)

| 원인 | 예외 | 코드 (retryable) |
| --- | --- | --- |
| 연결 실패, 시간 초과, 5xx | `ServerUnavailable` | `PROFILE_SERVER_UNAVAILABLE` (true) |
| P9 428, P8 404/410 또는 Catalogue 미준비 오류 | `CatalogueUnavailable` | `CATALOGUE_UNAVAILABLE` (false) |
| ACTIVE·P8 catalogue·snapshot 불일치, 재계산 `metadata_hash` 불일치, 같은 id의 내용 변경 | `CatalogueMismatch` | `CATALOGUE_BINDING_MISMATCH` (false) |
| P9/P8의 요청 source·origin 또는 Profile의 tool identity·origin·`tool_schema_hash`·catalogue/snapshot/`metadata_hash`/classifier 불일치, `core_result` identity 불일치 | `BindingMismatch` | `PROFILE_BINDING_MISMATCH` (false) |
| `profile_id`·`profile_version`·`profile_digest` 재계산 불일치, digest 알고리즘 오류 | `IntegrityMismatch` | `PROFILE_INTEGRITY_MISMATCH` (false) |
| 만료 | `ExpiredProfile` | `PROFILE_EXPIRED` (false) |
| Snapshot Tool 이름 중복, Profile 누락·중복·여분 | `IncompleteCatalogue` | `PROFILE_CATALOGUE_INCOMPLETE` (false) |
| 형식 오류(키 누락·여분, 정렬 위반, 지원하지 않는 버전, 서명된 Profile, JSON 중복 키·NaN, 64 MiB 초과) | `InvalidResponse` | `PROFILE_RESPONSE_INVALID` (false) |
| 검증된 snapshot에 요청 Tool 없음 | — | `TOOL_NOT_IN_METADATA` (false) |
| 세션이 다른 `catalogue_id`로 만들어졌음 | — | `SESSION_CATALOGUE_CHANGED` (false) |

실패한 평가에는 PEI·D1을 만들지 않는다(`/pei`, `/d1` → 409 `EVALUATION_FAILED`). 공급 검증 실패 시 새 평가 세션을 만들지 않으며, 기존 세션의 Catalogue 전환 거부는 그 세션의 상태를 새 Catalogue로 재구성하지 않는다.

## 3. 독립 검증 규칙 (코드 위치: `catalogue_v11.verify_catalogue`)

1. **ACTIVE ↔ P8 catalogue:** `catalogue_id`, `catalogue_version`, `snapshot_id`, `normalizer_version`, `snapshot_schema_version`, `source`, `metadata_hash`, `classifier_name`, `classifier_version`, `profile_schema_version`, `tool_count`, `profile_count`의 12개 바인딩 값이 같아야 한다.
   - P8의 `status`는 비교하지 않는다. 고정한 Catalogue가 조회 도중 ACTIVE가 아니게 될 수 있기 때문이다.
2. **Snapshot:**
   - `snapshot_schema_version`이 `1.0`이어야 한다.
   - `snapshot_id`, `snapshot_schema_version`, `normalizer_version`, `source`가 catalogue와 같아야 한다.
   - `tools`는 비어 있지 않고, `name` 오름차순(Python 문자열 비교)이며 이름이 중복되지 않아야 한다.
   - 개수는 `tool_count`와 같아야 한다.
3. **`metadata_hash`:** `{snapshot_schema_version, source, tools}`만으로 다시 계산한다(값을 추측해 채우지 않으며, 키가 없으면 형식 오류). 이 값이 snapshot, P8 catalogue, ACTIVE, 각 Profile의 값과 모두 같아야 한다.
4. **Profiles:** `tool_name`으로 대응시킨다(순서에 의존하지 않음). 개수와 이름 집합이 snapshot과 정확히 같아야 하고 `profile_count`와 실제 Profile 개수도 일치해야 한다.
5. **각 Profile:**
   - `profile`의 키는 합의된 12개, `integrity`의 키는 5개와 정확히 같아야 한다.
   - `profile_schema_version`은 `1.1`이어야 한다.
   - 서명이 있으면 거부한다(`signature_status`가 `NOT_CONFIGURED`이고 `key_id`·`signature`가 null일 때만 받음).
   - `tool`: `tool_origin=MCP`, 요청한 서버 ID, 해당 `tool_name`이어야 한다. `tool_schema_hash`는 1.0 식(Schema가 없으면 null)으로 다시 계산한다.
   - `catalogue_id`, `snapshot_id`, `metadata_hash`, `classifier`가 catalogue·snapshot과 같아야 한다.
   - `profile_id`는 1.0 식, `profile_version`은 7개 키, `profile_digest`는 `canonical(profile)`로 다시 계산한다(`integrity`는 입력이 아님).
   - `issued_at`이 올바른 시각이어야 하고, `expires_at`은 null이거나 미래여야 한다.
   - 8축 완전성과 `core_result`의 형상·식별자, capability와 detail의 일치는 1.0과 같은 규칙으로 검사한다.
6. 하나라도 실패하면 Catalogue 전체를 거부한다. 부분 결과나 1.0 Profile로 대체하지 않는다.

**Digest가 증명하는 범위:** 응답 내부의 일관성까지만 증명한다. 서명이 없는 상태에서 발행 주체의 암호학적 인증은 하지 않으며, 했다고 주장하지도 않는다.

## 4. ACTIVE 변경, 기존 세션, 캐시

- **한 평가 안:** ACTIVE가 알려 준 `catalogue_id` 하나만 P8로 조회한다. 조회 도중 서버의 ACTIVE가 바뀌어도 그 평가는 고정한 id를 그대로 쓴다.
  - P8이 다른 Catalogue로 답하면 `CATALOGUE_BINDING_MISMATCH`로 실패한다.
- **기존 세션:**
  - 세션 키 `_catalogue_key`에 `catalogue_id`를 넣었다. 1.0 기록은 이 값이 None이라 1.0 동작은 바뀌지 않는다.
  - 세션이 만들어진 뒤 ACTIVE가 다른 id로 바뀌면, 그 세션의 이후 호출은 `SESSION_CATALOGUE_CHANGED`(재시도 불가)로 실패한다.
  - S(t)는 새 Catalogue로 다시 만들지도, 섞지도 않는다. 새 세션은 새 Catalogue로 시작한다.
  - 이 방식을 택한 이유:
    - 세션의 `Evaluator`가 Catalogue와 corpus(suppression)를 생성 시점에 고정하므로, 중간에 교체하면 S(t)와 정적 근거가 서로 다른 버전이 된다.
    - 옛 Catalogue로 계속 평가하면(고정 유지) 서버가 ACTIVE를 바꾼 이유(재분류, Tool 변경)를 ARSF가 조용히 무시하게 된다.
- **캐시:**
  - 검증된 Catalogue는 `(서버 주소, "MCP", mcp_server_id, catalogue_id)`로 캐시한다.
  - 재사용하려면 새 ACTIVE 응답의 catalogue 수준 바인딩 12개가 모두 같아야 한다. 같은 id인데 내용이 다르면 서버 계약 위반으로 보고 `CATALOGUE_BINDING_MISMATCH`를 낸다.
  - 같은 Source·`metadata_hash`라도 `catalogue_id`나 Classifier가 다르면 다른 항목이다.
  - 유효기간은 `ARSF_CATALOGUE_TTL_SECONDS`(기본 300, `0`이면 캐시 없음)와 가장 이른 `expires_at` 중 빠른 쪽이다.
  - **ACTIVE 응답은 캐시하지 않는다.** 새 평가마다 조회하는 보수적 방식이다. 60초 TTL은 제안값일 뿐이라 넣지 않았다.

**남는 계약 문제**

- 장기 세션을 옛 Catalogue에 고정해 계속 평가할지(서버가 옛 Catalogue를 얼마나 보존하는지), 아니면 지금처럼 재시작을 요구할지 합의해야 한다.
- 거부된 세션을 Adapter·Host가 어떻게 새 세션으로 넘길지가 정해지지 않았다.
- ACTIVE 조회 비용과 TTL을 합의해야 한다.

## 5. 서버 계약과의 대조 결과 (구 "가정" 절)

| 항목 | 서버 구현 전 가정 | 실제 서버 계약(코드·Golden) → 현재 소비기 |
| --- | --- | --- |
| P9 응답 | `{"catalogue": {...}}` | **평면 객체.** `catalogue_id`, `catalogue_version`, `snapshot_id`, `metadata_hash`, `normalizer_version`, `snapshot_schema_version`, `classifier_name`, `classifier_version`, `profile_schema_version`, `tool_count`, `profile_count`, `status`, `activated_at`, `source`, `tool_origin`, `active`. 중첩 형태는 거부한다 |
| Catalogue 헤더의 분류기 | `classifier` 객체 | `classifier_name`·`classifier_version`. 각 Profile의 `classifier={name, version}`과 **정확히** 비교한다 |
| P8 최상위 | `catalogue`/`snapshot`/`profiles` | 여기에 `status: "CATALOGUE_FOUND"`가 더해진다(검사함) |
| Snapshot | `normalizer_version` 미상 | snapshot과 헤더 양쪽에 있으며, 서로 같은지 비교한다(`metadata_hash` 입력은 아님) |
| 개수 | `tool_count` | `tool_count`와 `profile_count`를 각각 실제 배열 길이와 대조한다 |
| 식별자 공식 | 미상 | 서버 문서 D절에 따라 재계산한다. `snapshot_id = "snap-"+hex(digest({metadata_hash, normalizer_version}))`, `catalogue_version = digest({source, metadata_hash, classifier{name,version}, normalizer_version, profile_schema_version})`, `catalogue_id = "cat-"+hex` |
| P9↔P8 바인딩 | 7개 키 | 12개 키 `CATALOGUE_BINDING_KEYS`. `status`는 제외한다(고정한 Catalogue는 INACTIVE로 서빙될 수 있음) |
| MCP Source | `mcp_server_version` 필수 | 그대로다. 버전을 모르면 `null`이고, Profile `tool`에는 버전이 있을 때만 키가 생긴다 |
| 오류 응답 | 404만 "없음" | P9 428 `METADATA_REQUIRED`, P8 404 `CATALOGUE_NOT_FOUND`, 410 `CATALOGUE_REVOKED`, 409 `CATALOGUE_NOT_READY`는 모두 `CATALOGUE_UNAVAILABLE`. 5xx(`PROFILE_STORE_UNAVAILABLE` 등)는 `PROFILE_SERVER_UNAVAILABLE`, 그 밖의 4xx는 `PROFILE_RESPONSE_INVALID` |
| 정렬 | 코드포인트 순 | 서버도 Python `sort(key=name)`이므로 같다 |

남은 제한: 응답 상한은 64 MiB이며 페이지 나누기는 없다(서버도 없음). 서명된 Profile은 거부한다(서버는 서명을 구현하지 않음).

## 6. built-in (이번 범위: 분석만)

ARSF의 built-in 공급·평가 경로는 미구현이다. 현재 요청은 `UNSUPPORTED_TOOL_ORIGIN`으로 거부한다.
확정된 식별 계약은 `tool_origin="HERMES_BUILTIN"`, `agent_id="hermes"`, `mcp_server_id=null`이다.
지원하려면 다음이 필요하다.

| 위치 | 필요한 변경 |
| --- | --- |
| PRE 입력 (`validation.py`) | `origin="built_in"`을 `HERMES_BUILTIN`으로 매핑해야 한다. `agent_id`는 Tool 인자가 아니라 **신뢰된 설정이나 인증된 Adapter 채널**에서 와야 하는데, 현재 PRE에는 그런 필드가 없다 |
| `catalogue_supply.dispatch` | `UNSUPPORTED_TOOL_ORIGIN` 분기를 built-in ACTIVE 조회로 바꿔야 한다. 서버 계약의 쿼리 `tool_origin=HERMES_BUILTIN&agent_id=…`를 소비해야 한다 |
| `catalogue_v11` | built-in Source 형상(`agent_id`, `mcp_server_id: null`), Profile `tool` 형상, built-in `profile_id` 식(MCP 식은 `[server, tool]`), `core_result.server` 값을 서버 Fixture로 확정해야 한다 |
| Core | `Evaluator(server=None)`로 동작하는 것은 이전에 확인했다. Tool 식별을 `(None, name)`으로 할지 `(agent_id, name)`으로 할지 합의해야 한다 |
| 엔진 세션 키 | 현재 `mcp_server_id`를 쓴다. built-in은 `agent_id`나 origin을 포함하도록 바꿔야 한다 |
| D1 | `D1Context`가 `mcp_server_id=None`이면 예외를 낸다. `runtime.pei_d1.to_d1`은 `origin`을 내보내지 않는다. 그러나 PD 스키마는 `{origin:"built_in", mcp_server_id:null}`을 허용하므로 이 형태로 내보내야 한다 |

자세한 분석: `BUILTIN_PROFILE_CONSUMPTION_DRAFT.md`

## 7. 신규 환경 연결 조건

1. SPS에 해당 MCP source의 완전한 Catalogue가 정상 등록돼 있어야 한다. P9는 조회 API이며 등록·활성화 명령이 아니다.
2. ARSF에 SPS 주소와 `ARSF_PROFILE_SUPPLY_MODE=catalogue-1.1`을 설정한다. ARSF가 DB에 직접 연결하지 않는다.
3. 실제 MCP의 source 식별자와 Tool 정의가 SPS Snapshot에 대응해야 한다. 현재 PRE 요청은 실행 환경의 전체 Snapshot을 증명하지 않으므로 이름 일치만으로 충분하다고 판단하지 않는다.
4. PRE 접수 후 상태를 조회하고, PEI_READY에서 인증된 /pei·/d1 조회를 사용한다. 202와 PEI_READY는 실행 허가가 아니다.
5. 다음 호출 평가를 위해서는 신뢰된 실행 상태·결과 callback이 필요하다. callback 자동 생산자는 별도 연동 대상이다.

## 8. 미해결 계약 사항

- 4절의 세션 정책과 ACTIVE TTL
- 서버에 정의된 built-in 계약의 ARSF 입력·identity·세션·D1 매핑 적용 (6절)
- 캐시/고정 Catalogue의 철회 전파·보존 정책. 현재 페이지 나누기는 지원하지 않으며 대용량 지원은 후속 계약 대상
- 서명 도입 시 키 배포와 검증 방법(현재는 서명된 Profile을 거부)
- `TOOL_NOT_IN_METADATA`가 1.1에서는 서버 Snapshot 기준이라는 점. Adapter가 보는 실제 `tools/list`와 서버 Snapshot이 어긋날 때의 처리

- MCP wire 밖 metadata(예: 별도 scope 선언)의 신뢰 출처·완전성 기준은 SPS 담당자와 확정해야 한다.
- (해결, 2026-10-29) 직접 호출용 Core의 로컬 분류 경로는 `evaluation_dev.local_evaluator`(개발·중간보고 전용)로 분리됐고, 운영 `Evaluator`는 서버 검증 `ProfileSet`을 필수로 받는다. 남은 한계: `ProfileSet`은 코드 경계이지 서명 검증이 아니며, 서버 응답의 진위는 3절의 검증 범위까지만 보장된다. 기본 공급 모드는 여전히 `resolve-1.0`이고(권장은 `catalogue-1.1` 명시), 1.0 기본값 변경·폐기는 별도 호환성 변경으로 다룬다.
