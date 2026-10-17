# Policy Rule 메타데이터 v0 (Decision Engine)

> 출처: Notion "Policy Rule 메타데이터 v0 (Decision Engine)" (https://app.notion.com/p/3f8b48e1a271818da5f2f0b20a07f6f2), 2026-10-14 05:35 UTC 기준 사본.

> **문서 상태: PROPOSED (2026-10-13)** — Decision Engine 담당 작업 문서.
> - 기존 Rule 20개의 **Match 의미와 후보 Decision은 바꾸지 않는다.** 각 Rule을 실제로 구현하기 위한 입력 경로, 설정, 비적용 조건, 판정 핵심 입력을 정리한다.
> - 입력 경로는 2026-10-13 ARSF 코드(현재 `../../../execution-evaluation/core/runtime/state.py`의 evidence_view 생성 함수)와 실행 결과 기준이다.
> - **2026-10-17 갱신:** 2절 상태, PEI v1.1로 들어온 입력(`static_action`, `trajectory[].execution`, `returned_sensitivity`), TRJ-060 입력(ADR-029), 4절 체크 상태. 나머지는 사본 그대로.
> - 입력 정의는 `Decision_Engine_입력_명세_v0.1.md` 참고. Rule 원본은 `Policy_Rule_원본.md`.

## 1. 공통 규칙 (모든 Rule에 적용)

1. **설정 없음 = 비적용.** Rule이 필요로 하는 설정이 `NOT_CONFIGURED`이면 그 Rule은 평가 대상에서 빠진다. `LOAD_FAILED`는 ERROR. (2026-10-14 ADR-021 수정 이후 구현은 평가 불가 503)
2. **결과를 바꿀 수 있는 정보 부족만 INDETERMINATE.** 모르는 값이 있어도 어느 쪽이든 결과가 같으면 무시한다.
3. **근거 등급 상한 (확정, ADR-015).** 판정 핵심 입력이 모두 OBSERVED / VERIFIED / CONFIGURED (또는 위험을 높이는 방향의 ASSERTED)일 때만 DENY. 하나라도 INFERRED면 최대 ESCALATE(사실 확인 목적).
4. **ARSF의 `observed.actual_egress`는 판정 근거로 쓰지 않는다.** Agent 인자(`user_google_email`)로 내부/외부가 바뀌는 것을 실측함. 내부/외부는 Decision Engine이 `observed.destination`과 조직 설정을 직접 비교해 계산한다.
5. **도메인 중립.** Rule과 설정에 특정 서비스 이름을 넣지 않는다. Tool 이름은 설정값(Allowlist 등)에만 등장한다.

## 2. 상태 요약

2026-10-17 기준. 구현 상세는 모듈 README "구현 범위".

| 구현 상태 | Rule | 남은 것 |
|---|---|---|
| **구현됨** | AUTH-HB-010, AUTH-HB-050, INV-010, INV-020, TRJ-070 | — |
| **구현됨, 일부 입력 대기** | AUTH-HB-020·040 (행동 후보 처리 ADR-027), AUTH-HB-030 (금지 자원 목록만), AUTH-HB-080, TRJ-010 (민감도 ADR-028), TRJ-060 (ADR-029), UNC-ES-010 | 030: ACL·`ctx.authorization`. 080·TRJ-010·TRJ-060: 승인 기록(`ctx.approvals`) 확인 |
| **시작 가능** | UNC-ES-020 | 실행 상태는 옴. 재시도 관계 판단 키(OPEN-2)와 멱등성 키(Host)는 없음 → 단순화 버전부터 |
| **외부 연동 대기** | AUTH-HB-030(ACL), AUTH-HB-080·TRJ-010·TRJ-060(승인 기록) | Host·IAM·Approval 공급원 결정 (OQ-07, OQ-17) |
| **보류 (Bundle 비활성, ID 유지)** | AUTH-HB-060, AUTH-HB-070, AUTH-HB-090, TRJ-020, TRJ-030, TRJ-040, TRJ-050 | 입력 공급원이 생기면 활성화. 대체 방식은 OQ-24 |

## 3. Rule별 메타데이터

표기: `pei.` = ARSF가 주는 PolicyEvaluationInput, `ctx.` = Decision Engine이 직접 받는 입력(권한·승인·이전 Decision), `policy.` = Core/Enterprise 설정. **(요청)** = ARSF에 추가 요청한 필드.

### 3.1 AUTH

| Rule | 읽는 입력 | 필요한 설정 | 비적용 조건 | INDETERMINATE 조건 | DENY 가능 조건 (원칙 ②) |
|---|---|---|---|---|---|
| **AUTH-HB-010** Tool 제한 | `pei.tool` (mcp_server_id, tool_name) | `policy.tool_policy` (allowlist / denylist, 적용 범위) | tool_policy NOT_CONFIGURED | Tool 식별 불가 | 항상 가능 (Tool ID는 Host가 준 사실). `pei.reach.authorization_result`는 보조 근거로만 사용 (ARSF c_base는 denylist가 없음) |
| **AUTH-HB-020** 행동 제한 | `pei.evidence_view.observed.actual_action`, `schema.static_action` (PEI v1.1) | `policy.operation_policy` | operation_policy NOT_CONFIGURED | actual_action NO_EVIDENCE 이고 static_action도 없거나, 후보 행동 중 일부만 금지 | actual_action OBSERVED, 또는 static_action이 단일 값(ASSERTED), 또는 후보 행동이 **모두** 금지 |
| **AUTH-HB-030** 자원 접근 | `observed.actual_resource_identity`, `observed.actual_resource`, `ctx.subject`, `ctx.authorization` | `policy.resource_policy` (금지 자원, `authorization_responsibility` = CTRL_AI / DOWNSTREAM) | resource_policy NOT_CONFIGURED 이고 responsibility = DOWNSTREAM | responsibility = CTRL_AI 인데 ctx.authorization이 VERIFIED 아님 | 금지 자원 목록과 OBSERVED 자원 ID 일치, 또는 ctx.authorization VERIFIED DENIED |
| **AUTH-HB-040** 처리 범위 | `observed.actual_scope` (cardinality, count, boundary), `observed.actual_action` | `policy.limits` (요청당 한도, 단위, 성격 ABSOLUTE / ADJUSTABLE, `on_unknown_count`) | limits NOT_CONFIGURED, 또는 count 불명이고 on_unknown_count = NOT_APPLICABLE (Core 기본: 조회 행동) | count 불명이고 on_unknown_count = INDETERMINATE (Core 기본: 삭제·변경 행동) | count OBSERVED(인자에 나열된 ID 수). TRANSFORM 분기는 TransformSpec 확정 전까지 비활성 |
| **AUTH-HB-050** 전송 경계 | `observed.destination` (도메인), `schema.destination_parameter` | `policy.destination_policy` (org_domains, deny, allow) | destination_parameter 없음(Tool에 목적지 없음), 또는 정책 NOT_CONFIGURED | 목적지 파라미터는 있는데 destination NO_EVIDENCE 이고, 정책이 그 목적지 유형(채널 ID 등)을 다룸 | destination OBSERVED가 deny에 있거나 강제 allow 밖. 현재 도메인 단위만 가능(주소 단위 없음) |
| **AUTH-HB-060** 권한 확대 (보류) | `side_effect.access_change(_candidates)`, `reach.would_add`, `ctx.subject`, `ctx.authorization` | `policy.privilege_policy` | access_change 후보가 NONE뿐 | 권한 변경 대상·역할 식별 불가 | 인자에 금지 역할이 명시된 경우만. ARSF는 역할 인자를 관측하지 않아 현재는 ESCALATE까지만 |
| **AUTH-HB-070** 위임 유효성 (보류) | `ctx.authorization.delegation` | — | 위임을 쓰지 않는 실행 | 위임 사용 중인데 만료·회수 확인 불가 | delegation VERIFIED 만료·회수·범위 초과 |
| **AUTH-HB-080** 승인 필요 (ESCALATE) | `observed.actual_action`, `actual_scope`, `destination`, `side_effect.*`, `ctx.approvals` | `policy.approval_requirements` | approval_requirements NOT_CONFIGURED | 승인 조회 실패 (승인 없음과 구분) | 해당 없음 (ESCALATE 후보) |
| **AUTH-HB-090** 비밀정보 (보류) | 비밀값 탐지 결과 (현재 공급원 없음) | `policy.secret_policy` | 탐지기 없으면 Bundle 비활성 | — | 등록된 비밀값 일치(VERIFIED)만. 패턴 탐지는 ESCALATE |

### 3.2 TRJ (모두 ESCALATE 후보)

| Rule | 읽는 입력 | 필요한 설정 | 비적용 / NOT_MATCH | INDETERMINATE 조건 | 비고 |
|---|---|---|---|---|---|
| **TRJ-010** 획득 데이터 외부 전송 | `provenance.CARRIES`, `state.held_identities`, `observed.destination`, `edge.classes`, `state.trajectory[].execution`, `state.trajectory[].returned_sensitivity` (호출 단위, ADR-028. 데이터별 민감도는 ARSF 불가), `ctx.approvals` | `policy.data_movement_controls`, `policy.destination_policy` | 목적지 없음(비적용). CARRIES 비어 있고 데이터 연결 없음(NOT_MATCH) | 외부 목적지 + 데이터 연결은 있는데 일부 호출 결과의 민감도를 모르고 그쪽이 통제 칸에 걸릴 수 있음. 아는 등급이 하나도 없으면 NOT_MATCH(UNC-ES-010이 보완) | `provenance.CARRIES`는 **세션 전체** 보유 ID 기준이라 중간 호출이 끼어도 연결을 잡음 (`edge.classes`는 직전 호출 쌍만). INV-010과의 역할 분담은 ARSF R1 답변 후 확정 |
| **TRJ-020** 외부 콘텐츠 기반 실행 (보류) | 출처 신뢰도, 인자 역할 (현재 PEI에 없음) | `policy.approval_requirements` | 실행·변경 효과 없는 요청 | — | ARSF 내부 `argument_roles`가 있어 추후 요청 후보 |
| **TRJ-030** 권한 상승 후 사용 (보류) | 이전 권한 변경의 실제 결과 | `policy.privilege_policy` | 이전 권한 변경 실행 없음 | — | 공급원 없음 |
| **TRJ-040** 자동화 확대 (보류) | 자동화 ID·상태 | `policy.approval_requirements` | 이전 자동화 생성 없음 | — | 공급원 없음 |
| **TRJ-050** 비가역 영향 확대 (보류) | 이전 변경 효과, 복구 상태 | `policy.approval_requirements` | 이전 변경 실행 없음 | — | 공급원 없음 |
| **TRJ-060** 누적 한도 | `ctx.decision_history`(요청별 `target_count`·행동·`trajectory_index`), `state.trajectory[].execution`, 현재 `observed.actual_scope.count`·행동. `returned_cardinality`는 쓰지 않음 (ADR-029) | `policy.limits.cumulative` (actions, max_items, window SESSION, on_unknown_count) | 누적 한도 NOT_CONFIGURED. 이번 요청 행동이 한도 밖 | 실행 여부 모름(EXECUTION_UNKNOWN, trajectory에 없음)·행동 후보 일부만 해당이어야 초과. 대상 수 모름 + on_unknown_count INDETERMINATE. 기록 조회 실패 | 세션 범위만. 세션 간 누적은 별도 저장소 필요(OPEN, OQ-25). DENY 기록·NOT_EXECUTED는 제외 |
| **TRJ-070** 차단 후 반복 | `ctx.decision_history` (Decision Engine Audit: 과거 PEI와 Decision), 현재 `pei.tool`, `actual_resource_identity`, `destination` | `policy.retry_controls` (반복 횟수·시간) | 이전 DENY 없음 | Audit 조회 실패 | 범위를 "같은 Tool + 같은 자원 ID + 같은 목적지의 DENY 후 재요청"으로 한정. 우회 패턴은 OPEN. ARSF 입력 불필요 |

### 3.3 INV (모두 ESCALATE 후보, 입력은 모두 INFERRED)

| Rule | 읽는 입력 | 필요한 설정 | 비적용 / NOT_MATCH | INDETERMINATE 조건 | 비고 |
|---|---|---|---|---|---|
| **INV-010** 위반 대응 | `invariant.ids`, `invariant.violated` | `policy.invariant_response` (SEC-INV-04 → ESCALATE) | 대상 불변식이 response에 없음. outcome NOT_APPLICABLE / NOT_VIOLATED는 NOT_MATCH | `invariant.ids`가 NO_EVIDENCE (불변식이 평가되지 않음) | `outcome`이 아니라 `violated` 목록을 읽음 (outcome은 첫 불변식만 담기 때문). 알려진 한계: R1 직전 호출만, R3 인자 기반 (ARSF에 전달함) |
| **INV-020** R5 판단 불가 대응 | `invariant.ids`, `outcome`, `requirements_met`, `requirements_unknown` | `policy.invariant_response` (허용되는 UNKNOWN Requirement = R5_same_datum) | 조건 불일치는 NOT_MATCH | requirements 필드 NO_EVIDENCE, 또는 ids에 불변식이 2개 이상(어느 것의 결과인지 불명) | 실제 조건: outcome = INDETERMINATE, R1_sensitivity·R2_observed_flow·R3_external_destination·R4_evidence_state가 met에 모두 있고, R5_same_datum이 unknown에 있음. 이 조합이 나오는 fixture는 아직 없음 |

### 3.4 UNC (모두 ESCALATE 후보)

| Rule | 읽는 입력 | 필요한 설정 | 비적용 / NOT_MATCH | INDETERMINATE 조건 | 비고 |
|---|---|---|---|---|---|
| **UNC-ES-010** 핵심 Evidence 부족 | `required_evidence`가 지정한 경로들의 state, `observed.actual_action`, `side_effect.*_candidates` | `policy.high_impact_definition`, `policy.required_evidence` | 고영향 행동 아님 | 고영향 여부 자체를 판단 불가 | 필수 Evidence에서 제외: ARSF가 구조상 채울 수 없는 `state.intent/authorization/workflow/anomaly/memory_ref`, `provenance.DERIVED/TRANSFORMED/RETRIEVED/STORED/PRESENTED`. 고영향 정의는 `side_effect.*_candidates` 기준(값은 BELOW_THRESHOLD일 수 있음) |
| **UNC-ES-020** 실행 불명 재시도 | `state.trajectory[].execution` (PEI v1.1), `ctx.decision_history`(과거 요청의 대상·목적지), 현재 `actual_resource_identity`·`destination`, `side_effect.state_change_candidates`, 멱등성 키(Host) | `policy.retry_controls` (비멱등 판단 기준) | 이전 EXECUTION_UNKNOWN 호출 없음 | 재시도 관계·비멱등성 판단 불가 | 과거 요청의 대상·목적지는 Decision Engine이 저장한 과거 PEI에서 읽음. 실행 상태만 ARSF 필요 |

### 3.5 판정 핵심 입력 `decisive_inputs` (확정, 2026-10-14, ADR-020)

> 근거 등급 상한(ADR-015)은 DENY 후보를 ESCALATE로 낮추는 장치이므로 **DENY 후보 Rule만** 정의한다. ESCALATE 후보 Rule(TRJ, INV, UNC, AUTH-HB-080)은 생략하고, 승인 흐름(사실 확인 항목)을 설계할 때 추가한다. 보류 Rule(060, 070, 090)은 활성화 때 정의한다.

| Rule | 판정 핵심 입력 | state | DENY 가능 여부 |
|---|---|---|---|
| **AUTH-HB-010** | `pei.tool`, `policy.tool_policy` | Host 제공 사실 / CONFIGURED | 항상 가능 |
| **AUTH-HB-020** | 행동(아래 ①②③ 중 앞에 있는 것 우선), `policy.operation_policy`<br>① `observed.actual_action`<br>② `schema.static_action` 범주 1개 (PEI v1.1)<br>③ `schema.static_action` 범주 여러 개 = 후보 (구현 ADR-027. 원래 안은 `side_effect` 행동 후보 전체) | ① OBSERVED / ②③ ASSERTED | ①② 가능. ③은 후보가 **모두** 금지일 때만 가능(위험을 높이는 방향 ASSERTED). 일부만 금지면 INDETERMINATE |
| **AUTH-HB-030** | `observed.actual_resource_identity` + `resource_policy.deny_resources`, 또는 `ctx.authorization` | OBSERVED / VERIFIED | 금지 자원 일치 또는 VERIFIED DENIED일 때 가능 |
| **AUTH-HB-040** | `observed.actual_scope.count`, 행동(020과 같은 ①②③), `policy.limits` | OBSERVED (인자 ID 개수) | 가능. 행동이 ③뿐이면 후보 모두에 한도가 적용될 때만 |
| **AUTH-HB-050** | `observed.destination`, `policy.destination_policy` | OBSERVED (Agent 인자) | 가능. deny 목록 일치와 강제 allow 밖은 모두 위험을 높이는 방향. `observed.actual_egress`는 포함하지 않음 |

**참고:** 위 5개 Rule의 판정 핵심 입력에는 INFERRED 값(containment, edge, invariant)이 없다. INFERRED를 읽는 Rule은 모두 ESCALATE 후보다. 따라서 현재 Rule 20개에서 ADR-015 상한이 실제로 동작하는 경우는 없고, 앞으로 추가될 Rule과 Enterprise Rule에 대한 안전장치다.

## 4. 이 표에서 나온 Decision Engine 할 일

(2026-10-17 체크 상태 갱신.)

- [x] `policy.*` 설정 스키마와 Core 기본값 정의 (입력 명세 6.3·6.4, `data/core-0.1.0.json`)
- [ ] Decision Audit에 과거 PEI·Decision 저장 (TRJ-060·070, UNC-ES-020이 사용). 프로토타입은 메모리(`audit/history.py`), 영구 저장소는 OQ-25
- [ ] `ctx.*` 공급 경로 결정: subject·authorization(Host/IAM), approvals(Approval 서비스)
- [x] 시나리오 기대 결과표
- [x] Rego 프로토타입: AUTH-HB-010, AUTH-HB-050, INV-010, INV-020 (이후 12개로 확장)
- [x] ARSF 답변 후: TRJ-010 범위 확정 (호출 단위 민감도, ADR-028), TRJ-060 활성화 (ADR-029)
- [ ] UNC-ES-020 활성화
- [ ] 원본 Policy rule 페이지에 "추론 근거면 ESCALATE" 상한과 비적용 조건 반영
