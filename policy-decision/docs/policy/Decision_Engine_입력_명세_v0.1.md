# Decision Engine 입력 명세 v0.1 (CTRL+AI Evidence Contract v0)

> 출처: Notion "CTRL+AI Evidence Contract v0 (Draft)" (https://app.notion.com/p/3f8b48e1a2718165b858f7f18ab13c21), 2026-10-14 07:00 UTC 기준 사본. ADR 등에서는 "Decision Engine 입력 명세 v0.1"로 부름.

> **문서 상태: PROPOSED (2026-10-13 개정)** — Decision Engine 담당 문서.
> - Decision Engine이 Rule 평가에 쓰는 입력 전체를 정의한다. Decision Engine API v0.1의 `evidence_view` 내부 상세(Policy rule 페이지 "정해야할 것")를 포함한다.
> - **ARSF는 CTRL+AI의 Evidence 생산자로 유지한다.** 교체 대상은 ARSF 안의 임의 Policy·Decision 로직(ALLOW/HOLD/ASK/BLOCK 등)뿐이다.
> - v0 대비 변경: 필드 이름을 실제 ARSF `evidence_view` 경로로 맞춤. 입력을 공급 주체별 세 갈래로 구분.
> - Rule별 사용 경로는 `Policy_Rule_메타데이터_v0.md` 참고.
> - **2026-10-17 갱신:** PEI v1.1 수신 상태(1·4·5절), `ctx.decision_history` 항목(6.1), `limits.cumulative` 형식(6.3), required_evidence(6.4), 7절 체크. PEI 필드의 JSON 형태·의미는 `../contract/`가 기준.
> - **2026-10-19 갱신:** 코드에 맞춤. 4.1 바깥 구조(`subject` 추가, `integrity`는 PEI 밖, legacy 거부), 4.2 v1.1 필드, 6.1 `ctx`(서버가 만듦, `evaluated_at` 추가, 키 형식), 6.2·6.3 Rule·설정 키를 코드 기준으로, 6.4 ADR-018 개정·ADR-031, UNC-ES-020 미구현 표시. 동작 변경 없음.

## 1. 입력의 세 갈래

| 갈래 | 공급 주체 | 내용 | Decision Engine 입장 |
|---|---|---|---|
| **A. PEI** | ARSF | API v0.1 D1 Request의 `policy_evaluation_input`: 식별자, tool, static_profile_ref, `evidence_view` 8개 영역, authorization(c_base), reach | 그대로 소비. 재계산하지 않음 |
| **B. PEI 추가 요청분** | ARSF (2026-10-17 PEI v1.1로 일부 수신, 5절) | 이전 호출 실행 상태, 처리 개수, 정적 action, (선택) 데이터별 민감도, 불변식별 결과 | 들어오기 전까지 해당 Rule은 대기 |
| **C. Decision Engine 직접 입력** | Host·IAM·Approval·Decision Audit·Admin | `ctx`: 실행 주체, 권한, 위임, 승인 기록, 이전 Decision / `policy`: Core·Enterprise 설정 | Decision Engine이 수집·정규화 |

**Rego 입력 구조 (제안)**

```text
input.pei      ← A + B (ARSF가 보낸 PEI 그대로)
input.ctx      ← C 중 요청별 사실 (evaluated_at, authorization, approvals, decision_history. 서버가 만듦, 6.1)
data.policy    ← C 중 설정 (Core Policy Bundle + Enterprise Configuration, 버전 관리)
```

- 설정을 `data`(Bundle)로, 요청별 사실을 `input`으로 나누는 것은 OPA의 일반적인 구분이다. 설정 버전과 요청 사실을 Audit에서 따로 남길 수 있다.

## 2. 공통 원칙

1. **Rule은 이 문서의 경로만 읽는다.** ARSF 내부 객체(`evaluation["reach"]` 등)를 직접 참조하지 않는다.
2. **도메인 중립:** Rule과 설정 형식에 특정 서비스 이름을 넣지 않는다. 서비스 이름은 설정 값(Allowlist 항목 등)에만 나타난다.
3. **값과 분류의 분리:** 목적지·자원 ID 같은 값은 요청 인자(OBSERVED)에서 온다. 내부/외부, 허용/금지 같은 분류는 Decision Engine이 `data.policy`와 비교해서 계산한다.
4. **비대칭 신뢰:** Agent가 준 값은 위험을 높이는 방향으로는 사실로 쓴다. 위험을 낮추는 방향(내부 주소다, 권한이 있다)은 신뢰 출처(VERIFIED·CONFIGURED) 없이는 쓰지 않는다.
5. **없음의 의미 구분:** NO_EVIDENCE(근거 없음, 모름), NOT_APPLICABLE(해당 없음), 설정 NOT_CONFIGURED(제한 미적용), LOAD_FAILED(오류)를 섞지 않는다.
6. **실행 전 시점:** 현재 요청 자신의 실행 결과는 입력에 없다.

## 3. Evidence state와 근거 등급

ARSF의 모든 필드는 `value / state / source / read (/ why)` 형식이다 (API v0.1 §11, 구현 확인).

| state | 의미 | ARSF에서 나오는 곳 (예) |
|---|---|---|
| `OBSERVED` | 현재 요청 인자나 실제 실행 기록에서 직접 확인 | observed.\*, provenance.\*, state.trajectory |
| `ASSERTED` | Tool 메타데이터의 자기 선언 | schema.\*, side_effect.\* |
| `INFERRED` | ARSF가 계산·추론 | containment.\*, edge.\*, invariant.\* |
| `BELOW_THRESHOLD` / `DEFERRED` | 분석했으나 결론 불가 | side_effect 차원 후보가 엇갈릴 때, containment cover |
| `NO_EVIDENCE` | 근거 없음. 일부는 구조상 영구히 비어 있음 | state.intent/authorization/workflow/anomaly/memory_ref, provenance 5개 |
| `VERIFIED` / `CONFIGURED` | 신뢰 시스템 확인 / 설정값 (ARSF 아님) | ctx.\*, data.policy |

### 3.1 근거 등급과 Decision 상한 (확정, 2026-10-13, ADR-015)

> **폐기 (2026-10-28, ADR-054):** 근거 등급 상한은 없앴다. DENY 후보는 판정 핵심 입력의 state와 관계없이 DENY다 (FACT_CHECK 없음). 아래 표의 "낼 수 있는 최대 후보" 열은 더 이상 적용하지 않는다. "없음/안전"의 근거 열(ADR-037)은 그대로 유효하다.

> **원칙:** Rule의 **판정 핵심 입력** 중 하나라도 INFERRED이면, 그 Rule은 MATCH하더라도 후보를 **최대 ESCALATE**로 제한한다. DENY 후보는 판정 핵심 입력이 모두 확정 등급일 때만 낼 수 있다.

**판정 핵심 입력(decisive input):** 그 값이 바뀌면 MATCH 여부가 바뀌는 입력. 여기 포함되지 않는 보조 필드(표시용 근거 등)가 INFERRED여도 등급을 낮추지 않는다. Rule마다 Bundle 메타데이터에 `decisive_inputs`로 명시한다.

| 판정 핵심 입력의 state | 낼 수 있는 최대 후보 | "없음/안전"의 근거로 쓸 수 있나 (ADR-037) |
|---|---|---|
| OBSERVED / VERIFIED / CONFIGURED | DENY (Rule에 정의된 후보 그대로) | 예 |
| ASSERTED | 위험을 **높이는** 방향일 때만 DENY 가능 (예: 단일 기능 Tool이 스스로 DELETE라고 선언). 위험을 낮추는 방향으로는 사용 불가. Tool이 "할 수 있는" candidates는 이번 요청의 사실이 아니므로 DENY 근거 아님 | `side_effect` 후보에서만 예 (Tool 자기 선언 `NONE`. 없으면 모든 호출이 판단 불가라 둔 예외). 그 밖은 아니오. **알려진 한계:** `schema.destination_parameter = []`도 지금은 "목적지 없음"으로 읽는다. ARSF의 `[]`는 "이름 규칙에 맞는 인자를 못 찾음"이라 목적지를 놓칠 수 있다 (ADR-037, EV 요청서 요청 3) |
| INFERRED | ESCALATE (근거 확인 목적) | 아니오 |
| ASSUMED | ESCALATE (근거 확인 목적). ARSF가 직접 근거 없이 ACTION에서 유도한 기본값 | 아니오 |
| BELOW_THRESHOLD / DEFERRED / NO_EVIDENCE | MATCH 아님. Rule INDETERMINATE (결과를 바꿀 수 있는 경우) 또는 비적용 | 아니오 |

- "없음/안전" 근거로 쓸 수 없는 state의 값은 위험 상승 쪽에만 쓴다. 예: ASSUMED `["DELETE_STATE"]`는 승인 요구 근거, ASSUMED `["NONE"]`은 "부작용 없음"이 아니라 확인 못 한 차원 → INDETERMINATE. 코드: `lib/evidence.rego` `negation_states`.

**상한으로 내려온 ESCALATE의 성격:** 실행 승인이 아니라 **사실 확인**이다 (원본 1.7절 "정보·기준 보완 목적의 ESCALATE").

- 확인자가 사실을 확인하면 해당 입력은 VERIFIED가 되고, 재평가에서 Rule이 원래 후보(DENY)를 낸다. Hard Boundary는 여전히 승인으로 해제되지 않는다.
- 확인자가 사실이 아님을 확인하면 재평가에서 NOT_MATCH.
- Audit에는 "DENY 후보가 근거 등급 때문에 ESCALATE로 제한됨"과 판정 핵심 입력의 state를 기록한다.

**주의:** ARSF는 `observed.actual_egress`를 OBSERVED로 표시하지만, 실제로는 Agent 인자(`user_google_email`)를 기준으로 계산한 분류다. 판정 근거로 쓰지 않는다 (Rule 메타데이터 공통 규칙 4).

## 4. A — ARSF PEI (현재 구현 확인)

### 4.1 바깥 구조 (API v0.1 §10, §12.1)

`policy_evaluation_input`: `schema_version`, `evaluation_id`, `session_id`, `call_id`, `trajectory_index`, `tool`, `static_profile_ref`, `subject`(선택, v1.1. Evidence Contract 4.7), `evidence_view`, `authorization`(boundary_id, boundary_version, c_base), `reach`(c_current, c_projected, would_add, authorization_result, unknown_dimensions).

`integrity.evaluation_digest`는 PEI **밖**(요청 최상위)에 있다 (Evidence Contract 3절). 필수 키 목록은 `adapter/pei.py` `REQUIRED_PEI_KEYS`.

> ⚠️ **현재 구현과 차이:** ARSF `evaluate_call()` 출력은 `policy_evaluation_input.fields[]` 목록 하나이고, 식별자·digest가 없으며 `reach`·`c_base`는 PEI 밖에 있다. D1 형식으로 감싸는 담당·시점을 ARSF에 확인 요청함. **2026-10-17:** ARSF에 D1 변환기(`execution-evaluation/core/runtime/pei_d1.py`, schema 1.1)가 생김. 식별자는 호출하는 통합 계층이 넣음. **2026-10-19:** Engine은 legacy `fields[]`를 기본으로 거부한다 (`adapter/pei.py`, 커밋 `d4c894f`). `service.py`는 `allow_legacy=False`로만 부른다. legacy는 테스트·trace 도구에서 명시적으로 켤 때만 받는다. (ADR-021 (3)의 2026-10-17 "allow_legacy stays on" 문구는 이 변경 전 기록이다.)

### 4.2 evidence_view 영역별 필드 (`core/runtime/state.py` 기준)

| 영역 | 필드 | state | Rule 사용 시 주의 |
|---|---|---|---|
| `observed` | actual_action, actual_resource, actual_resource_identity, actual_data, actual_scope(cardinality, count, boundary), actual_egress, destination(도메인 목록) | 값 있으면 OBSERVED, 없으면 NO_EVIDENCE | actual_action은 action 선택 인자가 있는 Tool에서만 채워짐. destination은 도메인 단위. actual_egress는 판정 근거 금지 |
| `schema` | destination_parameter, static_action, static_cardinality (뒤 둘은 v1.1) | ASSERTED | destination_parameter는 목적지 파라미터가 없는 Tool인지 판단에 사용 (`observed.actual_egress`가 반박하면 선언을 믿지 않음, `lib/destination.rego`). static_action은 행동 후보 (Evidence Contract 4.5). static_cardinality는 아직 어느 Rule도 읽지 않음 (7절) |
| `side_effect` | state_change, access_change, config_change, execution_effect, automation_effect, reversibility 및 각 _candidates | ASSERTED / BELOW_THRESHOLD | 후보끼리 다르면 값은 null. 고영향 판단은 _candidates 기준 |
| `containment` | 관측된 축별 판정, 축별 _profile_cover | INFERRED | 정적 프로필 값은 read 문장 안에만 있음 (필드 값 아님) |
| `edge` | speaking_features, contributions, classes, ESCALATING, CONTAINED, ignorance | INFERRED | 직전 호출과 현재 호출 한 쌍만. Bel/Pl 수치는 보정되지 않은 값이라 Core Rule 조건에 쓰지 않음 |
| `invariant` | ids, violated, outcome, first_unmet, finding_kind, same_datum_correlation, traced_data_flow, egress_semantics, requirements_met / unmet / unknown | INFERRED | ids·violated만 여러 불변식을 담음. 나머지는 첫 번째 불변식만. 평가 안 됨이면 전부 NO_EVIDENCE |
| `provenance` | CONSUMED, PRODUCED, CARRIES (+ 항상 비어 있는 DERIVED, TRANSFORMED, RETRIEVED, STORED, PRESENTED) | OBSERVED | CARRIES = CONSUMED (같은 관측, 두 이름). 세션 전체 보유 ID 기준. ID 수준이며 내용 이동 증명 아님 |
| `state` | trajectory(index, server, tool, + v1.1 execution, returned_cardinality, returned_sensitivity), capability, held_identities (+ 항상 비어 있는 intent, authorization, workflow, anomaly, memory_ref) | OBSERVED | trajectory에는 실행되지 않은 시도도 들어 있다. v1.1부터 항목별 `execution`으로 구분한다 (키가 없으면 미제공, Evidence Contract 4.2) |

## 5. B — ARSF에 요청한 추가 필드 (2026-10-13 요청)

> 2026-10-20: TRJ용 미반영 항목은 `EV_요청서_TRJ_v1.md`로 구체화했다. 아래 표의 `recurrences`·`trajectory[].effect`·인자 역할 행은 그 문서가 대체한다.
> 2026-10-21: 요청서를 v3로 다시 썼다 (ARSF Runtime API 기준). 작업 요청은 1) `trajectory[].observation` + `side_effect_candidates`(TRJ-030·040·050·060) 2) `provenance.carries_origin` 3) Chat 공간을 목적지로 인식 4) built-in Tool D1(프로필 공급 포함) 5) 내용 재등장(`recurrences`)을 켤 수 있게 하고 PEI로 전달. `subject`는 Hermes Hook·Adapter·Runtime API 모두 자리가 없어 EV 단독 요청이 아니므로 뺐다(PoC는 기업 설정 회사 도메인으로 해결). 필터 전달 주소는 PD가 CORE-APR-AUTOMATION(ADR-038)으로 해결했다. 이전 질문 대부분은 ARSF 코드로 확인해 "확인 부탁"으로 바꿨다. 인자 역할·멱등성 키는 지금 필요하지 않아 뺐고, `reach`·`c_base`·`execution` 필수·`trajectory_index`·`[]`/`null` 구분은 이미 ARSF에 있다.

전달한 요청서 최종본: Notion https://app.notion.com/p/3f9b48e1a27180b6bbcaebc5f19d1fd3 (저장소에는 없음). 형태·의미 합의는 `../contract/Evidence_Contract_v1.1.md`. 상태 칸은 2026-10-17 기준.

| 필드 (제안명) | 내용 | 쓰는 Rule | 상태 |
|---|---|---|---|
| `state.trajectory[].execution` | EXECUTED / NOT_EXECUTED / EXECUTION_UNKNOWN | TRJ-010, TRJ-060, UNC-ES-020 | **수신** (v1.1). TRJ-010·060이 사용 |
| `state.trajectory[].returned_cardinality` | 이전 호출 결과 속 고유 식별자 수의 하한 | TRJ-060 | **수신** (v1.1). 처리 건수가 아니고 하한이라 TRJ-060은 쓰지 않음 (ADR-029) |
| `schema.static_action` | Tool의 정적 action 값 (ASSERTED) | AUTH-HB-020 | **수신** (v1.1). AUTH-HB-020·040, TRJ-060이 사용 (ADR-027) |
| `schema.static_cardinality` | Tool의 정적 대상 수 (SINGLE / MULTIPLE / BULK, ASSERTED) | AUTH-HB-080 (CORE-APR-BULK) | **수신** (v1.1). ADR-018 경로 한정은 아직 구현 안 함 |
| 보유 데이터별 범주·민감도 | `state.held_identities` 항목별 category·sensitivity | TRJ-010 | ARSF 불가(결과에서 식별자와 범주 연결 못 함). 호출 단위 `state.trajectory[].returned_sensitivity`로 대체, **수신** (v1.1, ADR-028) |
| 불변식별 결과 분리 | outcome·requirements_\*를 불변식 ID별로 | INV-010, INV-020 | 불변식이 늘어날 경우 요청 |
| `provenance` 내용 재등장 (ARSF 내부 `recurrences`) | 이전 결과의 값이 현재 인자에 다시 나타남 (ID가 아닌 내용 복사) | TRJ-010 | 추가 요청 (F3, 2026-10-14) |
| 목적지 식별자·유형 | `observed.destination`에 도메인 외 채널·저장소·계정 ID와 유형 | AUTH-HB-050, TRJ-010 | 추가 요청 (F5, 2026-10-14) |
| 이전 호출 실제 결과 요약 (`state.trajectory[].effect`) | 실행된 호출에서 실제로 일어난 권한 부여·자동화 생성·삭제/수정과 그 대상 | TRJ-030, TRJ-040, TRJ-050 | 추가 요청 (2026-10-14) |
| 인자 역할·콘텐츠 출처 신뢰도 | 인자가 명령·대상·내용 중 무엇인지, 그 값이 외부 콘텐츠에서 왔는지 | TRJ-020 | 추가 요청 (F1 후속, 2026-10-14) |

함께 전달한 이슈: SEC-INV-04 R3 외부 판정 우회(Agent 인자 기준), R1 평가 범위(직전 호출만), SEC-INV-01~03 정의 계획 질문.

## 6. C — Decision Engine이 직접 받는 입력

### 6.1 input.ctx (요청별 사실)

`ctx`는 서버(`service.py`)가 요청마다 새로 만든다. 요청 본문에서 받지 않는다 (최상위 키 `request_id`, `policy_evaluation_input`, `integrity` 외 거부. `../contract/Decision_API_계약_v0.1.md` 4절). MVP에서 `approvals`·`authorization`은 공급원이 없어 `NOT_PROVIDED` 고정이다.

| 필드 | 내용 | 공급원 | 쓰는 Rule |
|---|---|---|---|
| `ctx.evaluated_at` | 평가 시각 (RFC 3339 UTC) | **서버 시각** (`service.py`. `engine.decide`는 없을 때만 지금 시각을 넣음) | AUTH-HB-080 승인 만료 비교 (커밋 `f138f67`. 같은 입력이면 같은 결과) |
| `ctx.subject` | principal_id, principal_type(USER/SERVICE/AGENT), agent_id, tenant, domain, state(VERIFIED 여부) | **서버는 넣지 않는다.** 실행 주체는 `pei.subject`(v1.1)로 받음 | `lib/destination.rego` 조직 경계만. `schema_version`이 `1.1`이 아니고 `pei.subject`도 없을 때의 대체 경로 (state VERIFIED + domain만 읽음) |
| `ctx.authorization` | status: VERIFIED / DELEGATED_DOWNSTREAM / NOT_PROVIDED / LOOKUP_FAILED, result: ALLOWED / DENIED / UNKNOWN, delegation(id, scope, expires_at, revoked. Rule이 읽지 않음) | MVP: 서버가 `{status: NOT_PROVIDED}` 고정. 운영: IAM / 하위 서비스 (OPEN) | AUTH-HB-030 (`authorization_responsibility: CTRL_AI`일 때만. status·result만 읽음). AUTH-HB-060/070은 미구현 |
| `ctx.approvals` | lookup_status(AVAILABLE / NOT_PROVIDED / LOOKUP_FAILED), records(status, approver_verified, expires_at, covers: requirement_ids·tool(mcp_server_id, tool_name)·resource_ids·destinations) | MVP: 서버가 `{lookup_status: NOT_PROVIDED, records: []}` 고정. 운영: Approval 서비스 (OQ-07) | AUTH-HB-080만 (`hb_080.rego`). TRJ-010은 승인 확인 미구현. 승인자 자격 상세·1회 사용은 미구현 |
| `ctx.decision_history` | status(AVAILABLE / LOOKUP_FAILED. 키가 없으면 NOT_PROVIDED로 보고 TRJ-070은 INDETERMINATE, ADR-035), records: 같은 세션의 과거 요청별 tool(mcp_server_id, tool_name), resource_ids, destinations, `carried_ids`(CARRIES)·`recurrence_sources`(재등장 출처 index, ADR-042), `trajectory_index`, decision, policy_version (처리 대상 수·행동은 ADR-044로 기록 안 함) | **Decision Engine 자체 기록** (서버가 `DecisionHistory.lookup(session_id)`로 채움). 프로토타입은 메모리 (`audit/history.py`, OQ-25) | TRJ-070 (TRJ-060·UNC-ES-020은 trajectory 사용, ADR-044·047) |

### 6.2 data.policy (Core Policy Bundle + Enterprise Configuration)

각 항목은 `status`(NOT_CONFIGURED / AVAILABLE / LOAD_FAILED), `enforced`, `version`, `source`를 가진다. 세부 형식은 6.3절, Core 기본값은 6.4절에 있다.

| 키 | 내용 | 쓰는 Rule |
|---|---|---|
| `tool_policy` | Tool allowlist / denylist, 적용 범위 | AUTH-HB-010 |
| `operation_policy` | 허용·금지 행동 | AUTH-HB-020 |
| `resource_policy` | 금지 자원, authorization_responsibility(CTRL_AI / DOWNSTREAM) | AUTH-HB-030 |
| `limits` | 요청당·누적 한도, 단위, 성격(ABSOLUTE / ADJUSTABLE), on_unknown_count | AUTH-HB-040, TRJ-060 |
| `destination_policy` | org_domains(내부 경계), deny, allow | AUTH-HB-050, TRJ-010, UNC-ES-010 |
| `privilege_policy` | 금지 권한 변경, 상한 | AUTH-HB-060 |
| `approval_requirements` | 승인 필요 조건, 승인자 자격, 유효기간 (뒤 둘은 미구현, 6.3) | AUTH-HB-080 |
| `secret_policy` | 비밀정보 취급 경로 | AUTH-HB-090 |
| `data_movement_controls` | 데이터 민감도 x 목적지 분류 x 효과별 통제 수준(NONE / ESCALATE / DENY) | TRJ-010 |
| `high_impact_definition`, `required_evidence` | 고영향 행동 정의, 필수 evidence_view 경로와 최소 state | UNC-ES-010 |
| `invariant_response` | 불변식 ID별 대응, INDETERMINATE 시 허용되는 UNKNOWN Requirement | INV-010, INV-020 |
| `retry_controls` | 반복 횟수·시간, 비멱등 판단 기준 | TRJ-070, UNC-ES-020 (non_idempotent, ADR-032) |
| `irreversible_change_controls` | 이전 호출의 상태 변경 행동, 이번 호출의 되돌리기 어려운 변경 행동 | TRJ-050 (ADR-049) |

### 6.3 data.policy 형식 (PROPOSED)

모든 키는 같은 껍데기를 갖는다.

```json
{
  "bundle_version": "core-0.1.0",
  "enterprise_version": null,
  "<key>": {
    "status": "NOT_CONFIGURED | AVAILABLE | LOAD_FAILED",
    "source": "core | enterprise | merged",
    "version": "...",
    "floor": false,
    "value": {}
  }
}
```

- `floor: true` = Hard Boundary. 기업 설정으로 완화할 수 없고 더 엄격하게만 바꿀 수 있다.
- `floor: false` = 기본값. 기업 설정이 대체할 수 있고, 대체 사실은 Audit에 남는다.

| 키 | value 형식 |
|---|---|
| `tool_policy` | allow: Tool 참조 목록(서버/Tool, 와일드카드 허용), allow_enforced: true/false, deny: Tool 참조 목록, scope: 적용 Agent·주체 (**미구현**. `hb_010.rego`가 읽지 않음) |
| `operation_policy` | rules: `[{tools: Tool 참조 glob 목록, deny: 행동 범주 목록, allow: 행동 범주 목록, allow_enforced}]` (`hb_020.rego`). 자원 범주별 규칙은 미구현 |
| `resource_policy` | authorization_responsibility: DOWNSTREAM / CTRL_AI, deny_resources: (자원 범주, ID 패턴) 목록 |
| `limits` | per_request: (행동 목록, max_targets, kind ABSOLUTE/ADJUSTABLE, on_unknown_count NOT_APPLICABLE/INDETERMINATE) / cumulative: (행동 목록, max_items, window SESSION, on_unknown_count NOT_APPLICABLE/INDETERMINATE). 단위는 처리 대상 수 (ADR-029) |
| `destination_policy` | org_boundary: (domains, source CONFIGURED/HOST_VERIFIED), unknown_classification: EXTERNAL, deny: 목적지 패턴, allow: 목적지 패턴, allow_enforced, internal_targets: 사내 채널 등 식별자 목적지 목록 (정확히 일치, 목록 밖은 UNKNOWN. CTRLAI-127) |
| `approval_requirements` | (id, 조건: 행동·부작용 후보·최소 대상 수·목적지 분류·최소 데이터 민감도, 승인자 자격, 유효기간) 목록. **구현된 조건은 `side_effect`(후보 조건 목록, 모두 충족)와 `scope.{count_greater_than, when_count_unknown}`뿐** (`hb_080.rego`). 행동·목적지 분류·민감도 조건, 승인자 자격, 유효기간은 미구현 (승인 만료는 기록의 `expires_at`으로만 봄) |
| `data_movement_controls` | levels: PUBLIC, INTERNAL, CONFIDENTIAL, SENSITIVE, RESTRICTED, CRITICAL (ARSF taxonomy 기준) / matrix: `[{min_level, destination, control}]`. 민감도 구간 x 목적지 분류(INTERNAL / TRUSTED_EXTERNAL / EXTERNAL / UNKNOWN. TRUSTED_EXTERNAL = destination_policy.allow에 있는 외부 목적지) 별 NONE / ESCALATE / DENY (DENY는 ID 일치 + OBSERVED 등급일 때만, 아니면 ESCALATE. ADR-056) / inferred_flow_edge_classes: CARRIES가 없을 때 보유 데이터 흐름으로 볼 `edge.classes` 값 목록 (INFERRED, ESCALATE만. Core `[]` = 끔, ADR-030) |
| `high_impact_definition` | any_of: (side_effect 차원, 후보에 포함될 값 또는 NONE 이외) 목록 |
| `required_evidence` | (적용 조건, evidence_view 경로, 최소 state) 목록 |
| `invariant_response` | 불변식 ID별: `on_violated`(VIOLATED 대응), `on_indeterminate.{required_met, allowed_unknown, candidate}`. `"*"` 키의 `on_violated`는 설정 없는 불변식의 기본 대응 (없으면 ESCALATE, INV-010만. INV-020은 `"*"`를 읽지 않음) |
| `retry_controls` | repeat_after_deny: `{min_prior_denies, window, key}`. 코드는 `min_prior_denies`만 읽고, window는 SESSION(세션 기록 범위), key는 tool·자원 ID·목적지로 고정. 같은 Tool이고 자원 ID·목적지가 각각 **겹치면** 같은 키 (둘 다 비면 겹침, ADR-031) / non_idempotent: state_change 후보 조건 (UNC-ES-020, ADR-032) |
| `irreversible_change_controls` | prior_change_actions: 이전 호출에서 상태 변경으로 보는 행동 범주 목록 / current_actions: 이번 호출에서 되돌리기 어렵게 하는 변경으로 보는 행동 범주 목록. 두 행동 모두 확정된 것만 셈 (ADR-041). 같은 자원 ID로 연결될 때만 TRJ-050 MATCH (ADR-049) |
| `secret_policy` | `categories`: 비밀정보로 보는 ARSF 데이터 범주 (예: `["CREDENTIAL"]`) / `destinations`: 반출로 보는 목적지 분류 (기본 TRUSTED_EXTERNAL, EXTERNAL, UNKNOWN). 기업 선택형 (AUTH-HB-090a, ESCALATE만, ADR-057) |
| `privilege_policy` | 보류 (입력 공급원 없음) |

**Core와 Enterprise 결합 규칙**

- deny 목록: 항상 합집합.
- 강제 allow 목록: 둘 다 강제면 교집합, 한쪽만 강제면 그쪽.
- floor 항목: 더 엄격한 쪽 (한도는 작은 값, 통제 수준은 높은 값).
- floor가 아닌 기본값: Enterprise 값이 있으면 대체.

### 6.4 Core 기본값 (2026-10-13)

> **확정된 결정 (ADR-016)**
> - **Q1 권한 확인 책임:** 기본값 `DOWNSTREAM`. 하위 서비스가 자체 인증으로 권한을 확인하고, CTRL+AI는 확인하지 않았음을 Audit에 기록한다.
> - **Q2 조직 경계:** 기업 설정이 없으면 Host가 인증한 사용자 도메인을 내부로 본다. 그것도 없으면 목적지 분류는 UNKNOWN이고 **외부로 취급**한다.
> - **Q3 데이터 이동 통제표:** 아래 표. 민감 데이터가 외부(또는 모름)로 갈 때만 ESCALATE.
> - **Q4 완화 가능 여부:** 명시적 금지(floor)는 완화 불가. 나머지 기본값은 기업이 바꿀 수 있고 변경은 Audit에 남는다.

**데이터 이동 통제표 (`data_movement_controls`, floor: false)**

| 보유 데이터 민감도 | 내부 목적지 | 허용된 외부 (TRUSTED_EXTERNAL) | 외부 목적지 | 목적지 분류 모름 |
|---|---|---|---|---|
| PUBLIC / INTERNAL | NONE | NONE | NONE | NONE |
| CONFIDENTIAL 이상 (CONFIDENTIAL, SENSITIVE, RESTRICTED, CRITICAL) | NONE | **ESCALATE** (기업이 NONE으로 완화 가능, ADR-017 F6) | **ESCALATE** | **ESCALATE** |
| 민감도 모름 | NONE | NONE | NONE (UNC-ES-010이 고영향 행동에서 보완) | NONE |

**키별 Core 기본값**

| 키 | Core 기본값 | 상태 | Core-only에서 결과 |
|---|---|---|---|
| `tool_policy` | NOT_CONFIGURED | 확정 (배포마다 Tool이 달라 미리 정할 수 없음) | AUTH-HB-010 비적용 |
| `operation_policy` | NOT_CONFIGURED | 확정 | AUTH-HB-020 비적용 |
| `resource_policy` | authorization_responsibility = DOWNSTREAM, deny_resources 없음 | 확정 (Q1) | AUTH-HB-030 비적용, Audit에 "권한 확인 하위 위임" 기록 |
| `limits` | NOT_CONFIGURED | 확정 | AUTH-HB-040, TRJ-060 비적용 |
| `destination_policy` | org_boundary = Host 인증 사용자 도메인(HOST_VERIFIED), unknown_classification = EXTERNAL, deny/allow 없음 | 확정 (Q2) | AUTH-HB-050 비적용. 분류는 TRJ-010이 사용 |
| `data_movement_controls` | 위 표 | 확정 (Q3) | TRJ-010 동작 |
| `invariant_response` | SEC-INV-04: VIOLATED → ESCALATE, INDETERMINATE + 허용 UNKNOWN = R5_same_datum → ESCALATE | 기존 INV Rule 그대로 | INV-010, INV-020 동작 |
| `approval_requirements` | CORE-APR-EXEC: execution_effect 후보에 NONE 이외 값이면 승인 필요 / CORE-APR-ACCESS: access_change 후보에 NONE 이외 값이면 승인 필요 (둘 다 floor: false) / CORE-APR-BULK: state_change 후보에 NONE 이외 값이 있고 `observed.actual_scope.count` > 100이면 승인 필요. count가 NO_EVIDENCE(조건으로 대상 선택)이면 reversibility 후보에 IRREVERSIBLE이 있고 state_change 후보에 DELETE_STATE 또는 MODIFY_STATE가 있을 때만 승인 필요 (ADR-018 개정: 메일 발송 같은 생성은 제외. `when_count_unknown`) (floor: false. 100은 ARSF BULK 구간 경계를 가져온 값이고, 판정은 구간 이름이 아니라 count로 함). 승인 조회가 NOT_PROVIDED(승인 시스템 없음)면 유효 승인 없음으로 보고, LOOKUP_FAILED면 INDETERMINATE | 확정 (ADR-017 F1·F2, ADR-018 대량 변경) | AUTH-HB-080이 코드·명령 실행과 권한 변경에 ESCALATE. 개발용 Agent 등은 기업 설정으로 해제. 후보 기준이라 복합 Tool의 단순 조회도 걸릴 수 있음(알려진 과잉 위험) |
| `high_impact_definition` | side_effect 후보에 reversibility IRREVERSIBLE, 또는 access_change·execution_effect가 NONE 이외 값 | 확정 (ADR-019). 편집 Tool 대부분이 포함되지만 required_evidence가 목적지 있는 호출로 좁혀 영향 작음 | UNC-ES-010 적용 대상 |
| `required_evidence` | 고영향 + 허용된 외부·외부·모름 목적지 + 보유 데이터 연결(CARRIES)이 있으면, 연결된 데이터의 민감도 근거 필수 (2026-10-14 허용된 외부 추가: 민감도를 모를 때가 통제표보다 느슨하지 않도록) | 확정 (ADR-019). 경로 `state.trajectory[].returned_sensitivity`, min_state ASSUMED: 결과를 읽은 이전 호출 중 아는 등급이 하나도 없을 때만 근거 부족 (2026-10-17, ADR-028) | Q3 "민감도 모름" 칸 보완 |
| `retry_controls` | repeat_after_deny: 같은 세션에 자원 ID·목적지가 각각 겹치는 차단 기록(DENY, 또는 ESCALATE 뒤 NOT_EXECUTED)이 2건 이상이면 다음 요청 MATCH. 같은 Tool은 겹침(둘 다 비어도 겹침, ADR-031), 다른 Tool은 자원 ID가 실제로 하나 이상 겹쳐야 같은 키 (ADR-033) / non_idempotent: state_change 후보에 NONE 이외 값 | 확정 (ADR-019, ADR-031·033으로 키·차단 기록 개정). 같은 요청은 어차피 다시 DENY되므로 Audit·경보 신호 성격. 프레임워크 자동 재시도 1회는 허용 | TRJ-070, UNC-ES-020 적용 기준 |
| `irreversible_change_controls` | prior_change_actions: UPDATE, DELETE / current_actions: DELETE (floor: false) | 2026-10-27 추가 (ADR-049, PROPOSED) | TRJ-050 동작: 실행된 수정·삭제 뒤 같은 자원 삭제 → ESCALATE |
| `secret_policy` | NOT_CONFIGURED | 기업 선택형 (ADR-057) | AUTH-HB-090 비선정 |
| `privilege_policy` | NOT_CONFIGURED | 보류 | 비적용 |

**Core-only 배포의 실제 동작 (이 기본값의 결과)**

- **DENY는 나오지 않는다.** AUTH Rule은 모두 설정이 있어야 동작하므로, 금지는 기업이나 배포 담당이 명시해야 생긴다.
- **ESCALATE는 다음 경우에만 나온다:** 코드·명령 실행 효과나 권한 변경 효과가 있는 Tool 호출과 대량 변경(AUTH-HB-080), 민감 데이터의 외부 전송(TRJ-010, INV-010/020), 통제 등급을 읽은 세션의 첫 외부 전송(TRJ-080, ADR-034, 세션당 1회), 고영향 행동의 핵심 근거 부족(UNC-ES-010), 차단 후 반복(TRJ-070), 외부 대상에 권한을 준 뒤 그 대상으로 전송(TRJ-030, ADR-048), 바꾼 자원을 다시 삭제(TRJ-050, ADR-049), 외부 내용을 쓴 변경(TRJ-020, ADR-045. ARSF가 recurrences를 보낼 때만). 실행 불명 재시도(UNC-ES-020, ADR-032).
- 나머지는 평가 오류나 누락이 없으면 ALLOW. 선정된 Rule이 0개면 선정 오류(ERROR)로 처리한다 (ADR-017 F8). Core에서도 INV·UNC Rule이 항상 선정되므로 정상 요청에서는 발생하지 않는다.

## 7. OPEN

- [x] INFERRED 단독 근거로 DENY 가능 여부 → 불가로 확정 (2026-10-13, 3.1절, ADR-015) → 2026-10-28 가능으로 변경 (ADR-054)
- [x] Rule별 `decisive_inputs` 확정 → DENY 후보 Rule 5개만 (2026-10-14, ADR-020, 메타데이터 3.5절)
- [ ] D1 형식으로 감싸는 담당·시점 → ARSF 변환기 있음(`pei_d1.py`). 통합 경로 전환 시점과 식별자 공급 주체 남음. 2026-10-19: `guard-app/pipeline.py`(브랜치 `feat/guard-orchestrator`, main 미병합)가 같은 프로세스에서 `to_d1()`로 감싸 `decide_for_enforcement()`를 부름. 병합 전이라 완료 아님
- [ ] C_base 출처: Admin Console 원본에서 뽑아 ARSF가 읽고, Decision Engine은 같은 버전 Snapshot을 씀. D1 `authorization.boundary_id / boundary_version`으로 버전 대조 (ADR-022 PROPOSED, ARSF 답변 대기. 배포 단위는 ADR-024 PROPOSED)
- [ ] `boundary_id` 단위 (tenant / Agent / 사용자). 어느 기업 설정을 적용할지 고르는 식별자로도 씀
- [ ] Tool 목록 걸러내기(visibility ENFORCE) 사용 여부
- [ ] **Tool로 읽지 않은 기밀 정보의 외부 전송** (2026-10-14 기록). Agent 기억, RAG 문서, 다른 Agent가 넘긴 내용처럼 Tool 밖에서 들어온 정보는 출처 추적이 없어 현재 Rule로 못 잡음. (사용자가 직접 프롬프트에 넣은 정보는 의도된 행동으로 봄) 읽은 내용을 본문에 복사하는 경우는 ARSF `recurrences` 회신 대기.
  - 선택지: A. 목적지 제한(AUTH-HB-050 강제 허용 목록, 구현됨) / B. 세션 오염(세션 보유 데이터 최고 민감도로 모든 외부 전송 통제. Tool로 읽은 데이터는 요청한 데이터별 민감도만으로 Decision Engine이 계산 가능, Tool 밖 출처는 Host 표시 필요) / C. 입력 지점 출처 표시(Host가 컨텍스트 입력에 출처·등급 표시) / D·E. 내용 검사(지문 대조, 분류 모델. 원문은 ARSF나 탐지기만 보고 Decision Engine은 결과만 받음)
  - 현재 결정: ARSF에 새 필드 요청 안 함. 기밀을 다루는 기업에는 A 권장. B는 과잉 차단(기밀 문서를 읽은 세션의 모든 외부 메일 ESCALATE)이 커서 보류
  - 판단 시점: ARSF가 데이터별 민감도와 `recurrences`를 회신한 뒤 과잉 차단 정도를 확인하고 결정. C·D·E는 CTRL+AI 범위에 넣을지 팀 결정 필요
- [ ] `ctx.*` 공급원: Host 인증, IAM, Approval 서비스 (OQ-07, OQ-17). MVP는 정함: 서버가 `ctx`를 만들고 `evaluated_at`·`decision_history`는 서버 값, `approvals`·`authorization`은 `NOT_PROVIDED` 고정, 실행 주체는 `pei.subject` (6.1, Decision API 계약 4절·10.2). 운영 공급원(승인 서비스·IAM 어댑터, 기록 저장소 OQ-25)은 남음
- [x] `data.policy` 형식(6.3)과 Core 기본값 핵심 4개(6.4) → 2026-10-13 확정
- [x] Core 기본값 PROPOSED 항목: high_impact_definition, required_evidence, retry_controls 횟수 → 확정 (2026-10-14, ADR-019)
- [x] TRJ-070 우회 패턴 중 "다른 Tool로 같은 데이터를 같은 목적지로" (ADR-033, 자원 ID가 있을 때만)
- [ ] TRJ-070 우회 패턴 중 "같은 데이터를 다른 목적지로", 자원 ID 없는 내용 복사. ARSF `recurrences` 회신 후 결정
- [ ] DENY 응답 형식: Agent에게 "정책상 차단, 재시도 무의미"를 전달해 반복 시도 줄이기 (Enforcement와 공동 합의)
- [ ] ADR-018 개수 모름 경로를 MULTIPLE/BULK Tool로 한정 (`schema.static_cardinality` 수신됨, 구현 대기)
- [x] approval_requirements Core 기본값: 실행·권한 변경 효과 → ESCALATE (2026-10-14, ADR-017)
- [x] approval_requirements: 대량 변경 승인 기준 → 상태 변경 + 대상 100개 초과, 개수 모름은 되돌릴 수 없는 변경만 (2026-10-14, ADR-018). TRJ-060 누적 한도는 Core에서 미설정 유지
- [x] 선정된 Rule이 0개일 때 → 선정 오류(ERROR) (2026-10-14, ADR-017)
- [ ] 가명화 범위: 자원 ID·주소·도메인 중 무엇을 해시할지 (OQ-15)
- [x] TRJ-060 단위·집계 → 처리 대상 수, 세션 기록과 trajectory 연결 (2026-10-17, ADR-029)
- [ ] 세션 간 누적(TRJ-060)이 필요한지, 필요하면 저장소 위치 (OQ-25)
