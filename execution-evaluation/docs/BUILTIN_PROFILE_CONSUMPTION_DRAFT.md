# ARSF의 built-in Tool Static Profile 소비 계약 (초안 v0.1, 미합의)

상태: **초안. 합의된 계약이 아니다.** Hermes Metadata Push와 Static Profile
Server(SPS)의 built-in 저장·조회는 **구현되지 않았다**는 전제로 쓴다. ARSF는
현재 `origin: built_in` PRE를 받으면 평가하지 않고 실패로 끝낸다(1절). 이 문서는
그 실패를 해제하려면 ARSF가 무엇을 받아야 하고 무엇을 검증해야 하는지, 그리고 각
팀이 정해야 할 값이 무엇인지 적는다. 모든 예시 값은 합성이며, `provider_id`·해시
규칙·`resolve` 확장 형식은 **예시일 뿐 운영 기본값이 아니다.**

작성 기준: `execution-evaluation` 2026-10-26 작업 트리(HEAD `8b7a94b` + 이번 변경).

---

## 0. 근거 자료와 한계

`Hermes_v0.22.2_Builtin_Tool_Registry.json` (NousResearch/hermes-agent `v0.22.2`,
commit `d923a5e…`, `tools.registry.discover_builtin_tools()` export)를 읽었다.

| 항목 | 실측 |
|---|---|
| 등록 Tool | 83개(이름 중복 없음), 모듈 44개, toolset 32종 |
| schema 형식 | 83개 전부 `{name, description, parameters}` — **MCP `inputSchema`가 아니다** |
| `check_fn`(가용성 조건) | 70개 |
| `dynamic_schema_overrides` | 9개 (런타임에 schema가 바뀔 수 있음) |
| `requires_env` 있음 | 5개 |
| registry 밖 bridge Tool | `tool_search`, `tool_describe`, `tool_call` |

**이 파일이 말하지 못하는 것**: 실제 세션에서 활성화된 toolset, `check_fn` 결과,
profile overlay, plugin, MCP bridge, 런타임 schema override, 사용자 환경. 즉 이
목록은 "소스 기본 등록"이지 "그 세션에서 LLM이 본 Tool 목록"이 아니다. ARSF가
평가에 써야 하는 것은 후자다(4절).

TEST-ONLY fixture: `tests/fixtures/hermes_builtin_tools_TEST_ONLY.json`(6개 Tool,
원문 schema, MIT 고지는 `THIRD_PARTY_NOTICES.md`).

---

## 1. 현재 동작 — 어디서 끝나는가

```text
POST /v1/runtime/evaluations  {"tool": {"origin": "built_in", "tool_name": "terminal"}, ...}
 → validation.parse_and_validate      origin ∈ {built_in, mcp}; built_in은 {origin, tool_name}만 허용
 → store.receive                      tool_origin="built_in", mcp_server_id=None 기록, 202
 → supply.ProfileSupplier.dispatch    record.tool_origin != "mcp" → FAILED UNSUPPORTED_TOOL_ORIGIN (retryable=false)
```

- 끝나는 지점: `core/runtime_api/supply.py` `dispatch()` 첫 분기. metadata 조회,
  Profile 조회, Evaluator 세션 생성, PEI, D1 **모두 일어나지 않는다.**
- `/pei`, `/d1`: `409 EVALUATION_FAILED`. 상태: `{"status":"FAILED","failure":{"code":"UNSUPPORTED_TOOL_ORIGIN","retryable":false}}`.
- 로컬 정적 분류로 폴백하지 않는다.
- 고정 테스트: `tests/test_builtin_profile_consumption.py::test_built_in_is_refused_without_profile_session_pei_or_d1`,
  `tests/test_runtime_api_p1.py::test_built_in_fails_honestly_not_eternally_received`.

---

## 2. MCP 형식을 필수로 가정하는 곳 (코드 확인)

| 위치 | 가정 | built-in에서의 문제 |
|---|---|---|
| `runtime_api/validation.py` `parse_and_validate` | built_in은 `{origin, tool_name}` 정확히 두 필드 | `provider_id`, snapshot 해시를 실을 자리가 없다(지금 보내면 400) |
| `runtime_api/supply.py` `dispatch`/`_metadata` | metadata snapshot이 `mcp_server_id`로 색인됨(`DEFAULT_METADATA_SNAPSHOTS`) | built-in snapshot의 키가 없다 |
| `runtime_api/supply.py` catalogue 캐시 | 키 `(base_url, mcp_server_id, metadata_hash)` | provider 축이 없다 |
| `capability_supply/client.py` `resolve_profile` | 요청 `tool: {mcp_server_id, tool_name}` | SPS에 built-in을 물을 형식이 없다 |
| `capability_supply/validate.py` `validated_core_result` | 응답 `profile.tool`의 `(mcp_server_id, tool_name)`이 요청과 같아야 함 | built-in 식별 비교 규칙이 없다 |
| `capability_supply/hashing.py` `tool_schema_hash` | `inputSchema`/`outputSchema`를 해시 | **Hermes 형식(`parameters`)이면 83개 전부 같은 해시**가 된다(실측). 바인딩이 아무것도 묶지 못함 |
| `capability_supply/hashing.py` `profile_id` | `cap-` + hash(`[server_id, tool_name]`) | server_id 자리에 무엇을 넣을지 미정. **가짜 MCP ID를 넣으면 안 된다** |
| `runtime_api/engine.py` `_catalogue_key`, 세션 | 한 세션 = 한 MCP 서버 catalogue. 다르면 `SESSION_CONTEXT_MISMATCH` | Hermes 세션은 built-in과 MCP Tool을 섞어 쓴다 → 지금 구조로는 한 세션에 못 담는다 |
| `runtime/pei_d1.py` `D1Context` | `mcp_server_id`가 비어 있지 않은 문자열이어야 함 | built-in D1을 만들 수 없다(`D1ContextError`) |
| `runtime/pei_d1.py` `to_d1` | `tool: {mcp_server_id, tool_name}`, `origin` 없음 | PD 스키마는 built-in일 때 `origin: "built_in"`, `mcp_server_id: null`을 요구 |
| `runtime/gateway.py` `identify` | `(server, tool)` | **server=None으로 동작한다**(TEST-ONLY 시험: identity `[None, "read_file"]`) — Core 평가 자체는 origin에 묶여 있지 않음 |

Core(`Evaluator`, 관측·상태·PEI)는 metadata가 `inputSchema` 형식이고 분류된
catalogue가 `classified=`로 들어오면 MCP 서버 ID 없이 평가한다(TEST-ONLY 시험).
막혀 있는 것은 **공급·검증·세션·D1**이다.

---

## 3. ARSF가 받아야 할 것 (제안, 미합의)

### 3.1 PRE 요청

```json
{"request_id": "req-1", "session_id": "sess-1", "call_id": "call-1",
 "tool": {"origin": "built_in", "provider_id": "<HERMES 담당 결정>", "tool_name": "terminal",
          "metadata_ref": {"snapshot_id": "<HERMES 결정>", "metadata_hash": "sha256:<규칙 합의 후>"}},
 "arguments": {"command": "ls"}, "context": {"data_source": "SYNTHETIC"}}
```

- `mcp_server_id`는 **보내지 않는다**(또는 `null`). built-in을 MCP 서버처럼 위장하지 않는다.
- `metadata_ref.metadata_hash`는 Hermes가 그 세션에서 **실제로 LLM에 노출한** Tool 목록 snapshot의 해시.

### 3.2 Profile 조회(`resolve`) 확장

```json
요청  {"request_id": "...", "tool": {"origin": "built_in", "provider_id": "...", "tool_name": "terminal",
                                    "tool_schema_hash": "sha256:..."},
      "client": {"arsf_version": "...", "profile_schema_versions_supported": ["1.0"]}}
응답  {"status": "PROFILE_FOUND", "source": "repository|generated",
      "profile": {"profile_id": "...", "profile_version": "...", "profile_schema_version": "1.0",
                  "tool": {"origin": "built_in", "provider_id": "...", "tool_name": "terminal",
                           "tool_schema_hash": "sha256:..."},
                  "metadata_hash": "sha256:<snapshot 해시>", "capability": {...}, "core_result": {...}, ...},
      "integrity": {"digest_algorithm": "SHA-256", "profile_digest": "sha256:...", "signature_status": "..."}}
```

### 3.3 ARSF 검증(현재 MCP 검증과 같은 강도)

1. `profile.tool.origin == "built_in"`, `(provider_id, tool_name)`이 PRE와 같다.
2. `tool_schema_hash`를 ARSF가 가진 snapshot에서 **합의된 정규화 규칙**으로 다시 계산해 같다.
3. `profile.metadata_hash == PRE.tool.metadata_ref.metadata_hash == ARSF가 가진 snapshot의 해시`.
4. `profile_id`·`profile_version`·`profile_digest`를 합의된 식으로 다시 계산해 같다.
5. 지원 schema version, 만료.
하나라도 다르면 **PEI를 만들지 않는다**(4절 실패 상태).

### 3.4 세션·D1

- 세션 catalogue 키: `(origin, provider_id 또는 mcp_server_id, metadata_hash, profile 버전 집합)`.
  built-in과 MCP를 한 세션에 섞으려면 "세션당 catalogue 여러 개"가 필요하다(결정 필요, 5절).
- D1 `tool`: `{"origin": "built_in", "mcp_server_id": null, "tool_name": "terminal"}` —
  PD 스키마(`$defs/pei/properties/tool`)가 이미 이 형태를 정의한다. `provider_id`는
  스키마에 정의가 없다(추가 키로만 허용) → PD 결정 필요.
- `D1Context.mcp_server_id`를 `None` 허용으로 바꾸고 `origin`을 받아야 한다.

---

## 4. Snapshot·Profile 바인딩과 실패 상태

```text
Hermes  세션 시작/Tool 목록 변경 → snapshot(정규화한 Tool 목록) push → snapshot_id, metadata_hash
Hermes  PRE: tool.metadata_ref = {snapshot_id, metadata_hash}
ARSF    snapshot을 metadata_hash로 찾는다. 없으면 실패(아래). 있으면 해당 Tool의 schema 해시 계산
ARSF    SPS resolve(origin, provider_id, tool_name, tool_schema_hash) → 3.3 검증 → 통과해야 Evaluator
```

| 상황 | 제안 상태(코드) | retryable | 기존 코드 여부 | PEI |
|---|---|---|---|---|
| PRE가 push보다 먼저 옴 / snapshot 없음 | `FAILED METADATA_UNAVAILABLE` | 예(제안: true) | 코드 있음(현재 false) | 없음 |
| PRE의 `metadata_hash` ≠ 보유 snapshot | `FAILED METADATA_STALE`(신규 제안) | 예 | 없음 | 없음 |
| Tool이 snapshot에 없음 | `FAILED TOOL_NOT_IN_METADATA` | 아니오 | 있음 | 없음 |
| SPS 응답 없음 / 미준비 | `FAILED PROFILE_SERVER_UNAVAILABLE` / `PROFILE_SUPPLY_ERROR` | 예 / 아니오 | 있음 | 없음 |
| Profile 바인딩 불일치(다른 Tool, 오래된 snapshot) | `FAILED PROFILE_BINDING_MISMATCH` | 아니오 | 있음 | 없음 |
| Profile 만료 | `FAILED PROFILE_EXPIRED` | 예 | 있음 | 없음 |

공통: `202` 접수는 **실행 허가가 아니다.** 실패 상태에서 `/pei`·`/d1`은
`409 EVALUATION_FAILED`이며, Adapter/Enforcement는 이것을 "증거 없음"으로 다뤄야
한다(허용으로 해석 금지). ARSF는 이 경우에도 로컬 정적 분류로 폴백하지 않는다.

---

## 5. 결정이 필요한 항목

**ARSF가 이번에 준비한 것**
- 현재 built-in 거부 동작을 테스트로 고정(프로필 조회·세션·PEI·D1 없음, 로컬 분류 없음).
- MCP 가정 지점 목록(2절)과 필요한 변경(3절).
- TEST-ONLY fixture와 시험: Hermes schema 형식에서 `tool_schema_hash`가 붕괴함, Core가
  `server=None` built-in identity를 평가하고 미실행 결과에서 학습하지 않음.

**Hermes 담당**
- `provider_id` 운영 값(예: 배포 인스턴스 단위인지 Hermes 버전 단위인지).
- snapshot 범위: 소스 기본 등록이 아니라 **세션에서 실제로 노출된** 목록인지, `check_fn`
  결과·toolset 활성화·`dynamic_schema_overrides` 반영 시점.
- push 시점(세션 시작, Tool 목록 변경)과 PRE에 싣는 `snapshot_id`/`metadata_hash`.
- schema 정규화: `parameters` → `inputSchema` 매핑을 누가 할지.

**Static Profile Server 담당**
- built-in 저장 키(`origin`, `provider_id`, `tool_name`)와 `resolve` 확장 형식.
- `tool_schema_hash`·`metadata_hash`·`profile_id`·`profile_version`·digest의 정규화와 식.
- 분류기 입력 형식(`parameters` 그대로인지, 정규화 후인지)과 코퍼스(어느 Tool 집합으로
  분류하는지: 코퍼스가 바뀌면 분류가 바뀐다).

**Decision Engine 담당**
- D1 `tool`에 `provider_id`를 둘지, `origin` 필수화 여부.
- FAILED/PEI 없음 상태를 어떻게 처리할지(승인 요구 등).
- (이번 수정 관련) 공개 범위 설정(`share_type='anyone'`)으로 `actual_egress`가
  `NO_EVIDENCE`일 때의 의미, 그리고 그 설정을 별도 Evidence 필드로 받을지.

---

## 6. 검증 사례

| 사례 | 상태 |
|---|---|
| built_in PRE → FAILED UNSUPPORTED_TOOL_ORIGIN, 조회·세션·PEI·D1 없음, 로컬 분류 없음 | 구현·통과 |
| built_in + `provider_id`/`mcp_server_id` → 400 | 구현·통과(현재 계약 고정) |
| `D1Context(mcp_server_id=None)` → 거부 | 구현·통과(변경 필요 지점 고정) |
| Hermes 형식 schema 6개 → `tool_schema_hash` 1종으로 붕괴, `inputSchema` 매핑 시 6종 | 구현·통과(TEST-ONLY) |
| Core가 built-in identity를 server=None으로 평가, NOT_EXECUTED에서 학습 없음 | 구현·통과(TEST-ONLY, 분류는 시험용 대역) |
| snapshot 해시 불일치 → METADATA_STALE, PEI 없음 | **계약 합의 후** |
| 다른 Tool의 Profile(이름 같고 schema 해시 다름) → PROFILE_BINDING_MISMATCH | **계약 합의 후** |
| built-in과 MCP를 섞은 세션의 PRE → PEI/D1 | **세션 설계 결정 후** |
| 실제 Hermes push → 실제 SPS built-in 조회 → ARSF PEI/D1 | **양쪽 구현 후** |
