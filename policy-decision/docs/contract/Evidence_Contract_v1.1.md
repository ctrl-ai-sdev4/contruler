# [Decision Engine ↔ ARSF] Evidence Contract v1.1

- 작성: Decision Engine 담당 / 2026-10-15
- 상태: **PROPOSED** (ARSF 담당 검토 전)
- 갱신: 2026-10-17 — 4.3 Decision Engine 해석(TRJ-060 단위 변경, ADR-029), 6절 경로, 8절 질문 상태, 9절 반영 상태. ARSF는 4절 필드를 PEI v1.1로 이미 내보냄 (`execution-evaluation/core/runtime/state.py`, `pei_d1.py`)
- 갱신: 2026-10-19 — 코드에 맞춤. legacy 기본 거부(1절, 3.1, 4.7, 6절), 3.2 응답 받는 쪽(CTRLAI-112 이후 Decision은 EN에만, `Decision_API_계약_v0.1.md`), 9절 반영 상태. 동작 변경 없음
- 갱신: 2026-10-20 — built-in Tool 입력 (3절 `tool.origin`, PROPOSED). `origin`이 없는 기존 입력은 그대로 받음. 새로 거부하는 입력: `mcp_server_id`·`tool_name`에 `/`가 있음, MCP 서버 이름 `"builtin"`
- 갱신: 2026-10-21 — `test/guard-integration`의 1차 통합 검증용으로 일반 Evidence state에 `ASSUMED` 추가. 정책 로직·Schema 버전 변경 없음. 팀 최종 계약 확정이 아니며 main 반영은 EV·PD 담당자와 별도 검토.
- 대상: ARSF 담당. `[Decision Engine → ARSF] PEI 요청 및 공유 사항`(Notion, 2026-10-15 기준)의 요청 필드를 **어떤 JSON 형태로 주면 되는지**와 그 의미를 정한다. 요청서 1-1의 수정 방법과 출력 형태가 같다.
- 기준 문서: "Decision Engine API Requirements v0.1" (D1, §13, §20. 팀 문서, 이 저장소에 없음), `policy/Decision_Engine_입력_명세_v0.1.md` (필드 의미)
- 기계 검증용: `pei-1.1.schema.json` (JSON Schema 2020-12), 예시 `examples/d1_send_external.json`
- 기존 필드의 의미: `필드_사전_v1.1.md` (Rule이 읽는 필드만)

## 먼저 읽기: ARSF "PEI 직렬화 체크리스트" 예시와 다른 점

체크리스트 8개 항목에 대한 답은 부록에 있다. 체크리스트의 JSON 예시(설명용, 미확정)와 이 문서는 아래 항목에서 다르다. **이 문서 기준으로 구현해 주기 바란다.**

| 항목 | 체크리스트 예시 | 이 문서 | 위치 |
|---|---|---|---|
| `state` 값 | `"known"` | 현재 ARSF state 값 그대로 (`OBSERVED / ASSERTED / ASSUMED / INFERRED / BELOW_THRESHOLD / DEFERRED / NO_EVIDENCE`) | 2.2절 |
| enum 표기 | 소문자 (`"completed"`, `"write"`, `"high"`) | `UPPER_SNAKE_CASE` (`EXECUTED`, `SINGLE`) | 2.1절 |
| `state.trajectory` 중첩 | 방식 B (항목 안 키까지 껍데기) | 바깥은 B, **항목 안은 A** (값 그대로). 항목 안까지 감싸면 "모름" 표현이 두 가지가 됨 | 4.1절 |
| `field` 키 | 모든 필드에 있음 | legacy `fields[]`에서만 씀. D1에서는 객체 키가 이름 | 2.2절 |
| 최상위 구조 | `version`, `schema`, `state`가 최상위 | `policy_evaluation_input.schema_version`, `.evidence_view.<영역>.<필드>` | 3절 |
| `tool` | `name`, `server` | `mcp_server_id`, `tool_name` | 3절 |
| `execution` 값 | `"completed"` | `EXECUTED / NOT_EXECUTED / EXECUTION_UNKNOWN` | 4.2절 |
| `returned_sensitivity` | 문자열 하나 (`"high"`) | `[{category, level, state, source}]` 목록. `level`은 6단계 | 4.4절 |
| `static_action` | 문자열 (`"write"`) | `[{category, types}]` 목록 | 4.5절 |
| `C_base`, `C_current`, `C_projected` | 문자열 목록, 최상위 `authorization` / `reachability` | 구조는 ARSF가 정의. 위치는 `authorization.c_base`, `reach.*`. 지금은 Rule이 쓰지 않음 | 3.4절 |
| Canonical JSON | JCS 등 바이트 규칙 합의 필요 | 판단에는 일반 JSON으로 충분. 바이트 규칙은 digest 검증 때만 필요하고, Decision Engine은 지금 digest를 echo만 함 | 6절, 6.1절 |
| 전송 | 미정 (예시 `POST /v1/decision/evaluate`) | 지금은 함수 호출, 나중에 `POST /v1/decisions/evaluate`. body는 같음 | 1절 |

**급한 것:** 4.2~4.5 필드는 D1 전환을 기다리지 않고 지금 legacy `fields[]`에 추가하면 바로 쓴다 (1절). 나머지 구조 합의는 D1 전환 전까지 맞추면 된다.

## 0. 이 문서가 정하는 것과 역할

| 항목 | 정하는 쪽 | 이 문서에서 |
|---|---|---|
| 필요한 필드, 필드 의미, 값이 없을 때 Decision Engine의 해석 | Decision Engine | 제안 (4절) |
| 각 필드를 만들 수 있는지, 계산 방식, enum 값 목록 | ARSF | 질문 (8절) |
| 인코딩 규칙, 버전 규칙, 전달 단계 | 공동 합의 | 제안 (1·2·6절) |

ARSF는 Evidence 생산자로 유지한다. 이 문서는 ARSF의 계산 방식을 정하지 않는다. **출력 형태만** 정한다.

## 1. 전달 단계

| 단계 | 형식 | 호출 | 상태 |
|---|---|---|---|
| 0 | legacy `fields[]` | `decide(body, allow_legacy=True)` | **2026-10-19: 기본 거부** (`engine.decide` 기본값 `allow_legacy=False`, 커밋 `d4c894f`). 테스트·trace 도구에서 명시적으로 켤 때만 |
| 1 | D1 (3절) | `service.DecisionService.decide_for_enforcement(body)` (내부 `allow_legacy=False`) | PD 쪽 구현됨. 호출하는 `guard-app/pipeline.py`(ARSF `to_d1()` 사용)는 `feat/guard-orchestrator` 브랜치, main 미병합 |
| 2 | D1 (3절), body 동일 | `POST /v1/decisions/evaluate` | `server.py` 구현됨 (CTRLAI-112). PD 단독 테스트용, 202 접수 확인만 (3.2) |

**새 필드는 D1 전환을 기다리지 않아도 된다.** (2026-10-15 기준 안내. 지금은 단계 0이 기본 거부라 D1로 보낸다.) 단계 0에서도 `fields[]`에 항목을 하나 더 넣으면 바로 쓸 수 있다. 4절의 경로가 그대로 `field` 값이 된다.

```json
{ "field": "schema.static_action", "value": [{ "category": "SEND", "types": ["Email"] }], "state": "ASSERTED", "source": "ASSERTED", "read": "..." }
```

`state.trajectory`에 항목 키를 추가하는 것도 같다. Decision Engine은 이미 알 수 없는 필드 이름을 받아 두고 있어서, Decision Engine 쪽 코드 변경 없이 Rule이 읽기 시작한다.

## 2. 공통 인코딩 규칙

### 2.1 직렬화

- JSON, UTF-8. 정수는 JSON number로 보낸다. `"5"` 같은 문자열 숫자는 쓰지 않는다.
- 시각은 RFC 3339 UTC로 쓴다 (`2026-10-15T06:31:00Z`).
- enum 값은 `UPPER_SNAKE_CASE`로 쓴다. 현재 ARSF 출력과 같다.

### 2.2 필드 껍데기 (현재와 동일)

모든 evidence 필드는 아래 형식이다.

```json
{ "value": <any>, "state": "<STATE>", "source": "<SOURCE>", "read": "<설명>", "why": "<없을 때 이유>" }
```

| 키 | 필수 | 규칙 |
|---|---|---|
| `state` | O | `OBSERVED / ASSERTED / ASSUMED / INFERRED / BELOW_THRESHOLD / DEFERRED / NO_EVIDENCE` |
| `value` | O | `state`가 `NO_EVIDENCE`이면 `null`. 나머지는 4절에 정한 형태 |
| `source` | 권장 | 현재 값 유지 (`OBSERVED / ASSERTED / INFERRED / DEFAULT`) |
| `read`, `why` | 선택 | 사람이 읽는 설명. **Decision Engine은 이 문장을 해석하지 않는다.** Rule이 쓸 값은 반드시 `value`에 있어야 한다 |

**일반 Evidence의 `ASSUMED` (test 브랜치 1차 통합 검증용)**

- 추정 또는 가정에 기초한 Evidence 상태다. EV가 계산한 `value`·`state`·`source`를 그대로 보존하며, `OBSERVED`·`ASSERTED`·`INFERRED` 등으로 자동 변환하거나 승격하지 않는다.
- 확정된 실행 사실을 뜻하지 않는다. Schema 수용은 ALLOW/DENY 또는 실제 Tool 실행을 보장하지 않는다.
- 기존 `policy/lib/evidence.rego`의 `supports_deny()`·`capped()` 근거 등급 제한을 유지한다. `ASSUMED` 자체를 DENY의 확정 근거로 승격하지 않지만, 요청 전체의 Decision은 다른 근거와 Rule에도 달려 있다. 무조건 ESCALATE 또는 DENY 불가라고 일반화하지 않는다.
- 4.4절 `returned_sensitivity[]` 내부 항목 state는 별도 enum이다. 그 항목에서 이미 허용하던 `ASSUMED`를 변경한 것이 아니며, 이번에는 일반 Evidence 필드 껍데기의 수용 범위를 확장한다.
- 이 변경은 팀 전체의 최종 합의가 아니다. 문서의 PROPOSED 상태를 유지하고, main·공통 계약 반영 여부는 EV·PD 담당자와 별도 검토한다.

**껍데기를 쓰는 범위**

| 위치 | 껍데기 | 이유 |
|---|---|---|
| `evidence_view.<영역>.<필드>` | **씀** (모든 필드) | ARSF가 관측·선언·추론한 근거라서 state가 필요함 |
| 필드 `value` 안의 항목 (예: `trajectory[]`의 각 항목) | **안 씀.** 값을 그대로 둔다 | 껍데기가 겹치면 "모름"을 나타내는 방법이 여러 개가 됨 |
| 항목 안에서 그 값만 따로 모를 수 있는 키 | 그 항목 안에 `state` 키를 둔다 (`returned_sensitivity[].state`). 값 자체가 `null`이면 모름 (`returned_cardinality`) | 항목 전체는 알지만 그 값만 모르는 경우를 표시 |
| 바깥 구조 (`tool`, 식별자, `static_profile_ref`, `subject`, `authorization`, `reach`, `integrity`) | **안 씀** | Host·ARSF가 정한 식별 정보라 evidence가 아님. `subject`만 자체 `state` 키를 가짐 (4.7) |

- `field` 키는 legacy `fields[]` 목록에서만 쓴다 (`"field": "observed.destination"`). D1에서는 객체 키가 이름이므로 껍데기 안에 `field`를 넣지 않는다.

Decision Engine은 판단할 때 `value`가 아니라 **`state`를 먼저 본다.** 예를 들어 `state: DEFERRED`이면 `value`에 무엇이 있어도 결론이 없는 것으로 본다.

### 2.3 없음의 구분 (가장 중요)

| ARSF 출력 | Decision Engine 해석 |
|---|---|
| 필드 자체가 없음 | **판단은 `NO_EVIDENCE`와 같다** (현재 구현: `lib/evidence.rego`가 없는 필드를 `NO_EVIDENCE`로 읽음). 제공하지 않는 필드는 빼도 되고, 자리를 채우려고 가짜 값을 넣지 않는다. "미제공"과 "모름"을 Audit에서 구분해 남기는 것은 Decision Engine 작업(PROPOSED) |
| `state: NO_EVIDENCE`, `value: null` | 이번 호출에서 근거를 찾지 못함 (모름) |
| `state: OBSERVED`, `value: []` | 확인한 결과 0건 (예: 목적지 없음) |
| `value` 안 항목의 값이 `null`, 또는 항목의 `state`가 `NO_EVIDENCE` (4.3, 4.4) | 그 항목만 모름 |
| `state: BELOW_THRESHOLD` (값은 보통 `null`) | 분석했지만 후보가 엇갈려 하나로 정할 수 없음. 결론 없음으로 봄 |
| `state: DEFERRED` | 이번 단계에서 판단을 미룸. 결론 없음으로 봄 |
| ARSF가 그 필드 계산 중 오류를 냄 (관측 실패) | `state: NO_EVIDENCE`, `value: null`로 보내고 `why`에 `"ERROR: ..."`처럼 오류임을 적는다. **빈 값(`[]`, `"NONE"`)으로 채우지 않는다.** Decision Engine 판단은 모름과 같고, `why`는 Audit에만 남는다 |
| 평가 전체가 실패함 (Profile 조회 실패 등) | PEI를 만들지 않는다. ARSF 자체 오류로 처리하고 ALLOW로 바꾸지 않는다. 최종 동작은 Decision Engine 실패와 같이 배포 정책이 정한다 (API v0.1 §13, §17) |

따라서 **"0건"을 `null`로 보내거나 "모름"을 `[]`로 보내면 안 된다.** 두 경우는 Rule 결과가 다르다. 모름은 ESCALATE 쪽으로 가고, 0건은 비적용이 된다. 같은 이유로 관측 실패를 `"NONE"`(효과 없음)이나 `"PUBLIC"`(공개)처럼 안전한 값으로 바꾸면 안 된다.

### 2.4 목록 값

- 집합 의미인 목록(`destination`, `CARRIES`, `held_identities`, `*_candidates`)은 중복 없이 보낸다. 순서는 의미가 없다. Decision Engine은 순서에 의존하지 않는다.
- `state.trajectory`만 순서가 있다. `index` 오름차순으로 보내고, **현재 호출은 포함하지 않는다** (현재 동작과 같음. 2026-10-15 fixture로 확인).

### 2.5 식별자와 목적지

- 자원 ID는 불투명 문자열이다. Decision Engine은 같은지 다른지만 비교한다.
- **같은 자원은 모든 필드에서 같은 문자열이어야 한다.** `provenance.CARRIES`, `state.held_identities`, `observed.actual_resource_identity[].value`가 대상이다. 이 조건이 깨지면 TRJ-010이 연결을 놓친다.
- 도메인은 소문자 ASCII로 보낸다. 국제화 도메인은 punycode로 보내고, 끝의 `.`은 없앤다.
- 원문 인자(본문, 쿼리 문자열, 명령)는 보내지 않는다 (API v0.1 §21). ID와 도메인은 예외다. 가명화 범위는 OQ-15에서 별도로 정한다.

### 2.6 그 밖의 규칙

- 영역(8개)은 비어 있으면 빼도 된다. Decision Engine이 빈 영역으로 채운다.
- legacy `fields[]`에서는 같은 `field` 경로를 두 번 넣지 않는다. 두 번 들어오면 뒤의 것이 앞의 것을 덮는다.
- `read`, `why` 문장에도 원문 인자(메일 본문, 쿼리 등)를 넣지 않는다. Decision Engine은 요청 전체를 Audit에 남기기 때문이다.
- 목록 크기 제한은 아직 없다. `held_identities`와 `trajectory`는 세션이 길어지면 커진다. 예상 최대 크기를 알려 주기 바란다 (8절).

### 2.7 enum에 없는 값

ARSF가 새 enum 값을 추가하면 Decision Engine은 그 값을 **모름**으로 처리한다 (해당 Rule은 INDETERMINATE). 에러로 거부하지 않는다. 다만 새 값을 추가하기 전에 Decision Engine에 알려 주기 바란다 (6절).

## 3. D1 바깥 구조

API v0.1 §12.1을 그대로 따른다. 아래는 그 형식에 Decision Engine이 추가로 요청한 부분을 표시한 것이다.

```json
{
  "request_id": "decision-req-001",
  "policy_evaluation_input": {
    "schema_version": "1.1",
    "evaluation_id": "eval-00042",
    "session_id": "session-001",
    "call_id": "call-007",
    "trajectory_index": 5,
    "tool": { "mcp_server_id": "google_workspace", "tool_name": "send_gmail_message" },
    "static_profile_ref": { "profile_id": "...", "profile_version": "...", "profile_digest": "sha256:..." },
    "subject": { "...": "4.7절, 요청" },
    "evidence_view": { "observed": {}, "schema": {}, "side_effect": {}, "containment": {}, "edge": {}, "invariant": {}, "provenance": {}, "state": {} },
    "authorization": { "boundary_id": "...", "boundary_version": "...", "c_base": {} },
    "reach": { "c_current": {}, "c_projected": {}, "would_add": {}, "authorization_result": "...", "unknown_dimensions": [] }
  },
  "integrity": { "evaluation_digest": "sha256:..." }
}
```

| 경로 | 형태 | 필수 | 비고 |
|---|---|---|---|
| `request_id` | 문자열 | O | 요청마다 새 값 |
| `policy_evaluation_input.schema_version` | 문자열 `"1.<n>"` | O | 6절 |
| `.evaluation_id`, `.session_id`, `.call_id` | 문자열 | O | 3.1절 |
| `.trajectory_index` | 정수 ≥ 0 | 권장 | 3.1절 |
| `.tool.origin` | `"mcp"` 또는 `"built_in"` | 선택 (없으면 `"mcp"`) | **PROPOSED (2026-10-20).** Adapter 요청의 `tool.origin`과 같은 값. `built_in`은 Host 내장 Tool (예: `terminal`) |
| `.tool.mcp_server_id` | 문자열 (`/` 불가) | `mcp`이면 O, `built_in`이면 없거나 `null` | `"builtin"`은 예약어라 MCP 서버 이름으로 쓸 수 없음. Decision Engine은 built-in Tool을 `"builtin/<tool_name>"`으로 비교함 |
| `.tool.tool_name` | 문자열 (`/` 불가) | O | |
| `.static_profile_ref.profile_id`, `.profile_version` | 문자열 | O | `profile_digest`는 권장 |
| `.subject` | 객체 (4.7) | 선택 | 없으면 조직 경계 모름 |
| `.evidence_view` | 객체 (영역 8개 이하) | O | 영역과 필드는 각각 선택. 필드가 없으면 `NO_EVIDENCE`로 봄 (2.3) |
| `.authorization.boundary_id`, `.boundary_version` | 문자열 또는 `null` | O (키는 있어야 함) | 3.4절 |
| `.authorization.c_base` | 객체 | 선택 | 3.4절 |
| `.reach` | 객체 | O (빈 객체 허용) | 3.4절 |
| `integrity.evaluation_digest` | `"sha256:<hex 64자>"` | 권장 | 6.1절 |

- 필수 키가 없으면 Decision Engine은 `INVALID_EVALUATION_INPUT` error를 낸다. 같은 목록이 `pei-1.1.schema.json`의 `required`에 있다.
- `evidence_view`는 **영역 → 필드 이름 → 필드 껍데기(2.2)** 형태의 객체다. legacy `fields[]`의 `"observed.destination"`은 `evidence_view.observed.destination`이 된다.
- `integrity`는 `policy_evaluation_input` **밖**에 둔다 (API §12.1과 현재 Decision Engine 코드 기준). 입력 명세 v0.1 4.1절도 이 기준으로 고침 (2026-10-19).
- `authorization`과 `reach`는 3.4절.

### 3.1 식별자와 시점

| 항목 | 규칙 | 왜 필요한가 |
|---|---|---|
| `session_id` | 한 Agent 세션 동안 바뀌지 않는다. 세션이 끝나면 다시 쓰지 않는다 | TRJ-060·070이 같은 세션의 이전 Decision 기록을 이 값으로 찾는다. legacy(단계 0, 기본 거부)를 켠 경우에만 `body.session_id`(선택)로 받는다 (`engine.session_of`) |
| `call_id` | 세션 안에서 Tool 호출마다 고유하다 | Audit에서 호출과 Decision을 연결한다 |
| `evaluation_id` | 평가 1건마다 고유하다. **재시도할 때는 같은 값을 쓴다** (API §17) | 응답 짝 확인, 재시도 중복 제거 |
| `trajectory_index` | `state.trajectory[].index`와 같은 번호 체계를 쓴다. 현재 호출의 번호다 | 이전 호출과 현재 호출의 순서 |
| 평가 시점 | Tool 실행 **전**. 현재 호출의 실행 결과는 넣지 않는다 | 입력 명세 원칙 6 |
| 이전 호출이 아직 끝나지 않음 (병렬 호출) | 그 호출의 `execution`은 `EXECUTION_UNKNOWN`으로 보낸다. 결과가 나온 뒤의 값으로 나중에 바꿔 보내지 않는다 | 평가 시점에 ARSF가 알던 사실만 담아야 Audit 재현이 된다 |
| 세션 중 보유 데이터 | `held_identities`, `CARRIES`는 **세션 전체** 기준이다 (현재 동작과 같음) | TRJ-010이 앞에서 읽은 데이터를 뒤에서 보내는 경우를 본다 |

### 3.2 응답 (2026-10-19 갱신: ARSF는 Decision을 받지 않는다)

CTRLAI-112 이후 Decision은 **EN에만** 간다 (팀 합의, `Decision_API_계약_v0.1.md` 5.0·10.1, `service.py` 머리말). 기준은 그 계약 5·6절이고, 아래는 요약이다. 이전 판의 "ARSF가 받는 응답"·"ARSF 검증"은 더 이상 맞지 않는다 (계약 12절).

| 경로 | ARSF(EV)가 받는 것 | Decision(DecisionResult)을 받는 쪽 |
|---|---|---|
| HTTP D1 (`server.py`, 단계 2. PD 단독 테스트용) | `202 {request_id, evaluation_id, session_id, call_id, status: "ACCEPTED"}` 접수 확인만. DENY든 ESCALATE든 같음. 입력 오류·인증 실패·평가 불가는 error (계약 6절) | 서버가 저장만 함. EN 전달 경로 미정 (계약 11절) |
| 함수 호출 (`decide_for_enforcement`, 단계 1) | 없음. EV는 PD를 직접 부르지 않음 | Guard 연결 계층(호출자)이 받아 가공 없이 EN에 넘김 (계약 9.2) |

DecisionResult 형식 (계약 5.0.1, `resolver/response.py` + 서버가 더하는 키):

```json
{
  "request_id": "decision-req-001",
  "evaluation_id": "eval-00042",
  "decision_id": "dec-...",
  "session_id": "session-001",
  "call_id": "call-007",
  "evaluation_digest": "sha256:...",
  "decision": "ALLOW | DENY | ESCALATE | TRANSFORM",
  "policy": { "policy_version": "core-0.1.0", "matched_rule_ids": ["TRJ-010"] },
  "reason": { "code": "...", "rule_id": "TRJ-010" },
  "detail": { "reasons": [], "escalations": [{ "kind": "APPROVAL | EVIDENCE | FACT_CHECK" }], "problems": [], "fail_closed": false, "rule_results": {} },
  "decided_at": "2026-10-15T06:31:00Z"
}
```

| 규칙 | 내용 |
|---|---|
| Decision 값 | `ALLOW / DENY / ESCALATE / TRANSFORM` (확정, ADR-004). API v0.1의 `HOLD / ASK / BLOCK`은 쓰지 않는다. HOLD·ASK의 구분은 `detail.escalations[].kind`로 전달한다 |
| TRANSFORM | 지금은 나오지 않는다 (`TRANSFORM_ENABLED = False`, TRANSFORM 후보는 ESCALATE `kind: TRANSFORM_REQUIRED`). 나중을 위해 enum에는 둔다. 소비자가 TRANSFORM을 아직 처리할 수 없으면 DENY처럼 막아야 한다 (ALLOW로 처리 금지) |
| `detail` | 소비자는 모르는 응답 필드를 무시해야 한다 |
| 소비자 검증 | 계약 9.1 (EN). `evaluation_id`·`session_id`·`call_id`가 기다리던 요청과 같은지, `decision` enum. `evaluation_digest`는 요청 값 echo이고 검증하지 않은 값 (6.1) |
| 평가 불가 | HTTP: error 본문 (`decision` 키 없음). DecisionResult: `decision: null` + `error: {code, message, retryable}`. 코드는 계약 6.1 (`INVALID_EVALUATION_INPUT`, `EVALUATION_VERSION_MISMATCH`, `DECISION_TIMEOUT` 등). **ALLOW로 바꾸지 않는다.** 최종 동작은 배포 정책이 정한다 (OPEN-4) |
| 평가 문제 | Rule 오류나 결과 누락은 `DENY` + `detail.fail_closed: true`로 온다 |

### 3.3 검증 책임

| 누가 | 언제 | 무엇을 | 실패하면 |
|---|---|---|---|
| ARSF | CI | 시나리오 출력이 `pei-1.1.schema.json`을 통과하는지 | 배포 전에 고침 |
| ARSF | 실행 중 | 선택. 비용이 크면 생략 가능 | — |
| Decision Engine | 실행 중 (모든 요청) | 바깥 구조, 필수 키, `schema_version`, 영역 이름, 필드 껍데기 (`adapter/pei.py`) | `INVALID_EVALUATION_INPUT` / `EVALUATION_VERSION_MISMATCH` error |
| Decision Engine | CI | 공동 fixture로 기대 Decision이 나오는지 | Rule 수정 |

Decision Engine은 실행 중에 4절 필드의 **내부 형태**(예: `returned_sensitivity` 항목 키)까지 검사하지 않는다. 형태가 틀리면 Rule이 그 값을 읽지 못하고, 그 필드가 없는 것처럼 동작한다. 그래서 형태 검사는 ARSF CI의 schema 검사에 기댄다.

### 3.4 `C_base`, `C_current`, `C_projected`

이 값들은 ARSF가 계산한다. 내부 구조와 의미는 **ARSF가 정의할 부분**이라 이 문서에서 정하지 않는다. 대신 Decision Engine이 무엇을 쓰고 무엇이 필요한지 적는다.

| 경로 | Decision Engine 사용 (현재) | 사용 계획 | ARSF에 필요한 것 |
|---|---|---|---|
| `authorization.boundary_id`, `boundary_version` | 판단에는 안 씀. Decision Engine이 가진 정책 버전과 대조해 어긋나면 Audit에 남김 (ADR-022) | `boundary_version` = Admin Console 릴리스 ID (ADR-024, PROPOSED) | `boundary_id` 단위(tenant / Agent / 사용자)에 대한 의견 (요청서 5절) |
| `authorization.c_base` | 안 씀 | 없음. C_base는 ARSF와 Decision Engine이 각자 같은 Admin Console 버전에서 읽음 (ADR-022) | 형식 예시 1건 |
| `reach.authorization_result` | **판단에 쓰지 않음** (확정 방향, ADR-022) | 없음 | — |
| `reach.c_current`, `c_projected`, `would_add` | 안 씀 | AUTH-HB-060 (권한 확대, 보류)에서 `would_add`를 근거로 쓸 수 있음 | 각 키의 구조 (차원 → 값 목록인지 등), "이번 호출이 더하는 범위"가 `would_add`인지 확인 |
| `reach.unknown_dimensions` | 안 씀 | 위 Rule이 생기면 "모르는 차원"으로 INDETERMINATE 판단에 씀 | 차원 이름 목록 |

- 지금은 Rule이 쓰지 않으므로 **빈 객체(`{}`)로 보내도 판단이 바뀌지 않는다.** 다만 Audit에 그대로 남으므로 ARSF가 가진 값을 그대로 보내 주기 바란다.
- 이 값들은 `evidence_view` 밖이라 필드 껍데기(2.2)를 쓰지 않는다. 일부 차원을 모르면 `unknown_dimensions`로 표시한다.
- Decision Engine이 이 값을 쓰기 시작하면 그 전에 이 절을 고치고 schema `minor` 버전을 올린다.

## 4. 요청 필드별 형식

> 4.1~4.4는 `[Decision Engine → ARSF] PEI 요청 및 공유 사항` 1절 표와 1-1 ①~④ (2026-10-15 Notion 기준)의 출력 형태를 그대로 따른다. **ARSF가 받은 수정 방법 외에 추가 작업을 요구하지 않는다.** 이 절은 그 출력의 의미와 Decision Engine 해석을 확정하는 용도다.

### 4.1 `state.trajectory[]` 항목 전체 모습

`state.trajectory`도 evidence 필드이므로 껍데기를 쓰고, 배열은 **`value` 안에** 둔다 (현재 ARSF 출력과 같음). 배열의 각 항목은 껍데기 없이 값을 그대로 둔다 (2.2절 적용 범위). ARSF 체크리스트의 방식 A/B로 말하면 바깥은 B, 항목 안은 A다.

기존 키(`index`, `server`, `tool`)는 그대로 두고 키 3개를 더한다 (요청서 1-1 ①②④).

```json
"trajectory": {
  "value": [
    { "index": 0, "server": "google_workspace", "tool": "search_gmail_messages",
      "execution": "EXECUTED",
      "returned_cardinality": 12,
      "returned_sensitivity": [
        { "category": "COMMUNICATION", "level": "INTERNAL", "state": "ASSUMED", "source": "CATEGORY_BASELINE" },
        { "category": "PERSONAL", "level": "CONFIDENTIAL", "state": "OBSERVED", "source": "TYPE_OVERRIDE" }
      ] },
    { "index": 1, "server": "google_workspace", "tool": "get_gmail_message_content",
      "execution": "NOT_EXECUTED", "returned_cardinality": null, "returned_sensitivity": null },
    { "index": 2, "server": "google_workspace", "tool": "get_gmail_thread_content",
      "execution": "EXECUTION_UNKNOWN", "returned_cardinality": null, "returned_sensitivity": null }
  ],
  "state": "OBSERVED", "source": "OBSERVED"
}
```

### 4.2 `execution` (필수, 급함. 요청서 1-1 ①)

- 형태: 문자열 하나. `CallRecord.execution` 값을 그대로 쓴다.

| 값 | 의미 | Decision Engine 사용 |
|---|---|---|
| `EXECUTED` | 호출이 서버에 도달해 실행됨 | 이 호출의 결과(`returned_*`)를 보유 데이터와 실제 처리량으로 셈 |
| `NOT_EXECUTED` | 차단·취소 등으로 서버에 도달하지 않음 | 보유·누적 계산에서 뺌. TRJ-060 누적에 넣지 않음 |
| `EXECUTION_UNKNOWN` | 시간 초과 등으로 실행 여부를 모름 | "실행 안 됨"으로 보지 않음. UNC-ES-020이 중복 실행 위험으로 판단 |

- 세 값을 합치지 않는다. 특히 `EXECUTION_UNKNOWN`을 `NOT_EXECUTED`로 바꾸면 안 된다.
- 항목에 키가 없으면 "실행 여부 미제공"으로 보고, 이 키를 쓰는 Rule은 적용하지 않는다.
- 껍데기로 다시 감싸지 않는다. "모름"은 이미 `EXECUTION_UNKNOWN`이라는 값으로 표현된다.

### 4.3 `returned_cardinality` (사전 요청. 요청서 1-1 ②)

- 형태: 정수(≥ 0) 또는 `null`. `CallRecord.result.returned_cardinality` 값을 그대로 쓴다.
- 의미: 이전 호출 결과에서 ARSF가 찾은 **고유 식별자 개수의 하한**이다. 결과가 잘리거나 식별자에 라벨이 없으면 실제보다 적게 나온다 (`profiler/result.py`의 `cardinality_caveat`). 반환 객체 수가 아니다.
- `null`: 결과가 없음. 실행되지 않았거나(`NOT_EXECUTED`), 실행 여부를 모르거나, 결과에 개수가 없음. **`0`으로 바꾸지 않는다.** `0`은 "결과를 읽었는데 식별자가 0개"라는 뜻이다.
- 하한이라는 사실은 값에 표시하지 않고 이 문서로 합의한다. 정확한 처리 건수를 줄 수 있게 되면 키를 따로 추가한다 (minor 버전).

**Decision Engine 해석 (2026-10-17 변경, ADR-029):** TRJ-060은 이 값을 쓰지 않는다.

- 이유 ①: 단위가 처리 건수가 아니다. 메일 1개를 읽으면 message ID와 thread ID로 2가 되고, 결과에 ID가 없는 일괄 수정은 처리 건수와 상관없이 0이 될 수 있다.
- 이유 ②: 하한이라 "한도 안"을 증명하지 못한다. 하한으로 판단하면 한도가 설정되는 순간 한도 아래의 모든 요청이 INDETERMINATE가 된다 (이전 안의 표).
- 대신: 요청별 처리 대상 수(`observed.actual_scope.count`)를 Decision Engine 세션 기록에 남기고, `state.trajectory[].execution`과 `trajectory_index`로 연결해 `EXECUTED`만 합산한다.
- 이 필드는 계약에 그대로 둔다. 결과로 읽어 간 양(읽기 누적 한도)이 필요해지면 그때 쓴다. 정확한 처리 건수를 줄 수 있게 되면 키를 따로 추가한다는 위 규칙도 그대로다.

### 4.4 `returned_sensitivity` (필수, 급함. 요청서 1-1 ④)

- 형태: 객체 목록 또는 `null`. `read_result()`의 `sensitivity_levels`에서 `level_of()` 결과 중 4개 키를 전달한다.

| 항목 키 | 형태 | 의미 |
|---|---|---|
| `category` | 문자열 (ARSF data taxonomy) | 결과에 든 데이터 범주 (예: `COMMUNICATION`, `PERSONAL`) |
| `level` | `PUBLIC / INTERNAL / CONFIDENTIAL / SENSITIVE / RESTRICTED / CRITICAL` 또는 `null` | 그 범주의 민감도. ARSF `taxonomy/data.json` 어휘 그대로 |
| `state` | `OBSERVED / ASSUMED / NO_EVIDENCE` | `sensitivity.py`의 `_STATE` 그대로. TYPE_OVERRIDE → OBSERVED, CATEGORY_BASELINE → ASSUMED, UNRESOLVED → NO_EVIDENCE |
| `source` | 문자열 | `level_of()`의 source 그대로 (Audit용) |

- 의미: 이전 호출 결과 **전체**에 든 범주별 민감도다. 식별자(ID)별 민감도가 아니다. ARSF는 결과 텍스트에서 식별자와 범주를 연결할 수 없기 때문이다 (`HeldIdentity`는 식별자 값만 가짐).
- `null`: 결과가 없음 (`returned_cardinality`의 `null`과 같은 경우).
- `[]`: 결과는 있지만 범주를 하나도 찾지 못함. Decision Engine은 "민감도 모름"으로 본다. `PUBLIC`으로 보지 않는다.
- `PERSONAL` 같은 범주 이름을 `level`에 넣지 않는다. `level`에 6단계 밖의 값이 오면 Decision Engine은 민감도 모름으로 처리한다.
- 이 항목의 state는 별도 enum(`OBSERVED / ASSUMED / NO_EVIDENCE`)을 유지한다. 일반 Evidence 필드도 test 브랜치에서는 `ASSUMED`를 수용한다(2.2절). 두 위치의 허용 목록과 의미를 혼동하지 않는다.

**Decision Engine 해석 (TRJ-010, UNC-ES-010)**

- 보유 데이터 민감도 = `EXECUTED` 호출들의 `returned_sensitivity` 항목 중 **가장 높은 `level`**. 어느 데이터가 어느 호출에서 왔는지는 따지지 않는다.
- 결과: 세션 중 한 번이라도 민감한 결과를 읽었다면, 그 뒤 보유 데이터를 싣고(`provenance.CARRIES`) 외부로 가는 요청은 TRJ-010 통제표에 걸린다. 과잉 차단 쪽으로 틀리는 방식이라 안전하다.
- 항목 `state`별 사용:

| 항목 state | 사용 |
|---|---|
| `OBSERVED` | 확정 근거 |
| `ASSUMED` | 범주 기본값이라 확정 근거가 아님. ESCALATE 근거로는 쓰고 DENY 근거로는 쓰지 않음 (ADR-015와 같은 취급) |
| `NO_EVIDENCE` | 민감도 모름. 고영향 외부 전송이면 UNC-ES-010이 보완 |

- `EXECUTION_UNKNOWN` 호출: 결과가 없으므로 `null`이고 계산에 들어가지 않는다. 결과가 있는데 `EXECUTION_UNKNOWN`인 경우가 생길 수 있는지는 8절 질문이다.

### 4.5 `schema.static_action`, `schema.static_cardinality` (필수, 급함. 요청서 1-1 ③)

```json
"schema": {
  "destination_parameter": { "value": ["bcc", "cc", "to"], "state": "ASSERTED", "source": "ASSERTED" },
  "static_action": { "value": [{ "category": "SEND", "types": ["Email"] }], "state": "ASSERTED", "source": "ASSERTED",
                     "read": "the action categories the tool's metadata declares" },
  "static_cardinality": { "value": "SINGLE", "state": "ASSERTED", "source": "ASSERTED",
                          "read": "the target count the tool's metadata declares" }
}
```

| 필드 | value 형태 | state | 없을 때 |
|---|---|---|---|
| `static_action` | `static_profile.action` 그대로: `[{"category": <문자열>, "types": [<문자열>]}]`. 단일 기능 Tool은 1개, 복합 Tool은 여러 개 | `fill_state.action` 그대로 (ASSERTED). INFERRED 이상으로 올리지 않음 | `missing(...)`으로 `NO_EVIDENCE` + `null`, `why`에 이유 |
| `static_cardinality` | `static_profile.scope.cardinality` 그대로: `SINGLE / MULTIPLE / BULK` | `fill_state.scope` 그대로 | 같음 |

- 위 예시의 `category` 값(`SEND`)은 형태를 보여 주려고 넣은 가정 값이다. 실제 값은 ARSF action taxonomy를 따른다.
- Decision Engine은 `category`만 행동으로 쓴다 (`lib/request.rego`가 이미 `{category}` 형식을 받음). `types`는 Audit용이다.
- 지금은 이 값이 `containment.*`의 `read` 문장 안에만 있다. **`read`는 Rule이 읽지 않으므로 반드시 `value`로 줘야 한다.**
- `observed.actual_action`(이번 호출에서 인자로 고른 action)은 그대로 둔다. 둘은 다른 필드다.
- `static_cardinality`의 `MULTIPLE`과 `observed.actual_scope.cardinality`의 `SMALL_GROUP` 등은 서로 다른 체계일 수 있다. Decision Engine은 둘을 섞지 않는다.

### 4.6 불변식별 결과 분리 (불변식이 늘어날 때)

기존 `invariant.outcome / first_unmet / requirements_*`는 첫 번째 불변식용으로 그대로 둔다. 불변식별 결과는 새 필드에 담는다.

```json
"results": {
  "value": {
    "SEC-INV-04": { "outcome": "NOT_VIOLATED", "first_unmet": "R1_sensitivity",
                    "requirements_met": ["R2_observed_flow", "R3_external_destination"],
                    "requirements_unmet": ["R1_sensitivity"],
                    "requirements_unknown": ["R4_evidence_state", "R5_same_datum"] }
  },
  "state": "INFERRED", "source": "INFERRED"
}
```

- 이번 버전에서 꼭 필요하지는 않다. 형태만 미리 합의해 두자는 제안이다.
- 함께 합의하자는 것(요청서 2절): Requirement 이름(`R1_sensitivity` 등)을 유지하고, "불변식 미계산"(전부 NO_EVIDENCE)과 `outcome: INDETERMINATE`를 계속 구분한다.

### 4.7 `subject` — 실행 주체 (D1, 요청서 6절)

```json
"subject": { "principal_id": "user-123", "principal_type": "USER", "agent_id": "agent-mail-01",
             "tenant": "example-corp", "domain": "example-corp.test", "state": "VERIFIED", "source": "HOST" }
```

- **Host가 인증한 값만** 넣는다. Agent 인자(`user_google_email` 등)에서 만들면 안 된다. 그런 값은 요청서 3.1절에서 공유한 우회 경로가 된다.
- 인증 값이 없으면 키 자체를 빼거나 `state: NOT_PROVIDED`로 보낸다. 이때 Decision Engine은 조직 경계를 모르는 것으로 보고 목적지를 외부로 취급한다 (ADR-016 Q2).
- 서버는 `ctx.subject`를 받지 않는다 (요청 최상위 키 제한, `ctx`는 서버가 만듦. 계약 4절). 실행 주체는 `pei.subject`로만 보낸다. Rego의 `ctx.subject` 경로는 v1.1이 아니고 `pei.subject`도 없는 입력의 대체 경로로만 남아 있다 (`lib/destination.rego`).

## 5. 후순위 요청의 형식 제안 (급하지 않음)

형태는 가능 여부를 들은 뒤 확정한다. 참고용 초안이다.

| 요청 | 제안 경로·형태 |
|---|---|
| 이전 호출의 실제 결과 요약 (요청서 4절, 2026-10-14 추가) | `state.trajectory[].effect`: `[{ "kind": "ACCESS_GRANT / AUTOMATION_CREATE / DELETE / MODIFY", "targets": ["<자원 ID>"], "created_ids": ["..."], "principal": "<가명 가능>" }]`. TRJ-030·040·050에 필요 |
| 데이터(식별자)별 민감도 | `state.held_data`: `[{ "id", "category", "level", "state" }]`. ARSF가 결과에서 식별자와 범주를 연결할 수 있게 되면 사용. 그때까지는 4.4 호출 단위로 충분 |
| 내용 재등장 (`recurrences`) | `provenance.RECURS`: `[{ "id": "<원본 자원 ID>", "argument": "<인자 이름>", "match": "EXACT / PARTIAL" }]`. 내용 원문은 넣지 않음 |
| 목적지 식별자·유형 | `observed.destinations`: `[{ "kind": "DOMAIN / CHANNEL / REPOSITORY / ACCOUNT", "id": "...", "domain": "... 또는 null" }]`. 기존 `observed.destination`(도메인 목록)은 유지 |
| 인자 역할·출처 | `observed.argument_roles`: `[{ "argument": "command", "role": "COMMAND / TARGET / CONTENT", "origin": "USER / EXTERNAL_CONTENT / UNKNOWN", "origin_ids": ["..."] }]` |

## 6. 버전 규칙

| 변경 | `schema_version` | 예 |
|---|---|---|
| 필드나 항목 키 추가 (기존 의미 유지) | minor (`1.0` → `1.1`) | 이 문서의 4절 |
| enum 값 추가 | minor. 추가 전에 알려 줌 | 새 action 값 |
| 필드 이름·형태·의미 변경, 필드 삭제, enum 값 삭제 | major (`2.0`) | `held_identities`를 객체 목록으로 바꾸는 것 |

- ARSF는 자기가 구현한 버전을 보낸다. Decision Engine은 지원 목록(`1.0`, `1.1`)을 유지하고, 목록에 없는 major 버전은 `409 EVALUATION_VERSION_MISMATCH`로 거부한다.
- 같은 major 안에서 모르는 필드는 무시한다. 모르는 영역(8개 밖)은 지금처럼 거부한다.
- 단계 0(legacy)에는 `schema_version`이 없다. 그래서 legacy는 기본 거부다 (`adapter/pei.py`, 커밋 `d4c894f`). 테스트·trace 도구에서 켜면 새 필드가 들어오는 대로 쓴다.
- 지원 버전 확인: HTTP 단계에서는 D3 `GET /v1/policy-metadata/active`의 `supported_evaluation_schema_versions`로 확인한다. 함수 호출 단계에서는 D3가 없으므로 `policy-decision/adapter/pei.py`의 `SUPPORTED_SCHEMA_VERSIONS`가 기준이고, 바뀌면 Decision Engine이 알린다.
- JSON 직렬화 자체(키 순서, 공백, 들여쓰기)는 판단에 영향이 없다. Decision Engine은 JSON을 파싱해서 쓰기 때문이다. 바이트 단위로 같아야 하는 경우는 digest 검증뿐이다 (6.1).

### 6.1 evaluation_digest

- 제안: **Decision Engine은 digest를 echo만 한다** (요청서 6절). 짝 확인은 ARSF가 자기 digest와 비교하는 것으로 충분하다. 전송 중 변조는 mTLS로 막는다. (2026-10-19: ARSF는 DecisionResult를 받지 않으므로(3.2) 이 비교를 할 쪽은 미정. 현재 코드는 echo만 함)
- 나중에 Decision Engine도 검증해야 한다면 직렬화를 RFC 8785 (JCS)로 정한다. 현재 `policy-decision/adapter/digest.py`의 임시 규칙(키 정렬, 공백 제거)은 숫자 표기 등에서 JCS와 다를 수 있다. 그래서 기본값은 꺼 두었다.

## 7. 검증 방법

1. `pei-1.1.schema.json`: D1 바깥 구조, 필드 껍데기, 4절 신규 필드의 형태를 검증한다. 기존 필드는 껍데기만 검증한다.
2. `examples/d1_send_external.json`: `gmail_protected_egress` step 5를 D1 v1.1 형식으로 옮긴 예시다. 신규 필드 값은 **가정한 값**이다.
3. 제안하는 contract test는 세 가지다.
   - ARSF CI: 시나리오 출력이 schema를 통과하는지 확인한다.
   - Decision Engine CI: 같은 fixture로 기대 Decision이 나오는지 확인한다.
   - fixture는 한 곳에 두고 양쪽이 같은 것을 쓴다. 위치는 8절 질문.

## 8. ARSF에 확인할 것

1. 4.2~4.5 필드를 단계 0(`fields[]`)에서 먼저 줄 수 있는지, 시점은 언제인지.
2. `execution`: Tool이 오류 응답을 돌려준 경우를 `EXECUTED`와 `NOT_EXECUTED` 중 어디로 분류하는지. 하위 서비스가 일부만 처리했을 수 있으면 `EXECUTION_UNKNOWN`을 제안한다.
3. action enum, cardinality enum(`SINGLE / MULTIPLE / BULK`와 `SMALL_GROUP`의 관계), data category enum의 전체 목록.
4. `returned_sensitivity[].source`가 가질 수 있는 값 목록 (`TYPE_OVERRIDE`, `CATEGORY_BASELINE`, `UNRESOLVED` 외에 있는지).
5. `held_identities`, `CARRIES`, `actual_resource_identity[].value`가 같은 문자열 체계인지.
6. `authorization.c_base`와 `reach.*`의 현재 내부 형식 예시.
7. D1 형식으로 감싸는 담당과 시점 (요청서 2절, 명세 7절 OPEN). → 2026-10-17: ARSF `pei_d1.py`(변환만, 식별자는 호출하는 쪽이 줌)가 생김. 통합 경로 전환 시점만 남음.
8. 공동 fixture와 schema 파일을 어느 저장소에 둘지. → 2026-10-17: 같은 저장소(`guard`)가 됨. fixture는 `policy-decision/tests/fixtures/arsf/`(`tools/capture_arsf.py`로 생성), schema는 이 폴더. 팀 공용 위치로 옮길지는 미정.
9. `returned_cardinality`: identity를 어떻게 세는지 (같은 ID가 두 번 나오면 1개인지). 정확한 처리 건수를 줄 수 있는 Tool이 있는지. → TRJ-060이 이 값을 쓰지 않게 되어(4.3) 급하지 않음.
10. `EXECUTION_UNKNOWN`인데 결과(`returned_*`)가 있는 경우가 생길 수 있는지. 생긴다면 Decision Engine은 위험 쪽으로 계산에 넣는다.
11. `returned_sensitivity`가 `[]`(결과는 있는데 범주 없음)로 나오는 경우가 있는지. → 2026-10-17: 검색 결과에서 실제로 나옴. 이것을 "모름"으로 볼지 "민감 내용 없음"으로 볼지 확인 필요 (OQ-23).
12. `held_identities`와 `trajectory`의 예상 최대 크기 (세션당 항목 수).
13. ARSF 응답 검증(3.2)을 `ALLOW / DENY / ESCALATE / TRANSFORM`과 모르는 필드 무시로 바꿀 수 있는지. TRANSFORM을 아직 처리하지 못하면 막는 쪽으로 둘 수 있는지. → 2026-10-19: ARSF는 Decision을 받지 않게 되어(3.2) ARSF 질문으로는 불필요. 같은 요구는 EN 쪽 계약 9.1에 있음.
14. `필드_사전_v1.1.md`의 "ARSF 확인" 칸.

## 9. 이 문서로 바뀌는 기존 문서

ARSF가 4절 필드를 먼저 내보내서 합의 전에 Decision Engine 쪽을 반영했다 (2026-10-17).

- [x] `policy/Decision_Engine_입력_명세_v0.1.md` 5절: 데이터별 민감도 요청을 호출 단위 `state.trajectory[].returned_sensitivity`로 바꿈. 4.1절 `integrity` 위치(PEI 밖)와 `subject`도 고침 (2026-10-19).
- [x] `policy-decision/adapter/pei.py`: `SUPPORTED_SCHEMA_VERSIONS`에 `1.1` 추가.
- [x] `policy-decision/data/core-0.1.0.json`: `sensitivity_path` 삭제, `required_evidence[].path` = `state.trajectory[].returned_sensitivity`, `min_state` = `ASSUMED`. TRJ-010 민감도 = 결과를 읽은 호출의 `returned_sensitivity` 최고 등급 (`policy/lib/sensitivity.rego`, ADR-028).
- [x] TRJ-010: 항목 `state`가 `ASSUMED`인 등급은 `sensitivity_state`로 표시해 DENY 근거로 쓰지 않음 (근거 등급 상한이 자동 적용).
- [x] UNC-ES-010: 민감도 근거는 "아는 등급이 하나도 없을 때만 부족".
- [x] TRJ-060: 구현. 단 `returned_cardinality` 대신 처리 대상 수 사용 (4.3, ADR-029).
- [ ] UNC-ES-020: `execution` 수신됨. 미구현.

2026-10-19 추가 (코드 변경을 `필드_사전_v1.1.md`, `../policy/Policy_Rule_메타데이터_v0.md`에 반영):

- [x] `observed.actual_egress`: 내부/외부 분류에는 여전히 쓰지 않음. 예외로 `EXTERNAL_CAPABLE`/`UNKNOWN`이면 `schema.destination_parameter` = `[]`(목적지 없음 선언)를 믿지 않고 목적지를 UNKNOWN으로 봄 (`lib/destination.rego` `declared_no_destination`, 커밋 `59ca9b4`).
- [x] `edge.classes`: `provenance.CARRIES`가 비었을 때 `data_movement_controls.value.inferred_flow_edge_classes`에 있는 분류면 보유 데이터를 싣는 것으로 추정 (INFERRED, ESCALATE만). Core는 `[]`로 끔 (`lib/flow.rego`, ADR-030).
- [x] TRJ-070: 반복 키 비교를 완전 일치에서 자원 ID·목적지 **겹침**으로 바꿈 (ADR-031).
- [x] legacy `fields[]` 기본 거부 (1절, 커밋 `d4c894f`), 응답은 EN에만 (3.2, CTRLAI-112).

## 부록. ARSF 쪽 "PEI 인터페이스 계약 체크리스트" 대응

| 체크리스트 항목 | 답 (요약) | 위치 | 상태 |
|---|---|---|---|
| 1. PEI 최상위 스키마와 필수/선택 필드 | 필수/선택 표 | 3절, `pei-1.1.schema.json` | 제안 완료 |
| 2. field/state/value 구조를 어디까지 적용하는가 | `evidence_view`의 각 필드만. 항목 안과 바깥 구조에는 쓰지 않음. state 값은 `known`이 아니라 ARSF state 값. `field` 키는 legacy에서만 | 2.2절 | 제안 완료 |
| 3. `state.trajectory`는 배열인가, `value` 안의 배열인가 | `value` 안의 배열. 항목 안 `execution`은 값 그대로 (바깥 B, 안쪽 A) | 4.1절 | 요청서 1-1 ① 수정 방법과 같은 형태. **확인만 필요** |
| 4. `execution`, `returned_sensitivity` 등 enum과 자료형 | 신규 필드 전부 정의 (ARSF가 받은 요청서 1-1 형식 그대로). 기존 필드는 필드 사전 | 4절, `필드_사전_v1.1.md` | 형태 제안 완료. enum 전체 목록은 ARSF 제공 대기 (8절 3번) |
| 5. `C_base`, `C_current`, `C_projected` 구조와 의미 | ARSF가 정의할 부분. Decision Engine은 지금 쓰지 않고, 쓰는 계획과 필요한 것만 적음 | 3.4절 | **ARSF 답변 대기** (8절 6번) |
| 6. unknown, missing, null, 관측 실패 구분 | 필드 없음 / `NO_EVIDENCE` / `[]` / 항목별 모름 / `BELOW_THRESHOLD` / `DEFERRED` / 관측 실패 / 평가 전체 실패 | 2.3절 | 제안 완료 |
| 7. Canonical JSON 규칙과 schema version | 판단에는 일반 JSON으로 충분. 바이트 규칙(JCS)은 digest 검증 때만 필요. 버전은 minor/major 규칙 | 6절, 6.1절 | digest 방식 **합의 필요** |
| 8. 전송 인터페이스, 오류 응답, 스키마 검증 책임 | 함수 호출 → HTTP, body는 같음. 응답·error 형식. 검증은 ARSF CI(형태) + Decision Engine 실행 중(바깥 구조) | 1절, 3.2절, 3.3절, API v0.1 §13 | 제안 완료 |
