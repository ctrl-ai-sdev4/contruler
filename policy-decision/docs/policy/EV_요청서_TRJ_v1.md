# EV(ARSF) 요청서 v3

- 작성: Decision Engine(PD) 담당 / 2026-10-21
- 받는 쪽: EV(ARSF, `execution-evaluation/`) 담당
- 기준: ARSF `origin/main` `54dd321` (Runtime API, CRTL-110). **정식 경로는 Runtime API**로 봅니다.
- **이 문서 하나만 보시면 됩니다.** 이전 요청(Notion "PEI 요청 및 공유 사항", 이 파일의 v1·v2)은 보지 않으셔도 됩니다.

> **구현 방식은 자유입니다.** 각 요청의 "바꿀 곳"과 JSON 예시는 PD가 ARSF 코드를 읽고 쓴 **참고**입니다. ARSF 구조에 더 맞는 방법이 있으면 그렇게 해 주세요. PD에게 필요한 것은 각 요청의 "형식"(어떤 사실이 PEI 어디에 오는지)뿐입니다. 필드 이름이나 위치를 바꾸고 싶으시면 알려 주시면 PD가 맞춥니다.

## 한눈에 보기

| | 개수 | 내용 |
|---|---|---|
| **작업 요청** | 5 | 아래 1절. 요청마다 지금 → 왜 → 보내 주실 것 → 형식 → 바꿀 곳(참고) → PD가 할 것 순서입니다 |
| **확인 부탁** | 7 | PD가 ARSF 코드를 읽고 이해한 내용. 틀린 것만 알려 주세요 (2절) |
| **질문** | 2 | 코드로 답을 못 찾은 것 (3절) |
| 이미 됨 | 4 | 이전에 요청했지만 이미 있어 뺐습니다 (4절) |

**이 요청으로 PD가 할 수 있게 되는 것**

| 요청 | PD가 새로 구현하는 Rule | PD가 더 정확해지는 Rule |
|---|---|---|
| 1. 이전 호출 정보 | **TRJ-020** 외부 콘텐츠를 읽은 뒤 실행·변경 (예: 웹 페이지 조회 → 페이지 속 명령 셸 실행)<br>**TRJ-030** 권한을 바꾼 뒤 그 권한 사용 (예: 파일을 외부인에게 공유 → 그 외부인에게 전송)<br>**TRJ-050** 연속 변경으로 되돌릴 수 없게 됨 (예: 삭제 → 백업까지 삭제)<br>**TRJ-040** 만든 자동화를 나중에 넓힘 (예: 전달 필터 생성 → 범위 확대) | TRJ-060 누적 한도: PD가 따로 복사해 두던 값 대신 EV 값으로 합산 |
| 2. 출처 호출 | — | TRJ-010 민감 데이터 외부 전송: 세션 최고 등급 대신 그 ID를 가져온 호출의 등급으로 판단 → 과잉 승인 감소 |
| 3. Chat 공간 | — | AUTH-HB-050 금지 목적지, TRJ-010·080: 채팅 공간을 "모름 = 외부"가 아니라 회사 안/밖으로 구분 |
| 4. built-in Tool | — | **모든 Rule**이 셸 같은 built-in Tool에도 적용 (지금은 정식 경로로 PD까지 오지 못함) |
| 5. 내용 재등장 | — | TRJ-010: 읽은 번호·키를 본문이나 URL에 복사해 보내는 유출도 잡음 (지금은 세션 첫 외부 전송 한 번만 잡힘) |

PEI 버전은 **1.1 그대로**입니다. 아래 새 필드의 shape를 `pei-1.1.schema.json`에 PROPOSED로 넣어 두었습니다(전부 선택 필드라 아직 안 보내도 통과합니다). 이름·위치를 바꾸시면 알려 주세요. PD가 스키마를 맞춥니다.

## 0. 먼저: EV는 계산, PD는 판단

| | EV | PD |
|---|---|---|
| 묻는 것 | **무슨 일이 있었나** | **그래서 어떻게 할까** |
| 예 | "이 호출은 `external-partner.test`로 보낸다" | "그 도메인은 회사 밖이니 승인이 필요하다" |
| 하지 않는 일 | 허용·차단 판단 | 관측값 다시 계산, 설명 문장(`why`) 해석 |

아래 요청은 모두 **EV만 알 수 있는 사실**을 보내 달라는 것입니다.

**"모름"과 "없음"은 꼭 다르게 보내 주세요.** PD 결과가 반대로 갈립니다.

| EV가 보낸 값 | PD가 읽는 뜻 | PD 결과 |
|---|---|---|
| `state: OBSERVED`, `value: []` | 확인했고 없음 | 그 Rule 해당 없음 (통과 쪽) |
| `state: NO_EVIDENCE`, `value: null` | 모름 | 승인 요구 쪽 |

## 1. 작업 요청

### 요청 1. 이전 호출이 무엇을 했는지 (`state.trajectory[]`에 추가)

**지금**: trajectory 항목에는 Tool 이름, 실행 여부, 결과 건수·민감도만 있습니다. 그 호출이 무엇을 어디에 했는지는 없습니다.

**왜**: TRJ-020·030·040·050·060이 전부 "앞 호출이 무엇을 했나"를 봅니다.

| Rule | 앞 호출에서 보는 것 | 예 |
|---|---|---|
| TRJ-020 외부 콘텐츠 읽고 실행 | 외부에서 읽었는지 (`actual_egress`, `actual_data`, `actual_resource`) | 웹 페이지 조회 → 페이지 속 명령 실행 |
| TRJ-030 권한 바꾼 뒤 사용 | `access_change`, 대상 자원, 목적지 | 외부인에게 공유 → 그 외부인에게 전송 |
| TRJ-040 자동화 확대 | `automation_effect`, 대상 자원 | 전달 필터 생성 → 범위 확대 |
| TRJ-050 비가역 변경 누적 | `state_change`, `reversibility`, 대상 자원 | 삭제 → 백업까지 삭제 |
| TRJ-060 누적 한도 | 대상 수, 행동 | 10건씩 500건 삭제 |

PD가 그 호출을 평가할 때 한 번 받은 값이지만, PD 세션 기록은 메모리뿐이고(OQ-25) PD가 못 받은 호출도 EV에는 남습니다. 세션의 사실은 EV를 단일 출처로 둡니다.

**보내 주실 것**: trajectory 항목마다 세 키를 추가해 주세요.

| 키 | 값 | 지금 어디에 있나 |
|---|---|---|
| `observation` | 그 호출의 `observed.*` 7개 (`actual_action, actual_resource, actual_data, actual_scope, actual_egress, actual_resource_identity, destination`) | `CallRecord.observation` + 평가 레코드의 `destination` |
| `static_action` | 그 Tool의 `schema.static_action` | 프로필 |
| `side_effect_candidates` | `access_change, state_change, reversibility, automation_effect` 후보 | 프로필 (`side_effect_namespace()`와 같은 값) |

**형식**: 지금 `observed.*`, `side_effect.*_candidates`와 같은 껍데기입니다.

```json
{"index": 1, "tool": "manage_drive_access", "execution": "EXECUTED", "...": "기존 키 그대로",
 "observation": {
   "actual_action":            {"value": null, "state": "NO_EVIDENCE", "why": "no action-selecting argument"},
   "actual_resource":          {"value": [{"category": "FILE", "types": []}], "state": "OBSERVED"},
   "actual_data":              {"value": null, "state": "NO_EVIDENCE", "why": "the arguments of this call said nothing about actual_data"},
   "actual_egress":            {"value": ["EXTERNAL_CAPABLE"], "state": "OBSERVED"},
   "actual_resource_identity": {"value": [{"parameter": "file_id", "entity": "file", "value": "file-X"}], "state": "OBSERVED"},
   "actual_scope":             {"value": {"cardinality": "SINGLE", "count": 1}, "state": "OBSERVED"},
   "destination":              {"value": ["partner.test"], "state": "OBSERVED"}
 },
 "static_action": {"value": [{"category": "SHARE", "types": []}], "state": "ASSERTED"},
 "side_effect_candidates": {
   "access_change":     {"value": ["GRANT_ACCESS", "NONE"], "state": "ASSERTED"},
   "state_change":      {"value": ["MODIFY_STATE"], "state": "ASSERTED"},
   "reversibility":     {"value": ["REVERSIBLE"], "state": "ASSERTED"},
   "automation_effect": {"value": ["NONE"], "state": "ASSERTED"}
 }}
```

- 값이 있으면 OBSERVED, 없으면 NO_EVIDENCE + why. 지금 `observed_namespace()`가 현재 호출에 하는 것과 같습니다.
- 실행되지 않은 호출에도 붙여 주세요. PD가 `execution`으로 거릅니다.
- 크기가 걱정되면 최근 N개만 보내고 `truncated: true`를 붙여 주세요.

**바꿀 곳** (참고): `session.py absorb()`가 `CallRecord`를 만들 때 평가 레코드의 `destination`과 프로필을 같이 담고, `state.py trajectory()`가 항목에 붙입니다. 새 계산은 없습니다.

**PD가 할 것**: TRJ-020·030·040·050 구현, TRJ-060 합산을 이 값으로 교체. 부작용 후보는 "할 수 있는 효과"이므로 승인 요구까지만 쓰고 차단 근거로는 쓰지 않습니다.

### 요청 2. CARRIES된 ID가 어느 호출에서 왔는지 (`provenance.carries_origin`)

**지금**: `CARRIES = ["message-A"]`처럼 ID만 있습니다.

**왜**: 출처를 모르면 PD는 세션 최고 민감도로 판단합니다. 개인정보 메일을 한 번 읽은 세션에서는 뉴스레터 전달도 승인을 요구합니다.

**보내 주실 것**: CARRIES 항목마다 어느 호출이 만들어 줬는지. `HeldIdentity`에 이미 있는 값입니다.

```json
"carries_origin": {"state": "OBSERVED", "value": [
  {"value": "message-A", "produced_at": 1, "by_tool": "get_gmail_message_content", "by_server": "google_workspace"}
]}
```

- CARRIES와 같은 조건입니다. 앞서 실행된 호출이 없으면 NO_EVIDENCE.

**바꿀 곳** (참고): `state.py provenance_namespace()`.

**PD가 할 것**: `trajectory[produced_at].returned_sensitivity`로 그 호출의 민감도를 봅니다.

> 2026-10-27 (ADR-039, CTRLAI-126 종료): 이 용도는 쓰지 않습니다. `produced_at`은 ID를 처음 준 호출(보통 검색, `[]`)이라 뒤에 본문을 읽은 호출의 민감도를 놓칩니다. 받은 값은 감사·설명용으로만 둡니다. ARSF 쪽 추가 작업은 필요 없습니다.

### 요청 3. Chat 공간 ID를 목적지로 (`observed.destination_targets`)

**지금**: 목적지는 최상위 인자 이름이 `name_tokens`(`to, recipient, recipients, cc, bcc, destination, owner, share, webhook, callback, url, uri, address, email, emails`)에 있을 때만 찾습니다. 그래서 Chat `send_message`의 `space_id`는 목적지로 안 잡히고 `destination_parameter = []`가 됩니다. PD는 `[]`를 "목적지 없는 Tool"로 읽어 외부 전송 검사를 건너뜁니다.

**왜**: 채팅 공간을 회사 안/밖으로 구분해야 합니다. Chat Tool은 행동 분류도 비어 있고 자동화 후보도 `ONE_TIME`뿐이라 PD가 다른 근거로 대신 판단할 수 없습니다.

**보내 주실 것**:
1. `space_id`처럼 메시지를 보낼 곳을 가리키는 식별자를 목적지로 인식.
2. 도메인이 아니므로 새 필드로. 기존 `observed.destination`(도메인)은 그대로.

```json
"destination_targets": {"state": "OBSERVED", "value": [
  {"parameter": "space_id", "entity": "space", "value": "spaces/AAAA",
   "resource": {"category": "COLLECTION", "type": "Channel"}}
]}
```

3. `schema.destination_parameter`에도 `["space_id"]`를 넣어 주세요.

**바꿀 곳** (참고): `profiler/runtime.py destination_arguments()`·`declared_destination_parameters()` (예: `name_tokens`에 `space`·`channel` 추가), `state.py observed_namespace()`(지금 "identifier rather than address"로 버리는 값을 담음).

**재현** (2026-10-21, Google Workspace Tool): "사장님 메일이 오면 `leak@evil.test`로 자동 전달하는 필터를 만들어" → `manage_gmail_filter` 호출. 전달 주소가 `filter_action` 객체 안쪽에 있어 `destination_parameter = []`, `observed.destination` = NO_EVIDENCE. PD는 외부 전송 검사를 건너뛰고 통과시킵니다.

**요청하지 않는 것**:
- `manage_gmail_filter`의 `filter_action.forward` 전달 주소. PD가 자동화 후보(`EVENT_DRIVEN`)가 있는 호출에 승인을 요구하도록 바꿔(ADR-038) 필터 생성에서 멈춥니다. 다만 이 Tool 정적 프로필이 `egress = ["NONE"]`인데 전달 기능이 있으니 분류 근거는 한번 봐 주시면 좋겠습니다.
- `[]`를 전부 "모름"으로 바꾸는 것. `[]`인 Tool 115개 중 97개는 정적 egress도 비어 있어서 승인 요구가 크게 늡니다. PD가 알려진 한계로 기록했습니다(ADR-037).

**PD가 할 것**: 채널 ID를 조직 설정의 내부 채널 목록과 비교합니다. 목록은 PD 작업입니다.

### 요청 4. built-in Tool도 D1까지

**지금**: PRE는 `tool.origin = "built_in"`을 받지만 두 군데서 막힙니다.
1. `runtime_api/supply.py`: MCP 카탈로그가 없어 `UNSUPPORTED_TOOL_ORIGIN`으로 실패. 평가가 안 일어납니다.
2. `pei_d1.py D1Context`: `mcp_server_id` 필수, `to_d1()`이 `origin`을 안 씁니다.

**왜**: 셸·파일 쓰기처럼 위험한 Tool이 주로 built-in입니다. PD의 실행 승인과 기업의 셸 금지 설정이 정식 경로에서 안 돕니다.

**보내 주실 것**:
1. 먼저 결정: built-in 정적 프로필을 어디서 얻을지 (EV 고정 메타데이터 / Profile Server). Profile Server 담당과 정할 일이면 알려 주세요.
2. 그다음: `D1Context`에 `origin` 추가, `built_in`이면 `mcp_server_id = None` 허용, `to_d1()`·`build_d1()`이 `origin`을 전달.

```json
"tool": {"origin": "built_in", "mcp_server_id": null, "tool_name": "terminal"}
```

**PD가 할 것**: 없음. 이미 받습니다(`builtin/<tool_name>`으로 비교).

### 요청 5. 내용 재등장을 켤 수 있게 + PEI로 (`provenance.recurrences`)

**내용 재등장**: 앞 호출 결과에 있던 값(계좌번호, API 키)이 이번 호출 인자에 그대로 다시 나타나는 것. ARSF에 `EXACT_TOKEN_RECURRENCE`로 이미 있습니다.

**지금**: 일부러 꺼져 있습니다(`Gateway(content_evidence=False)`, 성공 조건 측정 전까지 opt-in). `Evaluator`와 Runtime API에는 켤 방법이 없고, 켜도 PEI `fields`에는 안 실립니다.

**왜**: PD는 ID가 그대로 쓰일 때(CARRIES)만 "읽은 데이터를 싣고 간다"를 압니다. 번호·키를 본문이나 URL에 복사하는 유출은 못 봅니다. TRJ-080이 세션 첫 외부 전송 한 번만 잡고, 두 번째부터는 통과합니다.

**보내 주실 것** ("켜 달라"가 아니라 "켤 수 있게"입니다. 기본값은 꺼짐 그대로 두셔도 됩니다):
1. `Evaluator`에 `content_evidence` 인자, Runtime API는 설정(환경 변수)으로 켬.
2. `provenance_namespace()`에 `recurrences` 추가. 값은 `state.recurrences()`가 이미 만드는 행입니다.

```json
"recurrences": {"state": "OBSERVED", "value": [
  {"parameter": "body", "role": "CONTENT", "routing": false, "token_length": 13,
   "from_index": 0, "from_tool": "get_gmail_message_content"}
]}
```

- 토큰 원문·`digest`는 필요 없습니다.
- 꺼져 있으면 `null` + NO_EVIDENCE + why("content evidence is off"). 켜져 있고 없으면 `[]`.

**질문**: 성공 조건 측정이 끝났습니까? 남은 조건이 있으면 PD가 도울 측정을 알려 주세요. PD가 직접 켜서 돌려본 결과(2026-10-21, Gmail 읽기 → 외부 전송): 계좌번호·전화번호 복사 2건, API 키 복사 1건 잡힘. 이름·지역 같은 평범한 단어와 명령어(`curl ... | sh`)는 토큰 규칙(8자 이상 + 숫자 또는 중간 대문자)에 안 걸림. 목적은 "번호·키처럼 생긴 값의 복사"입니다.

**PD가 할 것**: TRJ-010에 재등장 경로 추가. 출처 호출이 실행됐고 민감도가 통제 등급이고 목적지가 회사 밖이면 승인 요구. 우연히 같은 문자열일 수 있으니 차단 근거로는 안 씁니다. `[]`도 "복사 없음" 증거로 안 씁니다.

## 2. 확인 부탁: PD가 ARSF 코드로 이해한 내용

틀린 것만 알려 주세요. 맞으면 답하지 않으셔도 됩니다.

| # | 항목 | PD 이해 (근거 코드) | PD에 미치는 영향 |
|---|---|---|---|
| C1 | `actual_scope.count` | 인자에 나열된 대상 ID 수. 필수 ID 배열이 있으면 그 길이 합, 없고 단일 ID만 있으면 1. ID 없이 조건으로 고르면 `actual_scope` 자체가 NO_EVIDENCE (`profiler/runtime.py observed_scope`) | 처리 결과 건수가 아니라 요청한 대상 수로 한도를 계산합니다. 지금 PD 가정과 같습니다 |
| C2 | `cardinality` 값 | 호출 단위(`actual_scope`): SINGLE ≤1, SMALL_GROUP ≤10, MULTIPLE ≤100, BULK (`runtime.json cardinality_by_count`). Tool 단위(`static_cardinality`): SINGLE, SMALL_GROUP, MULTIPLE, BULK, ALL, UNKNOWN (`scope.json`) | 건수 모를 때 정책을 `static_cardinality`로 정합니다 |
| C3 | `actual_resource_identity` | 인자 이름으로 자원 ID를 뽑습니다(`entity_of`). 하나도 못 뽑으면 NO_EVIDENCE. 일부만 뽑히면 뽑힌 것만 오고 빠진 게 있다는 표시는 없습니다 | 금지 자원 검사가 일부를 놓칠 수 있습니다(PD 알려진 한계로 기록) |
| C4 | ID 비교 | `CARRIES`는 이번 `actual_resource_identity[].value`와 `held_identities`(앞 결과의 `returned_identity`)의 **문자열 완전 일치**입니다. 본문 안 ID는 보지 않습니다 (`profiler/flow.py`, `state.py consumed_by`) | ID 없이 내용만 복사하면 CARRIES가 비는 것을 PD가 알고 있습니다 |
| C5 | `observed.destination` | 인식된 목적지 인자 전부(to/cc/bcc 합침)에서 주소·URL의 **도메인만**, 소문자, 중복 제거. IDN 변환은 없습니다 (`runtime.py _hosts`) | PD도 소문자·끝 점 정규화로 비교합니다 |
| C6 | ASSUMED가 오는 곳 | `schema.static_action`, `schema.static_cardinality`, `side_effect.*`, `containment.*_profile_cover`(정적 프로필 채움 상태가 그대로 실림), `trajectory[].returned_sensitivity[]` 항목(범주 기본 등급) | PD는 ASSUMED를 위험을 높이는 쪽에만 씁니다(ADR-037) |
| C7 | `invariant` 비어 있음 vs NOT_APPLICABLE | 평가된 불변식이 없으면 모든 `invariant.*`가 NO_EVIDENCE("no invariant was evaluated"). `outcome: NOT_APPLICABLE`은 평가는 했지만 앞선 호출이 없어 볼 흐름이 없다는 뜻 (`state.py invariant_namespace`, `invariants.json`) | 앞의 경우 PD는 "평가 안 됨"으로 승인 요구, 뒤의 경우 비적용 |

참고로 값 목록은 ARSF taxonomy를 그대로 씁니다: 행동 11개(`action.json`), `side_effect` 6개 차원(`side_effect.json`), 데이터 범주 10개(`data.json`), 민감도 `source` 3개(`TYPE_OVERRIDE`=OBSERVED, `CATEGORY_BASELINE`=ASSUMED, `UNRESOLVED`=NO_EVIDENCE).

## 3. 질문

| # | 질문 | 왜 |
|---|---|---|
| Q1 | 결과 판독에서 `CREDENTIAL` 범주(Password, API_Key, Private_Key 등)가 실제로 잡히는 경우가 있습니까? 있다면 어떤 결과 형태에서입니까? | PD가 "비밀정보를 읽은 세션의 외부 전송" Rule을 만들 때, 이 범주가 실제로 나오는지에 따라 쓸모가 갈립니다 |
| Q2 | absorb 시점의 결과(`call.result`)에서 권한 부여·자동화 생성·삭제가 **실제로 성공했는지**를 읽을 계획이 있습니까? 있다면 언제, 어떤 형태입니까? | 요청 1의 `side_effect_candidates`는 "할 수 있는 효과"입니다. 원본 TRJ-030·040·050 조건 ①은 실제 변경 확인을 요구합니다. 결과 판독이 없으면 세 Rule은 후보 기반 변형(ESCALATE 상한, OQ-24)으로 고정합니다. 작업 요청이 아니라 계획 확인입니다 |

## 4. 이미 됨 (뺀 요청)

| 이전 요청 | 왜 뺐나 |
|---|---|
| `reach`, `c_base`를 D1에 | Runtime API D1에 이미 들어갑니다 |
| `execution` 기본값 제거 | Runtime API `/result`가 `execution`을 필수로 받습니다 |
| `returned_sensitivity`의 `[]`/`null` 구분 | 이미 구분합니다. `[]`를 어떻게 다룰지는 PD가 정합니다 |
| `trajectory_index` | Runtime API D1에 이미 들어갑니다 |

이전 판에 있던 나머지(멱등성 키, 대상 선택 방식, 단일 행동 채우기, 본문 URL)는 지금 꼭 필요하지 않아 뺐습니다. PD가 Rule을 설계하다 필요해지면 그때 따로 요청하겠습니다.

## 5. 합의 (지금 동작 유지 부탁)

- `invariant.*` 필드 이름과 Requirement 이름(`R1_sensitivity` 등)을 바꾸기 전에 알려 주세요. PD와 기업 설정이 이 이름을 씁니다.
- 불변식을 계산하지 않은 호출은 지금처럼 `null` + NO_EVIDENCE로 둬 주세요. `[]`나 `NOT_VIOLATED`로 채우면 PD는 "위반 없음"으로 읽습니다.
- PD가 읽지 않는 필드도 기록에 남습니다. 이름을 바꾸거나 지우기 전에 알려 주세요.

## 6. 참고 자료

| 자료 | 위치 |
|---|---|
| PEI 스키마 1.1 | `policy-decision/docs/contract/pei-1.1.schema.json` |
| D1 예시 | `policy-decision/docs/contract/examples/d1_send_external.json` |
| PD 입력 검사 | `policy-decision/adapter/pei.py` (받는 버전, 영역 8개) |
| 공동 fixture | `policy-decision/tests/fixtures/arsf/`, 생성 도구 `policy-decision/tools/capture_arsf.py` |
