# Catalogue / Profile Schema 1.1 Consumer (ARSF)

작성: 2026-10-27 · 대상 코드: `core/capability_supply/hashing_v11.py`, `catalogue_v11.py`,
`core/runtime_api/catalogue_supply.py`, `engine.py`(세션 키), `app.py`/`__main__.py`(모드 선택)

## 0. 상태 — 먼저 읽을 것

- **구현·검증 범위:** ARSF 쪽 1.1 Consumer와, 합의된 계약 문구로 만든 **합성 응답** 기반 테스트.
  - `tests/test_catalogue_v11.py` — 검증기·클라이언트
  - `tests/test_runtime_api_catalogue_v11.py` — Runtime 통합. 모의 1.1 HTTP 서버를 사용한다.
- **미실행:** 실제 Static Profile Server의 P8/P9 HTTP 연동. 서버에 P8/P9가 아직 없다.
  1.1 Golden Fixture 대조도 아직 하지 않았다(Fixture가 없음).
- 기존 1.0 실서버·격리 PostgreSQL 검증(2026-10-27)은 **1.0 경로의 결과**이며, 1.1 검증을 대신하지 않는다.
- 합성 응답(`tests/catalogue_v11_synthetic.py`)은 서버가 발행한 Golden Fixture가 아니다.
  - 해시는 이 모듈의 구현을 쓰지 않고 `hashlib`/`json`으로 계약 문구에서 직접 계산해, 같은 오류가 서로를 통과시키지 않게 했다.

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
  PROFILE_READY   (기록에는 검증된 entries, Evaluator에는 검증된 snapshot.tools 사본)
  EVALUATING → PEI_READY   (기존 엔진 그대로: Evaluator(tools=snapshot.tools, classified=entries))
  /pei, /d1, /result       (기존과 같음. /pei profile_ref에 catalogue_id·snapshot_id·profile_schema_version 추가)
```

- `built_in`은 1.1 모드에서도 `UNSUPPORTED_TOOL_ORIGIN`이며, 서버를 한 번도 호출하지 않는다.
- 로컬 `classify_tools`/`classify_tool`은 성공 경로와 실패 경로 모두에서 호출되지 않는다. 테스트가 이 함수를 호출 즉시 실패하도록 바꿔서 확인한다.
- 1.1 실패를 1.0 resolve로 대신하지 않는다. 모의 서버는 1.0 `POST resolve` 호출 수를 세며, 테스트에서 항상 0회다.

### 실패 코드 (1.1 모드)

| 원인 | 예외 | 코드 (retryable) |
| --- | --- | --- |
| 연결 실패, 시간 초과, 5xx | `ServerUnavailable` | `PROFILE_SERVER_UNAVAILABLE` (true) |
| ACTIVE 또는 P8 404 | `CatalogueUnavailable` | `CATALOGUE_UNAVAILABLE` (false) |
| ACTIVE·P8 catalogue·snapshot 불일치, 재계산 `metadata_hash` 불일치, 같은 id의 내용 변경 | `CatalogueMismatch` | `CATALOGUE_BINDING_MISMATCH` (false) |
| Profile의 tool identity·origin·`tool_schema_hash`·catalogue/snapshot/`metadata_hash`/classifier 불일치, `core_result` identity 불일치 | `BindingMismatch` | `PROFILE_BINDING_MISMATCH` (false) |
| `profile_id`·`profile_version`·`profile_digest` 재계산 불일치, digest 알고리즘 오류 | `IntegrityMismatch` | `PROFILE_INTEGRITY_MISMATCH` (false) |
| 만료 | `ExpiredProfile` | `PROFILE_EXPIRED` (false) |
| Snapshot Tool 이름 중복, Profile 누락·중복·여분 | `IncompleteCatalogue` | `PROFILE_CATALOGUE_INCOMPLETE` (false) |
| 형식 오류(키 누락·여분, 정렬 위반, 지원하지 않는 버전, 서명된 Profile, JSON 중복 키·NaN, 64 MiB 초과) | `InvalidResponse` | `PROFILE_RESPONSE_INVALID` (false) |
| 검증된 snapshot에 요청 Tool 없음 | — | `TOOL_NOT_IN_METADATA` (false) |
| 세션이 다른 `catalogue_id`로 만들어졌음 | — | `SESSION_CATALOGUE_CHANGED` (false) |

모든 실패는 PEI·D1을 만들지 않는다(`/pei`, `/d1` → 409 `EVALUATION_FAILED`). 세션도 만들지 않는다.

## 3. 독립 검증 규칙 (코드 위치: `catalogue_v11.verify_catalogue`)

1. **ACTIVE ↔ P8 catalogue:** `catalogue_id`, `snapshot_id`, `metadata_hash`, `source`, `classifier`, `profile_schema_version`, `tool_count`가 같아야 한다.
   - P8의 `status`는 비교하지 않는다. 고정한 Catalogue가 조회 도중 ACTIVE가 아니게 될 수 있기 때문이다.
2. **Snapshot:**
   - `snapshot_schema_version`이 `1.0`이어야 한다.
   - `snapshot_id`와 `source`가 catalogue와 같아야 한다.
   - `tools`는 비어 있지 않고, `name` 오름차순(Python 문자열 비교)이며 이름이 중복되지 않아야 한다.
   - 개수는 `tool_count`와 같아야 한다.
3. **`metadata_hash`:** `{snapshot_schema_version, source, tools}`만으로 다시 계산한다(값을 추측해 채우지 않으며, 키가 없으면 형식 오류). 이 값이 snapshot, P8 catalogue, ACTIVE, 각 Profile의 값과 모두 같아야 한다.
4. **Profiles:** `tool_name`으로 대응시킨다(순서에 의존하지 않음). 개수와 이름 집합이 snapshot과 정확히 같아야 한다.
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
  - 재사용하려면 새 ACTIVE 응답의 catalogue 수준 바인딩 7개가 모두 같아야 한다. 같은 id인데 내용이 다르면 서버 계약 위반으로 보고 `CATALOGUE_BINDING_MISMATCH`를 낸다.
  - 같은 Source·`metadata_hash`라도 `catalogue_id`나 Classifier가 다르면 다른 항목이다.
  - 유효기간은 `ARSF_CATALOGUE_TTL_SECONDS`(기본 300, `0`이면 캐시 없음)와 가장 이른 `expires_at` 중 빠른 쪽이다.
  - **ACTIVE 응답은 캐시하지 않는다.** 새 평가마다 조회하는 보수적 방식이다. 60초 TTL은 제안값일 뿐이라 넣지 않았다.

**남는 계약 문제**

- 장기 세션을 옛 Catalogue에 고정해 계속 평가할지(서버가 옛 Catalogue를 얼마나 보존하는지), 아니면 지금처럼 재시작을 요구할지 합의해야 한다.
- 거부된 세션을 Adapter·Host가 어떻게 새 세션으로 넘길지가 정해지지 않았다.
- ACTIVE 조회 비용과 TTL을 합의해야 한다.

## 5. 이 구현의 가정 (Golden Fixture로 확정 필요)

- `catalogue`와 `snapshot`의 키 이름은 `source`(`{tool_origin, mcp_server_id, mcp_server_version}`, 버전은 null 허용)와 `classifier`(객체 전체를 비교)로 가정했다. 맞지 않으면 형식 오류로 실패한다.
- ACTIVE 응답은 `{"catalogue": {...}}` 형태이고, P8 응답의 최상위는 `catalogue`, `snapshot`, `profiles`로 가정했다. 그 밖의 최상위 키는 허용한다.
- Profile `tool`에는 `mcp_server_version`이 선택적으로 올 수 있고, 있으면 snapshot source의 값과 같아야 한다고 가정했다. 그 밖의 키는 거부한다.
- Snapshot 정렬은 Python `str` 비교(코드포인트 순)로 판단한다. 서버의 정렬 기준과 같은지 확인이 필요하다.
- ACTIVE·P8의 404는 `CATALOGUE_UNAVAILABLE`(재시도 불가)로 처리한다. 등록 중 상태나 202 같은 응답이 생기면 다시 정해야 한다.
- 응답 크기 상한은 64 MiB이고 페이지 나누기는 지원하지 않는다(계약에 없음).

## 6. built-in (이번 범위: 분석만)

이번에 구현한 것은 없다. 현재의 `UNSUPPORTED_TOOL_ORIGIN` 동작도 그대로 두었고, 테스트로 고정했다.
확정된 식별 계약은 `tool_origin="HERMES_BUILTIN"`, `agent_id="hermes"`, `mcp_server_id=null`이다.
지원하려면 다음이 필요하다.

| 위치 | 필요한 변경 |
| --- | --- |
| PRE 입력 (`validation.py`) | `origin="built_in"`을 `HERMES_BUILTIN`으로 매핑해야 한다. `agent_id`는 Tool 인자가 아니라 **신뢰된 설정이나 인증된 Adapter 채널**에서 와야 하는데, 현재 PRE에는 그런 필드가 없다 |
| `catalogue_supply.dispatch` | `UNSUPPORTED_TOOL_ORIGIN` 분기를 built-in ACTIVE 조회로 바꿔야 한다. 쿼리 매개변수(`tool_origin=HERMES_BUILTIN&agent_id=…`)는 아직 미합의 |
| `catalogue_v11` | built-in Source 형상(`agent_id`, `mcp_server_id: null`), Profile `tool` 형상, built-in `profile_id` 식(MCP 식은 `[server, tool]`), `core_result.server` 값을 서버 Fixture로 확정해야 한다 |
| Core | `Evaluator(server=None)`로 동작하는 것은 이전에 확인했다. Tool 식별을 `(None, name)`으로 할지 `(agent_id, name)`으로 할지 합의해야 한다 |
| 엔진 세션 키 | 현재 `mcp_server_id`를 쓴다. built-in은 `agent_id`나 origin을 포함하도록 바꿔야 한다 |
| D1 | `D1Context`가 `mcp_server_id=None`이면 예외를 낸다. `runtime.pei_d1.to_d1`은 `origin`을 내보내지 않는다. 그러나 PD 스키마는 `{origin:"built_in", mcp_server_id:null}`을 허용하므로 이 형태로 내보내야 한다 |

자세한 분석: `BUILTIN_PROFILE_CONSUMPTION_DRAFT.md`

## 7. 서버 P8/P9와 Golden Fixture가 나오면 할 공동 검증

1. **Golden Fixture 오프라인 대조:** 서버가 발행한 ACTIVE·P8 원문과 출처(커밋, DB 행, 생성 명령)를 받는다.
   - `verify_active`와 `verify_catalogue`가 통과하는지 본다.
   - 재계산한 `metadata_hash`, `profile_version`, `profile_digest`가 서버 DB의 `integrity_digest`와 같은지 확인한다.
   - Fixture 원문은 수정하지 않고 테스트 fixture로 추가한다(출처 기록 포함).
2. **필드 이름과 가정 확인:** 5절의 가정을 하나씩 확정한다. 다르면 이 모듈을 고치고, 합성 빌더도 같이 고친다.
3. **격리 PostgreSQL과 실제 서버:** 공유 RDS를 쓰지 않는다. 1.0 실서버 검증과 같은 절차로 진행한다.
   - P9 등록(또는 서버의 Catalogue 생성)으로 ACTIVE를 만든다.
   - ARSF를 `catalogue-1.1` 모드로 실행한다.
   - 다음을 실제 HTTP로 확인한다: Adapter 형식 PRE → `PEI_READY`/D1, 로컬 분류 0회, 고정한 `catalogue_id`, 1.0 resolve 호출 0회.
4. **ACTIVE 전환:** 세션 진행 중 새 Catalogue를 ACTIVE로 만든다.
   - 기존 세션은 `SESSION_CATALOGUE_CHANGED`, 새 세션은 새 id여야 한다.
   - P8으로 옛 id를 다시 조회할 수 있는지(서버의 보존 정책)도 확인한다.
5. **장애 주입:** 실제 응답을 전송 중에만 변조한다. Digest, version, Snapshot 해시, 누락·중복, 다른 id, 404, 5xx를 각각 넣는다.
6. **1.0과 1.1 비교:** 같은 Tool 집합에서 1.0 resolve의 `core_result`와 1.1의 값을 비교한다. 정규화(이름 정렬)에 따른 corpus 차이가 있는지 기록한다.

## 8. 미해결 계약 사항

- 5절의 가정 전체
- 4절의 세션 정책과 ACTIVE TTL
- built-in ACTIVE 쿼리와 Profile 형상 (6절)
- Catalogue 상태 어휘(ACTIVE 외의 값), 폐기·보존 정책, 페이지 나누기
- 서명 도입 시 키 배포와 검증 방법(현재는 서명된 Profile을 거부)
- `TOOL_NOT_IN_METADATA`가 1.1에서는 서버 Snapshot 기준이라는 점. Adapter가 보는 실제 `tools/list`와 서버 Snapshot이 어긋날 때의 처리
