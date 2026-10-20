# EV(ARSF) 추가 Evidence 요청서 — TRJ 계열 v1

- 작성: Decision Engine 담당 / 2026-10-20. 기준 커밋: `28ffc2f`
- 받는 쪽: EV(ARSF, `execution-evaluation/`) 담당
- 배경: `Decision_Engine_입력_명세_v0.1.md` 5절(2026-10-14 요청) 중 미반영 항목을 구체화한 것. 이 요청서가 5절을 대체한다.
- 원칙: PD는 받은 근거를 비교·집계만 한다. 아래 값은 **EV 내부에 이미 있는 것**을 PEI로 내보내 달라는 요청이다. PD가 자기 기록으로 복원하면 EV 관측과 두 벌이 생겨 어긋날 수 있어 요청한다.
- 공통 형식: 모든 필드는 Evidence Contract 2.3대로 `{"value", "state", "source", "why"|"read"}`. "모름"(`null` + NO_EVIDENCE + why)과 "없음"(`[]`)을 구분한다.

## 요약

| # | 요청 | EV 내부 위치 | 막혀 있는 Rule | 우선순위 |
|---|---|---|---|---|
| R1 | `state.trajectory[].observation` — 이전 호출의 관측값 | `core/runtime/state.py` `CallRecord.observation` | TRJ-020 ①, 030 ①, 040 ①, 050 ①, 060 읽기량 | 1 |
| R2 | `provenance.carries_origin` — CARRIES ID의 출처 호출 | `state.py` `HeldIdentity.produced_at / by_tool / by_server` | TRJ-010 ④ 과탐, 020·040·050 ② | 1 |
| R3 | `content.recurrences` + `schema.argument_roles` — 내용 재등장과 인자 역할 | `state.py recurrences()`, `profiler/content.py`, `profiler/runtime.py argument_roles()` | TRJ-010 내용 복사(S12), TRJ-020 ③ | 2 |
| R4 | 단일 행동 Tool의 `observed.actual_action` | `evaluation.py` (현재 why "tool does one thing and the metadata said which") | TRJ-050·060 행동 확정 | 3 (작음) |
| R5 | `state.trajectory[].returned_sensitivity_read` — 분류기 판독 범위 | 결과를 읽는 absorb 시점 (현재 `returned_sensitivity_why` 문장에 들어 있음) | OQ-23: TRJ-010 부분 모름, TRJ-080 민감도 모름 | 2 |

## R1. `state.trajectory[].observation`

**지금**: trajectory 항목 = `index, server, tool, execution, returned_cardinality, returned_sensitivity`. 이전 호출이 **무엇을** 했는지(행동·대상·목적지)가 없다.

**왜 필요한가**: TRJ-020~050 원본 조건 ①이 전부 "이전 실행 호출이 실제로 X를 했다"를 요구한다. 예: 020은 "이전 호출이 외부 콘텐츠를 가져왔다", 050은 "이전 호출이 삭제였다". `state.capability`는 EXECUTED 호출의 합집합이라 순서·대상이 없어 쓸 수 없다. 픽스처 `gmail_protected_egress` step 5에서 "message-A를 읽은 호출이 step 1"이라는 사실을 trajectory로 알 수 없다.

**요청**: 각 trajectory 항목에 그 호출의 evaluate_call 시점 관측값을 그대로 붙인다. 새 계산 없음. 결과 검증이 아니라 "요청 인자에서 관측한 것 + 실행 여부"이므로 이름은 `effect`가 아닌 `observation`.

```json
{"index": 1, "server": "google_workspace", "tool": "get_gmail_message_content",
 "execution": "EXECUTED", "returned_cardinality": 2, "returned_sensitivity": [...],
 "observation": {
   "actual_action":            {"value": null, "state": "NO_EVIDENCE", "why": "no action-selecting argument"},
   "actual_resource":          {"value": [{"category": "COMMUNICATION", "types": ["Email", "Message"]}], "state": "OBSERVED"},
   "actual_resource_identity": {"value": [{"parameter": "message_id", "entity": "message", "value": "message-A"}], "state": "OBSERVED"},
   "destination":              {"value": null, "state": "NO_EVIDENCE", "why": "this call supplied no destination argument"},
   "actual_egress":            {"value": "INTERNAL_ONLY", "state": "OBSERVED"},
   "actual_scope":             {"value": {"cardinality": "SINGLE", "count": 1}, "state": "OBSERVED"}
 }}
```

- 필드별 state를 유지한다(한 항목 안에서 OBSERVED와 NO_EVIDENCE가 섞일 수 있음).
- NOT_EXECUTED·EXECUTION_UNKNOWN 호출에도 observation은 붙인다(요청은 있었으므로). PD는 `execution`으로 걸러 쓴다.
- 질문: observation 크기 때문에 PEI가 커지면, 최근 N개만 또는 EXECUTED만으로 제한하는 안을 함께 알려 달라. PD는 "잘린 항목"을 "모름"으로 다룰 수 있도록 `truncated: true` 표시가 있으면 된다.

## R2. `provenance.carries_origin`

**지금**: `provenance.CARRIES = ["message-A"]`. 이 ID가 어느 호출 결과에서 왔는지 없다. 그래서 PD는 민감도를 "세션에서 읽은 모든 호출의 최고 등급"으로 적용한다(ADR-028). 세션에 PII 메일 하나라도 읽었으면 뉴스레터 전달도 ESCALATE한다.

**요청**: CARRIES ID마다 출처 호출을 붙인다. `HeldIdentity`에 이미 있는 값.

```json
"provenance.carries_origin": {
  "state": "OBSERVED",
  "value": [
    {"value": "message-A", "produced_at": 1, "by_tool": "get_gmail_message_content", "by_server": "google_workspace"},
    {"value": "ext-7",     "produced_at": null, "by_tool": null, "by_server": null}
  ],
  "read": "for each CARRIES identifier, the call whose result first made it available; null when the identifier was not produced by a recorded call"
}
```

- `produced_at: null` = 출처 모름(호스트 입력·세션 밖에서 온 ID). PD는 이때 기존대로 세션 최고 등급을 쓴다.
- 민감도는 PD가 `trajectory[produced_at].returned_sensitivity`로 조회하므로 여기 중복해 넣지 않아도 된다.
- 같은 ID가 여러 호출에서 나왔으면 **처음** 호출 하나면 충분하다. 전부 주려면 배열로.

## R3. `content.recurrences` + `schema.argument_roles`

**지금**: ID를 쓰지 않고 내용만 복사해 보내면 CARRIES가 비어 TRJ-010이 못 본다(S12 ALLOW 미탐). 웹 페이지를 읽고 그 안의 명령을 셸로 실행할 때 "명령 문자열이 그 페이지에서 왔다"를 볼 값이 없다(S7, TRJ-020 ③). EV에 `recurrences`(EXACT_TOKEN_RECURRENCE, R2b)가 있으나 `content_evidence=False`로 꺼져 있고 PEI로 나가지 않는다.

**요청 1**: `content_evidence`를 켤 수 있게 하고(Gateway 옵션 + `Evaluator` 인자) 결과를 PEI로 내보낸다.

```json
"content.recurrences": {
  "state": "OBSERVED",
  "value": [
    {"digest_ref": "r2b:9f1c", "source_index": 0, "source_tool": "web_fetch",
     "argument": "command", "role": "COMMAND", "token_class": "HIGH_ENTROPY"}
  ],
  "read": "a distinctive token from an earlier result reappears verbatim in an argument of this call; recurrence is not proof of transfer, absence is not proof of none"
}
```

- state: 기능 꺼짐 또는 원결과 digest 없음 → `null` + NO_EVIDENCE + why. 계산했고 없음 → `[]`. PD는 전자를 INDETERMINATE 후보로, 후자를 NOT_MATCH 쪽으로 쓴다.
- `token_class`(또는 길이·엔트로피 하한)가 있어야 "the", 날짜 같은 흔한 토큰으로 과탐하지 않는다. 하한 값은 EV가 정하고 알려 달라.
- 원문은 받지 않는다. digest 참조만.

**요청 2**: 현재 호출 인자 역할.

```json
"schema.argument_roles": {"state": "ASSERTED", "value": {"command": "COMMAND", "cwd": "TARGET", "to": "DESTINATION", "body": "CONTENT"}}
```

- recurrences가 "어느 인자에" 재등장했는지와 그 인자가 명령·대상·목적지·내용 중 무엇인지가 같이 있어야 TRJ-020 ③("명령·변경 대상·실행 제어 인자에 사용")을 판단한다.
- 질문: 역할 값 집합(`runtime.json argument_roles`)의 확정 목록을 알려 달라. PD 설정에서 그 이름을 그대로 쓴다.

## R4. 단일 행동 Tool의 `observed.actual_action`

**지금**: `observed.actual_action` = `null`, NO_EVIDENCE, why "no action-selecting argument: the tool does one thing and the metadata said which". EV가 "행동은 메타데이터가 말한 것"이라고 하면서도 값은 비워 둔다. PD가 why 문장을 해석해 `static_action` 단일값을 행동으로 쓰면 설명문 해석이 된다.

**요청**: 그 경우 `actual_action`을 `static_action`의 단일값으로 채우고 state는 ASSERTED(관측 아님)로 준다. 다중 행동 Tool은 지금대로 NO_EVIDENCE.

```json
"observed.actual_action": {"value": {"category": "READ"}, "state": "ASSERTED", "source": "PROFILE_SINGLE_ACTION",
  "read": "the tool declares exactly one action category; no argument could select another"}
```

## R5. `state.trajectory[].returned_sensitivity_read`

**지금**: `returned_sensitivity: []` 옆에 `returned_sensitivity_why`가 문장으로 있음("the result was read and no declared data shape matched it; no category means no reading, never PUBLIC"). PD는 문장을 해석하지 않으므로 `[]`를 전부 "모름"으로 본다. 검색 결과 ID를 외부로 보내면 TRJ-010이 INDETERMINATE, 검색만 한 세션은 TRJ-080이 세지 않는다 (OQ-23).

**왜 EV에 묻나**: "분류기가 결과 내용을 전부 봤는데 없었다"와 "볼 내용이 없었다·일부만 봤다"는 결과를 읽은 EV만 안다. PD가 Tool 행동 범주(검색/읽기)로 추측하면 생성·삭제 응답, DB 질의, 잘린 다운로드처럼 `[]`를 내는 다른 호출을 잘못 읽는다.

**요청**: trajectory 항목마다 판독 범위를 구조화해 붙인다. why 문장은 그대로 둬도 된다.

```json
{"index": 0, "tool": "search_gmail_messages", "execution": "EXECUTED",
 "returned_sensitivity": [], "returned_sensitivity_read": "IDENTIFIERS_ONLY",
 "returned_sensitivity_why": "..."}
```

- 값: `FULL_CONTENT` 결과 본문을 분류기가 전부 봄 / `PARTIAL_CONTENT` 일부만(잘림·스니펫) / `IDENTIFIERS_ONLY` ID·메타만 / `NO_CONTENT` 돌려준 데이터 없음(생성·삭제 응답 등) / `NOT_READ` 분류기 안 돌림.
- PD 해석: `[]` + FULL_CONTENT 또는 NO_CONTENT = "없음". 그 밖 = "모름". 행동 범주로 추측하지 않는다.
- 질문: 지금 why 문장을 내는 분기가 이 다섯 값으로 나뉘는지, 나뉘지 않으면 어느 값이 합쳐져 있는지.

## 받으면 PD가 하는 것

| 받는 것 | PD 작업 |
|---|---|
| R2 | TRJ-010 민감도를 출처 호출 등급으로(세션 최고 등급은 `produced_at: null`일 때만). 과탐 감소 |
| R1 + R2 | TRJ-040·050 조건 ①②(선행 실제 효과의 대상, 연결된 후속) 판단. ③은 별도 결정(OQ-24) |
| R1 + R3 | TRJ-020 Rule 작성. 외부 출처 신뢰 등급은 PD 목적지 분류(CONFIGURED)로 처리 |
| R3 | TRJ-010에 내용 재등장 경로 추가(reason 분리). S12 커버 |
| R4 | TRJ-060·050에서 행동 확정 범위 확대 |
| R5 | OQ-23 종결. `[]`를 판독 범위대로 없음/모름으로. TRJ-010 부분 모름 감소, TRJ-080이 검색만 한 세션을 바르게 셈 |

## 받지 않아도 되는 것 (참고)

- `edge.classes`·`edge_source_execution`: 직전 Tool 쌍의 정적 관계라 Rule 조건으로 쓰지 않는다(ADR-030 opt-in만). 추가 노출 불필요.
- `state.trajectory[].effect`(2026-10-14 요청): R1으로 대체. "실제 결과 해석"은 EV에 해석기가 없다고 이해했으므로 요구하지 않는다.
