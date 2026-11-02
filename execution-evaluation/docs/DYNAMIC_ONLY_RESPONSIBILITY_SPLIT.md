# ARSF를 동적 평가 전용 모듈로 분리 — 정적 처리 책임을 SPS로 이전 (2026-10-30)

이 문서는 ARSF(`execution-evaluation`)와 Static Profile Server(SPS)의 **확정된 책임 분리**, 그에 따른 ARSF의 신뢰 모델,
운영 Core의 최소 입력 계약, Tool metadata 의존성 조사 결과, 인터페이스 변경, 기본 공급 모드 변경, 레거시 경로의 지원 범위를
기록한다. 2026-10-29의 1차 변경(프로필 필수화·로컬 분류 분리)은 [`SPS_PROFILE_REQUIRED_INTERFACE_CHANGE.md`](SPS_PROFILE_REQUIRED_INTERFACE_CHANGE.md)에
있고, 이 문서가 그 후속이다. 1.1 소비 계약의 세부는 [`CATALOGUE_V11_CONSUMER.md`](CATALOGUE_V11_CONSUMER.md).

## 1. 책임 분리

| 책임 | SPS | ARSF |
| --- | --- | --- |
| Tool metadata 수집·정규화·관리 | ○ | ✕ (SPS의 정규화 Snapshot을 공급받아 읽기만) |
| Static Profile 생성(8축 분류) | ○ | ✕ (운영 경로에 분류기 없음) |
| Static Profile의 정적 내용·metadata 정합성 검증(해시·버전·digest·분류기 버전·capability 대조) | ○ | ✕ (서버 발행 값은 출처 추적용으로 보존만) |
| Static Profile 저장·버전 관리·공급(P9/P8) | ○ | 수신 측 최소 처리(§3) |
| SPS 프로필을 신뢰하고 사용 | | ○ |
| 현재 호출 인자의 동적 관측·계산(목적지·공개 범위·식별자·데이터 형태·Bel/Pl) | | ○ |
| 이전 호출 이력·관측·누적 상태 `S(t)` 유지, callback 반영 `S(t+1)` | | ○ |
| 다음 호출의 동적 평가(containment·관계·Reach·불변식), PEI·D1 생성·제공 | | ○ |
| SPS 프로필 캐시(TTL·만료·catalogue pin) | | ○ (사용 수명 정책) |

**신뢰 모델.** ARSF는 설정된 SPS(`profile_server_url`)의 응답을 신뢰한다. 서명·digest를 검증하지 않으므로 "ARSF가 응답 진위를
보장한다"는 주장은 하지 않는다. TLS 인증서 검증을 끄지 않으며, Tool 인자·HTTP 요청으로 다른 서버나 프로필 본문·fixture 경로·로컬
모드를 지정할 수 없다. "신뢰한다"는 것이 잘못된 응답을 파싱하지 않고 쓰거나 다른 Tool의 프로필을 쓰는 것을 뜻하지는 않는다(§3).

## 2. 운영 Core의 최소 입력 계약

`evaluation.Evaluator(catalogue: runtime.supplied.SuppliedCatalogue, *, server, config, boundary, mode, content_evidence)`

| 입력 | 출처 | 비고 |
| --- | --- | --- |
| **정적 입력 1개:** `SuppliedCatalogue` = SPS 프로필(`core_result`) + SPS 정규화 Snapshot(`snapshot.tools`) + 서버 발행 식별자(refs) + 출처 라벨 | 공급 계층(`runtime_api/catalogue_supply.py`)이 P8 응답으로 생성 | 프로필과 Snapshot은 identity `(server, tool)`로 1:1 대응해야 하며 ARSF는 재분류하지 않는다 |
| 명확한 Tool identity, 현재 호출 인자 | PRE 요청(`evaluate_call(tool, arguments, server=)`) | |
| 실행 상태·실행 결과 | 결과 callback(`absorb_result(result=, execution=)`) | 세 상태 모두 이력에 반영, `EXECUTED`만 결과를 증거로 학습(불변) |
| 이전 세션 상태 `S(t)` | Evaluator 내부 `Session`/`RuntimeState` | 프로필에 쓰여지지 않음 |
| 신뢰된 평가 설정, 조직 경계 `C_base` | `profiler.loader.runtime_config()`, `reach.authorization.Boundary`(`ARSF_CBASE_*`) | |

기존 SPS 응답만으로 충분한지 실제 코드로 확인했다: 동적 계산이 읽는 metadata 필드는 모두 P8 `snapshot.tools`에 있고(실서버 응답과
Golden Fixture의 `snapshot.tools`가 저장소의 `examples/metadata` 123개와 필드 단위로 동일함을 확인), 8축 프로필은 `core_result`
그대로다. **새 SPS 필드·새 API는 필요 없다.** 동적 경로가 실제로 읽는 Snapshot 필드는 다음과 같다(2026-10-30 전수 조사; 읽는 함수는
`profiler/runtime.py`, `profiler/context.py`, `profiler/schema_analyzer.py`, `profiler/identity.py`, `runtime/supplied.py`):

| 필드 | 필수/선택 | 누락 시 | 영향 |
| --- | --- | --- | --- |
| `name` | **필수** | `SuppliedCatalogue`가 거부(`CatalogueRequired`) | identity `(server, tool)` |
| `description` (도구) | **필수(의미상)** — 형식상 선택 | `""`로 처리되어 전송 동사·수신 대상 판별이 꺼진다: `observed.destination*`·`schema.destination_parameter`가 비고 목적지 인자가 CONTENT로 분류됨(fail-open) | 목적지·외부 전송·공개 범위 |
| `inputSchema.properties[*]` 이름 | **필수** | 빈 `properties` → 파라미터 채널 전부 비어 관측 증거 없음 | 역할·식별자·scope·corpus suppression |
| `inputSchema.properties[*].description` | **필수(의미상)** | `""` → SELF/INBOUND/수신자/설정 표식 판별과 옵션 인용(공개 범위) 불가 | 목적지 역할, `audience_widening`, `param_desc` 채널 |
| `inputSchema.properties[*].type`, `enum`, `anyOf`/`oneOf` | 선택 | 없으면 해당 판별만 생략(불리언 전용=설정, enum=설정, 배열 식별자 개수) | 역할·`actual_scope` |
| `inputSchema.required` | 선택 | `[]` | 대상 개수 집계 우선순위 |
| 스키마 안의 `format` | 선택 | 토큰 없음 | `param_format` 채널 |
| `annotations`(불리언 값만; `openWorldHint` 등) | 선택 | 토큰 없음 | `potential_egress` 규칙 1개 + 전체 집합 억제 |
| `title` | 선택 | 영향 없음(호출별 관측에서 비움) | — |
| `outputSchema`, `meta`, `_required_google_scopes`, `properties[*].default/items/additionalProperties` | 읽지 않음 | 영향 없음 | — |

SPS 담당자와 확정할 것은 **위 표의 필수·선택 필드가 정규화·저장·P8 반환 과정에서 그대로 보존**되는 것뿐이다(원본에 없는 값을 SPS가 추정해
채울 필요는 없고, `_required_google_scopes`처럼 MCP wire에 없을 수 있는 값은 동적 계산이 쓰지 않는다). 필드가 빠지거나 바뀌면 관측이 달라지므로
제거·변경 전 사전 협의를 요청한다(요청 문안은 저장소 밖 작업 폴더에 둔다).

## 3. 공급 계층(1.1)에서 제거한 것과 유지한 것

| 제거(SPS 책임으로 이전) | 유지(계산 입력의 최소 처리) |
| --- | --- |
| `metadata_hash`·`snapshot_id`·`catalogue_version/id` 재계산 | 접속 실패·timeout·HTTP 오류 처리, 응답 크기 상한(64 MiB) |
| `tool_schema_hash` 재계산(Snapshot inputSchema/outputSchema 대비) | JSON 파싱(중복 키·NaN 거부), 객체 형상·필수 필드·타입 |
| `profile_id`·`profile_version`·`profile_digest` 재계산, digest 알고리즘 검사 | 지원 버전 거부(`profile_schema_version` 1.1, snapshot schema 1.0) |
| 헤더↔프로필 분류기(`classifier`) 일치 비교, `metadata_hash`·`catalogue_version`·`normalizer_version` 비교 | 요청 origin/source/tool ↔ 응답 대응(P9가 고정한 `catalogue_id`·`snapshot_id`·`source`·개수 ↔ P8, Snapshot ↔ 헤더, 프로필 ↔ catalogue/snapshot ↔ 자기 Tool ↔ `core_result` identity) |
| `capability` ↔ `core_result.detail` 대조(정적 타당성 재판정) | 필요한 프로필의 누락·모호한 중복·초과, 개수 일치 |
| 서명된 Profile 거부 | `core_result` 8축 형상·필수 키, 비유한 수치 거부, `inputSchema` 타입 |
| Snapshot `tools` 정렬 검사, 프로필 키 집합 정확 일치(여분 키 거부) | `expires_at` 만료, ACTIVE 상태, catalogue pin, 캐시 TTL(사용 수명 정책 — 정적 검증과 별개, 그대로 유지) |

출처 추적 값(`profile_id`, `profile_version`, `profile_digest`, `catalogue_id`, `snapshot_id`, `profile_schema_version`,
`metadata_hash`, `signature_status`)은 서버 값 그대로 보존되어 `/pei profile_ref`·D1 `static_profile_ref`·`profile_supply`에 실린다.
ARSF가 더 이상 확인하지 않는 값을 "ARSF 검증 완료"로 표시하지 않는다(`accepted_at`; `verified_at`은 같은 시각의 호환용 옛 이름이며 정적 내용의 독립 검증 시각이 아니다 — §5).

레거시 `resolve-1.0` 공급자(`runtime_api/supply.py`, `capability_supply.client/validate/catalogue`)는 1.0 계약의 해시 대조를 **그대로**
가진다(로컬 metadata 스냅샷에 묶이는 1.0 계약 자체의 성질). 운영 경로가 아니며 명시 선택 시에만 로딩된다(§6).

## 4. Tool metadata 의존성 전수 조사 (1단계 결과)

분류: ① Static Profile 생성 ② SPS 프로필 정적 검증 ③ 현재 호출 인자의 동적 의미 해석 ④ 결과의 동적 Evidence 추출
⑤ 관계·Reach·불변식 ⑥ 개발·시험·중간보고 ⑦ 경로 상수/미사용.

| 위치 | 읽는 metadata 필드 | 호출 경로 | 영향 | SPS 응답에 있음 | 판단 |
| --- | --- | --- | --- | --- | --- |
| `profiler/runtime.py` `_param_descriptions`, `_sends_to_entity`, `_transmits`, `_names_no_place`, `_routing`, `destination_arguments/strengths`, `argument_roles`, `declared_destination_parameters`, `observed_egress`, `audience_widening`, `destination_targets`, `destination_hosts` | `description`, `inputSchema.properties[*].description/type/enum/anyOf` | `evaluate_call` → `observe`, `state.observed_namespace/schema_namespace` | 목적지·내부/외부·공개 범위·식별자형 목적지·`schema.destination_parameters` | ○ `snapshot.tools` | ③ **유지** — 동적 입력으로 SuppliedCatalogue.tools에서 공급 |
| `profiler/runtime.py` `observed_scope`, `_reduced`/`observed_axes` → `context.build_context` | `inputSchema`(required/arrays, 공급된 파라미터의 속성), `annotations`, scope 선언; `name/title/description`은 의도적으로 비움 | `observe` | 대상 개수(scope), resource/data/egress 관측 Bel/Pl | ○ | ③ 유지 |
| `profiler/context.py` `corpus_suppression` (ubiquitous params/description tokens/annotations/param descriptions) | 카탈로그 **전체** 도구의 `inputSchema.properties` 이름, `title+description` 토큰, `annotations`, 파라미터 설명 | `Gateway.__init__` | 호출자 identity 파라미터 억제, caller domain 판별 | ○ | ③ 유지 — 전체 Catalogue 공급이 필요한 근거 1 |
| `profiler/runtime.py` `observed_identity`, `observed_value_data`, `result.read_result` | 인자/결과 값 + suppression만 | `observe`, `absorb_result` | 식별자·값 형태·결과 ID | — | ③④ 유지(metadata 미사용) |
| `runtime/gateway.py` `_metadata_by_identity`, `identify` | `name`, `_server` | 모든 lookup | identity | ○ | ③⑤ 유지 |
| `runtime/gateway.py` `every_tool`, `reach/*` | 프로필 identity 집합(프로필만) | Reach 후보 전수 | Reach 계산 범위 | ○ | ⑤ 유지 — 전체 Catalogue 공급이 필요한 근거 2(조회 최적화로 줄이지 않음) |
| `profiler/flow.py`, `relation.py`, `edge.py`, `trajectory.py`, `invariant/` | 프로필 belief/`sensitivity_evidence`만 | `evaluate_call`, `relationships` | 관계·불변식 | ○(core_result) | ⑤ 유지 |
| `profiler/classifier.py`, `derivation.py`, `impact.py`, `scope_enricher.py`, `verify.py`, `config/rules/{action,side_effect}.rules.json`, `derivation.json` | metadata 전체 | `profiler.local_dev.classify_locally`만 | Static Profile 생성 | 해당 없음 | ① **운영 경로에서 제거**(개발 진입점에만) |
| `capability_supply/catalogue_v11.py`(변경 전) `tool_schema_hash`·`metadata_hash` 재계산, `capability` 대조 | `inputSchema`/`outputSchema`, Snapshot 전체 | 공급(P1) | 프로필 거부 | — | ② **제거** |
| `capability_supply/validate.py`, `hashing.py`, `runtime_api/supply.py` `_metadata` | 로컬 `examples/metadata` 스냅샷 | 레거시 1.0만 | 1.0 바인딩 | — | ②⑥ 레거시로 격리(명시 선택 시에만 로딩) |
| `evaluation.load_metadata/load_scenario`, `arsf_paths.EXAMPLES/METADATA_DIR/SCENARIOS_DIR`, `examples/run_evaluation.py`, `arsf_middle_report/` | 로컬 JSON 파일 | 개발·예제·중간보고·시험 | — | — | ⑥⑦ 유지(운영 경로가 호출하지 않음; 격리 검증으로 확인) |

## 5. 인터페이스 변경 (직접 호출 Python API; HTTP 계약은 유지)

| 전 (2026-10-29) | 후 (2026-10-30) |
| --- | --- |
| `runtime.profiles.ProfileSet(entries, source=)`, `verified_profile_set(entries, source=)`, `ProfilesRequired` | `runtime.supplied.SuppliedCatalogue(entries, tools, *, source, server, refs)`, `supplied_catalogue(...)`, `CatalogueRequired` (`runtime/profiles.py` 삭제) |
| `Evaluator(tools, *, profiles=ProfileSet, server=...)` / `Gateway(tools, config, policy, *, profiles=)` | `Evaluator(catalogue, *, server=...)` / `Gateway(catalogue, config, policy, *, ...)` — tools는 `catalogue.tools` |
| `profiler.local_dev.classify_locally(tools, server=) -> ProfileSet`, `local_profile_set(entries)` | `classify_locally(tools, server=) -> SuppliedCatalogue(LOCAL_DEV)`, `local_catalogue(entries, tools, server=)` |
| `capability_supply.catalogue_v11.VerifiedCatalogue`, `verify_active`, `verify_catalogue`, `fetch_verified_catalogue`, 12개 `CATALOGUE_BINDING_KEYS` | `AcceptedCatalogue`, `accept_active`, `accept_catalogue`, `fetch_accepted_catalogue`, 6개 `CATALOGUE_BINDING_KEYS` + `CATALOGUE_PROVENANCE_KEYS`; `PROFILE_SCHEMA_VERSION`·`SNAPSHOT_SCHEMA_VERSIONS_SUPPORTED` 상수가 이 모듈로 이동 |
| `capability_supply` 패키지가 1.0 client/validate/catalogue를 eager import | 1.0 진입점은 lazy(`__getattr__`); 공용 `common.py`(AXES, CORE_RESULT_REQUIRED, timestamp) 신설 |
| `store.complete_profile_supply(id, ProfileSet, ...)`, `engine.on_profile_ready(store, id, tools)` | `complete_profile_supply(id, SuppliedCatalogue, ...)`, `on_profile_ready(store, id, tools=None)`(tools 무시; 기록의 catalogue 사용) |
| `supply_mode_from_environment({})` → `resolve-1.0` | → `catalogue-1.1` (`DEFAULT_SUPPLY_MODE`) |

**HTTP 소비자 영향:** 요청·응답 형식, 상태 전이, 오류 코드 목록, `/pei`·`/d1` 본문 형식은 변경 없음. 상태 조회의 `profile_supply`에
`accepted_at`이 추가된다(이 평가의 공급 처리가 서버 Catalogue를 사용 대상으로 받아들인 시각; 새 조회·캐시 재사용 모두 평가마다 새로 찍히고
캐시 재사용은 `reused: true`로 구분). `verified_at`은 같은 시각의 옛 이름으로 유지되지만 **의미가 달라졌다**: 2026-10-30 전에는 해시·digest 재계산을
통과한 시각이었고, 지금은 수용 시각일 뿐 정적 내용의 독립 검증 시각이 아니다. `profile_supply` 스키마는 추가 속성을 허용하므로 기존 소비자의
파싱은 깨지지 않으나, `verified_at`을 "ARSF가 검증했다"는 뜻으로 읽던 소비자는 해석을 바꿔야 한다. `PROFILE_INTEGRITY_MISMATCH`는 1.1에서
더 이상 발생하지 않는다(코드·문서 목록에는 남음).
**기본 공급 모드 변경(호환성 변경):** 환경 변수를 비운 배포는 1.0 대신 1.1로 동작한다. 1.0을 계속 쓰려면 `ARSF_PROFILE_SUPPLY_MODE=resolve-1.0`을
명시해야 한다. 알 수 없는 값은 시작 시 설정 오류(값은 echo하지 않음)이며, 1.1 실패가 1.0으로 자동 전환되지 않는다. 실행 설정(host·port·docs·
profile_server_url·timeout)의 항목별 우선순위는 기존 계약 그대로 **명령행 > 환경 변수 > JSON 파일 > 기본값**이다. 공급 모드는 이 우선순위와 별개로
**환경 변수 `ARSF_PROFILE_SUPPLY_MODE`만** 지원한다(명령행 옵션·JSON 키 없음).

## 6. 레거시·개발 경로의 지원 범위

- `resolve-1.0`: 명시 선택 시에만. 로컬 metadata 스냅샷(`examples/metadata`)과 1.0 계약의 해시 대조에 의존. 시작 로그 `LEGACY` 경고.
  지원 종료 시에는 조용히 다른 모드로 대체하지 않고 설정 오류와 이행 안내를 낼 예정(별도 결정). 실제 SPS 코드(catalogue 모드)의
  `POST /resolve`로 PEI_READY까지 동작함을 확인했다(도구당 1회 resolve가 정상).
- `evaluation_dev.local_evaluator` / `profiler.local_dev`: 개발·시험·중간보고 전용. Runtime API는 import하지 않고 저장소는 `LOCAL_DEV`를 거부.
- `arsf_middle_report`, `examples/`, `tests/`: 저장소에 그대로 남긴다(삭제·Git 추적 제거 없음). 운영 서버는 이들 없이 동작한다(격리 검증).

## 7. 운영에서 더 이상 필요하지 않은 폴더·파일 (안전하게 분리 가능한 경로)

운영(1.1) 경로가 읽지 않음을 격리 사본(해당 경로 제거·import 차단·규칙 파일 접근 차단)에서 PRE→PEI_READY→/pei·/d1→callback→다음 PRE로 확인:
`examples/metadata`, `examples/scenarios`, `examples/run_evaluation.py`, `arsf_middle_report/`, `core/evaluation_dev.py`,
`core/profiler/{classifier,derivation,impact,scope_enricher,verify,local_dev}.py`, `config/rules/{action.rules,side_effect.rules,derivation}.json`,
`core/capability_supply/{client,validate,catalogue,hashing,hashing_v11,joint_verify}.py`(레거시 1.0·진단 도구; 1.0 모드 선택 시에만 필요).
동적 평가가 쓰는 `config/taxonomy`, `config/rules/{_defaults,data,resource,egress,annotation}`, `config/schema`, `config/policy/invariants.json`은 필요하다.

## 8. 검증 요약 (상세 산출물은 저장소 밖 작업 폴더)

- 동적 계산 보존: 대표 사례(첫 PRE, 민감 정보 조회 후 외부 전송, 내부 전송, 식별자형 목적지, 공개 공유, EXECUTED 유효/null/""·NOT_EXECUTED·
  EXECUTION_UNKNOWN + 첨부 결과 + 다음 PRE, 재전송·충돌·SESSION_BUSY·중복 callback·D1 불변)의 PEI/D1 전문을 변경 전/후 비교 → 차이 0.
- 정적 의존성 차단: 격리 사본(§7 경로 제거·차단)에서 실제 Runtime API 경로 PEI_READY 도달, 정적 모듈 로딩 0, 1.0 client/validate/hashing 미로딩.
- 신뢰 모델: 분류기·모든 `hashing_v11` 레시피를 차단한 채 Golden Fixture·합성 카탈로그 수용; digest/버전/분류기 변조는 수용되어 그대로 전달,
  source/tool/catalogue/snapshot 대응 불일치·누락·중복·버전·형식 오류는 거부.
- 실제 SPS 코드(JSON fixture 저장소) + ARSF HTTP 체인 1.1·1.0, 전체 회귀 테스트.
