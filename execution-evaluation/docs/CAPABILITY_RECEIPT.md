> **2026-11-12 후속 Core 통합:** 내장 Tool 공급·다중 출처 세션·서버 영수증을 Runtime DB에 연결했습니다. 이 문서의 이전 보류 사항과 구분하며, 최신 범위·저장 형식 2·적용 조건은 [Core 통합 기록](../../docs/CORE_MAIN_SYNC.md)을 확인하세요. Docker 재빌드·실제 Profile 변경은 아직 실행하지 않았습니다.

# 호출별 capability 영수증 (`GET /v1/runtime/evaluations/{evaluation_id}/receipt`, 2026-11-12)

한 평가에 대해 흩어져 있던 근거를 한 번에 읽는 조회입니다. 상태 조회, PEI·D1(내부 토큰), 통제 기록(PD+EN), 결과 callback을 이어 줍니다. 코드: `core/runtime_api/receipt.py`, 경로 등록: `core/runtime_api/app.py`.

## 인증과 동작

- `ARSF_CONTROL_AUTH_TOKEN`(Adapter가 가진 control 토큰). 순서는 `/control`과 같습니다: 토큰 없음 503 `CONTROL_ENDPOINT_DISABLED`, 틀림 401, 없는 ID 404.
- **읽기만 합니다.** 아직 통제가 계산되지 않은 평가는 `decision.control_status: "not_read"`로 답하고 Decision을 일으키지 않습니다.
- 메모리에만 있습니다(평가 기록과 같은 수명). 재시작하면 사라집니다.
- OpenAPI 화면에는 넣지 않았습니다(`include_in_schema=False`). 기존 문서 계약 시험의 연산 목록은 그대로입니다.

## 본문 (`receipt_schema_version` "1.0")

| 키 | 내용 |
| --- | --- |
| `evaluation_id`, `request_id`, `session_id`, `call_id`, `received_at`, `status` | 식별자와 평가 상태 |
| `tool` | `origin`, `tool_name`, MCP면 `mcp_server_id`, 내장이면 `agent_id` |
| `profile` | SPS가 보낸 `profile_id`, `profile_version`, `profile_digest`, (1.1) `catalogue_id`, `snapshot_id` |
| `state_before` | 이 호출의 D1이 실은 S(t): `trajectory_index`, `trajectory[]`(각 행 `index`, `server`, `tool`, `execution`, `returned_sensitivity`, `returned_sensitivity_why`, `returned_cardinality`), `held_identities.count`, `capability`, `d1_state_fields`(state.* 필드별 증거 상태) |
| `call_evidence` | (2026-11-19) 이 호출의 D1 근거: `actual_action`·`action_basis`·`static_action`·`static_action_possible`의 값과 state, 차원별 `tool_candidates`(정적)와 `call_candidates`(호출 단위), `side_effect_call_basis`, 목적지는 state와 개수만. [CALL_CONTRACTS.md](CALL_CONTRACTS.md) |
| `d1_sha256` | 이 평가의 D1 본문 정규 JSON sha256 |
| `decision` | `control_status`, `pd`(`decision`, `decision_id`, `reason_code`, `matched_rule_ids`, `policy_version`, `decided_at`, `error`), `en`(`decision`, `directive`, `decision_id`), 실패 시 `failure` |
| `settlement` | 결과 callback 기록: `execution`, `call_index`, `next_state_index`, `result_summary` |

들어가지 않는 것: 인자, 결과 내용, 관측값·목적지 주소, 보유 ID 값(개수만), PD `detail`, ESCALATE 메시지·TRANSFORM 본문.

## 세션 영수증을 만드는 법

이 호출이 남긴 S(t+1)은 자기 영수증에 없습니다. 같은 세션의 **다음** 평가 영수증 `state_before.trajectory`에서 `index == 이 호출의 settlement.call_index`인 행이 그것입니다.

- `execution: NOT_EXECUTED`, `returned_sensitivity: null` → 미실행 이력만 전달
- `execution: EXECUTED`, `returned_sensitivity: [{category, level, …}]` → 반환 민감도 전달 (예: Notion 결과의 `PERSONAL`)
- `[]` → 결과는 읽었고 인식된 범주 없음 (PUBLIC이라는 뜻 아님)

Adapter 도구 `adapter/tools/ctrlai_receipt.py`가 이 조회와 Adapter의 로컬 영수증을 `evaluation_id`로 이어 보여 줍니다.

## 시험

`tests/test_receipt.py` (6): 인증·없는 ID·Decision 미유발, 토큰 미설정 503, 한 영수증의 ID·출처·프로필·PD 규칙·EN·정산, 다음 영수증에 첫 호출 행(D1과 같은 값), NOT_EXECUTED 전달, 인자·결과·보유 ID 값 미포함.
