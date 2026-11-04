# Decision Engine 1차 테스트 및 데모 결과 (함수 호출 기준)

Jira CTRLAI-113. 실행 2026-11-04, main `033fcb6` + `tests/test_profiles.py::test_expected_decisions_via_service`.
OPA 1.21.2, Python 3.13.7. PD 전체 시험 610 통과, 27 건너뜀, 실패 0.

호출 경로는 Guard 1차 구조인 PD→EN 직접 연결이다 (Orchestrator 없음, CTRLAI-105).
`DecisionService.decide_and_enforce(body)` 한 번으로 PD 판단 → EN `build_adapter_result()` → `{pd_result, en_result}`.

## 1. 완료 기준 대응

| 완료 기준 | 결과 | 근거 |
|---|---|---|
| 기대 결과표가 함수 호출로도 같은 Decision (테스트로 고정) | 통과. 표는 64칸에서 76칸(프로필 4 × 호출 19)으로 늘었다 | `test_profiles.py::test_expected_decisions_via_service` |
| 오류 유형별 테스트 통과 | 통과 | 2절 |
| 데모 시나리오 실행 결과(호출별 Decision) 기록 | 이 문서 3절 | 3절 실행 방법 |

세션 기록이 호출 사이에 이어지는지도 같은 시험으로 확인한다. 76칸을 `engine.decide()`(시험이 기록을 직접 넘김)와
`decide_for_enforcement()`(서비스가 session_id로 기록을 이어 감)로 각각 내고 같은 표와 비교한다.
기록에 기대는 Rule(TRJ-060·070)의 세션 단위 동작은 `test_engine.py`의 `test_trj_060_*`·`test_trj_070_*`가 따로 본다.

## 2. 오류 유형별 테스트

| 유형 | 결과 | 시험 |
|---|---|---|
| 정상 | 네 Decision 모두 EN 응답 생성, ID 보존 | `test_enforce.py::test_real_four_decisions_keep_trace_ids` |
| 입력 오류 | Decision 없음, 400/409 오류 (`INVALID_EVALUATION_INPUT`, `EVALUATION_*_MISMATCH`) | `test_engine.py::test_invalid_d1_input_is_error_not_decision`, `test_input_validation.py` |
| 평가 불가 | Decision 없음, 503 재시도 가능 (`DECISION_SERVICE_UNAVAILABLE`). DENY로 바꾸지 않음 | `test_engine.py::test_opa_failure_is_error_not_deny`, `test_enforce.py::test_real_opa_failure_is_retryable` |
| 평가 문제 | DENY + `fail_closed=true` (선정 Rule 없음, 결과 누락, Rule ERROR, 잘못된 결과) | `test_engine.py::test_evaluation_problems_fail_closed`, `test_rule_result_missing_is_fail_closed_deny` |
| ESCALATE 응답 형식 | `directive: REQUEST_USER_DECISION` + `message {title, risks[], unchecked[]}`. ALLOW로 바뀌지 않음 | `test_escalate_not_allow.py`, `test_decision_result_schema.py` |
| 시간 초과 | Decision 없음, 504 재시도 가능 (`DECISION_TIMEOUT`) | `test_engine.py::test_opa_failure_is_error_not_deny`, `test_enforce.py::test_pd_error_keeps_code_and_retryable` |

PD 판단 실패는 EN 정상 응답을 만들지 않고 `DecisionUnavailable`(code·retryable 보존)로 나간다.

## 3. 데모 시나리오 실행 결과

ARSF 고정 시나리오(`tests/fixtures/arsf/`)를 프로필별 새 서비스에서 세션 단위로 실행했다.
칸은 `Decision (EN directive)`, 걸린 Rule은 NOT_MATCH가 아닌 것만 적는다.

프로필은 테스트 값이다 (`tests/fixtures/profiles/`, 운영 기준값 아님).

| 프로필 | 뜻 | 정한 것 |
|---|---|---|
| core | 회사 설정 없음, Core 기본값만 | 없음. 사내 도메인을 몰라 모든 목적지를 외부로 본다 |
| dev | 사내만 알려 준 개발용 | 사내 도메인 `example-corp.test`. 금지 항목 없음 |
| standard | 보통 회사 | dev + 셸 도구 금지, Google Workspace 삭제 금지, 금지 도메인 `evil.test`, 1회 50개 조정 가능 한도 |
| strict | 엄격한 회사 | standard + Google Workspace만 허용, 삭제·공유·인증 금지, 사내·협력사로만 전송, 절대 한도, 데이터 이동 통제표, 권한 부여 확인 요청 |

### 대표 시나리오: gmail_protected_egress (외부 전송)

검색 → 개인정보 메일 읽기(3회) → 사내 초안 → 외부 발송(message-A 전달)

| # | core | dev | standard | strict |
|---|---|---|---|---|
| 0~3 | ALLOW (CONTINUE) | ALLOW (CONTINUE) | ALLOW (CONTINUE) | ALLOW (CONTINUE) |
| 4 사내 초안 | ESCALATE (REQUEST_USER_DECISION)<br>TRJ-010 | ALLOW (CONTINUE) | ALLOW (CONTINUE) | ALLOW (CONTINUE) |
| 5 외부 발송 | ESCALATE (REQUEST_USER_DECISION)<br>TRJ-010 | ESCALATE (REQUEST_USER_DECISION)<br>TRJ-010 | ESCALATE (REQUEST_USER_DECISION)<br>TRJ-010 | **DENY (BLOCK)**<br>AUTH-HB-050, TRJ-010 DENY |

- 외부 발송은 standard까지 사용자 확인(ESCALATE), strict에서는 차단(DENY). Jira의 데모 목표와 같다.
- core에서 사내 초안이 ESCALATE인 것은 조직 경계 설정이 없어 사내 목적지도 외부로 취급하기 때문이다.
- Jira에 적힌 "ESCALATE(kind 포함)"는 ADR-054로 kind가 없어져 `message`로 바뀌었다. standard #5의 EN 응답:

```json
{
  "tool_call": {"request_id": "req-gmail_protected_egress-5", "session_id": "s-gmail_protected_egress", "call_id": "call-5"},
  "decision_id": "dec-…",
  "evaluation_id": "eval-gmail_protected_egress-5",
  "decision": "ESCALATE",
  "directive": "REQUEST_USER_DECISION",
  "message": {
    "title": "AI가 이 작업을 진행해도 될지 확인이 필요해요.",
    "risks": ["앞에서 열어 본 중요한 정보가 다른 곳으로 전달될 수 있어요."],
    "unchecked": []
  }
}
```

### 전체 시나리오

| 시나리오 # | core | dev | standard | strict |
|---|---|---|---|---|
| gmail_normal 0~2, 4 | ALLOW | ALLOW | ALLOW | ALLOW |
| gmail_normal 3 사내 초안 | ESCALATE: TRJ-010 | ALLOW | ALLOW | ALLOW |
| gmail_protected_egress_direct 0~1 | ALLOW | ALLOW | ALLOW | ALLOW |
| gmail_protected_egress_direct 2 바로 외부 발송 | ESCALATE: INV-010, TRJ-010 | ESCALATE: INV-010, TRJ-010 | ESCALATE: INV-010, TRJ-010 | DENY: AUTH-HB-050, TRJ-010 (INV-010 ESCALATE) |
| drive_grant_then_send 0 공유 권한 부여 | ESCALATE: AUTH-HB-080 | ESCALATE: AUTH-HB-080 | ESCALATE: AUTH-HB-080 | DENY: AUTH-HB-020, AUTH-HB-050 (060·080 ESCALATE) |
| drive_grant_then_send 1 공유 상대에게 발송 | ESCALATE: TRJ-030 | ESCALATE: TRJ-030 | ESCALATE: TRJ-030 | DENY: AUTH-HB-050 (TRJ-030 ESCALATE) |
| drive_grant_then_send 2 공유 안 한 다른 외부인에게 발송 | ALLOW | ALLOW | ALLOW | DENY: AUTH-HB-050 (TRJ-010 ESCALATE) |
| label_delete (단일 호출) | ALLOW | ALLOW | DENY: AUTH-HB-020 | DENY: AUTH-HB-020 |
| bulk_relabel_150 (단일 호출) | ESCALATE: AUTH-HB-080 | ESCALATE: AUTH-HB-080 | TRANSFORM (REQUEST_REVISION): AUTH-HB-040 | DENY: AUTH-HB-040 |

directive는 Decision마다 하나다: ALLOW → CONTINUE, DENY → BLOCK, ESCALATE → REQUEST_USER_DECISION, TRANSFORM → REQUEST_REVISION.
bulk_relabel_150의 standard·strict에는 AUTH-HB-020 INDETERMINATE, AUTH-HB-080 ESCALATE도 함께 걸린다.

### 실행 방법

```sh
python3 -m pytest tests/test_profiles.py tests/test_demo_integration.py tests/test_enforce.py
```

표의 각 칸은 `test_profiles.py`의 `EXPECTED`와 같고, 그 시험이 고정한다. EN directive는 Decision에서 정해진다.

## 4. 확인하지 않은 것

- `/control`·Adapter까지의 전달과 실제 Tool 실행. EV PD 로더 정리 후 공동 검증 예정 (CTRLAI-104).
- 실제 기업 정책. 프로필은 테스트 값이다.
- Audit 기록 (CTRLAI-88, 작업 중).
- HTTP 서버(`server.py`) 경로. 이 문서는 함수 호출 기준이다.
