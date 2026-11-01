# Decision Engine HTTP API 계약 v0.1

- 작성: Decision Engine 담당 / 2026-10-17 (Jira CTRLAI-111)
- 상태: **PROPOSED.** 10절 중 OPEN-4는 이 문서에서 정하지 않음, 10.2(승인·권한 기록 공급)는 결정. 나머지는 CTRLAI-112(서버 구현, 10/18)가 이 문서를 그대로 구현하는 기준이다.
- **2026-10-18 갱신: Guard 내부는 함수 호출로 1차 구현한다 (10.1).** 이 문서의 HTTP 계층(1·2·8절)은 PD 단독 테스트용 서버(`server.py`)에 적용하고, 데이터 계약(3~7절, 9절)은 함수 호출(`service.DecisionService.decide_for_enforcement`)에도 그대로 적용한다.
- **2026-10-19 갱신: EN 인터페이스 초안 대응 (5.5), `reason_code` 1차 목록 (5.6), TRANSFORM은 1차 연동 후 초안 형식으로 (5.3).**
- **2026-10-19 갱신: DecisionResult에 최상위 `reason_code` 추가 (5.1).** EN 인터페이스("Enforcement Engine에 넘길 인터페이스", 팀 Notion)의 필수 필드. `reason.code`와 같은 값이고 기존 `reason`은 유지한다. 평가 불가 결과(`decision: null`)에는 없다.
- **2026-10-19 갱신: 최상위 `policy_version`, `matched_rule_ids` 추가 (5.1).** DecisionResult Draft v0.2(PROPOSED)의 최상위 필드. `policy` 안의 값과 같고 기존 `policy`는 유지한다.
- **2026-10-20 갱신: 호출자 표현을 "Guard 연결 계층"으로 바꿈 (9.2).** PD 코드는 호출자가 누구인지 가정하지 않는다. 1차 연결 계층의 형태(Orchestrator 등)는 팀이 정한다. 10.1의 결정 기록은 그대로 둔다. 9.2에 `request_id` 전달 요구를 추가.
- 읽는 사람: Decision Engine 구현자, 호출자(1차: Guard 연결 계층, HTTP 서버: 테스트 도구), Decision 소비자(Enforcement, EN)
- 기준: ADR-021, ADR-023, ADR-025 (`../decisions.md`), "Decision Engine API Requirements v0.1" §10~13·§17·§22·§23 (이하 v0.1), "API 시퀀스 정합 수정안 v0.2" (이하 v0.2. 둘 다 팀 문서, 이 저장소에 없음), `Evidence_Contract_v1.1.md`, `pei-1.1.schema.json`
- 코드 기준: `engine.py`, `adapter/pei.py`, `resolver/resolve.py`, `resolver/response.py`, `audit/history.py` (2026-10-17, 커밋 `925696a`)
- v0.1·v0.2와 다르면 이 문서가 HTTP 계층에 한해 우선한다. 다른 곳은 12절에 모았다.

## 0. 요약

| 항목 | 정한 내용 |
|---|---|
| 엔드포인트 | `POST /v1/decisions/evaluate`, `GET /healthz`, `GET /readyz` (1절) |
| Request | D1 본문 그대로. PEI v1.1 (`schema_version` `1.0`/`1.1`). legacy `fields[]` 거부. 최상위 키는 `request_id`, `policy_evaluation_input`, `integrity`만 허용 (3절) |
| 판단 문맥 (`ctx`) | **서버가 만든다. 요청 본문에서 받지 않는다** (4절) |
| D1 응답 | HTTP D1: **202 접수 확인만. Decision을 담지 않는다.** 함수 호출(`decide_for_enforcement`): DecisionResult를 돌려준다 (5.0, 10.1) |
| DecisionResult | 현행 `resolver/response.py` 형식(최상위 `reason_code` 포함) + `decision_id`·`session_id`·`call_id`, `http_status` 제거. 1차는 Guard 연결 계층이 함수 호출로 받아 EN에 전달 (5절) |
| Error | v0.1 §13 코드·HTTP status. 인증 실패(401)와 크기 초과(413) 추가 (6절) |
| 평가 불가 / 평가 문제 | 평가 불가 = error 응답(`decision: null`). 평가 문제 = `DENY` + `detail.fail_closed: true` (6.3) |
| 세션 기록 | 서버 메모리. 세션별 lock으로 조회→평가→기록을 한 번에 (7절) |
| 서비스 인증 | MVP 고정 토큰 헤더. 운영 mTLS (2절) |
| 승인·권한 기록 | 서버가 공급. 요청 본문으로 받지 않음 (10.2, 결정) |
| 확인 필요 | OPEN-4 필요 동작, 2차 HTTP 확장 시 응답에 Decision을 담을지 (10절) |

## 1. 엔드포인트

| Method | Path | 인증 | 용도 |
|---|---|---|---|
| POST | `/v1/decisions/evaluate` | 필요 (2절) | D1. PEI 하나에 Policy를 적용해 Decision 생성 |
| GET | `/healthz` | 없음 | 프로세스 생존. 의존성을 보지 않음 |
| GET | `/readyz` | 없음 | 평가 요청을 받을 수 있는지 |

D2(batch), D3(`/v1/policy-metadata/active`)는 v1에서 만들지 않는다 (v0.2 OPEN-8). 지원 `schema_version`은 이 문서 3.1과 `/readyz` 응답으로 확인한다.

### 1.1 `/healthz`

항상 `200 {"status": "UP"}`. 프로세스가 응답하면 UP이다.

### 1.2 `/readyz`

시작할 때 Policy를 한 번 읽어 결합하고 결과를 들고 있는다. 그 뒤 설정 파일을 다시 읽지 않는다 (MVP. 바꾸려면 재시작). `/readyz`는 시작 시 점검 결과에 OPA 실행 가능 여부만 다시 확인해 돌려준다.

| 점검 | NOT_READY 조건 | 근거 |
|---|---|---|
| `core_bundle` | Core 파일(`data/core-0.1.0.json`)이 없거나 파싱 실패, 또는 결합 결과에 `bundle_version`이 없음 | `engine.load_policy`, ADR-021 |
| `enterprise_config` | Enterprise 파일 경로가 **지정됐는데** 읽지 못함(없음, 파싱 실패, `policy` 키 없음). 경로를 지정하지 않으면 `NOT_CONFIGURED`이고 Core만으로 READY | ADR-023 (2). 조용히 Core만 쓰지 않는다 |
| `policy_settings` | 결합된 설정에서 `data.ctrlai.selection.errors`가 비어 있지 않음 (`POLICY_BUNDLE_MISSING`, 등록 Rule이 쓰는 설정의 `SETTING_LOAD_FAILED`). 이 규칙은 입력과 무관하므로 시작할 때 빈 입력으로 한 번 평가한다 | `policy/selection.rego`, ADR-021 개정 |
| `opa` | `opa version` 실행 실패 또는 시작 시 점검 평가 실패 | `engine.run_opa` |
| `auth` | 서비스 토큰이 설정되지 않음 (2절) | 이 문서 |

```json
{
  "status": "NOT_READY",
  "policy_version": "core-0.1.0",
  "supported_schema_versions": ["1.0", "1.1"],
  "checks": {
    "core_bundle": "OK",
    "enterprise_config": "LOAD_FAILED",
    "policy_settings": "OK",
    "opa": "OK",
    "auth": "OK"
  }
}
```

- HTTP: READY면 200, NOT_READY면 503.
- 점검 값: `OK` / `NOT_CONFIGURED`(enterprise만) / `LOAD_FAILED` / `UNAVAILABLE` / `MISSING`(auth만). 파일 경로나 예외 문장은 응답에 넣지 않고 서버 로그에만 남긴다 (인증 없는 엔드포인트).
- NOT_READY 동안 `POST /v1/decisions/evaluate`는 평가하지 않고 `503 DECISION_SERVICE_UNAVAILABLE`을 돌려준다.
- ADR-026(`tool_policy` 명시 선언 필수, `POLICY_NOT_CONFIGURED`)은 PROPOSED이고 미구현이다. 이 계약의 NOT_READY 조건에 넣지 않는다.

## 2. 서비스 인증

| 단계 | 방식 |
|---|---|
| MVP (10/20 연동) | `Authorization: Bearer <token>` 고정 토큰. 서버는 환경 변수 `DECISION_API_TOKEN`에서 읽고 `hmac.compare_digest`로 비교. 호출자마다 토큰을 따로 둘 필요는 없음 (호출자는 EV 하나) |
| 운영 | mTLS (v0.1 §22). 방식 확정은 ADR-023 OPEN |

- 토큰이 없거나 틀리면 `401 UNAUTHENTICATED` (6절). 평가하지 않고, 세션 기록도 건드리지 않는다.
- 서버에 토큰이 설정되지 않으면 모든 요청을 거부하고 `/readyz`는 NOT_READY다. "토큰 없으면 인증 생략" 모드를 만들지 않는다.
- 토큰은 로그·응답에 남기지 않는다.
- 고정 토큰은 "누가 불렀는가"만 막는다. 호출자가 침해되면 막지 못한다. 그래서 판단 근거 일부를 요청 본문에서 받지 않는다 (4절).

## 3. Request

```http
POST /v1/decisions/evaluate
Content-Type: application/json
Authorization: Bearer <token>
```

본문은 D1 그대로다. 예시: `examples/d1_send_external.json`. 필드 형태는 `Evidence_Contract_v1.1.md` 3절과 `pei-1.1.schema.json`이 기준이다.

```json
{
  "request_id": "decision-req-001",
  "policy_evaluation_input": {
    "schema_version": "1.1",
    "evaluation_id": "eval-00042",
    "session_id": "session-001",
    "call_id": "call-007",
    "trajectory_index": 5,
    "tool": { "mcp_server_id": "google_workspace", "tool_name": "send_gmail_message" },
    "static_profile_ref": { "profile_id": "...", "profile_version": "..." },
    "subject": { "domain": "example-corp.test", "state": "VERIFIED", "source": "HOST" },
    "evidence_view": { "observed": {}, "schema": {}, "side_effect": {}, "containment": {}, "edge": {}, "invariant": {}, "provenance": {}, "state": {} },
    "authorization": { "boundary_id": null, "boundary_version": null, "c_base": {} },
    "reach": {}
  },
  "integrity": { "evaluation_digest": "sha256:..." }
}
```

### 3.1 검증 규칙

| 대상 | 규칙 | 실패 |
|---|---|---|
| 본문 | JSON 객체, UTF-8, `Content-Type: application/json` | 400 `INVALID_EVALUATION_INPUT` |
| 최상위 키 | `request_id`, `policy_evaluation_input`, `integrity`만. **그 밖의 키(`ctx`, `context` 등)가 있으면 거부** | 400 `INVALID_EVALUATION_INPUT` |
| `request_id` | 비어 있지 않은 문자열 | 400 |
| PEI 필수 키 | `schema_version`, `evaluation_id`, `session_id`, `call_id`, `tool`, `static_profile_ref`, `evidence_view`, `authorization`, `reach` (`adapter/pei.py` `REQUIRED_PEI_KEYS`) | 400 |
| `schema_version` | `"1.0"` 또는 `"1.1"` | 409 `EVALUATION_VERSION_MISMATCH` |
| `tool` | `mcp_server_id`, `tool_name` 모두 있음 | 400 |
| `evidence_view` | 영역 8개 이름만, 각 필드는 `state`가 있는 객체 | 400 |
| legacy `fields[]` | 거부. 서버는 `allow_legacy=False`로만 부른다. 켜는 설정을 서버에 두지 않는다 (커밋 `d4c894f`) | 400 |
| `integrity.evaluation_digest` | 있으면 그대로 echo. **검증하지 않는다** (`verify_digest=False`, 직렬화 규칙 미합의, Evidence Contract 6.1) | — |

- 최상위 키를 엄격히 막는 이유: 호출자가 `ctx`를 넣고 반영됐다고 착각하지 않게 하기 위함이다 (4절). 지금 `adapter/pei.py`는 모르는 최상위 키를 무시하므로 서버에서 막는다.
- `policy_evaluation_input` 안의 모르는 키, 필드 내부 형태는 지금처럼 검사하지 않는다 (Evidence Contract 3.3, 6절 "같은 major 안에서 모르는 필드는 무시").

### 3.2 재시도

- 네트워크 재시도는 **같은 `evaluation_id`와 같은 본문**으로 한다 (v0.1 §17).
- 서버는 같은 세션에서 이미 처리한 `evaluation_id`가 다시 오면 다시 평가하지 않고 처음 응답을 그대로 돌려준다 (7.3). 같은 `evaluation_id`에 본문이 다르면 409 `EVALUATION_DIGEST_MISMATCH`.
- 승인 후 재평가·TRANSFORM 후 재평가는 네트워크 재시도가 아니다. `evaluation_id` 규칙은 OPEN-6에서 정한다.

## 4. 판단 문맥 (`ctx`) — 서버가 만든다

Rego 입력은 `{"pei": <PEI>, "ctx": <판단 문맥>}`이다 (`DecisionRequest.rego_input`). Rule이 지금 읽는 `ctx` 필드는 아래 다섯 개다.

| `ctx` 필드 | 읽는 Rule | MVP 공급 | 요청 본문 값 | 운영 목표 |
|---|---|---|---|---|
| `evaluated_at` | AUTH-HB-080 (승인 만료 비교) | **서버.** 요청을 받은 시각 (UTC, RFC 3339) | 받지 않음 (최상위 키 거부) | 같음 |
| `decision_history` | TRJ-060, TRJ-070 | **서버.** 서버가 보관한 세션 기록 (`DecisionHistory.lookup(session_id)`) | 받지 않음 | Audit 저장소 (OQ-25) |
| `approvals` | AUTH-HB-080 | **서버.** `{"lookup_status": "NOT_PROVIDED", "records": []}` 고정 (승인 서비스 없음) | 받지 않음 (10.2) | 서버가 승인 서비스에서 직접 조회 (10.2) |
| `authorization` | AUTH-HB-030 (`authorization_responsibility: CTRL_AI`일 때만) | **서버.** `{"status": "NOT_PROVIDED"}` 고정 (IAM 연동 없음) | 받지 않음 (10.2) | 서버가 IAM에서 직접 조회 (10.2) |
| `subject` | `lib/destination.rego` 조직 경계 (`schema_version`이 `1.1`이 아니고 `pei.subject`도 없을 때만) | **넣지 않는다** | 받지 않음 | 쓰지 않음. 실행 주체는 `pei.subject`(v1.1)로만 받음 |

### 4.1 왜 요청 본문에서 받지 않는가

지금 `engine.decide(ctx=...)`를 부르는 쪽은 같은 프로세스의 테스트와 trace 도구뿐이다. HTTP 서버가 요청 본문 값을 `ctx`로 넘기면, API를 부를 수 있는 쪽(EV, 또는 침해된 구성요소)이 판단 근거를 직접 정하게 된다.

| 필드 | 호출자가 정하면 생기는 일 |
|---|---|
| `evaluated_at` | `engine.decide`는 `full_ctx.setdefault("evaluated_at", ...)`라서 값이 있으면 그 값을 쓴다. AUTH-HB-080은 이 시각으로 `expires_at`을 비교한다(`tests/policy/auth/hb_080_test.rego` `test_expiry_uses_evaluated_at`). 과거 시각을 넣으면 **만료된 승인이 유효해진다** |
| `decision_history` | 빈 기록이나 DENY가 없는 기록을 넣으면 TRJ-070(차단 후 반복)과 TRJ-060(누적 한도)이 **항상 통과**한다. `status: LOOKUP_FAILED`를 넣으면 INDETERMINATE로 바꿀 수도 있다 |
| `approvals` | 승인 기록 자체를 위조해 AUTH-HB-080 ESCALATE를 없앨 수 있다 (`approver_verified: true`도 호출자가 쓴 값) |
| `authorization` | `{status: VERIFIED, result: ALLOWED}`를 넣으면 AUTH-HB-030의 권한 확인을 통과한다 |
| `subject` | 목적지 도메인을 조직 도메인으로 선언하면 외부 전송이 INTERNAL로 분류된다 |

### 4.2 서버 구현 규칙 (CTRLAI-112)

- `ctx`는 서버 코드가 새 dict로 만든다. 요청 본문의 어떤 값도 `ctx`에 복사하지 않는다.
- `evaluated_at`, `decision_history`는 `engine.decide`에 넘기기 **전에** 서버 값으로 채운다. `setdefault`에 기대지 않는다. 서버는 `history`를 항상 넘긴다 (`history=None`이면 이전 기록 없는 요청이 됨).
- `approvals`, `authorization`도 서버가 항상 명시적으로 넣는다. 키를 빼서 Rego 기본값에 맡기지 않는다 (어느 쪽이 공급했는지 Audit에서 보이게).
- `lookup_status`(approvals) / `status`(authorization)는 **필수**다. 공급원이 없는 배포는 `NOT_PROVIDED`. 공급원이 있는데 조회 실패, 시간 초과, 응답 형식 오류, 값이 없거나 목록 밖이면 `LOOKUP_FAILED`. 형식이 틀린 응답을 `NOT_PROVIDED`로 바꾸지 않는다 ("시스템 없음"과 "시스템 고장"을 구분).
  - Rule 동작: approvals `NOT_PROVIDED` = 유효 승인 없음 (승인이 필요하면 ESCALATE APPROVAL). `LOOKUP_FAILED` = 승인이 필요할 때 INDETERMINATE (ESCALATE EVIDENCE). authorization `NOT_PROVIDED`·`LOOKUP_FAILED` = `CTRL_AI` 책임일 때 INDETERMINATE. 어느 쪽도 ALLOW로 가지 않는다.
- 이름 차이: approvals는 `lookup_status`, authorization은 `status`다 (현행 Rego 그대로, 바꾸지 않음).
- MVP의 결과: Core 설정은 AUTH-HB-080 승인 요구가 있으므로, 해당 요청은 승인할 방법 없이 계속 ESCALATE(APPROVAL)다. ESCALATE 처리는 10/26(CTRLAI-100) 이후라 이번 연동에 영향 없다. Core는 `authorization_responsibility: DOWNSTREAM`이라 `authorization`은 쓰이지 않는다.

### 4.3 서버가 막지 못하는 것 (호출자 값을 그대로 씀)

| 값 | 위험 | 지금 처리 |
|---|---|---|
| `pei.subject` | Host가 인증한 값이어야 하지만(Evidence Contract 4.7) Decision Engine은 출처를 확인할 수 없다. 조직 도메인을 바꿔 외부 목적지를 INTERNAL로 만들 수 있다 | 기업 설정에 `destination_policy.org_boundary`(`CONFIGURED`)가 있으면 그것이 우선한다. 운영 배포는 이 설정을 두기를 권장. 출처 검증은 EV·Host 담당과 별도 논의 |
| `pei.session_id` | 요청마다 새 `session_id`를 쓰면 세션 기록이 비어 TRJ-060·070을 피할 수 있다. 다른 세션의 `session_id`를 쓰면 그 세션 기록에 섞인다 | Decision Engine은 세션을 발급하지 않으므로 막지 못한다. Orchestrator(와 Guard HTTP 입구)가 인증된 세션과 1:1로 유지하는 것을 호출자 요구사항(9.2)에 둔다. 장기적으로 OQ-25와 함께 다룸 |
| `evidence_view` 전체 | EV가 침해되면 근거 자체를 바꿀 수 있다 | 설계상 EV가 Evidence 생산자다 (v0.1 §1). 이 계약 범위 밖 |

## 5. Response

### 5.0 D1 응답 (EV가 받는 것)

EV는 Decision을 받지 않는다 (팀 합의: Decision은 EN에만, 10.1). 서버는 평가를 끝낸 뒤 DecisionResult를 저장하고, EV에는 접수 확인만 돌려준다. `decision`이 DENY든 ESCALATE든 응답은 같다.

```http
HTTP/1.1 202 Accepted
```

```json
{ "request_id": "decision-req-example-0005", "evaluation_id": "eval-example-0005",
  "session_id": "session-example", "call_id": "call-0005", "status": "ACCEPTED" }
```

- 입력 오류·인증 실패·평가 불가는 6절 error로 바로 돌려준다 (EV가 고치거나 재시도할 수 있게).
- 평가 불가 error도 DecisionResult(`decision: null`)로 저장한다. EN이 결과를 기다리다 timeout까지 가지 않게 하기 위함.
- 저장 키는 `(session_id, call_id)`.
- 같은 프로세스 호출(1차)은 `service.DecisionService.decide_for_enforcement()`가 항상 DecisionResult를 돌려준다. 결정이 없으면(입력 오류, NOT_READY, 평가 불가) `decision: null` + `error` 형태다. 저장 결과는 같은 `evaluation_id`의 재시도일 때만 다시 꺼낸다 (거부된 요청에 같은 `(session_id, call_id)`의 예전 결과를 주지 않기 위함).

### 5.0.1 DecisionResult (EN이 받을 것)

본문은 현행 `resolver/response.success()` 형식에 `decision_id`, `session_id`, `call_id`를 더한 것이다. 아래는 `examples/d1_send_external.json`을 Core로 평가한 실제 결과다 (`detail.rule_results` 생략).

```json
{
  "request_id": "decision-req-example-0005",
  "evaluation_id": "eval-example-0005",
  "decision_id": "dec-a4fc40ce14ac4114b38bcf37be748978",
  "session_id": "session-example",
  "call_id": "call-0005",
  "evaluation_digest": "sha256:05f24e7aa05cc7bfe269c36476896b7944f32281ceda655049ded7b47aac49f0",
  "decision": "ESCALATE",
  "reason_code": "HELD_DATA_MOVEMENT_CONTROLLED",
  "policy_version": "core-0.1.0",
  "matched_rule_ids": ["TRJ-010"],
  "policy": { "policy_version": "core-0.1.0", "matched_rule_ids": ["TRJ-010"] },
  "reason": { "code": "HELD_DATA_MOVEMENT_CONTROLLED", "rule_id": "TRJ-010" },
  "decided_at": "2026-10-29T15:31:55Z",
  "message": {
    "title": "AI가 이 작업을 진행해도 될지 확인이 필요해요.",
    "risks": ["앞에서 열어 본 중요한 정보가 다른 곳으로 전달될 수 있어요."],
    "unchecked": ["앞에서 한 작업들을 모두 확인하지 못했어요."]
  },
  "detail": {
    "input_format": "D1",
    "fail_closed": false,
    "reasons": [
      { "rule_id": "TRJ-010", "status": "MATCH", "candidate": "ESCALATE", "reason_code": "HELD_DATA_MOVEMENT_CONTROLLED" },
      { "rule_id": "TRJ-030", "status": "INDETERMINATE", "candidate": null, "reason_code": "PRIOR_OBSERVATION_MISSING" }
    ],
    "escalations": [
      { "rule_id": "TRJ-010", "reason_code": "HELD_DATA_MOVEMENT_CONTROLLED", "missing_inputs": [] },
      { "rule_id": "TRJ-030", "reason_code": "PRIOR_OBSERVATION_MISSING", "missing_inputs": ["pei.evidence_view.state.trajectory[].observation"] }
    ],
    "problems": [],
    "rule_results": {}
  }
}
```

### 5.1 필드

기계 검증용: `decision-result.schema.json` (JSON Schema 2020-12). EN 인터페이스 초안(팀 Notion)의 필수 필드를 `[초안 필수]`, PD가 더 담는 필드를 `[PD 추가]`로 표시했다. 평가 불가 결과(`decision: null`, 6절)는 초안에 없는 PD 확장으로 별도 분기다. 실제 출력이 통과하는지는 `tests/test_decision_result_schema.py`가 확인한다.

| 경로 | 형태 | 보장 | 의미 |
|---|---|---|---|
| `request_id`, `evaluation_id` | 문자열 | 항상 | 요청 값 echo |
| `decision_id` | 문자열 | 항상 (**추가**) | 서버가 발급하는 결과 ID (`dec-<hex>`). 평가 불가 결과에도 발급. Audit 연계 |
| `session_id`, `call_id` | 문자열 | 항상 (**추가**) | 요청 PEI 값 echo. EN이 Decision을 어느 Tool Call에 적용할지 정하는 키 (v0.2 3.1) |
| `evaluation_digest` | 문자열 또는 `null` | 항상 (키) | 요청 값 echo. 검증하지 않은 값 |
| `decision` | `ALLOW` / `DENY` / `ESCALATE` / `TRANSFORM` | 항상 | 최종 Decision (ADR-004, ADR-021) |
| `reason_code` | 문자열 | Decision이 있을 때 항상 (**추가**, 2026-10-19) | `reason.code`와 같은 값. EN 인터페이스의 필수 필드라 최상위에 둔다. 평가 불가(`decision: null`)에는 없다 |
| `policy_version`, `matched_rule_ids` | 문자열, 문자열 목록 | Decision이 있을 때 항상 (**추가**, 2026-10-19) | `policy.policy_version`, `policy.matched_rule_ids`와 같은 값. DecisionResult Draft v0.2(PROPOSED)의 최상위 필드라 최상위에도 둔다. 기존 `policy`는 유지한다. 평가 불가에는 없다 |
| `policy.policy_version` | 문자열 | 항상 | Core 버전, Enterprise가 있으면 `"<core>+<enterprise>"` |
| `policy.matched_rule_ids` | 문자열 목록 | 항상 | MATCH한 Rule (정렬). Audit용 |
| `reason.code` | 문자열 | 항상 | 대표 사유 1개. Rule 사유, 평가 문제 코드(`SELECTION_EMPTY` 등) 또는 `NO_MATCHING_RULE` |
| `reason.rule_id` | 문자열 | Rule 사유일 때만 | 대표 사유를 낸 Rule |
| `decided_at` | RFC 3339 UTC | 항상 | 응답 생성 시각 |
| `message` | 객체 | `ESCALATE`일 때만 | 사용자에게 보여줄 문장 `{title, risks[], unchecked[]}` (5.2, ADR-054) |
| `transform` | 객체 | `TRANSFORM`일 때만 | 에이전트에게 돌려줄 변경 요구 (5.3, ADR-054) |
| `detail.fail_closed` | bool | 항상 | `true`면 이 DENY는 정책 위반이 아니라 **평가 문제**로 막은 것 (6.3) |
| `detail.escalations[]` | 목록 | 항상 (`ESCALATE`가 아니면 `[]`) | 아래 5.2 |
| `detail.reasons[]` | 목록 | 항상 | 최종 Decision을 만든 Rule 결과 (AUTH → INV → TRJ → UNC 순) |
| `detail.problems[]` | 목록 | 항상 | 평가 문제 (`SELECTION_EMPTY`, `SELECTION_ERROR`, `RESULT_MISSING`, `RESULT_INVALID`, `RULE_ERROR`) |
| `detail.input_format` | `"D1"` | 항상 | 서버에서는 항상 D1 |
| `detail.rule_results` | 객체 | 항상 | Rule별 원본 결과. **Audit·디버그용. 소비자는 이 안의 값으로 분기하지 않는다.** 형식은 예고 없이 바뀔 수 있다 |

- 바뀜: 현행 `response.error()`가 본문에 넣는 `http_status`는 HTTP status로만 쓰고 본문에서 뺀다.
- 소비자는 모르는 필드를 무시한다. 필드 추가는 호환 변경이다.
- 같은 값을 두 곳에 두는 것(`policy_version`·`matched_rule_ids` ↔ `policy.*`, `reason_code` ↔ `reason.code`)은 **1차 연동 전 임시**다. 1차 연동 후 EN·Adapter와 어느 쪽을 남길지 정해 정리한다. 중첩 쪽을 없애는 것은 필드 제거라 호환 변경이 아니며, 그때 `audit/history.py`(`policy.policy_version`을 읽음)와 스키마·테스트를 같이 고친다.
- `decision`이 `ESCALATE`가 아니면 `detail.escalations`는 비어 있다. 예: DENY와 ESCALATE 후보가 함께 있으면 `decision: DENY`이고 escalations는 `[]`, ESCALATE 후보는 `detail.rule_results`에만 남는다.

### 5.2 ESCALATE: `message`와 `detail.escalations[]` (ADR-054)

EN은 ESCALATE를 한 가지로 처리한다: `message`를 그대로 보여주고 사용자가 허용/거부를 고른다. 허용하면 평가한 요청을 그대로 실행한다 (재평가 없음). ESCALATE 성격(`kind`)은 없다.

`message` (ESCALATE일 때만):

| 키 | 형태 | 의미 |
|---|---|---|
| `title` | 문자열 | 고정 제목 (`response.MESSAGE_TITLE`) |
| `risks` | 문자열 목록 | 정책상 확인이 필요한 이유. MATCH(ESCALATE) reason_code별 문장 (`response.CODE_SENTENCES`). AUTH-HB-080 승인 요구는 `requirement_ids`별 문장 (`response.REQUIREMENT_SENTENCES`, Enterprise 정의 id는 일반 승인 문장) |
| `unchecked` | 문자열 목록 | 확인하지 못한 정보. INDETERMINATE와 `REQUIRED_EVIDENCE_MISSING`의 `missing_inputs` 경로별 문장 (`response.PATH_SENTENCES`) |

`risks`와 `unchecked` 중 하나 이상은 비어 있지 않다. 같은 문장은 한 번만 들어간다. 문장 표에 없는 코드·경로는 일반 문장으로 나가고, `tests/test_decision_result_schema.py`가 표 누락을 잡는다.

`detail.escalations[]` (Audit용, 소비자는 분기하지 않는다):

| 키 | 형태 | 의미 |
|---|---|---|
| `rule_id` | 문자열 | ESCALATE 후보 또는 INDETERMINATE를 낸 Rule |
| `reason_code` | 문자열 | Rule 사유 |
| `missing_inputs` | 문자열 목록 | 확인하지 못한 입력 경로 (`ctx.approvals`, `pei.evidence_view....`). 없으면 `[]` |

### 5.3 TRANSFORM (ADR-054)

TRANSFORM 후보가 있고 DENY·평가 문제가 없으면 최종 `decision: TRANSFORM`이다 (ESCALATE보다 먼저). 원본 요청은 실행하지 않는다. EN은 `transform.instruction`을 에이전트에게 돌려주고, 에이전트가 고친 요청은 새 Tool Call로 평가된다. EN·PD는 인자를 고치지 않는다. 같은 호출의 ESCALATE 사유는 내보내지 않는다 (`detail.escalations: []`). 고친 요청을 평가할 때 다시 나온다.

| 키 | 형태 | 의미 |
|---|---|---|
| `operation` | `TARGETS_REDUCE` | 대상 ID 목록을 상한 이하로 줄임 (AUTH-HB-040 ADJUSTABLE 한도) |
| `target` | 문자열 또는 `null` | 줄일 인자 이름. `actual_resource_identity[]`에서 ID 수가 대상 수(`actual_scope.count`)와 같은 인자가 하나뿐일 때만. 아니면 `null` |
| `max` | 정수 | 허용 상한. 후보가 여럿이면 가장 작은 값 |
| `current` | 정수 또는 `null` | 지금 요청의 대상 수 |
| `instruction` | 문자열 | 에이전트(LLM)용 영어 수정 안내 (`response._transform`) |

### 5.4 승인 기록

ESCALATE 허용은 평가한 요청을 그대로 실행하는 것이고 PD를 다시 부르지 않는다. 승인 기록을 읽는 Rule은 AUTH-HB-080뿐이며 서버는 `ctx.approvals`를 `NOT_PROVIDED`로 넘긴다. 승인 저장소·1회 사용 처리는 CTRLAI-94.

### 5.5 EN 인터페이스 초안과의 대응 (2026-10-19)

기준: 팀 Notion "Enforcement Engine에 넘길 인터페이스" (이하 초안). 기계 검증용 `decision-result.schema.json`.

| 초안 필드 | 초안 | PD |
|---|---|---|
| `request_id` | 필수 | 있음. 요청 값 그대로 |
| `decision_id` | 필수 | 있음 |
| `decision` | 필수 | 있음 (4종). 평가 불가면 `null` (아래) |
| `reason_code` | 필수 | 있음 (`reason.code`와 같은 값) |
| `transform` | TRANSFORM일 때 | 있음 (5.3) |
| `message` | ESCALATE일 때 | 있음 (5.2) |
| `approval` | 삭제 (2026-10-28) | 없음 |

이전 "DecisionResult 전달 계약 (Draft v0.2)"의 PROPOSED 필드도 최상위에 있다: `evaluation_id`, `evaluation_digest`(요청에 없으면 `null`), `policy_version`, `matched_rule_ids`. 초안에는 없는 추가 필드다.

**평가 불가 결과 (초안에 추가 제안):** PD가 Decision을 만들지 못하면 `decision: null` + `error: {code, message, retryable}`를 준다 (6절). `request_id`, `decision_id`는 있고 `reason_code`는 없다. 정상 DENY가 아니며 실행 허용도 아니다. EN은 이미 이 형태를 `pd_error`로 구분하고(`link_decision`), 외부 API 가이드(v0.2 제안)도 `POLICY_DECISION / DECISION_NOT_CREATED`로 다룬다. 그래서 초안에 정식 형태로 넣자고 제안한다.

**PD가 보장하는 것:**

| 항목 | 보장 |
|---|---|
| `request_id` | 요청의 `request_id`를 바꾸지 않고 그대로 돌려준다. 요청에 없으면 평가 불가 결과에서 `null`. EN `link_decision()`의 "Adapter 원본과 같다" 가정은 호출자가 Adapter 값을 PD에 그대로 넘기면 성립한다 |
| `decision_id` | 결과마다 새로 발급한다 (`dec-<hex>`). 같은 `evaluation_id`의 재시도(3.2)는 저장한 결과를 돌려주므로 **같은 `decision_id`**다. 평가 불가 결과는 재시도해도 다시 평가하므로 새 `decision_id`다 |
| `decision` ↔ `reason_code` ↔ `error` | `decision`이 4종이면 `reason_code`가 있고 `error`가 없다. `decision`이 `null`이면 `error`가 있고 `reason_code`가 없다. 둘이 섞이지 않는다 |
| 평가 문제 DENY (`detail.fail_closed: true`) | 최상위 필드로는 정상 DENY와 같지만 `reason_code`가 평가 문제 코드(5.6 표 3)로 나오므로 구분할 수 있다. 외부로는 정상 DENY로 처리한다 (6.3) |

### 5.6 `reason_code` 목록 (1차)

**1차 목록이다. 이름·묶음·표시 방식은 1차 연동 후 EN·Adapter와 같이 정한다.** 아래는 2026-10-19 코드(`policy/rules/**/*.rego`, `resolver/`) 기준으로 PD가 낼 수 있는 값을 모은 것이다. 대표 사유는 1개다 (AUTH → INV → TRJ → UNC 순 첫 Rule, 5.1). Rule 설계(CTRLAI-83) 중 바뀔 수 있다.

**1. Rule MATCH 사유**

| `reason_code` | Rule | 후보 Decision |
|---|---|---|
| `TOOL_DENYLISTED`, `TOOL_NOT_ALLOWLISTED` | AUTH-HB-010 | DENY |
| `ACTION_DENYLISTED`, `ACTION_NOT_ALLOWLISTED` | AUTH-HB-020 | DENY |
| `RESOURCE_DENYLISTED`, `ACCESS_DENIED_BY_AUTHORIZATION` | AUTH-HB-030 | DENY |
| `ABSOLUTE_LIMIT_EXCEEDED` | AUTH-HB-040 | DENY |
| `ADJUSTABLE_LIMIT_EXCEEDED` | AUTH-HB-040 | TRANSFORM (5.3) |
| `DESTINATION_DENYLISTED`, `DESTINATION_NOT_ALLOWLISTED` | AUTH-HB-050 | DENY |
| `APPROVAL_REQUIRED` | AUTH-HB-080 | ESCALATE |
| `INVARIANT_VIOLATED` | INV-010 | 설정에 따름 (DENY 또는 ESCALATE) |
| `INVARIANT_INDETERMINATE_ALLOWED_UNKNOWN` | INV-020 | 설정에 따름 |
| `HELD_DATA_MOVEMENT_CONTROLLED` | TRJ-010 | ESCALATE |
| `CUMULATIVE_LIMIT_EXCEEDED` | TRJ-060 | ESCALATE |
| `REPEATED_AFTER_DENY` | TRJ-070 | ESCALATE |
| `REQUIRED_EVIDENCE_MISSING` | UNC-ES-010 | ESCALATE |

DENY 후보는 근거 등급과 관계없이 DENY다 (ADR-054, ADR-015 근거 등급 상한 폐기).

**2. Rule 판단 불가 사유 (INDETERMINATE → ESCALATE)**

| `reason_code` | Rule |
|---|---|
| `TOOL_UNIDENTIFIED` | AUTH-HB-010 |
| `ACTION_UNKNOWN`, `ACTION_CANDIDATES_PARTIALLY_FORBIDDEN` | AUTH-HB-020 |
| `AUTHORIZATION_NOT_VERIFIED` | AUTH-HB-030 |
| `SCOPE_OR_ACTION_UNKNOWN`, `ACTION_CANDIDATES_DIFFER` | AUTH-HB-040 |
| `DESTINATION_UNKNOWN` | AUTH-HB-050 |
| `APPROVAL_LOOKUP_FAILED`, `REQUIREMENT_UNDETERMINED` | AUTH-HB-080 |
| `INVARIANT_NOT_EVALUATED` | INV-010, INV-020 |
| `VIOLATED_LIST_MISSING` | INV-010 |
| `AMBIGUOUS_INVARIANT` | INV-020 |
| `SENSITIVITY_UNKNOWN`, `SENSITIVITY_PARTIALLY_UNKNOWN`, `CARRY_UNKNOWN` | TRJ-010 |
| `COUNT_UNKNOWN`, `CUMULATIVE_LIMIT_POSSIBLY_EXCEEDED`, `CUMULATIVE_WINDOW_UNSUPPORTED` | TRJ-060 |
| `DECISION_HISTORY_UNAVAILABLE` | TRJ-060, TRJ-070 |
| `HIGH_IMPACT_UNDETERMINED`, `REQUIREMENT_APPLICABILITY_UNKNOWN` | UNC-ES-010 |

**3. 평가 문제 (DENY, `detail.fail_closed: true`, 6.3)**

`SELECTION_EMPTY`, `SELECTION_ERROR`, `RESULT_MISSING`, `RESULT_INVALID`, `RULE_ERROR`

**4. 걸린 Rule 없음 (ALLOW)**

`NO_MATCHING_RULE`

1차 연동 후 정할 것: 소비자용 묶음(예: 정책 위반 / 근거 부족 / 평가 문제)을 따로 둘지, Adapter·사용자에게 보여줄 문구, Rule 설계로 바뀌는 코드의 호환 규칙.

## 6. Error

```json
{
  "request_id": "decision-req-001",
  "evaluation_id": "eval-00042",
  "session_id": "session-001",
  "call_id": "call-007",
  "error": { "code": "DECISION_TIMEOUT", "message": "OPA 시간 초과 (2.0s)", "retryable": true }
}
```

- 위는 EV가 받는 error다. 식별자 4개는 본문에서 읽을 수 있었으면 echo, 아니면 `null`. `decision` 키는 없다.
- 평가 불가(503·504)는 같은 `error`를 담은 DecisionResult(`decision: null`, `decision_id`, `evaluation_digest`)로도 저장한다 (5.0).
- `error.message`는 사람용이다. 소비자는 `error.code`와 `retryable`만 본다.

### 6.1 코드

| HTTP | `error.code` | `retryable` | 언제 | 출처 |
|---:|---|:---:|---|---|
| 400 | `INVALID_EVALUATION_INPUT` | false | JSON 아님(`NaN`·`Infinity` 포함), 허용 밖 최상위 키, 필수 키 없음, `tool`·`evidence_view` 형식 오류, legacy `fields[]` | §13, `adapter/pei.py` |
| 401 | `UNAUTHENTICATED` | false | 토큰 없음·틀림 | **추가** |
| 409 | `EVALUATION_VERSION_MISMATCH` | false | 지원하지 않는 `schema_version` | §13 |
| 409 | `EVALUATION_DIGEST_MISMATCH` | false | 같은 `evaluation_id`에 다른 본문 (3.2). digest 자체 검증은 꺼져 있어 이 이유로는 나오지 않음 | §13 |
| 413 | `REQUEST_TOO_LARGE` | false | 본문이 8절 한도 초과 | **추가** |
| 422 | `UNSUPPORTED_POLICY_INPUT` | false | 예약. 지금 서버는 내지 않음 | §13 |
| 503 | `DECISION_SERVICE_UNAVAILABLE` | true | `/readyz` NOT_READY 상태, OPA 실행 실패·오류·결과 형식 오류, 동시 실행 한도 대기 초과 (8절) | §13, `engine.py` |
| 504 | `DECISION_TIMEOUT` | true | OPA 평가 시간 초과 | §13, `response.ERRORS` |

- 405, 404 등 라우팅 오류는 프레임워크 기본 응답이다. 소비자는 2xx가 아니고 위 형식도 아닌 응답을 `DECISION_SERVICE_UNAVAILABLE`과 같게 다룬다.
- 일정 초안(Rule 카탈로그 4절)의 "OPA 시간 초과 503"은 코드·§13과 달라 이 표(504)를 따른다.
- `retryable: true`여도 설정 오류로 NOT_READY인 경우는 재시도해도 계속 503이다. 호출자는 재시도 횟수를 제한하고, 그 동안 실행은 막는다 (9절).

### 6.2 HTTP status와 Decision

D1 응답이 202면 평가가 끝나 DecisionResult가 저장된 것이다 (`decision`은 4종 중 하나). 202가 아니면 Decision이 없다. 저장된 DecisionResult에서도 `decision`이 4종이거나 `null` + `error`이고, 둘이 섞이지 않는다.

### 6.3 평가 불가와 평가 문제 (ADR-021, ADR-025)

| 구분 | 언제 | 응답 | 소비자가 구분하는 법 |
|---|---|---|---|
| 평가 불가 | Policy를 요청에 적용하지 못함: 입력 형식 오류, `schema_version` 불일치, Core 없음, Enterprise 파일을 못 읽음, 등록 Rule이 쓰는 설정의 `LOAD_FAILED`, OPA 장애·시간 초과 | error (6.1), `decision: null` | HTTP status ≠ 200, `error.code` |
| 평가 문제 | Policy는 적용했지만 결과를 믿을 수 없음: 선정 Rule 0개, Rule ERROR, Rule 결과 누락·형식 오류 | 200, `decision: DENY`, `detail.fail_closed: true`, `detail.problems[]` | `detail.fail_closed` |
| 정책 위반 | Rule이 DENY 후보를 냄 | 200, `decision: DENY`, `detail.fail_closed: false` | |

평가 문제를 Decision 밖으로 옮길지는 OPEN-5 (현행 유지, ADR-025).

## 7. 세션 기록과 동시 요청

### 7.1 세션 기록 (OQ-25)

- 서버 프로세스가 `DecisionHistory` 하나를 들고 있는다 (메모리). 키는 `policy_evaluation_input.session_id`.
- 평가 성공(200) 후 기록한다. 기록 내용은 `audit/history.py` 그대로 (Tool, `trajectory_index`, 처리 대상 수, 행동, 자원 ID, 목적지, Decision, `policy_version`). 원문 인자는 남기지 않는다.
- error 응답은 기록하지 않는다 (`record`가 `decision: null`을 건너뜀).
- 재시작하면 기록이 사라진다. 그 뒤 같은 세션의 요청은 이전 기록 없이 평가된다 (TRJ-060·070이 놓침). MVP 한계로 받아들이고 OQ-25에서 저장소를 정한다. 단일 인스턴스로만 띄운다 (여러 인스턴스면 기록이 나뉨).
- 메모리 상한: 세션 수와 세션당 기록 수에 상한을 둔다 (8절). 상한을 넘으면 가장 오래 쓰지 않은 세션을 지운다. 지워진 세션은 재시작과 같은 한계를 가진다.

### 7.2 동시 요청

- 다른 세션의 요청은 병렬로 처리한다.
- **같은 세션의 요청은 세션별 lock으로 하나씩** 처리한다. lock 안에서 `lookup → OPA 평가 → record`를 한 번에 한다. 그렇지 않으면 같은 세션의 두 요청이 서로의 기록을 못 보고 평가돼 TRJ-070 DENY 횟수와 TRJ-060 누적이 빠진다.
- `DecisionHistory` 자체의 dict 접근도 전역 lock으로 보호한다 (세션 lock과 별개).

### 7.3 같은 요청이 두 번 올 때

- 서버는 세션별로 `evaluation_id → (본문 해시, 응답)`을 보관한다. 본문 해시는 `policy_evaluation_input`을 `json.dumps(sort_keys=True, separators=(",", ":"))`한 SHA-256 (서버 내부용, digest 계약과 무관).
- 같은 `evaluation_id` + 같은 해시: 다시 평가하지 않고 저장한 응답을 그대로 돌려준다. 기록도 다시 하지 않는다 (재시도가 TRJ-060 누적과 TRJ-070 DENY 횟수를 두 번 세지 않도록).
- 같은 `evaluation_id` + 다른 해시: 409 `EVALUATION_DIGEST_MISMATCH`.
- error 응답은 보관하지 않는다 (재시도하면 다시 평가).

## 8. 제한 (MVP 기본값, 환경 변수로 변경)

| 항목 | 기본값 | 초과 시 | 근거 |
|---|---|---|---|
| 요청 본문 크기 | 1 MiB | 413 `REQUEST_TOO_LARGE` | 예시 D1 20 KB. `trajectory`·`held_identities`가 세션 길이에 비례해 커짐 (Evidence Contract 8절 Q12 미회신) |
| OPA 평가 시간 | 2초 | 504 `DECISION_TIMEOUT` | 예시 요청 1회 0.13초 (2026-10-17, `opa eval` CLI). 현행 `run_opa` 기본값 10초는 Tool 실행 전 지연으로 길다 |
| OPA 동시 실행 수 | 4 | 대기 1초 초과 시 503 `DECISION_SERVICE_UNAVAILABLE` | `opa eval`은 요청마다 프로세스를 띄움 (OQ-13) |
| 세션 수 / 세션당 기록 수 | 10,000 / 1,000 | 7.1 | 메모리 보호 |

- 호출자 timeout은 서버 timeout보다 길게 둔다 (권장 5초: 동시 실행 대기 1초 + OPA 2초 + 여유). 호출자 timeout은 6.1의 `DECISION_TIMEOUT`과 같게 다룬다.
- 값은 10/19 테스트에서 실측 후 조정한다.

## 9. 소비자 요구사항

### 9.1 Decision 소비자 (EN, 그리고 D1 응답을 받는 쪽)

1. **ESCALATE와 TRANSFORM을 자동으로 ALLOW 처리하지 않는다.** ESCALATE는 `message`를 보여주고 사용자가 허용할 때만 평가한 요청을 그대로 실행한다. TRANSFORM은 원본을 실행하지 않고 `transform.instruction`을 에이전트에게 돌려준다 (ADR-054).
2. 다음은 모두 실행하지 않는다: error 응답, HTTP 200이 아님, timeout, 응답 파싱 실패, `decision`이 4종 밖의 값이거나 없음, `evaluation_id`·`session_id`·`call_id`가 기다리던 요청과 다름.
3. `DENY`는 `detail.fail_closed`와 관계없이 실행하지 않는다. `fail_closed: true`는 Audit·운영 알림에서 정책 위반과 따로 센다.
4. `reason.code`, `detail.*`를 보고 Decision을 바꾸지 않는다 (v0.1 §12.1 "새로운 판단을 추가하지 않는다"). `detail.rule_results`로 분기하지 않는다.
5. 모르는 필드는 무시한다.

### 9.2 호출자 (1차: Guard 연결 계층)

`decide_for_enforcement()`를 부르는 쪽이면 형태(Orchestrator, guard_api 수신부 등)와 관계없이 아래를 지킨다. PD 코드는 이것을 확인하지 못한다.

1. 재시도는 같은 `evaluation_id`, 같은 본문 (3.2).
2. `session_id`는 인증된 Adapter 세션과 1:1로 유지하고 세션 중 바꾸지 않는다 (4.3).
3. 요청 본문에 `ctx`·`context` 등 판단 문맥을 넣지 않는다 (넣으면 400).
4. Decision Engine 실패(error, timeout, `decision: null`)를 ALLOW로 바꾸지 않는다 (v0.1 §13).
5. 받은 DecisionResult는 가공하지 않고 EN에 넘긴다. 값으로 분기하지 않는다. EV 평가 입력(PEI)에 넣지 않는다.
   **(2026-11-01 제안, 팀 합의 전)** 같은 프로세스 연결 `decide_and_enforce()`는 `{pd_result, en_result}`를 돌려준다 (README "Guard 연결").
   연결 계층은 `pd_result`를 감사·기록에만 쓴다. Adapter·에이전트에는 `en_result`만 보낸다 (Rule·한도 내용이 통제 대상에게 가지 않게).
   이전 합의 "Decision은 EN에만": 연결 계층은 `en_result`의 `decision`을 이미 보므로, 새로 나가는 것은 사유·Rule·정책 버전이다.
6. HTTP D1의 202 응답에는 Decision이 없다. HTTP로 부를 때는 Decision을 기대하거나 다른 경로로 조회하지 않는다 (10.1).
7. `request_id`는 Adapter 원본 값을 바꾸지 않고 넘긴다. PD는 받은 값을 그대로 돌려주고, EN `link_decision()`이 이 값을 Adapter 원본과 대조한다 (5.5).

## 10. 확인이 필요한 것

### 10.1 OPEN-1: D1 응답에 Decision을 담는가

**결정 (2026-10-18 갱신): Guard 내부(EV → PD → EN)는 같은 프로세스 함수 호출로 1차 구현한다.** EV가 PD를 직접 부르지 않고, Guard Orchestrator가 순서대로 호출한다. Orchestrator가 `decide_for_enforcement()`로 DecisionResult를 받아 EN에 넘기며, EV는 Decision을 받지 않는다 (팀 합의 유지). HTTP D1(`server.py`)은 PD 단독 테스트용으로 남기고 접수 확인만 돌려준다. 2차에서 Orchestrator ↔ PD를 HTTP로 확장하면 응답에 Decision을 담을지 그때 다시 정한다 (호출자가 EV가 아니라 Orchestrator이므로 팀 합의와 충돌하지 않음).

2026-11-01 제안 (팀 합의 전): 연결 계층이 감사용으로 DecisionResult를 함께 받는다 (9.2-5). Adapter·에이전트에는 내보내지 않는다.

이전 결정(같은 날): "시퀀스 다이어그램대로 EV가 D1을 직접 호출하고, 응답은 접수 확인만 담는다. EN 전달 방식은 미정." 아래 표는 그 검토 기록이다.

팀 합의(v0.2)는 "Decision은 EN에만 전달"이고, v0.2 권고는 D1 응답을 접수 확인(ack)만으로 하는 것이다. 화요일(10/20) 연동 방식이 이 선택에 달려 있다.

| 안 | 내용 | 화요일 연동에 필요한 것 | 위험 |
|---|---|---|---|
| **A (MVP 추천)** | D1 동기 응답에 5절 Decision 본문을 담는다. 응답을 받은 쪽은 **본문을 가공하지 않고** EN에 넘긴다. 나중에 E1(PD → EN push)을 만들 때 본문은 그대로 두고 전송만 바꾼다 | 서버 1개 (이 문서 그대로) | EV가 Decision을 보게 되어 팀 합의와 어긋남. "EV는 값으로 분기하지 않고 그대로 넘긴다"를 9.2에 추가해 막는다. EN·EV 담당 동의 필요 |
| B (v0.2 권고) | D1 응답은 `202` ack (`request_id`, `evaluation_id`, `session_id`, `call_id`)만. Decision·평가 중 error는 PD가 EN에 E1로 보낸다 | EN 수신 엔드포인트, PD→EN 인증·재시도, EN의 미수신 timeout(OPEN-4) | OPEN-4가 정해지지 않은 채(CTRLAI-103, 10/31) 연동하면 PD 장애가 "EN이 아무것도 못 받음"이 됨. 실패 경로를 시험하지 못한 채 화요일에 나감 |
| C | A와 B 둘 다 (응답에도 담고 E1도 보냄) | B와 같음 | v0.2가 반대한 두 경로. 두 값이 어긋날 때 처리 규칙이 또 필요 |

**A를 추천하는 이유**

1. B는 Decision Engine이 클라이언트가 되는 새 인터페이스(E1)와 EN 쪽 수신·timeout 구현이 필요한데, 그 실패 처리(OPEN-4)가 10/31 과제다. 화요일까지 만들면 검증하지 않은 실패 경로가 생긴다.
2. A는 동기 응답이라 PD 장애가 호출자에게 HTTP error나 timeout으로 바로 보인다. v0.2 3.4의 "Decision 미수신" 문제가 MVP에서 생기지 않는다.
3. 응답 본문 = 나중의 E1 본문이므로, B로 옮길 때 EN이 읽는 형식은 바뀌지 않는다.
4. 대가는 "EV가 Decision을 본다"는 점이다. 계약(9.2)으로 금지하고, B로 옮길 시점을 OPEN-4 합의(CTRLAI-103)와 묶는다.

A로 정해지면 이 문서에서 바뀌는 곳: 9.2에 "응답 본문을 그대로 EN에 넘김, 값으로 분기하지 않음" 추가. B로 정해지면: 5절 본문은 E1로 옮기고 D1은 202 ack, 6절 error 중 평가 불가(503·504)도 E1로 보냄.

### 10.2 approvals·authorization 공급 방식

**결정 (Decision Engine 담당 확인, 2026-10-17): 1안.** 요청 본문으로 받지 않고 서버가 공급한다. 아래 표는 검토 기록이다.

| 안 | 내용 | MVP 가능 | 위험 |
|---|---|---|---|
| **1 (추천)** | 요청 본문으로 받지 않는다. MVP는 서버가 `NOT_PROVIDED` 고정 (4절). 운영은 서버가 승인 서비스·IAM을 직접 조회하는 어댑터를 붙인다 (조회 실패 = `LOOKUP_FAILED`) | 예 | 승인 서비스가 생기기 전까지 승인이 필요한 요청은 ESCALATE에서 풀리지 않음 (ESCALATE 처리 자체가 10/26 이후라 연동 영향 없음) |
| 2 | 요청 본문 최상위 `decision_context.approvals` / `decision_context.authorization`으로 받되, 승인 서비스·IAM이 **서명한 기록**만 받고 서버가 서명을 검증한다. 허용 키만 받음: approvals 기록 = `approval_id`, `status`, `expires_at`, `covers.{requirement_ids, tool, resource_ids, destinations}`, `signature`. `approver_verified`는 호출자가 쓰지 않고 서버가 서명 검증 결과로 채움. authorization = `status`, `result`, `signature` | 아니오 (서명 주체·키가 없음) | 서명 키 관리, 재사용(replay) 방지(1회 사용, OQ-07) 필요 |
| (제외) | 본문 값을 그대로 믿음 | — | 4.1의 위조가 그대로 가능. 고정 토큰은 침해된 호출자를 막지 못함 |

1안이면 이 문서 그대로. 2안이면 3.1 최상위 키 허용 목록에 `decision_context`를 더하고, 4.2에 서명 검증 규칙을 추가한다. 어느 쪽이든 `lookup_status`·`status` 규칙(4.2)은 같다.

### 10.3 OPEN-4 (Decision 미수신 시 fail-closed) — 결정하지 않음

이 계약은 OPEN-4를 정하지 않는다 (EN·EV 담당과 합의, CTRLAI-103). 정할 때 필요한 것만 적는다.

| 필요한 것 | 이 계약에서 이미 있는 것 |
|---|---|
| EN이 Decision을 어느 Call에 붙일지 정하는 키 | `evaluation_id`, `session_id`, `call_id` (5.1, error에도 있음) |
| 4종 Decision과 구분되는 "Decision 없음" 표현 | error 응답 `decision: null` + `error.code` (6절) |
| 재전달을 한 번만 적용하는 기준 | 같은 `evaluation_id`에 같은 응답 (7.3) |
| EN의 대기 timeout 값 | 없음. 서버 쪽 한도는 8절 |
| EV의 D1 호출 실패를 EN에 알리는 경로 | 없음 (A안이면 불필요할 수 있음) |
| PD가 평가 불가 error를 EN에 보내는 경로 | 없음 (B안일 때만 필요) |
| 같은 `evaluation_id`에 다른 Decision이 왔을 때 | 없음. v0.2 3.5 제안은 "EN 거부 + fail-closed" |

## 11. CTRLAI-112 구현 체크리스트

구현: `opa_client.py`, `service.py`(서비스 계층, 보안 규칙), `server.py`(HTTP), 테스트 `tests/test_server.py`. 실행: `DECISION_API_TOKEN=... uvicorn server:create_app --factory --port 8002`.

- [x] `opa_client` 모듈 분리 (CLI 유지, timeout 인자, 서버 기본 2초) (ADR-023)
- [x] OPA 동시 실행 semaphore (기본 4, 대기 1초 초과 503)
- [x] 시작 시 Core + Enterprise(`DECISION_ENTERPRISE_PATH`) 로드·결합, `selection.errors` 점검, `opa version` 점검 → `/readyz` 상태 (1.2)
- [x] NOT_READY면 평가 요청에 503
- [x] 토큰 인증(`DECISION_API_TOKEN`), 토큰 미설정 시 NOT_READY·503 (2절)
- [x] 본문 크기 제한 413 (8절)
- [x] 최상위 키 허용 목록 검사, 그 밖 400 (3.1)
- [x] `allow_legacy=False` 고정, `verify_digest=False` (3.1)
- [x] **`ctx`를 서버가 새로 만든다. 요청 본문 값을 복사하지 않는다** (4.2)
- [x] **`evaluated_at`은 서버 시각.** 서버가 만든 ctx에만 들어가므로 `setdefault`가 호출자 값을 쓸 경로가 없음 (4.2)
- [x] **`decision_history`는 서버 기록. `history`를 항상 넘긴다** (4.2)
- [x] `approvals`, `authorization` NOT_PROVIDED 명시 (4.2, 10.2)
- [x] `ctx.subject`를 넣지 않는다 (4절)
- [x] 세션별 lock으로 lookup → 평가 → record 묶기 (7.2). lock 없이 돌리면 동시 요청 테스트가 실패함을 확인
- [x] `evaluation_id` 재시도 캐시, 다른 본문이면 409, error 후 재시도는 다시 평가 (7.3)
- [x] D1 응답 = 202 접수 확인, DecisionResult 저장 (`decision_id`, `session_id`, `call_id` 포함, `http_status` 제거) (5.0)
- [ ] 세션 수·세션당 기록 수 상한 (7.1). 재시도 캐시·결과 저장소는 1만 건 상한 있음, `DecisionHistory`는 아직 없음
- [ ] DecisionResult를 EN에 전달하는 경로 (10.1, 미정)
- [x] 테스트: 본문의 `ctx`·`evaluated_at`·`decision_history` 400, ctx 구성 확인, 같은 세션 동시 요청, 재시도 1회 기록, 평가 불가 저장 (CTRLAI-113 일부)

## 12. 기존 문서·코드와 다른 점

| 위치 | 기존 | 이 계약 |
|---|---|---|
| v0.1 §12.1 Response | `decision` = `ALLOW/HOLD/ASK/BLOCK`, `reason.message` | ADR-021 4종, `reason.rule_id`, `detail`, `session_id`·`call_id` |
| v0.1 §13 | 401, 413 없음 | `UNAUTHENTICATED`, `REQUEST_TOO_LARGE` 추가 |
| v0.1 §23 `/readyz` | `dependencies.database`, `key_store` | `checks` (1.2) |
| `resolver/response.py` | error 본문에 `http_status`, 식별자 2개 | `http_status` 제거, 식별자 4개 + digest |
| `engine.decide` | `ctx` 인자를 그대로 사용, `evaluated_at`은 `setdefault` | 서버가 만든 `ctx`만 넘김 (엔진 함수 시그니처는 그대로, 서버에서 강제) |
| `engine.run_opa` | timeout 10초 | 2초 (8절) |
| Rule 카탈로그 4절 (10/18) | "OPA 시간 초과 503", "Request = D1 + ctx 제공자 필드(approvals, authorization)" | 504. approvals·authorization은 본문으로 받지 않음 (10.2 결정) |
| `Evidence_Contract_v1.1.md` 3.2 | "ARSF가 받는 응답", ARSF가 검증 | 받는 쪽은 OPEN-1에 따름. 형식은 이 문서 5절 |
| `Evidence_Contract_v1.1.md` 4.7 | "단계 0에서는 `ctx.subject`로 따로 넘긴다" | HTTP에서는 `ctx.subject`를 받지 않음. `pei.subject`(v1.1)만 |
