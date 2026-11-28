# Decision Engine 프로토타입

> **로컬 OPA Docker HTTP 연결 (2026-11-11):** `DECISION_OPA_URL=http://127.0.0.1:8181`로 별도 OPA를 사용할 수 있습니다. 규칙 로드·Compose·Core 실행 방법은 [OPA 연결 안내](docker/opa/README.md)를 참고하세요. 미설정 시 기존 OPA CLI 방식입니다. 회사 설정은 요청별로 전달하며 Console 자동 적용·DB 정책 연동은 후속 작업입니다.

Policy Rule 설계(입력 명세 v0.1, Rule 메타데이터 v0, ADR-015~021)를 실제 ARSF 출력으로 검증하기 위한 프로토타입.
Guard 내부 호출(1차)은 `service.DecisionService.decide_and_enforce()` (PD → EN, 아래 "Guard 연결"). DecisionResult만 필요하면 `decide_for_enforcement()`. 단독 테스트용 HTTP 서버는 `server.py` (계약: [Decision_API_계약_v0.1.md](docs/contract/Decision_API_계약_v0.1.md)).
`engine.decide()`는 D1 요청 하나를 받아 D1 응답(또는 error)을 돌려주는 저수준 평가 함수.

## 문서

설계 근거는 [`docs/`](docs/README.md)에 있음. 이 README에 나오는 ADR·OQ 번호는 `docs/decisions.md`, `docs/open-questions.md`.

| 폴더 | 내용 |
|---|---|
| [`docs/policy/`](docs/policy/) | Rule 원본(20개 정의), Rule 메타데이터(입력 경로·설정·INDETERMINATE 조건), 입력 명세(`data.policy` 형식, Core 기본값), 시나리오 기대 결과표, 보안 요구사항, Core/Enterprise 구조 |
| [`docs/contract/`](docs/contract/) | ARSF PEI v1.1 계약: 필드 형태·의미, 필드 사전, JSON Schema, 예시 |
| [`docs/decisions.md`](docs/decisions.md) | Policy·Decision Engine ADR |
| [`docs/open-questions.md`](docs/open-questions.md) | Policy 관련 미결 질문 |

Rule을 구현할 때: Rule 원본 → 메타데이터 → 필드 사전 → 관련 ADR 순서로 읽음 ([`docs/README.md`](docs/README.md) "읽는 순서").

## 입력 형식

| 형식 | 판별 | 처리 |
|---|---|---|
| D1 (API v0.1 §12.1) | `policy_evaluation_input.evidence_view` 있음 | 필수 필드·schema_version 검증 (`1.0`, `1.1` 지원) |
| legacy (현재 ARSF 출력) | `policy_evaluation_input.fields[]` 있음 | 기본 거부. `allow_legacy=True`(`--allow-legacy`)일 때만 D1 형식으로 변환, 식별자는 null |

legacy는 식별자·schema_version이 없어 요청을 추적·검증할 수 없으므로 테스트·trace 도구에서만 허용. Rego·Resolver는 D1 형식만 읽음.
`evaluation_digest`는 그대로 돌려주기만 함. 직렬화 규칙 합의 전까지 검증(`verify_digest`)은 꺼 둠 (`adapter/digest.py`).

D1의 request/evaluation/session/call ID는 공백뿐인 값을 포함해 빈 문자열·null·비문자열을 거부한다.
Evidence state는 계약의 7개 값만 받으며, integrity는 객체여야 한다. 재시도 캐시 조회 전에도
같은 입력 검증을 수행한다. PEI의 필드별 value 전체 검증은 아직 범위 밖이다.

## 정책 설정 사전 검증

`adapter/validation.py`와 `data/schema/policy.schema.json`이 Core 원본, Enterprise 부분 설정,
결합된 유효 설정을 검사한다. 이 값 단위 검사는 등록·배포 시점에 한다 (`tools/validate_policy.py`,
`config.merge(schema=True)`, 나중에 Admin Console 등록). 실패 시 CLI는 오류 경로를 출력한다.

PD 실행(서비스 시작, `engine.decide`)은 `jsonschema` 없이 가벼운 검사만 한다: 모르는 설정 키, 잘못된 status,
Core id 재정의, 지원하지 않는 relax. 이런 오류는 NOT_READY로 요청을 거부한다.
값 단위 오타(예: 통제 값 `DENYY`)는 실행 시 잡지 않으므로 설정을 바꾸면 아래 명령으로 먼저 확인한다.

```bash
python3 -m pip install -r requirements.txt
python3 tools/validate_policy.py --enterprise data/enterprise.demo-1.json
python3 tools/validate_policy.py --enterprise data/enterprise.demo-1.json --show-effective
```

CI에서도 위 검증 명령의 종료 코드를 사용한다 (0 성공, 1 설정·결합 오류, 2 인자·파일 접근 오류).
저장소 공용 CI 설정은 이 변경에 포함하지 않는다. OPA 바이너리나 Audit 저장소 없이 실행 가능하다.

- 검사: 알려진 설정·하위 키, 타입, enum, 고정 민감도 순서, 음수·잘못된 한도,
  조건 연산자·차원·값, 중복 ID, 지원 Evidence 경로, 기존 relax 제약.
- Enterprise는 부분 설정을 허용하지만, 결합 결과에서는 Rule이 필요로 하는 필드를 확인한다.
  `_`로 시작하는 메타데이터는 허용한다.
- 결과 JSON은 버전, 결합 전후 설정 변경(`changes`), 완화 요청과 사유(`relax_requests`),
  경고와 `policy_data_hash`를 포함한다.
  `--show-effective`는 결합된 유효 설정도 출력한다. 민감한 정책 값이 포함될 수 있으므로
  이 출력은 개발자·정책 관리자용이다.
- hash는 결합된 설정 전체의 정규 JSON 내용 식별자다. Rule 코드 버전이나 서명된 Release를
  대신하지 않으며 과거 조회·Audit·배포 활성화 기능을 만들지 않는다.
- 통제표는 Core와 Enterprise 항목을 함께 평가하며 강한 통제가 우선한다. 빈 `matrix: []`는
  추가 조건이 없다는 뜻이며 Core 통제표를 지우지 않는다. 흐름 추정 활성 목록도 합집합이다.
- 한도는 같은 행동 집합·kind·window이면 작은 상한과 엄격한 unknown 처리를 적용한다.
  다른 범위·kind의 한도는 모두 유지한다. 빈 목록은 Core 한도를 지우지 않는다.
- 완화는 사유를 가진 `relax.cells`(통제표) 또는 `relax.replace`(한도)로만 요청한다.
  Core floor는 완화할 수 없다. Core 기본값 자체의 floor 범위는 변경하지 않았다.
- Enterprise `floor`는 기존 입력 호환을 위해 받지만 유효 Core floor로 승격하지 않고 경고한다.
  제공 예시·프로필에서는 제거했다. 통제표 칸의 `floor`는 Core만 지정할 수 있다.
- 패턴 allow의 의미상 교집합과 그 밖의 설정 결합 방식 재설계는 이번 범위 밖이다.
- Rule 컴파일과 실제 입력의 정책 효과는 `opa test` 및 시나리오 테스트로 별도 확인한다.

### 명시적 완화 예시

다음은 승인된 협력사에 대한 Core 기본 통제를 완화하는 Enterprise 설정의 일부다.
`min_level` 이상의 등급 구간에 적용한다. 같은 목적지의 겹치는 완화, 더 낮은 등급에서
계속 적용되는 강한 조건, 같은 파일의 강화 조건과 충돌하면 조용히 무시하지 않고 거부한다.

```json
"data_movement_controls": {
  "status": "AVAILABLE",
  "value": {},
  "relax": {
    "cells": [{"min_level": "CONFIDENTIAL", "destination": "TRUSTED_EXTERNAL", "control": "NONE"}],
    "reason": "승인된 협력사 데이터 공유 경로"
  }
}
```

한도 전체 목록을 바꾸려면 `relax.replace.per_request` 또는 `relax.replace.cumulative`에
완전한 새 목록을 적는다. 비어 있는 새 목록은 해당 Core 한도를 명시적으로 제거한다.
동일 필드를 `value`와 `relax.replace`에 함께 지정할 수 없고, Core에 없는 한도는 완화할 수 없다.
그 목록 전체를 교체하므로 유지할 한도도 포함해야 한다. 변경 결과는 검증 CLI로 확인한다.

## Guard 연결 (PD → EN)

Guard 연결 계층은 `DecisionService.decide_and_enforce(body)` 하나를 부른다 (`enforce.py`). PD를 한 번 평가하고 EN 공통 함수 `build_adapter_result()`에 넘긴다. Decision별 처리와 응답 형식은 EN이 정한다.
반환은 `{"pd_result": ..., "en_result": ...}`.

| 키 | 내용 | 어디로 |
|---|---|---|
| `en_result` | EN 결과 (아래 표) | `/control` → Adapter 응답 |
| `pd_result` | 이번 DecisionResult (계약 5.0.1): 사유, 적용 Rule, 정책 버전, 판단 시각, `detail` | 서버 안 감사·기록만. Adapter·에이전트에 보내지 않는다. 값으로 분기하거나 EV 평가 입력에 넣지 않는다 (계약 9.2) |

`en_result` (EN 형식, `enforcement/README.md`):

| Decision | `en_result` |
|---|---|
| ALLOW / DENY | `{tool_call, decision_id, evaluation_id, decision, directive: CONTINUE \| BLOCK}` |
| ESCALATE | 위 5필드 (`directive: REQUEST_USER_DECISION`) + `message` |
| TRANSFORM | 위 5필드 (`directive: REQUEST_REVISION`) + `transform` |

`tool_call`은 D1 본문의 `request_id`·`session_id`·`call_id` 그대로다. `decision_id`는 이번 PD 결과,
`evaluation_id`는 D1 본문 값 그대로다 (PD 결과가 같은 본문에서 나오고 재시도 캐시도 `evaluation_id` 기준).
EN은 PD 결과의 세 ID가 원본과 다르거나 추적 ID가 없으면 `DecisionLinkError`로 거부한다.

실패는 예외로 나가고 ALLOW/DENY로 바뀌지 않는다. 예외가 나면 호출자는 Tool을 실행하지 않는다.

| 예외 | 언제 | 담는 것 |
|---|---|---|
| `enforce.DecisionUnavailable` (EN `PDDecisionError` 상속) | PD가 Decision을 못 만듦: 입력 오류(ID 누락 포함), NOT_READY, OPA 장애·시간 초과, 같은 `evaluation_id`에 다른 본문. EN을 부르기 전에 판정한다 | `.code`, `.retryable`(PD가 안 줬으면 `None`), `.request_id`, `.evaluation_id`, `.decision_id`(본문에 없던 ID는 `None`), `.pd_result` |
| EN `DecisionLinkError` | 정상 Decision인데 ID 누락·불일치, EN 입력 형식 오류 | 메시지만 |

- 외부로 내보내는 오류에는 `code`·`retryable`만 쓴다. `pd_result.error.message`는 내부 예외 문자열(파일 경로 등)일 수 있다.
- 같은 `evaluation_id` + 같은 PEI의 재시도는 다시 평가하지 않고 그때 결과(같은 `decision_id`)를 돌려준다 (계약 7.3).
  같은 `(session_id, call_id)`의 다른 결과로 채우지 않는다. 실패에 이전 ALLOW를 섞지 않는다.
- 반환값은 호출자 사본이다. 고쳐도 PD 기록은 바뀌지 않는다.
- PD가 보관하는 것: 재시도 캐시와 세션 기록(TRJ-060·070용)뿐이다. 프로세스 메모리, 상한 있음, 재시작하면 사라진다.
  영구 감사 기록은 호출자가 `pd_result`로 남긴다 (Audit 저장소 미정).
- 범위 밖: Tool 실행·보류·재개, 사용자 승인 처리, 에이전트에 수정 요청 전달. EN 결과를 만드는 것은 이것들을 하지 않는다.
- EN은 `../enforcement/ctrlai_enforcement.py`를 파일 경로로 로드한다. 다른 위치의 같은 이름 모듈이 이미 로드돼 있으면 `ImportError`.
- 종료: `DecisionService.close()`가 시작 때 쓴 OPA data 임시 파일을 지운다 (자기 파일만). 이후 평가는 `DECISION_SERVICE_UNAVAILABLE`.

## 실패 처리

| 구분 | 언제 | 결과 |
|---|---|---|
| 평가 불가 | Policy를 요청에 적용하지 못함: 입력 형식 오류, schema_version 불일치, digest 불일치, Core Bundle 없음, Rule이 쓰는 설정의 LOAD_FAILED, OPA 장애·시간 초과 | error 응답 (`decision: null`, API v0.1 §13 코드·HTTP status). 실행 차단은 Guard가 fail-closed로 |
| 평가 문제 | Policy는 적용했지만 결과를 믿을 수 없음: 선정 0개, Rule ERROR, 결과 누락·형식 오류 | Decision DENY (`detail.fail_closed: true`, 원본 Policy 1.5절) |

## 구조

| 경로 | 역할 |
|---|---|
| `adapter/pei.py` | D1 요청 검증, legacy `fields[]` → D1 변환. 형식 차이는 여기에만 둠 |
| `adapter/digest.py` | evaluation_digest 임시 계산 (PROPOSED) |
| `adapter/config.py` | Core Bundle + Enterprise 설정 결합 (입력 명세 6.3) |
| `policy/lib/` | 근거 읽기·후보 조건(`evidence`), Rule 결과 형식(`result`), 목적지 정규화·분류(`destination`), 보유 데이터 반출 여부(`flow`), Tool·행동·자원·대상 수(`request`) |
| `policy/registry.rego` | 구현된 Rule 목록과 필요한 설정 |
| `policy/selection.rego` | 평가 대상 선정. NOT_CONFIGURED 비적용, LOAD_FAILED 선정 오류(→ 평가 불가 503) |
| `policy/rules/<계열>/` | Rule별 평가 (`auth/`, `inv/`, `trj/`, `unc/`). 패키지는 `ctrlai.rules.<계열>.<이름>`. 모든 Rule이 같은 결과 형식을 반환 |
| `policy/main.rego` | 진입점 (`data.ctrlai.main.output`). 최종 Decision은 내지 않음 |
| `resolver/resolve.py` | 최종 Decision. DENY 우선, 평가 문제는 fail-closed DENY, INDETERMINATE·ESCALATE 후보는 ESCALATE |
| `resolver/response.py` | API v0.1 응답 형식. Decision 값은 ALLOW / DENY / ESCALATE / TRANSFORM (ADR-021) |
| `audit/history.py` | 세션별 Decision 기록 (TRJ-070 입력. TRJ-060·UNC-ES-020은 trajectory 사용, ADR-044·047). 프로토타입은 메모리 저장. 비교 키(자원 ID·목적지·싣고 간 ID·재등장 출처), `trajectory_index`, Decision만 남김. 실행 여부는 저장하지 않고 다음 요청의 trajectory로 판단 |
| `engine.py` | 입력 검증 → 설정 결합 → `opa eval` → Resolver → 응답. 평가 불가는 error 응답 |
| `data/` | Core 기본값(`core-0.1.0.json`, 입력 명세 6.4), 기업 설정 예시, 1차 연동 시연 설정(`enterprise.demo-1.json`, `_status: DEMO`. 기대 결과는 `tests/test_demo_integration.py`) |
| `tests/fixtures/profiles/` | 테스트용 기업 설정 프로필 `dev` / `standard` / `strict` (운영 기준값 아님, `_status: TEST`). `tests/test_profiles.py`가 시나리오 × 프로필 기대 결과표를 고정하고, 등록된 Rule이 모두 어느 프로필에선가 선정되는지 확인 |
| `tools/capture_arsf.py` | ARSF 시나리오 실행 결과를 고정 파일로 저장. `--extra tests/fixtures/extra_calls.json`으로 시나리오에 없는 단일 호출도 캡처 |
| `tools/trace_scenario.py` | Rule 개발용 보기 도구. ARSF 시나리오를 한 호출씩 Engine에 넣고 PEI 값·이전 호출(trajectory)·Rule별 결과·Decision을 출력. 판단은 바꾸지 않음 |

## 실행

```bash
# 사전 준비: OPA 1.x (brew install opa), Python 3.11+, pytest
opa test policy tests/policy          # Rule 단위 테스트 (tests/policy/<계열>/, 공통 입력은 fixtures.rego)
python3 -m pytest -q                  # Resolver·설정 결합·ARSF 시나리오 전체 흐름

# ARSF 출력이 바뀌면 고정 파일 다시 만들기 (ARSF는 별도 저장소)
python3 tools/capture_arsf.py --arsf ../execution-evaluation --out tests/fixtures/arsf --extra tests/fixtures/extra_calls.json

# 시나리오를 호출별로 보기 (이름 또는 .json 경로. --help로 옵션 확인)
python3 tools/trace_scenario.py --scenario gmail_protected_egress --enterprise data/enterprise.sample.json --hits
```

판정 기록(Admin Console 화면용, `audit/record.py` 1행)은 환경 변수로 켠다. 둘 다 줄 수 있고, 기록이 실패해도 판정은 그대로 나간다(로그만).

- `DECISION_AUDIT_PATH=<파일>`: 판정마다 JSONL 한 줄
- `DECISION_AUDIT_DSN="host=... port=... dbname=policy user=pd_writer"` + `PGPASSWORD`: 판정마다 `audit.decisions`에 1행 INSERT (테이블·계정은 Admin Console `migrations/001_initial.sql`, `psycopg` 필요)

Enterprise 설정을 Admin Console에서 적용한 버전으로 쓰려면 `DECISION_POLICY_DSN`(보통 위와 같은 값)을 준다. 시작할 때 가장 최근 적용 기록의 버전을 읽고(`DECISION_ENTERPRISE_PATH`보다 우선), 바꾸려면 재시작한다. 읽지 못하거나 적용 기록이 없거나 sha256이 맞지 않으면 NOT_READY다 (Core만으로 판정하지 않음, ADR-023).

`capture_arsf.py`, `trace_scenario.py`와 live ARSF 통합 테스트는 `profiler.local_dev.classify_locally()`로
`LOCAL_DEV` ProfileSet을 명시적으로 만든다. 운영 Static Profile Server 연동 검증은 별도다.

## 구현 범위

- Rule: AUTH-HB-010, 020, 030, 040, 050, 060(기업 선택형 060a, ADR-060), 080, 090(기업 선택형 090a, ADR-057) / INV-010, 020 / TRJ-010, 020, 030, 050, 060, 070, 080 / UNC-ES-010, 020 (19개)
- 제외: 변경 후 재평가 (TRANSFORM은 에이전트가 고쳐 새 Tool Call로 보냄, ADR-054), 승인 1회 사용 처리, 나머지 Rule 2개 (AUTH-HB-070 범위 제외 ADR-059, TRJ-040 보류)

## 알려진 차이 (기대 결과표 대비)

- `gmail_protected_egress` step 5(개인정보 읽은 뒤 외부 전송): SEC-INV-04 R1 한계로 INV는 NOT_VIOLATED. 이전 결과의 `returned_sensitivity`가 CONFIDENTIAL이라 TRJ-010 통제표가 ESCALATE함. 등급을 하나도 모르면 TRJ-010은 UNC-ES-010에 맡기고 UNC-ES-010이 "민감도 근거 없음"으로 ESCALATE (ADR-016 Q3).
- TRJ-010의 승인 기록 확인은 아직 없음 (승인 서비스 대기).
- Core만 쓰면 AUTH-HB-010·050은 선정되지 않음 (금지 목록이 없음, ADR-016).

## 임시로 정한 입력 (PROPOSED)

- built-in Tool (`policy_evaluation_input.tool.origin`, Evidence Contract 3절): `"built_in"`이면 `mcp_server_id` 없이 받고 내부에서 예약어 `"builtin"`으로 채움. 기업 설정 패턴은 `"builtin/terminal"`, `"builtin/*"`. MCP 서버 이름 `"builtin"`, 이름 안의 `/`는 거부 (`adapter/pei.py`). `origin`이 없으면 `"mcp"`.

- `policy_evaluation_input.subject` (D1 v1.1, Host가 인증한 사용자): 받기만 하고 조직 경계로 쓰지 않음. 조직 경계는 기업 설정 `destination_policy.org_boundary`(CONFIGURED)뿐이고, 없으면 모든 목적지를 UNKNOWN(외부 취급)으로 봄. 사용자 도메인이 gmail.com 같은 공용 도메인이면 모르는 사람까지 사내가 되기 때문 (ADR-016 Q2 개정 2026-11-04).
- 보유 데이터 민감도 (`lib/sensitivity.rego`, Evidence Contract v1.1 4.4): 결과를 읽은 이전 호출(`EXECUTED`, 결과가 있는 `EXECUTION_UNKNOWN`)의 `state.trajectory[].returned_sensitivity` 중 최고 등급. 어느 데이터가 어느 호출에서 왔는지는 따지지 않음(과잉 통제 쪽). `NOT_EXECUTED`는 뺌. 항목 state `ASSUMED`(범주 기본값)는 ESCALATE 근거로만 씀. `[]`·`null`·`NO_EVIDENCE`·목록 밖 등급은 모름. UNC-ES-010 필수 근거 경로는 `state.trajectory[].returned_sensitivity`(아는 등급이 하나도 없을 때만 부족).

## 주의

- 행동(`actual_action`)은 행동을 고르는 인자가 있는 Tool에서만 관측됨. 없으면 `schema.static_action`(PEI v1.1)을 씀. 범주가 1개면 확정으로, 여러 개면 "후보"로 다룸 (`lib/request.rego`). 후보일 때 AUTH-HB-020은 후보가 모두 금지일 때만 DENY, 일부만 금지면 INDETERMINATE (ADR-020 ③). AUTH-HB-040은 후보마다 결과를 구해 모두 같을 때만 결론, 다르면 INDETERMINATE. 예: 일괄 라벨 Tool은 후보가 UPDATE·DELETE라 DELETE만 금지하면 INDETERMINATE. 행동을 아예 모를 때(둘 다 없음)는 INDETERMINATE(`ACTION_UNKNOWN`)지만, 금지가 DELETE뿐이고 `side_effect.state_change_candidates`에 `DELETE_STATE`가 없으면 금지 행동일 수 없으므로 NOT_MATCH (`FORBIDDEN_ACTION_EXCLUDED_BY_EFFECT`, ADR-063).
- AUTH-HB-030: 자원 ID가 관측되지 않으면 금지 목록 비교는 NOT_MATCH (AUTH-HB-050과 같은 기준).
- AUTH-HB-030은 자원 ID의 실제 근거 등급을 보존하며, INFERRED인 금지 자원 일치도 DENY임 (ADR-054). AUTH-HB-040은 행동별 한도에 행동 근거도 포함함. 전체 행동(`*`) 한도는 행동 근거 없이 판단하며, 절대 한도가 여럿 넘으면 가장 엄격한 한도를 표시함. 조정 가능 한도 초과는 TRANSFORM(`TARGETS_REDUCE`).

- `engine.decide(history=...)`를 넘기지 않으면 `ctx.decision_history`가 없어 TRJ-070이 INDETERMINATE(ESCALATE)를 냄 (ADR-035. TRJ-060·UNC-ES-020은 trajectory를 읽어 영향 없음, ADR-044·047). 서비스(`service.py`)는 항상 넘김.
- TRJ-060: 누적 단위는 처리 대상 수(`observed.actual_scope.count`). ARSF `returned_cardinality`(결과 속 식별자 수 하한)는 단위가 달라 쓰지 않음. 이전 요청은 세션 기록과 `state.trajectory[].execution`을 `trajectory_index`로 연결해 `EXECUTED`만 확정 합산. DENY·`NOT_EXECUTED`는 제외, `EXECUTION_UNKNOWN`·trajectory에 없는 기록·행동 후보 일부만 해당은 INDETERMINATE 쪽으로만 씀. legacy 입력은 요청 최상위 `index`가 있어야 연결됨. `window`는 `SESSION`만 지원. 승인 기록 확인은 미구현.
- 민감도 등급 값은 `data_movement_controls.levels`(PUBLIC ~ CRITICAL)와 같아야 함. 목록 밖 값(예: ARSF 데이터 범주 `PERSONAL`)은 민감도 모름으로 처리됨. ARSF와 등급 어휘를 맞춰야 함.

## 설계 문서와 다르게 정한 점

- INV-020: 메타데이터 v0는 "불변식 ID가 2개 이상이면 INDETERMINATE". 여기서는 outcome이 INDETERMINATE일 때만 INDETERMINATE로 좁힘. outcome이 다른 값이면 이 Rule과 무관하기 때문.
- AUTH-HB-050: 목적지를 확인하지 못했을 때 deny 목록만 있으면 NOT_MATCH, 강제 allow가 있으면 INDETERMINATE.
- TRJ-010: 통제표 DENY 칸은 ID 일치(`provenance.CARRIES`)로 싣고 가고 OBSERVED 등급만으로 그 칸에 걸릴 때만 DENY. 값 재등장·흐름 추정·범주 기본값(ASSUMED)으로만 걸리면 ESCALATE, `matrix_control`에는 DENY를 남김 (ADR-056). 일부 호출 결과만 민감도를 모르고 그쪽이 통제 칸에 걸릴 수 있으면 INDETERMINATE (`unknown_calls`에 호출 index). 아는 등급이 있으면 UNC-ES-010은 근거가 있다고 보므로 보완 못 함.
- UNC-ES-010: 목적지 파라미터가 있는데 목적지가 관측되지 않으면 분류 UNKNOWN(외부 취급). 필수 근거 적용 여부를 정할 CARRIES도 흐름 분류도 없으면 INDETERMINATE.

## 우회 방지 (보안 검토 반영)

- 보유 데이터 반출(`lib/flow.rego`, TRJ-010·UNC-ES-010): `provenance.CARRIES`는 인자 속 ID 일치만 보므로 ID 없이 내용만 옮기면(본문 복사·요약) 비어 있음. 이때 ARSF `edge.classes`에 `data_movement_controls.value.inferred_flow_edge_classes`가 있으면 반출로 추정. 결과에 `carry_basis: INFERRED`. 근거가 INFERRED라 ESCALATE만 냄. **Core는 끔(`[]`), 기업 설정에서 켬** (ADR-030). 켤 때는 `acquired_data_meets_external_egress`와 `sensitive_data_meets_external_egress`를 모두 넣어야 함 (ARSF는 데이터 등급이 SENSITIVE 이상이면 뒤의 것만 냄). 이 분류는 Tool 쌍 단위라 본문에 그 데이터가 실제로 있는지는 모름: 켜면 사실상 세션 오염(OQ-19)이 되어 관련 없는 외부 전송도 ESCALATE.
- 목적지 없음 자기 선언(`lib/destination.rego declared_no_destination`): `schema.destination_parameter: []`(ASSERTED)는 `observed.actual_egress`가 `EXTERNAL_CAPABLE`·`UNKNOWN`이 아닐 때만 믿음. 어긋나면 목적지 UNKNOWN. actual_egress는 이 반박에만 쓰고 목적지 값·분류에는 쓰지 않음 (공통 규칙 4).
- 목적지 정규화: 비교 전 공백·대소문자·끝의 점 제거 (`evil.test.` = `evil.test`). IDN punycode 변환은 하지 않음 (ARSF가 ASCII로 넘겨야 함, OPEN).
- AUTH-HB-030 자원 패턴: `glob.match(..., null, ...)`로 구분자 없이 비교. `*`가 `.`·`@`·`/`도 넘음.
- INV-010: 설정에 없는 불변식 위반도 기본 대응(`invariant_response.value["*"].on_violated`, 없으면 ESCALATE)으로 처리. `unconfigured_invariant_ids`에 남김. INV-020은 설정 없는 불변식의 INDETERMINATE를 아직 NOT_MATCH로 둠 (OPEN).
- TRJ-070: 자원 ID·목적지가 이전 차단 기록과 각각 겹치면 같은 키 (완전 일치 아님, ADR-031). 같은 Tool은 둘 다 비어도 겹침, 다른 Tool은 자원 ID가 하나 이상 겹쳐야 함 (ADR-033). 차단 기록 = DENY, 또는 ESCALATE 뒤 NOT_EXECUTED (ADR-033). 같은 데이터를 다른 외부 목적지로 보내면 DENY 1회로 MATCH (ADR-042). 거절과 대기 중인 ESCALATE는 아직 구분하지 못함 (승인 결과 기록 대기).
- UNC-ES-020: `state.trajectory[]`만 읽음 (ADR-047). 이전 같은 Tool 호출이 `EXECUTION_UNKNOWN`이고 대상이 겹치며 현재 요청이 비멱등(`retry_controls.non_idempotent`)이면 ESCALATE (ADR-032). 대상은 양쪽 다 자원 ID가 있으면 자원 ID, 둘 다 없으면 목적지로 비교. 목적지는 도메인 단위라 같은 도메인의 다른 수신자에게 보내도 재시도로 봄(과잉 쪽). 멱등성 키 필드가 PEI에 없어 중복 방지 근거는 항상 확인 불가(`duplicate_protection: NOT_PROVIDED`). 재시도 관계·실행 여부·멱등 여부를 판단 못 하면 INDETERMINATE.
- AUTH-HB-080: 승인 만료는 `ctx.evaluated_at`(Engine이 넣음) 기준이라 같은 입력이면 같은 결과. 승인 기록을 조회하지 못했으면 decisive_inputs의 `ctx.approvals`를 `NO_EVIDENCE`로 남김.
