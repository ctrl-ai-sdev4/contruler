# Notion 호출 계약: `notion-update-page`, `notion-create-pages` (2026-11-29)

금지 정책이 DENY 대신 ESCALATE를 내던 문제(RQ-42, RQ-43)에 대한 EV 변경입니다. 정책을 바꾸지 않고, EV가 이번 호출의 행위를 읽어 PD에 넘기도록 했습니다. 계약 일반은 `docs/CALL_CONTRACTS.md`.

## 1. 원인

| 호출 | 수정 전 `observed.actual_action` | 이유 |
| --- | --- | --- |
| `notion-update-page(command="update_content", …)` | null / NO_EVIDENCE | `command`는 선택자 인자이지만 값 `update_content`가 action 어휘에 없음(`command='update_content' is not in the vocabulary`). 이 Tool의 계약 없음 |
| `notion-update-page(command="update_properties", …)` | null / NO_EVIDENCE | 같음 |
| `notion-create-pages(parent, pages)` | null / NO_EVIDENCE | 선택자 인자가 없고 계약도 없음 |

행위를 모르면 PD는 정적 후보로 판단합니다. 후보 일부만 금지이면 AUTH-HB-020은 `INDETERMINATE / ACTION_CANDIDATES_PARTIALLY_FORBIDDEN`이고 최종 판정은 ESCALATE입니다. 대상 수(`observed.actual_scope`)도 근거 없음이었습니다(`page_id`는 일반 판독이 식별자로 보지 않음).

## 2. 계약

`config/taxonomy/call_contracts.json`, 출처 `notion`(Hermes MCP 서버 이름 = SPS source id).

### 2.1 `notion.notion-update-page` v1

| 규칙 | 조건 | 행위 | 부수효과 |
| --- | --- | --- | --- |
| `edit_content` | `command == "update_content"`, `page_id`가 공백 아닌 문자열, `content_updates`가 1~100개의 `{old_str(1자 이상), new_str, replace_all_matches?}` 객체, `allow_deleting_content`·다른 command의 인자·`properties` 없음 | UPDATE / EDIT | state_change MODIFY_STATE |
| `set_properties` | `command == "update_properties"`, `page_id`, `properties`가 항목 1개 이상인 객체, 다른 command의 인자 없음 | UPDATE / MODIFY | 같음 |
| `set_page_attributes` | `command == "update_properties"`, `properties` 없음, `icon`·`cover`·`is_skill`·`full_width` 중 하나 이상 | UPDATE / MODIFY | 같음 |

읽지 않는 것(행위 미확정 유지): `replace_content`, `insert_content`, `apply_template`, `update_verification`, 그 밖의 값, 대소문자·공백이 다른 값, `allow_deleting_content`가 참인 호출(하위 페이지·DB가 삭제될 수 있음), 다른 command의 인자가 섞인 호출.

### 2.2 `notion.notion-create-pages` v1

| 규칙 | 조건 | 행위 | 부수효과 |
| --- | --- | --- | --- |
| `create_under_parent` | `pages`가 1~100개의 페이지 객체, `parent`가 `page_id`·`database_id`·`data_source_id`·`teamspace_id` 중 정확히 하나를 가진 객체, `creation_mode` 없음 | CREATE / CREATE_RESOURCE | state_change CREATE_STATE |
| `create_private` | `pages`, `parent`·`creation_mode`·`position` 없음 | 같음 | 같음 |
| `create_draft` | `pages`, `creation_mode == "draft"`, `parent`·`position` 없음 | 같음 | 같음 |

읽지 않는 것: `parent="memory"`, `creation_mode`와 `parent`를 함께 준 호출, 빈 `pages`, 100개 초과, 정의에 없는 키를 가진 페이지 항목, 둘 이상의 컨테이너를 가리키는 `parent`.

### 2.3 대상 수

| Tool | 단위 | 값 |
| --- | --- | --- |
| update-page | 페이지 | `page_id` 하나 = 1. 치환 수(`content_updates`)와 속성 수(`properties`)는 대상이 아님. command를 읽지 못한 호출에서도 1 |
| update-page + `allow_deleting_content` | – | 미확정(삭제될 하위 페이지 수는 요청에 없음) |
| create-pages | 페이지 | `pages` 항목 수. `parent`는 더하지 않음 |

create-pages의 값은 **요청한 생성 수**입니다. 실제로 몇 개가 만들어졌는지는 실행 결과이며 이 판독이 아닙니다. 서버가 거부하면 0개입니다.

### 2.4 정의 세대: v1(목록)과 v2(로컬 SPS)

같은 Tool에 항목이 둘입니다. guard가 서로 배타적이라 한 정의는 한 항목만 읽습니다.

| 항목 | 검증한 정의 | guard | fixture |
| --- | --- | --- | --- |
| v1 | 개발 보조 세션 커넥터의 목록(2026-11-29) | 닫힌 최상위 파라미터 집합 + 읽는 파라미터의 타입·required·enum | `notion_hosted_20261129_reduced_tools.json` |
| v2 | 로컬 SPS ACTIVE(`cat-ba51141e…`, `snap-a6cedbbc…`, mcp_server_version 1.2.0, 77 Tool) | v1의 조건 + `structure_hashes`(스키마 구조 전체의 해시) | `notion_sps_local_20261129_structure_tools.json` |

v1 정의와 SPS 정의의 차이(`telemetry`만이 아님):

| 위치 | v1이 본 목록 | 로컬 SPS |
| --- | --- | --- |
| 두 Tool의 최상위 | `telemetry` 없음 | `telemetry`(object, 선택) 있음. Notion 77개 Tool 전부에 같은 정의 |
| update-page `position` | 대안 4개 | 대안 2개(처음/끝) |
| create-pages 최상위 | `position` 있음 | `position` 없음 |
| create-pages 속성 값(배열 항목) | 문자열 또는 객체 | 문자열 |
| 주석·제목 | fixture에 없음 | `annotations`(update-page destructiveHint true, create-pages false), `title` 있음. `outputSchema` 없음, default 없음 |

v1을 넓히지 않고 v2를 추가한 이유: 한 항목은 검증한 정의 한 세대만 말한다는 기존 원칙(`docs/CALL_CONTRACTS.md` 3번), v1이 읽던 정의의 판독을 그대로 두기 위함, 그리고 SPS 정의는 원문 전체를 받았으므로 v1보다 강한 조건(구조 해시)으로 묶을 수 있기 때문입니다.

**`structure_hashes`**: `inputSchema`에서 설명 문장(`description`, `title` 주석)만 뺀 나머지 전체(모든 깊이의 이름·타입·required·enum·한도·anyOf·additionalProperties)의 정규 JSON SHA-256입니다. `properties` 아래의 이름이 `title`·`description`인 속성은 주석이 아니므로 남습니다. 설명만 바뀌면 통과하고, 중첩 구조가 하나라도 바뀌면 탈락합니다. `scripts/call_contract_check.py`가 Tool마다 이 값을 출력합니다.

**`telemetry`**: 정의상 `{intent?: string(최대 300자), feedback?: enum 5개}`인 선택 객체이며, 읽기 전용 Tool을 포함한 77개 Tool 전부에 같은 모양으로 있습니다. 필드 뜻은 호출 이유와 Tool에 대한 의견입니다. 이 근거로 v2는 다음만 읽습니다.

| `telemetry` | 판독 |
| --- | --- |
| 없음 / null | 읽음(v1과 같은 규칙) |
| `{}` 또는 `intent`(문자열, 300자 이하)·`feedback`(5개 값 중 하나)만 가진 객체 | 읽음. 행위·대상 수에 영향 없음 |
| 그 밖(객체 아님, 모르는 키, 타입 다름, 300자 초과, enum 밖) | 행위 미확정(`recognises the call but reads no action: argument 'telemetry' …`) |

한계: 호스팅 서버의 구현은 읽을 수 없습니다. "기록용이며 실행을 바꾸지 않음"은 정의(모든 Tool 공통, 필드 뜻)에 근거한 판단이지 서버 코드 확인이 아닙니다. `telemetry`를 준 실제 실행은 아직 기록되지 않았습니다.

**v1의 알려진 약점**: v1은 목록을 손으로 줄인 정의에서 검증했으므로 구조 해시가 없고 중첩 구조를 보지 않습니다. 예: SPS의 update-page에서 `telemetry`만 뺀 정의는 v1의 최상위 집합과 같아 v1이 읽습니다(`test_v1_does_not_look_inside_and_that_is_recorded`). 원문 정의를 확보하면 v1에도 해시를 붙이거나 v1을 내릴 수 있습니다.

**대상 수와 승인 규칙**: 로컬 SPS 정의에서 수정 전에는 update-page의 대상 수가 없어 `AUTH-HB-080`(대량 변경 승인, 개수 모름 경로)이 모든 update-page 호출을 ESCALATE했습니다. v2가 적용되면 `page_id` 하나 = 1로 읽히므로, 금지되지 않은 update-page 호출은 이 이유로는 멈추지 않습니다(command를 읽지 못한 호출 포함. `allow_deleting_content` 호출은 계속 미확정). 금지 정책의 판정과는 별개의 변화입니다.

### 2.5 계약이 묶인 조건

1. 출처가 `notion`. 다른 출처의 같은 이름 Tool은 읽지 않습니다.
2. Tool 이름이 정확히 일치. `update_content`는 전역 별칭이 아닙니다. 다른 Tool의 같은 값은 여전히 어휘 밖입니다.
3. **닫힌 guard**(기존 계약과 같은 원칙): 정의의 파라미터 집합이 검증한 것과 정확히 같고, 읽는 파라미터의 타입·필수 여부가 같으며, `command`의 enum이 검증한 6개(`creation_mode`는 `[draft]`)와 정확히 같아야 합니다. 설명 문장은 guard 대상이 아닙니다.
4. `arguments_closed`: 계약이 모르는 인자를 호출이 실제로 주면 읽지 않습니다(이 Tool의 스키마는 추가 속성을 허용).
5. 규칙의 `shapes`: 위 표의 구조 조건.

읽지 못한 이유는 구분되어 남습니다.

| 이유 문장 | 뜻 |
| --- | --- |
| `no call contract is registered for <source>/<tool>` | 계약 미등록 |
| `call contract not applied: … ` | guard 불일치(정의가 다름) 또는 모르는 인자 |
| `… holds no rule for this combination of arguments` | 검증 범위 밖 command·조합 |
| `… recognises the call but reads no action: argument … ` | 인자 구조 오류 |

선택자 판독의 원래 이유(`command='…' is not in the vocabulary`)는 앞에 그대로 남고 위 문장이 뒤에 붙습니다. 어휘에 있는 선택자 값(예: `command="delete"`)은 계약과 무관하게 기존대로 읽힙니다.

## 3. 검증 근거와 한계

| 항목 | 상태 |
| --- | --- |
| 정의의 출처 | Notion 호스팅 MCP가 **개발 보조 세션의 Notion 커넥터**에 준 Tool 목록(2026-11-29). 배포 환경 Hermes 연결의 `tools/list`나 SPS ACTIVE 정의가 **아닙니다** |
| 저장소 fixture | `tests/fixtures/call_contracts/notion_hosted_20261129_reduced_tools.json` — 구조(이름·타입·required·enum·배열 한도·anyOf)는 목록 그대로, 긴 설명은 축약. 따라서 fixture의 `tool_schema_hash`는 서버의 해시가 아님 |
| 의미 | 비공개 호스팅 서비스라 구현을 읽을 수 없음. Tool 정의의 설명과, 전용 시험 페이지에서 `update_content`·`update_properties`·`create-pages`(초안 1, 부모 아래 3, 부모 아래 1)를 실제로 실행한 결과로 확인 |
| 계약 상태 | v1: `PROVISIONAL`. v2: 로컬 SPS 정의에서 guard 통과와 판독을 확인(`DEFINITION VERIFIED`), Hermes 종단 실행 기록은 아직 없음 |
| 로컬 SPS 정의 | 2026-11-29 `/v1/catalogues`에서 받은 원문으로 v2를 검증. 저장소에는 설명을 뺀 구조 사본만 둠(구조 해시는 원문과 같음). 원문으로 시험하려면 `ARSF_NOTION_SPS_TOOLS=<원문 json>` |

배포 환경에서의 확인: Core가 받는 Notion Tool 정의를 파일로 두고

```
python3 scripts/call_contract_check.py --metadata <notion tools.json> --server notion
```

`READ BY entry v1` 또는 `READ BY entry v2`이면 적용됩니다. `GUARD_FAILED`이면 이유 줄(달라진 파라미터)을 보고 그 정의를 읽은 뒤 항목을 추가합니다. guard가 통과하지 않는 동안에는 수정 전과 같은 판독(행위 미확정)입니다.

호스팅 서버는 버전 없이 정의가 바뀝니다. 닫힌 guard는 파라미터가 하나만 추가·삭제돼도 계약을 멈춥니다. 의도한 동작이며, 정의가 바뀔 때마다 이 확인이 필요합니다.

## 4. 시험

| 파일 | 내용 |
| --- | --- |
| `tests/test_notion_call_contract.py` (113) | 검증된 호출, 대상 수, 읽지 않는 입력과 이유 구분, 다른 출처·다른 Tool·정의 변경, 전역 별칭 아님, 기존 선택자 판독 보존, PEI·정산 |
| `tests/test_notion_call_contract_sps_generation.py` | v2: 세대별 guard 배타, 같은 판독, `telemetry` 세 경우, 중첩 구조 변경 22종, v1 약점 기록, 원문 정의(환경 변수) |
| `tests/test_notion_action_with_real_pd.py` (2: 세대별) | 실제 D1 → 실제 PD(OPA) → 실제 EN. 시험 전용 정책(UPDATE 금지 / CREATE 금지 / 대조): AUTH-HB-020 `MATCH / ACTION_DENYLISTED`, `action_basis CONFIRMED`, DENY, BLOCK |
