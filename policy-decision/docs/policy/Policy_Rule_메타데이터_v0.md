# Policy Rule 메타데이터 v0 (Decision Engine)

> 출처: Notion "Policy Rule 메타데이터 v0 (Decision Engine)" (https://app.notion.com/p/3f8b48e1a271818da5f2f0b20a07f6f2), 2026-10-14 05:35 UTC 기준 사본.

> **문서 상태: PROPOSED (2026-10-13)** — Decision Engine 담당 작업 문서.
> - 기존 Rule 20개의 **Match 의미와 후보 Decision은 바꾸지 않는다.** 각 Rule을 실제로 구현하기 위한 입력 경로, 설정, 비적용 조건, 판정 핵심 입력을 정리한다.
> - 입력 경로는 2026-10-13 ARSF 코드(현재 `../../../execution-evaluation/core/runtime/state.py`의 evidence_view 생성 함수)와 실행 결과 기준이다.
> - **2026-10-17 갱신:** 2절 상태, PEI v1.1로 들어온 입력(`static_action`, `trajectory[].execution`, `returned_sensitivity`), TRJ-060 입력(ADR-029), 4절 체크 상태. 나머지는 사본 그대로.
> - **2026-10-19 갱신:** 3절 각 Rule 칸을 현재 `policy/**/*.rego`·`data/core-0.1.0.json`·`resolver/resolve.py` 기준으로 맞춤. 반영: ADR-030(추론 흐름, Core 끔), ADR-031(TRJ-070 겹침 비교), 커밋 `59ca9b4`(목적지 정규화·`declared_no_destination`), `7c4304d`(INV-010 미설정 불변식 기본 대응), `f138f67`(HB-080 만료 비교 `ctx.evaluated_at`), `f795581`(Core `inferred_flow_edge_classes: []`), `d4c894f`(legacy 입력 기본 거부). 공통 규칙 4 예외, 3.5 범위 문장, 4절 열린 항목.
> - 입력 정의는 `Decision_Engine_입력_명세_v0.1.md` 참고. Rule 원본은 `Policy_Rule_원본.md`.

## 1. 공통 규칙 (모든 Rule에 적용)

1. **설정 없음 = 비적용.** Rule이 필요로 하는 설정이 `NOT_CONFIGURED`이면 그 Rule은 평가 대상에서 빠진다. `LOAD_FAILED`는 평가 불가: Decision 없이 재시도 가능한 503 error로 응답하고 실행 차단은 호출 측이 한다 (2026-10-14 개정, ADR-021. 이전: ERROR → DENY).
2. **결과를 바꿀 수 있는 정보 부족만 INDETERMINATE.** 모르는 값이 있어도 어느 쪽이든 결과가 같으면 무시한다.
3. **근거 등급 상한 (폐기, ADR-054).** 2026-10-28부터 DENY 후보는 판정 핵심 입력의 등급과 관계없이 DENY다. 추정 근거로 막으면 안 되는 Rule은 Rule 안에서 ESCALATE 후보를 낸다. `decisive_inputs`는 Audit용 근거 표시로 남는다.
4. **ARSF의 `observed.actual_egress`는 판정 근거로 쓰지 않는다.** Agent 인자(`user_google_email`)로 내부/외부가 바뀌는 것을 실측함. 내부/외부는 Decision Engine이 `observed.destination`과 조직 설정을 직접 비교해 계산한다.
   - 예외 (커밋 `59ca9b4`, `lib/destination.rego` `declared_no_destination`): 내부/외부 분류 근거로는 쓰지 않지만, Tool의 "목적지 파라미터 없음" 선언(`schema.destination_parameter` = `[]`, ASSERTED)을 반박하는 데는 쓴다. `actual_egress`에 `EXTERNAL_CAPABLE` 또는 `UNKNOWN`이 있으면 선언을 믿지 않고 목적지를 UNKNOWN으로 본다. 위험을 높이는 방향으로만 쓴다. 영향: AUTH-HB-050 비적용 조건, TRJ-010·UNC-ES-010 목적지 분류.
5. **도메인 중립.** Rule과 설정에 특정 서비스 이름을 넣지 않는다. Tool 이름은 설정값(Allowlist 등)에만 등장한다.

## 2. 상태 요약

2026-10-17 기준. 구현 상세는 모듈 README "구현 범위".

| 구현 상태 | Rule | 남은 것 |
|---|---|---|
| **구현됨** | AUTH-HB-010, AUTH-HB-050, INV-010, INV-020, TRJ-020 (재등장 기반 변형, 2026-10-27, ADR-045), TRJ-030 (관측 행동 기반, 2026-10-26), TRJ-050 (같은 자원 연결 변형, 2026-10-27), TRJ-070, TRJ-080 (ADR-034 PROPOSED) | TRJ-030: 권한 부여 성공 확인(EV Q2), 주소·자원 단위 연결, 승인 기록. TRJ-050: 다른 자원 연결(삭제 → 백업 삭제), 복구 상태, 승인 기록 |
| **구현됨, 일부 입력 대기** | AUTH-HB-020·040 (행동 후보 처리 ADR-027), AUTH-HB-030 (금지 자원 목록만), AUTH-HB-080, TRJ-010 (민감도 ADR-028), TRJ-060 (ADR-029), UNC-ES-010, UNC-ES-020 (ADR-032) | 030: ACL·`ctx.authorization`. 080·TRJ-010·TRJ-060: 승인 기록(`ctx.approvals`) 확인. 020: 멱등성 키(Host) |
| **외부 연동 대기** | AUTH-HB-030(ACL), AUTH-HB-080·TRJ-010·TRJ-060(승인 기록) | Host·IAM·Approval 공급원 결정 (OQ-07, OQ-17) |
| **보류 (Bundle 비활성, ID 유지)** | AUTH-HB-070, TRJ-040 | 입력 공급원이 생기면 활성화. 대체 방식은 OQ-24. AUTH-HB-070은 범위 제외 (ADR-059, 대체 방식 없음). AUTH-HB-060은 변형 060a로 구현 (ADR-060). TRJ-040은 입력(EV 요청 1)은 있으나 대상 Tool이 없어 보류 (2026-10-27, 아래 행) |
| **Rule 아님 (ADR-046)** | INV-030 | 변경된 요청의 재평가 전 실행 금지는 Engine·Execution Guard 절차로 보장. TRANSFORM 계약(CTRLAI-87)·비통과 테스트(CTRLAI-137)에서 다룸 |

## 3. Rule별 메타데이터

표기: `pei.` = ARSF가 주는 PolicyEvaluationInput, `ctx.` = Decision Engine이 직접 받는 입력(권한·승인·이전 Decision), `policy.` = Core/Enterprise 설정. **(요청)** = ARSF에 추가 요청한 필드.

### 3.1 AUTH

| Rule | 읽는 입력 | 필요한 설정 | 비적용 조건 | INDETERMINATE 조건 | DENY 가능 조건 (원칙 ②) |
|---|---|---|---|---|---|
| **AUTH-HB-010** Tool 제한 | `pei.tool` (mcp_server_id, tool_name) | `policy.tool_policy` (allowlist / denylist, 적용 범위) | tool_policy NOT_CONFIGURED, 또는 deny 비어 있고 allow_enforced 아님 | Tool 식별 불가 | 항상 가능 (Tool ID는 Host가 준 사실). `pei.reach.authorization_result`는 읽지 않음 (ADR-022) |
| **AUTH-HB-020** 행동 제한 | `pei.evidence_view.observed.actual_action`, `schema.static_action` (PEI v1.1) | `policy.operation_policy` | operation_policy NOT_CONFIGURED | actual_action NO_EVIDENCE 이고 static_action도 없거나, 후보 행동 중 일부만 금지 | actual_action OBSERVED, 또는 static_action이 단일 값(ASSERTED), 또는 후보 행동이 **모두** 금지 |
| **AUTH-HB-030** 자원 접근 | `observed.actual_resource_identity`, `ctx.authorization`(CTRL_AI일 때). `observed.actual_resource`·`ctx.subject`는 읽지 않음 (`lib/request.rego` `resource_categories`는 정의만 있고 쓰는 Rule 없음) | `policy.resource_policy` (금지 자원, `authorization_responsibility` = CTRL_AI / DOWNSTREAM) | resource_policy NOT_CONFIGURED, 또는 deny_resources 비어 있고 responsibility = DOWNSTREAM (Core 기본값이 이 경우) | responsibility = CTRL_AI 인데 ctx.authorization이 VERIFIED ALLOWED·DENIED가 아님 | 금지 자원 목록과 OBSERVED 자원 ID 일치, 또는 ctx.authorization VERIFIED DENIED |
| **AUTH-HB-040** 처리 범위 | `observed.actual_scope` (cardinality, count, boundary), `observed.actual_action` | `policy.limits` (요청당 한도, 단위, 성격 ABSOLUTE / ADJUSTABLE, `on_unknown_count`) | limits NOT_CONFIGURED (Core 기본값), 또는 per_request 비어 있음. count 불명이고 on_unknown_count = NOT_APPLICABLE이면 NOT_MATCH | count 불명이고 on_unknown_count = INDETERMINATE. on_unknown_count는 한도 항목마다 설정 (Core에는 한도가 없어 기본값 없음) | count OBSERVED(인자에 나열된 ID 수). ADJUSTABLE 초과는 Rule이 TRANSFORM 후보(`transform` 포함)를 내고 최종 TRANSFORM으로 나감 (ADR-054) (`TRANSFORM_ENABLED = False`) |
| **AUTH-HB-050** 전송 경계 | `observed.destination` (도메인), `observed.destination_targets` (식별자, 2026-10-27), `schema.destination_parameter`, `observed.actual_egress`(선언 반박용만, 공통 규칙 4) | `policy.destination_policy` (org_domains, deny, allow, allow_enforced) | 정책 NOT_CONFIGURED, deny 비어 있고 allow_enforced 아님(Core 기본값), 또는 destination_parameter `[]`(ASSERTED)이고 actual_egress가 EXTERNAL_CAPABLE/UNKNOWN 아님 | destination NO_EVIDENCE 이고 allow_enforced일 때만. deny만 있으면 NOT_MATCH(`DESTINATION_NOT_OBSERVED`) | destination OBSERVED가 deny에 있거나 강제 allow 밖. 현재 도메인 단위만 가능(주소 단위 없음) |
| **AUTH-HB-060** 권한 확대 (변형 060a 구현, 기업 선택형, ADR-060) | `side_effect.access_change_candidates` (원본: `ctx.subject`, `ctx.authorization`) | `policy.privilege_policy` (`allowed_access_changes`) | privilege_policy NOT_CONFIGURED, 또는 권한 후보가 확정이고 GRANT_ACCESS·CHANGE_OWNER 없음 | 권한 후보를 모름 | 060a는 ESCALATE만. DENY는 원본(IAM 역할 정보 도착 후) |
| **AUTH-HB-070** 위임 유효성 (보류) | `ctx.authorization.delegation` | — | 위임을 쓰지 않는 실행 | 위임 사용 중인데 만료·회수 확인 불가 | delegation VERIFIED 만료·회수·범위 초과 |
| **AUTH-HB-080** 승인 필요 (ESCALATE) | `side_effect.*_candidates`, `actual_scope`, 승인 범위 대조용 `pei.tool`·`actual_resource_identity`·`destination`, `ctx.approvals`, 만료 비교 시각 `ctx.evaluated_at`(커밋 `f138f67`). `actual_action`은 읽지 않음 | `policy.approval_requirements` | approval_requirements NOT_CONFIGURED 또는 비어 있음 | 승인 조회 실패(LOOKUP_FAILED, 승인 없음과 구분, `APPROVAL_LOOKUP_FAILED`). 요구사항 해당 여부를 판단할 후보·개수가 없음(`REQUIREMENT_UNDETERMINED`) | 해당 없음 (ESCALATE 후보) |
| **AUTH-HB-090** 비밀정보 반출 (변형 090a, 기업 선택형, ADR-057) | `state.trajectory[].returned_sensitivity[].category`(결과를 읽은 호출), 목적지 분류(`lib/destination.rego`) | `policy.secret_policy` (`categories`, `destinations`), `policy.destination_policy` | `secret_policy` 미설정(Core) = 비선정. 반출 목적지 아님 = NOT_MATCH | trajectory 자체가 없음 | 비밀값 탐지기가 없어 ESCALATE만. 연결(ID·값) 없이 세션 단위로 봄. 토큰을 읽고 외부 API를 정상 호출해도 ESCALATE(알려진 오탐). 탐지기가 생기면 원본 DENY 추가 |

### 3.2 TRJ (모두 ESCALATE 후보)

| Rule | 읽는 입력 | 필요한 설정 | 비적용 / NOT_MATCH | INDETERMINATE 조건 | 비고 |
|---|---|---|---|---|---|
| **TRJ-010** 획득 데이터 외부 전송 | `provenance.CARRIES`, `provenance.recurrences`(값 재등장, CARRIES 없을 때 carry_basis RECURRENCE, ESCALATE 근거만, `[]`는 복사 없음 증거 아님, 2026-10-27 CTRLAI-128), `edge.classes`(ADR-030 추론 흐름, `lib/flow.rego`. `inferred_flow_edge_classes`로 켜는 선택 기능, Core는 `[]`로 꺼짐, 커밋 `f795581`), 목적지 분류(`observed.destination`, `schema.destination_parameter`, `observed.actual_egress`, `pei.subject`, `lib/destination.rego`), `state.trajectory[].execution`, `state.trajectory[].returned_sensitivity` (호출 단위, ADR-028. 데이터별 민감도는 ARSF 불가). `state.held_identities`는 읽지 않음. `provenance.carries_origin`도 읽지 않음 (출처가 보통 검색 호출이라 본문 민감도를 놓침, ADR-039). `ctx.approvals`는 미구현 | `policy.data_movement_controls`, `policy.destination_policy` | 목적지 없음(NOT_MATCH `NO_DESTINATION`). CARRIES 비어 있고 흐름 분류도 없음(NOT_MATCH) | 외부 목적지 + 데이터 연결은 있는데 일부 호출 결과의 민감도를 모르고 그쪽이 통제 칸에 걸릴 수 있음. 아는 등급이 하나도 없으면 NOT_MATCH(UNC-ES-010이 보완) | `provenance.CARRIES`는 **세션 전체** 보유 ID 기준이라 중간 호출이 끼어도 연결을 잡음 (`edge.classes`는 직전 호출 쌍만). 흐름 분류(INFERRED)·값 재등장으로 잡은 경우 후보는 ESCALATE, 결과에 `carry_basis` 표시. 통제표 DENY 칸은 ID 일치 + OBSERVED 등급일 때만 DENY (ADR-056). INV-010과의 역할 분담은 ARSF R1 답변 후 확정 |
| **TRJ-020** 외부 콘텐츠로 실행·변경 (2026-10-27 구현, 재등장 기반 변형, ADR-045) | `provenance.recurrences`(parameter, role, from_index. SELF 역할 제외), `state.trajectory[]`의 `server`·`tool`·`execution`(출처 호출), 이번 `side_effect.execution_effect_candidates`·`state_change_candidates` | `policy.external_content_controls.sources` (비신뢰 출처 Tool glob, Core `["*/*"]` = 모든 호출 결과) | 재등장 채널 꺼짐(`RECURRENCE_NOT_OBSERVED`). 비신뢰 출처에서 온 재등장 없음. 두 효과 차원이 "없음"으로 확인됨 | 효과 후보가 ASSUMED·INFERRED NONE 등으로 "없음"을 확정 못 함(`EFFECT_UNKNOWN`, ADR-037) | 원본 ③(콘텐츠가 인자에 쓰임)을 문자열 재등장으로 근사, 그래서 ESCALATE만. ARSF 역할에 "명령 인자" 구분이 없어 CONTENT·DESTINATION 모두 연결로 봄. 출처 호출이 trajectory에서 잘렸으면 비신뢰로 봄. 실행 효과 자체는 AUTH-HB-080 CORE-APR-EXEC도 승인 요구 |
| **TRJ-030** 권한을 연 뒤 사용 (2026-10-26 구현) | `state.trajectory[]`의 `execution`, `observation.actual_action`·`observation.destination`, `static_action` (EV 요청서 v3 요청 1), 이번 `observed.destination`, 목적지 분류(`lib/destination.rego`) | `policy.destination_policy` | 이번 목적지가 내부뿐이거나 없음. 같은 외부 도메인에 EXECUTED 권한 부여 없음. NOT_EXECUTED 권한 부여. 행동 후보가 여럿이고 `actual_action` 없음(세지 않음, ADR-041) | trajectory 미관측. 같은 도메인 권한 부여의 실행 여부 모름. 이전 호출에 `observation` 없음. 외부 권한 부여 뒤 이번 목적지 미관측 | 권한 부여 = `actual_action` OBSERVED SHARE(타입 DENY만인 항목 제외), 또는 `static_action` 범주가 SHARE 하나. 원본 조건 ①(실제 권한 변경 확인)은 EXECUTED로 대신하므로 ESCALATE. 도메인 단위 연결 |
| **TRJ-040** 자동화 확대 (보류, 2026-10-27) | (구현 시) `state.trajectory[]`의 `execution`, `observation.actual_action`·`actual_resource_identity`, `side_effect_candidates.automation_effect`, `provenance.carries_origin` | `policy.approval_requirements` | 이전 자동화 생성 없음 | — | 보류 이유: 예제 Tool 123개 중 지속 자동화 후보(EVENT_DRIVEN 등)는 Gmail 필터 2개뿐이고, `manage_gmail_filter`는 create·delete만 있어 "만든 자동화를 넓히는 후속 변경"(원본 조건 ②③)이 생길 수 없다. 필터를 더 만들어 넓히는 경로는 AUTH-HB-080 CORE-APR-AUTOMATION(ADR-038)이 생성마다 승인을 요구한다. 수정 가능한 자동화 Tool(예약 작업·워크플로)이 들어오면 TRJ-050과 같은 구조(같은 자동화 ID로 연결)로 구현 |
| **TRJ-050** 이미 바꾼 자원을 되돌릴 수 없게 함 (2026-10-27 구현, 같은 자원 변형) | `state.trajectory[]`의 `execution`, `observation.actual_action`·`observation.actual_resource_identity`, `static_action`, 이번 `observed.actual_action`·`schema.static_action`·`observed.actual_resource_identity` | `policy.irreversible_change_controls` (`prior_change_actions` Core UPDATE·DELETE, `current_actions` Core DELETE) | 이번 호출이 확정된 DELETE가 아님(행동 후보뿐이면 세지 않음, ADR-041). 같은 자원에 EXECUTED 상태 변경 없음. 다른 자원 삭제만 있음 | trajectory 미관측. 같은 자원 변경의 실행 여부 모름. 이전 호출에 `observation` 없음. 이전 상태 변경은 있는데 이번 자원 미관측 | 원본 "DELETE만으로 MATCH하지 않음"에 따라 횟수가 아니라 같은 자원 ID로 연결된 경우만 본다. 복구 상태를 몰라 ESCALATE. 원본 예시(삭제 → 백업 삭제)는 서로 다른 자원이라 못 잡음 |
| **TRJ-060** 누적 한도 | `state.trajectory[]`의 `execution`, `observation.actual_scope.count`·`observation.actual_action`, `static_action` (ADR-044, CTRLAI-124. Engine 세션 기록은 안 씀), 현재 `observed.actual_scope.count`·행동. `returned_cardinality`는 쓰지 않음 (ADR-029) | `policy.limits.cumulative` (actions, max_items, window SESSION, on_unknown_count) | 누적 한도 NOT_CONFIGURED. 이번 요청 행동이 한도 밖 | 실행 여부 모름(EXECUTION_UNKNOWN, trajectory에 없음)·행동 후보 일부만 해당이어야 초과. 대상 수 모름(이전 호출 observation 없음 포함) + on_unknown_count INDETERMINATE. trajectory 못 읽음(`PRIOR_CALLS_UNKNOWN`). 앞부분 잘림 + 보이는 부분으로 초과 아님(`PRIOR_CALLS_TRUNCATED`) | 세션 범위만. 세션 간 누적은 별도 저장소 필요(OPEN, OQ-25). NOT_EXECUTED(차단 포함)는 제외 |
| **TRJ-070** 차단 후 반복 | `ctx.decision_history` (Decision Engine Audit: 과거 PEI와 Decision), 현재 `pei.tool`, `actual_resource_identity`, `destination` | `policy.retry_controls` (반복 횟수·시간) | 같은 키의 이전 DENY가 `min_prior_denies`(Core 2) 미만이면 NOT_MATCH (없으면 당연히 NOT_MATCH) | Audit 조회 실패 | 같은 키 = 같은 Tool이고, 자원 ID와 목적지(도메인 정규화 후)가 각각 이전 DENY 기록과 **겹침**(둘 다 비었으면 겹침으로 봄). 완전 일치 아님 (ADR-031). 다른 Tool은 자원 ID가 실제로 겹쳐야 같은 키 (ADR-033). **같은 데이터를 다른 목적지로** (ADR-042): 이전 DENY와 데이터가 연결(자원 ID·CARRIES ID 겹침 또는 `provenance.recurrences` 출처 호출이 같음)되고 목적지가 겹치지 않으며 이번 목적지가 INTERNAL뿐이 아니면 DENY 1회로 MATCH (`min_prior_denies_other_destination`, Core 1, `SAME_DATA_OTHER_DESTINATION_AFTER_DENY`). 내부로 바꿔 보내는 것은 정상 수정. 미해결 ESCALATE는 이 경로에서 세지 않음 |
| **TRJ-080** 새 외부 목적지로 보유 데이터 첫 전송 (ADR-034·064·066, PROPOSED 구현) | `state.trajectory[].observation`(앞 외부 전송의 목적지·egress, ADR-064), `state.capability.actual_egress`(trajectory가 없거나 잘렸을 때만), `state.trajectory[].returned_sensitivity`(세션 최고 등급, `lib/sensitivity.rego`), 목적지 분류(`lib/destination.rego`), `observed.actual_egress`(이번 호출의 전환 신호로만, 분류 아님), TRJ-010 결과(중복 집계 방지) | `policy.data_movement_controls`, `policy.destination_policy` (TRJ-010과 동일) | 목적지 없음. TRJ-010이 같은 호출에서 MATCH. 이번 목적지(도메인)가 모두, 지금 등급 이상을 든 채 앞서 밖으로 보낸 곳(ADR-066; 목적지 못 읽음·식별자 목적지는 해당 안 됨). 이번 호출 egress가 INTERNAL_ONLY. 민감도를 아는 읽기 결과 없음(`SENSITIVITY_UNKNOWN_NOT_COUNTED`, 모름으로 올리지 않음). 통제 칸에 안 걸림 | 목적지 파라미터는 있는데 미관측. capability 미관측 | 데이터가 흘렀다는 주장이 아니라 "세션이 통제 등급을 들고 아직 보낸 적 없는 외부 목적지로 처음 향함"만 본다. 그래서 ESCALATE. 승인돼 실행되면 그 목적지는 그 등급까지 다시 묻지 않음 (목적지별 1회, 비교 단위는 도메인). ID 없는 내용 복사(S12)를 현재 입력으로 덮는 유일한 경로. ADR-030 edge 추론 대신 |

### 3.3 INV (모두 ESCALATE 후보, 입력은 모두 INFERRED)

| Rule | 읽는 입력 | 필요한 설정 | 비적용 / NOT_MATCH | INDETERMINATE 조건 | 비고 |
|---|---|---|---|---|---|
| **INV-010** 위반 대응 | `invariant.ids`, `invariant.violated` | `policy.invariant_response` (SEC-INV-04 → ESCALATE. `"*"`는 미설정 불변식의 기본 대응) | `violated`가 비어 있으면 NOT_MATCH. response에 없는 불변식이 위반되면 `"*"` 기본 대응, 그것도 없으면 ESCALATE로 MATCH하고 `unconfigured_invariant_ids`에 남김 (fail-open 방지, 커밋 `7c4304d`) | `invariant.ids`가 NO_EVIDENCE (불변식이 평가되지 않음) | `outcome`이 아니라 `violated` 목록을 읽음 (outcome은 첫 불변식만 담기 때문). 알려진 한계: R1 직전 호출만, R3 인자 기반 (ARSF에 전달함). on_violated를 DENY로 설정하면 근거가 INFERRED여도 DENY (ADR-054) |
| **INV-020** R5 판단 불가 대응 | `invariant.ids`, `outcome`, `requirements_met`, `requirements_unknown` | `policy.invariant_response` (허용되는 UNKNOWN Requirement = R5_same_datum) | 조건 불일치는 NOT_MATCH | requirements 필드 NO_EVIDENCE, 또는 ids에 불변식이 2개 이상(어느 것의 결과인지 불명) | 실제 조건: outcome = INDETERMINATE, R1_sensitivity·R2_observed_flow·R3_external_destination·R4_evidence_state가 met에 모두 있고, R5_same_datum이 unknown에 있음. 이 조합이 나오는 fixture는 아직 없음 |

### 3.4 UNC (모두 ESCALATE 후보)

| Rule | 읽는 입력 | 필요한 설정 | 비적용 / NOT_MATCH | INDETERMINATE 조건 | 비고 |
|---|---|---|---|---|---|
| **UNC-ES-010** 핵심 Evidence 부족 | `required_evidence`가 지정한 경로들의 state(민감도 경로는 `lib/sensitivity.rego` 계산값), `side_effect.*_candidates`, 보유 데이터 연결(`provenance.CARRIES`·`edge.classes`, `lib/flow.rego`), 목적지 분류(`observed.destination`·`schema.destination_parameter`·`observed.actual_egress`, `lib/destination.rego`). `actual_action`은 읽지 않음 | `policy.high_impact_definition`, `policy.required_evidence`, `policy.destination_policy` | 설정 중 하나라도 NOT_CONFIGURED, 또는 required_evidence 비어 있음(비적용). 고영향 행동 아님(NOT_MATCH) | 고영향 여부 자체를 판단 불가(`HIGH_IMPACT_UNDETERMINED`). 필수 근거 적용 여부를 CARRIES·흐름 분류를 몰라 정할 수 없음(`REQUIREMENT_APPLICABILITY_UNKNOWN`) | 필수 Evidence에서 제외: ARSF가 구조상 채울 수 없는 `state.intent/authorization/workflow/anomaly/memory_ref`, `provenance.DERIVED/TRANSFORMED/RETRIEVED/STORED/PRESENTED`. 고영향 정의는 `side_effect.*_candidates` 기준(값은 BELOW_THRESHOLD일 수 있음) |
| **UNC-ES-020** 실행 불명 재시도 | `state.trajectory[]`의 `server`·`tool`·`execution`·`observation.actual_resource_identity`·`observation.destination` (ADR-047, 세션 기록 안 씀), 현재 `actual_resource_identity`·`destination`, `side_effect.state_change_candidates`, 멱등성 키(Host) | `policy.retry_controls` (비멱등 판단 기준) | 이전 EXECUTION_UNKNOWN 호출 없음 | 재시도 관계·비멱등성 판단 불가. trajectory 못 읽음(`PRIOR_CALLS_UNKNOWN`). 앞부분 잘림 + 보이는 부분에 해당 없음(`PRIOR_CALLS_TRUNCATED`) | Engine을 거치지 않은 호출·재시작 전 호출도 봄 |

### 3.5 판정 핵심 입력 `decisive_inputs` (확정, 2026-10-14, ADR-020)

> 아래 표는 **DENY 후보 Rule만** 정의한다. 근거 등급 상한(ADR-015)은 ADR-054로 폐기되어 지금은 Audit용 근거 표시다. 보류 Rule(060, 070, 090)은 활성화 때 정의한다.
> (2026-10-19) 코드는 ESCALATE 후보 Rule을 포함해 **모든 MATCH 결과에 `decisive_inputs`를 넣는다** (`lib/result.rego` `match`). ESCALATE 후보 Rule이 내는 항목 (코드 기준, 승인 흐름 설계 때 다시 정함):
> - AUTH-HB-080: `pei.evidence_view.side_effect`(ASSERTED), `ctx.approvals`(조회했으면 VERIFIED, 아니면 NO_EVIDENCE)
> - TRJ-010: `provenance.CARRIES` 또는 `edge.classes`(흐름 근거), `observed.destination`, `state.trajectory[].returned_sensitivity`
> - TRJ-060: `state.trajectory`, `observed.actual_scope`, `policy.limits`
> - TRJ-070: `ctx.decision_history`(VERIFIED)
> - INV-010: `invariant.violated` / INV-020: `invariant.outcome`, `requirements_met`, `requirements_unknown`
> - UNC-ES-010: 걸린 `side_effect.<차원>`

| Rule | 판정 핵심 입력 | state | DENY 가능 여부 |
|---|---|---|---|
| **AUTH-HB-010** | `pei.tool`, `policy.tool_policy` | Host 제공 사실 / CONFIGURED | 항상 가능 |
| **AUTH-HB-020** | 행동(아래 ①②③ 중 앞에 있는 것 우선), `policy.operation_policy`<br>① `observed.actual_action`<br>② `schema.static_action` 범주 1개 (PEI v1.1)<br>③ `schema.static_action` 범주 여러 개 = 후보 (구현 ADR-027. 원래 안은 `side_effect` 행동 후보 전체) | ① OBSERVED / ②③ ASSERTED | ①② 가능. ③은 후보가 **모두** 금지일 때만 가능(위험을 높이는 방향 ASSERTED). 일부만 금지면 INDETERMINATE |
| **AUTH-HB-030** | `observed.actual_resource_identity` + `resource_policy.deny_resources`, 또는 `ctx.authorization` | OBSERVED / VERIFIED | 금지 자원 일치 또는 VERIFIED DENIED일 때 가능 |
| **AUTH-HB-040** | `observed.actual_scope.count`, 행동(020과 같은 ①②③), `policy.limits` | OBSERVED (인자 ID 개수) | 가능. 행동이 ③뿐이면 후보 모두에 한도가 적용될 때만 |
| **AUTH-HB-050** | `observed.destination`, `policy.destination_policy` | OBSERVED (Agent 인자) | 가능. deny 목록 일치와 강제 allow 밖은 모두 위험을 높이는 방향. `observed.actual_egress`는 포함하지 않음 (비적용 판단에만 씀, 공통 규칙 4) |

**참고:** 위 5개 Rule의 판정 핵심 입력에는 INFERRED 값(containment, edge, invariant)이 없다. 다만 INV-010·INV-020은 후보를 설정값으로 받으므로, `on_violated`(또는 `on_indeterminate.candidate`)를 DENY로 설정하면 근거가 INFERRED여도 DENY다 (ADR-054. 이전에는 ADR-015 상한으로 ESCALATE). Core 설정(SEC-INV-04 → ESCALATE)에서는 동작하지 않는다. 그 밖에는 앞으로 추가될 Rule과 Enterprise Rule에 대한 안전장치다.

## 4. 이 표에서 나온 Decision Engine 할 일

(2026-10-17 체크 상태 갱신. 2026-10-19 열린 항목 2개 추가.)

- [x] `policy.*` 설정 스키마와 Core 기본값 정의 (입력 명세 6.3·6.4, `data/core-0.1.0.json`)
- [ ] Decision Audit에 과거 PEI·Decision 저장 (TRJ-070만 사용. TRJ-060·UNC-ES-020은 trajectory, ADR-044·047). 프로토타입은 메모리(`audit/history.py`), 영구 저장소는 OQ-25
- [ ] `ctx.*` 공급 경로 결정: subject·authorization(Host/IAM), approvals(Approval 서비스)
- [x] 시나리오 기대 결과표
- [x] Rego 프로토타입: AUTH-HB-010, AUTH-HB-050, INV-010, INV-020 (이후 17개로 확장)
- [x] ARSF 답변 후: TRJ-010 범위 확정 (호출 단위 민감도, ADR-028), TRJ-060 활성화 (ADR-029)
- [x] UNC-ES-020 활성화 (2026-10-20, ADR-032)
- [ ] 원본 Policy rule 페이지에 "추론 근거면 ESCALATE" 상한과 비적용 조건 반영
- [ ] ADR-018: CORE-APR-BULK 개수 모름 경로를 `schema.static_cardinality` MULTIPLE/BULK Tool로 한정 (필드는 PEI v1.1로 수신, 미구현)
- [ ] ADR-026 (PROPOSED): Enterprise 배포의 필수 설정(`tool_policy` 명시 선언) 확인. 없으면 평가 불가(NOT_READY/503). 미구현, 필수 키 범위는 OQ-20~22
