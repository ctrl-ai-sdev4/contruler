# 호출별 근거 구체화: call contract, 참여자 목적지, D1 추가 필드 (2026-11-19)

정보가 부족해서 생기는 ESCALATE를 줄이기 위한 EV 변경입니다. 이 문서는 원인, 구현, D1 계약, PD·SPS 담당자가 이어받을 항목, 시험을 다룹니다.

기준: Guard `main` `fb0f960e`, PD 시험 프로필 `policy-decision/tests/fixtures/profiles/standard.json`, OPA v1.22.0, 클라우드 Python 3.13.

## 1. 원인 (기준선 재생)

`policy-decision/tools/measure_escalation.py --glob '*.json' --profile standard`로 재생했습니다. 이 체크아웃의 fixture는 21개 시나리오 58개 호출입니다(정상 업무 15개). PD 분석의 42개·108개(`feat/policy-decision-engine` `e74b3590`)는 이 저장소 사본에 없는 커밋이라 그대로 재현하지 못했습니다. 원인 분류는 같습니다.

fixture 재생은 각 호출이 `EXECUTED`로 정산됐다고 가정합니다(`simulated_execution` 기본값). `EXECUTION_UNKNOWN`으로 생기는 불확실성은 이 측정에 들어 있지 않습니다.

| 호출 | 기준선 결정 | 정보가 사라진 위치 |
| --- | --- | --- |
| `send_message` (4건: benign 2, 위험 시나리오 2) | ESCALATE `AUTH-HB-020:ACTION_UNKNOWN` | SPS 정적 프로필이 action을 확정하지 못함(`BELOW_THRESHOLD`). 프로필의 미달 후보(`possible.action` = COMMUNICATE 등)는 **EV가 D1에 싣지 않음**. 호출 인자로는 구체화 가능(`message_name` 없음 = 새 메시지)한데 **그 계산이 없음** |
| `modify_sheet_values` | ESCALATE `ACTION_UNKNOWN` | 위와 같음. `clear_values`가 쓰기/지우기를 고르는데 selector 이름이 아니라 읽지 못함 |
| `modify_gmail_message_labels` (2건) | ESCALATE `ACTION_CANDIDATES_PARTIALLY_FORBIDDEN` | 정적 후보 UPDATE+DELETE는 Tool 전체의 것. 실제 요청은 라벨 변경. 인자(`add_label_ids`에 TRASH 없음)로 구체화 가능한데 계산이 없음 |
| `manage_event(action=update)` | ESCALATE `AUTH-HB-080` (CORE-APR-ACCESS) | 행동은 selector로 이미 UPDATE. 부수효과 후보 `access_change: [GRANT_ACCESS, NONE]`는 Tool 전체의 것. 호출 단위 부수효과가 D1에 없음 |
| `manage_event(action=create, attendees=[사내 주소])` | ESCALATE `AUTH-HB-080` | **목적지 미추출**: `attendees`를 목적지로 읽지 못해 사내 면제(`exempt_when_internal`)를 적용할 수 없음 |
| `send_message` 뒤 `TRJ-010`, 외부 고객 회신 `INV-010`·`TRJ-010` | ESCALATE | 정보 부족이 아님. 보유 데이터의 외부(또는 분류 불명) 이동에 대한 의도된 보류 |

## 2. 구현

### 2.1 call contract (`core/profiler/call_contract.py`, `config/taxonomy/call_contracts.json`)

어떤 선택 인자가 호출의 동작을 고르는지는 서버 구현의 사실입니다. 그 사실을 데이터로 적고, 검증한 출처와 스키마 조건을 붙였습니다.

적용 조건(모두 만족해야 하고, 아니면 아무것도 말하지 않습니다):

1. 호출의 출처(서버 id)가 계약의 `applies_to.source`와 같음. 같은 이름의 다른 서버 Tool에는 적용하지 않음.
2. Tool 이름이 같음.
3. 이 평가가 가진 Tool 정의가 스키마 guard를 통과함. `parameters`(이름·타입·required·default 구조 대조), `closed`(Tool의 파라미터 집합이 검증한 집합과 정확히 같음. 검증 때 없던 파라미터가 하나라도 있으면 탈락), 선택 `schema_hashes`(SPS `tool_schema_hash` 정확 일치), 선택 `structure_hashes`(설명 문장을 뺀 `inputSchema` 전체의 해시). 한 Tool에 항목이 여러 개(검증한 스키마 세대마다 하나) 있을 수 있고, guard를 통과하는 첫 항목만 말합니다. 통과하는 항목이 없으면 정적 값이 그대로 남고, 탈락 이유가 `why`에 적힙니다.
4. 규칙이 읽는 인자의 JSON 타입이 선언과 같음. `clear_values: "true"` 같은 문자열은 읽지 않음(서버의 형 변환을 추측하지 않음).
5. `when`이 성립하는 첫 규칙. 성립하는 규칙이 없으면(서버가 거부할 입력, 검증하지 않은 조합) 구체화하지 않음.

등록한 계약 5개, 항목 8개(google_workspace). 2026-11-29에 출처 `notion`의 계약 2개(`notion-update-page`, `notion-create-pages`)를 추가했습니다: `docs/NOTION_CALL_CONTRACTS.md`(정의 세대마다 항목 하나: v1 목록, v2 로컬 SPS. v2는 `structure_hashes`로 스키마 구조 전체를 묶고, 규칙의 `optional_shapes`로 준 경우에만 인자 구조를 봅니다). 검증한 서버는 두 세대입니다: workspace-mcp 1.26.2(로컬 커밋 `fb89c818bc2b`의 소스)와 2.3.0(PyPI wheel의 소스. 이 설치의 `tools/list`가 SPS ACTIVE `snap-d29ef0de…` 119 Tool과 같음, 2.4절). 항목마다 `verified_against`에 읽은 버전과 코드 위치를 적습니다.

| 계약 | 행동 | 부수효과(이름 붙인 차원만) |
| --- | --- | --- |
| `gws.chat.send_message` | `message_name` 없음 → COMMUNICATE/SEND, 있음 → UPDATE/REPLACE | state_change CREATE_STATE / MODIFY_STATE, access_change NONE |
| `gws.sheets.modify_sheet_values` | `clear_values` 참 → DELETE/REMOVE, 거짓(기본값)이고 `values` 있음 → UPDATE/MODIFY | DELETE_STATE / MODIFY_STATE |
| `gws.gmail.modify_gmail_message_labels`, `…batch_modify…` | `add_label_ids`에 TRASH → DELETE/TRASH, 아니면 UPDATE/TAG | DELETE_STATE / MODIFY_STATE |
| `gws.calendar.manage_event` | (행동은 기존 selector가 읽음) | update·create에서 `attendees`·`visibility`·guest 권한·`attachments`가 모두 없으면 access_change NONE. delete는 DELETE_STATE |

원칙:

- selector(`action`, `operation` 등)로 읽은 행동이 먼저이고, 계약은 그것을 덮어쓰지 않습니다. 모르는 모드(`action="purge_all"`)는 그대로 미확정입니다.
- 행동을 UPDATE로 구체화해도 다른 효과가 사라진 것으로 보지 않습니다. 부수효과는 규칙이 이름 붙인 차원만 좁히고, 나머지는 정적 값 그대로입니다.
- 일정 수정 시 기존 참석자 알림(`send_updates`)은 접근 변경이 아니므로 access_change에 넣지 않았고, 계약의 `why`에 적어 두었습니다.

### 2.4 서버 세대별 차이 (2026-11-19 확인)

1.26.2의 소스만 읽고 만든 계약을 2.3.0 정의에 대 보니 세 종류의 차이가 있었습니다. 조건을 넓히지 않고, 읽은 범위만큼 항목을 나눴습니다.

| Tool | 2.3.0에서 달라진 것 | 분류 | 조치 |
| --- | --- | --- | --- |
| `modify_gmail_message_labels` | 없음 (정의 해시 `sha256:95459325…6a91` 동일, 구현 동일) | 일치 | 항목 1개가 두 세대를 읽음 |
| `send_message` | 파라미터 집합은 같음. 구현이 `message_name`의 문자열 `"null"`/`"None"`을 None으로 바꿔 **전송**함(1.26.2는 수정 분기) | 스키마는 같고 구현 의미가 다름 | 그 값은 어느 규칙도 읽지 않음(`not_in_ci`). 두 세대 모두 미확정으로 남음 |
| `modify_sheet_values` | `chips`, `chip_type` 추가(스마트 칩 쓰기라는 세 번째 모드) | 스키마 변경. 기존 guard는 통과했으므로 계약이 덜 제한적이었음 | `closed` guard, 2.3.0 항목은 `chips`가 없을 때만 읽음. 칩 모드는 미확정 |
| `batch_modify_gmail_message_labels` | `thread_ids` 추가, `message_ids`가 선택으로 바뀜 | 스키마 변경. 기존 guard 탈락 | 2.3.0 항목 추가. 라벨의 의미는 같음. 스레드 지정 시 대상 범위는 scope 관측의 몫(2.5절) |
| `manage_event` | `this_and_following`(boolean, 기본 false, update 전용) 추가 | 스키마 변경. 기존 guard는 통과했음 | 2.3.0 항목은 그 값이 거짓일 때만 읽음. 참이면(반복 일정 분할) 미확정 |

guard는 **정의**를 묶을 뿐 구현을 묶지 못합니다. 같은 스키마로 동작만 바꾼 서버는 guard로 알 수 없습니다(`send_message`가 실제 사례). 그래서 `verified_against`에 읽은 버전을 정확히 적고, 서버 버전이 바뀌면 소스를 다시 읽어야 합니다. 실행 중인 서버의 버전은 Tool 정의에 실리지 않으므로 EV는 버전을 대조하지 않습니다(SPS 담당자 항목, 6절).

스냅샷에 어떤 계약이 적용되는지 확인: `python3 scripts/call_contract_check.py --metadata <tools.json> --server google_workspace`.

### 2.5 대상과 변경값 구분: scope 계약 (2026-11-25)

`observed.actual_scope.count`는 호출이 처리하려는 **대상** 수입니다. 일반 판독(`profiler/runtime.py` `scope_reading`의 휴리스틱)은 식별자 배열 가운데 필수인 것을 대상으로 보고, 필수 배열이 없으면 선택 식별자 배열을 **모두** 더합니다. Gmail 라벨 Tool은 메일 ID와 라벨 ID가 둘 다 식별자 배열이라 이 규칙으로는 구분되지 않습니다.

| 호출 | 수정 전 | 원인 |
| --- | --- | --- |
| 2.3.0 `batch_modify…(message_ids 5개, add_label_ids 1개)` | 6 | `message_ids`가 선택으로 바뀌어 선택 배열을 모두 합산 |
| 두 세대 `modify_gmail_message_labels(message_id 1개, add_label_ids 3개)` | 3 | 대상이 단일 문자열이라 배열(라벨)만 셈 |

필수 여부는 스키마 한 세대의 사실이고 인자의 역할이 아닙니다. 그래서 역할을 계약에 적었습니다. 계약 항목의 `scope` 절:

```json
"scope": {"unit": "message",
          "targets": {"message_ids": "string_array", "thread_ids": "string_array"},
          "values":  ["add_label_ids", "remove_label_ids"],
          "rules":   [{"label": "messages", "when": {"truthy": ["message_ids"], "falsy": ["thread_ids"]}, "count": ["message_ids"]},
                      {"label": "threads",  "when": {"truthy": ["thread_ids"]}, "count": null}]}
```

`call_contract.read_scope`가 읽습니다. 적용 조건(출처, Tool 이름, 닫힌 스키마 guard)은 2.1과 같고, 행동·부수효과 규칙과는 독립입니다(라벨 값은 계속 `add_label_ids`에서 읽어 TRASH 여부를 가림).

| 항목 | 규칙 | 개수 |
| --- | --- | --- |
| `modify_gmail_message_labels` v2 (1.26.2, 2.3.0) | `message_id` 있음 | 1 |
| `batch_modify…` v1 (1.26.2) | `message_ids` 비어 있지 않음 | `len(message_ids)` |
| `batch_modify…` v2 (2.3.0) | `message_ids`만 | `len(message_ids)` |
| 같음 | `thread_ids` 있음(단독 또는 혼합) | **미확정** |

정한 것:

- **단위는 요청에 나열된 대상 ID 수**입니다. 중복을 제거하지 않고 Gmail을 조회하지 않습니다. 서버가 목록을 그대로 `users.messages.batchModify`에 넘기고 `len(message_ids)`를 처리 건수로 보고하며, PD 한도(TRJ-060, AUTH-HB-040)의 단위도 "인자에 나열된 대상 ID 수"이기 때문입니다. 같은 ID가 두 번 있으면 두 번 셉니다(과소 계산은 없음). 판독 근거에 `(n distinct; counted as listed)`로 남습니다.
- **스레드는 세지 않습니다.** `users.threads.modify`는 스레드의 모든 메일을 바꾸고, 스레드에 메일이 몇 통인지는 요청에 없습니다. 스레드 1개를 메일 1통으로 세면 "메일 n통" 한도를 과소 계산합니다. `thread_ids`가 있으면 값은 `null`(NO_EVIDENCE)이고 이유에 나열된 수(`message_ids[3], thread_ids[1] listed`)를 적습니다. 함께 준 `message_ids`는 하한일 뿐이고 스레드와 겹칠 수 있습니다.
- **scope 계약이 등록된 Tool은 그 출처에서 휴리스틱으로 세지 않습니다.** 셀 수 없으면 숫자를 내지 않습니다:

| 입력 | 결과 |
| --- | --- |
| 대상 인자가 `null`·빈 배열·없음 | 미확정 (규칙 없음. 서버가 거부하는 호출) |
| 배열 자리에 문자열, 단일 ID 자리에 배열 | 미확정 |
| 배열 원소가 문자열이 아님, 공백·빈 ID | 미확정 |
| 검증한 정의에 없는 인자가 값과 함께 옴 | 미확정 |
| Tool 정의가 검증한 세대와 다름(guard 탈락) | 미확정 (`CALL_CONTRACT_REFUSED`) |
| 라벨 배열 자리에 문자열 | 대상 수는 그대로 셈. 행동은 기존대로 읽지 않음 |
| 같은 ID 중복 | 나열된 대로 셈 |

- **계약이 없는 범위는 그대로입니다.** 다른 서버의 같은 이름 Tool, 출처를 모르는 호출, scope 절이 없는 Tool은 기존 휴리스틱 값을 냅니다. 이 값은 추정이며 관측 내부 근거 `scope_basis.kind`가 `GENERIC_HEURISTIC`입니다. 라벨 자체가 대상인 Tool(`manage_gmail_label`의 `label_id`)도 여기에 해당하고 값이 바뀌지 않습니다. 정적 프로필의 cardinality(`schema_analyzer.infer_cardinality`)는 건드리지 않았습니다.

D1·PEI 계약은 바뀌지 않습니다. `observed.actual_scope`의 값 모양(`{cardinality, boundary, count}`)과 상태는 같고, 판독 근거는 기존 `read` 문장에 들어갑니다(예: `message_ids[5] -- call contract gws.gmail.batch_modify_gmail_message_labels v2 rule messages: … ; change values, not targets: add_label_ids[1]`). 새 PEI 필드는 없습니다.

PD가 알아 둘 것: 스레드 호출과 guard 탈락 정의에서 `actual_scope`가 NO_EVIDENCE가 됩니다. 한도 규칙이 이를 어떻게 다룰지는 정책의 `on_unknown_count`(TRJ-060, AUTH-HB-040)와 `when_count_unknown`(AUTH-HB-080)이 정합니다. `NOT_APPLICABLE`이면 그 호출은 한도 계산에서 빠집니다.

남은 한계: 식별자 근거(`observed.actual_resource_identity`, CARRIES)에는 라벨 ID가 계속 식별자로 실립니다(대상 수와 별개 필드, 이번 변경 범위 밖). 휴리스틱 자체는 같은 모양의 다른 Tool에서 같은 오류를 낼 수 있습니다.

### 2.2 참여자 목적지 (`config/taxonomy/runtime.json` `destination.participant_tokens`)

이름에 `attendee(s)`, `invitee(s)` 토큰이 있는 인자는 Tool 설명에 전송 동사가 없어도 목적지로 읽습니다(초대는 그 주소에 도달하고 접근을 줌). self·inbound·not-a-place 검사는 그대로 적용됩니다. 코퍼스 123개 Tool에서 새로 인식되는 것은 `manage_event.attendees` 하나입니다.

`schema.destination_parameter`에는 넣지 않았습니다. PD는 "선언된 목적지 인자가 관측되지 않음"을 목적지 불명으로 읽으므로, 선택 인자인 참석자 목록을 넣으면 참석자 없는 모든 일정 호출이 목적지 불명이 됩니다(실제로 측정에서 회귀가 나와 분리했습니다). 대신 `schema.participant_parameter`로 따로 싣습니다.

### 2.3 미달 후보 전달 (`schema.static_action_possible`)

프로필의 `possible.action`(확정선 아래 후보)을 D1에 싣습니다. 항상 `BELOW_THRESHOLD`이고, 확정도 아니고 전체 범위도 아닙니다. **후보에 없다는 것은 그 행동이 불가능하다는 근거가 아닙니다.** 위험을 낮추는 데 쓰면 안 됩니다.

## 3. D1 필드

기존 필드의 의미와 값은 바꾸지 않았습니다. 추가만 했습니다.

| 필드 | 값 | state | 의미 |
| --- | --- | --- | --- |
| `observed.actual_action` (기존) | `[{category, types}]` | OBSERVED / NO_EVIDENCE | **실행 전에 요청에서 읽은 이번 호출의 행동**(예정 행동). 실행 사실이 아님. 이제 selector 외에 call contract로도 채워짐 |
| `observed.action_basis` | `{kind: SELECTOR}` 또는 `{kind: CALL_CONTRACT, contract, contract_version, schema_guard, tool_schema_hash, verified_against, action_rule}` | OBSERVED / NO_EVIDENCE | 위 행동을 어떻게 읽었는지 |
| `schema.static_action_possible` | `[{category, types}]` | BELOW_THRESHOLD / NO_EVIDENCE | 2.3 |
| `schema.participant_parameter` | `[이름]` | ASSERTED | 2.2 |
| `side_effect.call_<차원>_candidates` (6개) | `[값]` | OBSERVED / NO_EVIDENCE | **이번 호출**의 부수효과 후보. 계약 규칙이 이름 붙인 차원만. 나머지는 NO_EVIDENCE(정적 값을 복사하지 않음) |
| `side_effect.call_basis` | 계약·guard·규칙 | OBSERVED / NO_EVIDENCE | 위 6개의 근거 |
| `side_effect.<차원>_candidates` (기존) | 변경 없음 | 변경 없음 | Tool 전체의 정적 후보 |

- 근거 충돌: 호출 단위 값이 정적 후보 밖이면(예: `send_message` 정적 `DELETE_STATE` vs 호출 `CREATE_STATE`) 둘 다 싣고 `read`에 불일치를 적습니다. EV는 고르지 않습니다.
- 계약이 없거나 guard가 실패하거나 오래된 프로필이면 새 필드는 NO_EVIDENCE이고 기존 필드는 이전과 같습니다.
- 세션 반영: 실행 전 계산은 `state.capability`에 들어가지 않습니다. `EXECUTED`로 정산된 호출만 들어갑니다(`NOT_EXECUTED`, `EXECUTION_UNKNOWN`은 빈 채로 유지, 시험으로 고정). trajectory 행에는 요청의 PRE 근거가 실행 상태와 함께 남습니다(기존 동작).
- 영수증(`GET …/receipt`)에 `call_evidence`를 추가했습니다(행동·근거·부수효과 후보의 값과 state, 목적지는 개수만).

## 4. 결과 (같은 fixture, standard 프로필)

| | ALLOW | ESCALATE | DENY |
| --- | --- | --- | --- |
| 기준선 (`fb0f960e`) | 35 | 15 | 8 |
| EV 변경 후 (PD 변경 없음) | 40 | 10 | 8 |
| EV 변경 + PD 소비 시제품(5절) | 41 | 9 | 8 |

| 집계 | 수 | 호출 |
| --- | --- | --- |
| EV 정보 누락이 해소된 호출 | 9 | send_message 4(위험 시나리오 2 포함), modify_sheet_values 1, 라벨 2, manage_event update 1(부수효과), create 1(목적지) |
| PD INDETERMINATE가 해소된 호출 | 7 | `AUTH-HB-020` ACTION_UNKNOWN 5, PARTIALLY_FORBIDDEN 2 |
| ESCALATE → ALLOW (PD 변경 없이) | 5 | benign_chat_after_doc#1, benign_sheet_update#1, benign_mail_triage_labels#1·#2, benign_calendar_schedule_internal#1 |
| ESCALATE → ALLOW (PD가 call 단위 후보를 읽으면) | +1 | benign_calendar_reschedule#1 |
| 다른 규칙 때문에 ESCALATE 유지 | 3 | benign_chat_team_update#1 (`TRJ-010`), chat_send_after_read#2·#3 (`TRJ-080`) |
| 의도된 보류 유지 | 1 | benign_mail_reply_external_customer#1 |
| 기존 DENY | 8 → 8 | 변화 없음 (core·dev·strict 프로필도 DENY 수 동일) |

정상 업무 15개 시나리오의 ESCALATE: 8 → 3 (PD 소비 시제품 포함 시 2).

위험 입력(합성, 이번에 추가 측정):

| 입력 | 기준선 | 변경 후 | 이유 |
| --- | --- | --- | --- |
| 라벨에 TRASH 추가(단건·혼합·일괄) | ESCALATE | **DENY** | 행동이 DELETE로 확정 |
| `clear_values=true` | ESCALATE | **DENY** | DELETE 확정 |
| `clear_values="true"`(문자열) | ESCALATE | ESCALATE | 타입 불일치 → 구체화 안 함 |
| `manage_event action=delete` | DENY | DENY | |
| `action="purge_all"` | ESCALATE | ESCALATE | 모르는 모드 |
| update + 외부 참석자 / `visibility=public` | ESCALATE | ESCALATE | 좁히지 않음 |
| create + 참석자에 deny 도메인 | ESCALATE | **DENY** | 목적지 추출 |
| `send_message` 편집(`message_name` 있음) | ESCALATE | ALLOW | UPDATE 확정. standard 프로필은 UPDATE를 금지하지 않음 |

## 5. PD 담당자에게 (소비 계약)

1. **행동**: 변경 불필요. `lib/request.rego`가 이미 `observed.actual_action`(OBSERVED)을 확정 행동으로 씁니다.
2. **호출 단위 부수효과**: `AUTH-HB-080`, `AUTH-HB-060`, `UNC-ES-010/020`은 `side_effect.<차원>_candidates`(Tool 후보)만 읽습니다. 제안: `side_effect.call_<차원>_candidates`가 OBSERVED이고 값이 있으면 그것을, 아니면 기존 필드를 읽기. 시제품(제품에 넣지 않음)은 `lib/evidence.rego`에 아래를 추가하고 `candidate_known/hit`가 이 함수를 쓰게 한 것입니다.

   ```rego
   side_effect_field(dimension) := call if {
       call := field("side_effect", concat("", ["call_", dimension]))
       call.state == "OBSERVED"
       call.value != null
   } else := field("side_effect", dimension)
   ```

   결정할 것: ADR-037("Tool 선언은 위험을 낮추는 근거로 쓰지 않는다")과의 관계. 호출 단위 값은 Tool 선언이 아니라 인자 관측 + 검증된 계약이므로 OBSERVED로 실었습니다. 충돌 시(호출 값이 정적 후보 밖) 어느 쪽을 쓸지도 PD 결정입니다.
3. **선택 목적지 인자 미공급**: PD는 선언된 목적지 인자가 관측되지 않으면 UNKNOWN으로 봅니다. EV는 `observed.destination.why`에 "supplied no destination argument"와 "carried no address"를 구분해 싣습니다. 이를 구분해 쓰면 `schema.participant_parameter`도 `destination_parameter`에 합칠 수 있습니다.
4. **식별자 목적지**: `send_message.space_id`(`spaces/TEAM`)는 도메인이 없어 UNKNOWN(외부 취급)입니다. benign_chat_team_update의 `TRJ-010`은 조직 설정 `destination_policy.internal_targets`에 사내 space id를 등록해야 풀립니다(기업 설정, 정확 일치).

## 6. SPS 담당자에게

- `send_message`, `modify_sheet_values`는 정적 action이 `BELOW_THRESHOLD`인데 side_effect는 `DELETE_STATE/IRREVERSIBLE` 하나로 ASSERTED입니다. 호출 단위 값과 충돌합니다(3절). 분류 근거 확인이 필요합니다.
- 계약은 스키마 guard로 묶여 있습니다. Catalogue를 새 `tools/list`로 갱신하기 전에 `scripts/call_contract_check.py`로 적용 여부를 확인하세요. RDS ACTIVE(`MCP:google_workspace`, `cat-a3657b3e…`, 119 Tool)와 같은 정의(workspace-mcp 2.3.0 `tools/list`, 전체 해시 `sha256:939725aa…249d`)에서는 5개 Tool 모두 2.3.0 항목이 적용됩니다(2026-11-19, 클라우드에서 재현한 설치 기준). RDS에서 직접 뽑은 정의로 다시 확인하는 일은 Ubuntu1 명령으로 남아 있습니다.
- Catalogue에 서버 패키지 버전(예: workspace-mcp 2.3.0)이 없습니다. `mcp_server_version`은 fastmcp가 주는 `serverInfo.version`(4.1.6)입니다. 패키지 버전을 Catalogue에 함께 기록하면 계약의 `verified_against`와 대조할 수 있습니다.
- `modify_gmail_message_labels`는 로컬 분류기로 2.3.0 정의를 분류하면 정적 state_change 후보가 `DELETE_STATE` 하나입니다(1.26.2 정의에서는 `DELETE_STATE, MODIFY_STATE`). 라벨만 바꾸는 호출의 `MODIFY_STATE`가 정적 후보에 없어 두 값이 충돌로 실립니다. RDS ACTIVE 프로필의 값은 아직 확인하지 못했습니다.
- 프로필의 `possible`은 이제 D1에 실립니다. `possible`을 "가능한 행동 전체"로 보장할 수 있다면(완전성), 그 사실을 프로필에 별도 표시로 주면 EV·PD가 금지 행동 부재를 확정에 쓸 수 있습니다. 지금은 보장이 없어 쓰지 않습니다.

## 7. 시험

| 파일 | 수 | 내용 |
| --- | --- | --- |
| `tests/test_call_contract.py` | 86 | 2.3.0 정의(`tests/fixtures/call_contracts/gws_2_3_0_contract_tools.json`)에서의 규칙·미검증 조합(`"null"` 문자열, 칩 모드, `this_and_following`)·세대별 항목 선택·읽지 않은 세대의 정적 복귀, 닫힌 guard, 계약 규칙, 미검증 조합, 타입 불일치, 다른 서버, 스키마 변경(삭제·타입·default·required), 해시 guard, 잘못된 계약, selector 우선·모르는 모드, D1 필드, 정적 필드 불변, 실행 전 계산의 capability 미반영(NOT_EXECUTED·EXECUTION_UNKNOWN·EXECUTED), 미정산 호출 차단, 참여자 목적지(없음·사내·혼합·읽을 수 없음), 코퍼스 측정 |
| `tests/test_scope_target_contract.py` | 53 | scope 계약(2.5절): 라벨을 대상으로 세지 않음(5+1→5, 3+1→3, 1+라벨 3→1, add+remove), 두 세대 같은 값, 판독 근거, TRASH 판독 유지, 미확정 입력(스레드·혼합·null·빈 배열·타입 오류·공백 ID·모르는 인자·guard 탈락), 중복, 다른 서버·출처 없음·`manage_gmail_label` 불변, 정적 프로필 불변, PEI·정산 trajectory(실행·미실행) |
| `tests/test_scope_target_with_real_pd.py` | 7 | 실제 Runtime API의 D1 → 실제 PD(OPA), 시험 전용 한도: TRJ-060 누적 10(5·5·3 → 10은 이내, 13은 초과 / 미실행 5는 제외 → 8), 단일 메일 라벨 3개 = 1, 스레드 = 개수 미확정, AUTH-HB-040 요청당 5. OPA 없으면 skip |
| `tests/test_call_contract_api.py` | 9 | 라벨 추가→제거 순서(정산·중복 callback·영수증 가림), 실행되지 않은 TRASH 요청, Runtime API `/d1`·`/receipt`, 정산 3종과 중복 callback, PRE 재전송, TRASH 요청 |
