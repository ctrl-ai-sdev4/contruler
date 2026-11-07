# CTRL+AI Enforcement Module

## 개요 및 역할

Enforcement Module(EN)은 CONTRULER에서 Policy Decision(PD)의 결과를 원본 Tool Call과
연결하고, 후속 실행 제어에 사용할 통제 결과를 생성합니다. 구현은
[ctrlai_enforcement.py](ctrlai_enforcement.py)의 독립 Python 함수이며 표준 라이브러리만 사용합니다.

EN은 정책을 다시 판단하거나 Tool을 직접 실행하지 않습니다. HTTP 송신, 원본 요청 보관,
사용자 승인·거절 UI, 실행 재개·취소, Agent 인자 수정, Runtime State Commit,
감사 정보 영구 저장도 수행하지 않습니다. 통제 결과 생성과 실제 실행
제어·시스템 통합 완료를 구분해야 합니다.

현재 로컬 소스 확인 기준은 **2026-11-02**, `fix/en-pd-contract`의 HEAD
`1bc012c857030485b0d9d30f9820f9366f939547`와 그 위의 미커밋 EN 보완 코드·테스트입니다.
권장 신규 진입점은 **`build_adapter_result()`**이며 기존 개별 builder는 호환성과 내부 재사용을 위해 유지합니다.
PD는 아직 이 공통 함수를 호출하지 않습니다. PD 소스·테스트·README의 전환은 PD 담당자 후속 작업입니다.
이번 문서 작업의 EN 단위 재실행 결과와 과거 `feat/ctrlai-69@dafe511`,
`feat/ctrlai-63@28d86fc` 시점의 관찰·검증 기록은 아래에서 구분합니다.
Commit·Push·PR 병합은 아직 수행하지 않았으며 Jira 완료 상태를 선언하지 않습니다.

## 현재 구현 현황

| 기능 | 관련 이슈 | 현재 상태 | 통합 경계 |
| --- | --- | --- | --- |
| 원본 Call과 PD 결과의 검증·연결 | CTRLAI-60 | 구현 완료·합성 단위 검증 완료 | request_id 동일성은 임시 제약 |
| ALLOW/DENY 내부 통제 결과 | CTRLAI-61 | 구현·연결 검증 보완 완료 | 정확한 3필드 유지. 명시적 PD session/call ID 충돌 거부 |
| ALLOW/DENY EN→Adapter 통제 응답 | EN 보완 | 구현 완료 | 원래 decision_id/evaluation_id를 포함한 정확한 5필드. PD 호출부는 기존 3필드 경로 유지 |
| 네 Decision 공통 Adapter 응답 | EN 보완 | `build_adapter_result()` 구현 완료 | 공통 ID 검증 후 개별 Adapter builder 재사용. PD 공통 함수 호출 전환은 미연결 |
| ESCALATE 내부 결과 | CTRLAI-65 | 구현 완료·단위 및 회귀 검증 완료 | 사용자 판단 필요 의미와 PD message 보존 |
| ESCALATE EN→Adapter 통제 응답 | CTRLAI-65 | 현재 개발 기준으로 구현·단위 및 회귀 검증 완료 | 정확한 6필드 dictionary 생성. 실제 전달·수신 통합은 미완료 |
| TRANSFORM 내부 결과 | CTRLAI-69 | 내부 3필드 결과 구현·단위 검증 기록 확보 | 원본 Call 연결과 PD transform 보존. 실제 실행 제한은 미검증 |
| TRANSFORM EN→Adapter 통제 응답 | CTRLAI-69 | 현재 개발 기준의 외부 6필드 응답 구현·단위 검증 기록 확보 | TRANSFORM/REQUEST_REVISION. 팀 최종 승인 여부 미확인, 실제 전달·수신 미검증 |
| 실제 PD+OPA→EN TRANSFORM 호환 | CTRLAI-69 | 과거 내부·외부 builder 각각 1개 통과 기록. 이번 재실행 없음 | 지정 Fixture·시험 프로필에 대한 직접 함수 호출. 신규 공통 함수·dispatcher·Adapter 연동 검증은 아님 |
| PD→EN 기본 Python 호출 | PD 연결 코드 | 기존 Decision별 분기 구현됨 | ALLOW/DENY는 내부 3필드, ESCALATE·TRANSFORM은 외부 6필드. 신규 공통 함수로의 전환은 PD 담당자 범위 |
| CONTRULER API·Adapter·Hermes 연동 | 타 모듈 협업 | 추가 구현·협의 및 검증 필요 | 정규 최종 응답, 정상 ESCALATE·TRANSFORM 수신, 실제 보류·재개·수정 안내 전달 완료를 뜻하지 않음 |

검증의 실행 환경·대상·개수는 아래 테스트 절을 기준으로 합니다.

## 주요 함수 및 인터페이스

공개 함수 여덟 개 모두 keyword-only 인자 `original_call`, `pd_response`를 받습니다:
`link_decision()`, `build_allow_deny_result()`, `build_allow_deny_adapter_result()`,
`build_escalate_result()`, `build_escalate_adapter_result()`, `build_transform_result()`,
`build_transform_adapter_result()`, `build_adapter_result()`.
전체 PD Schema를 검증하는 모델이 아니라 각 함수에 필요한 연결·형식 검증을 수행합니다.

`original_call`에는 `request_id/session_id/call_id`가 필요합니다.
반환값의 `tool_call`은 이 세 식별자만 담으며 실행할 Tool·인자 또는 보류 요청 저장소가 아닙니다.
식별자는 공백만으로 구성되지 않은 UTF-8 인코딩 가능한 문자열이어야 합니다.
유효한 값의 앞뒤 공백은 제거하지 않습니다.

### link_decision()

원본 Call의 세 ID를 검증하고 PD의 `request_id`와 원본 값을 정확히 비교합니다.
정상 Decision은 ALLOW, DENY, ESCALATE, TRANSFORM 네 종류를 받습니다.
`decision=None`이고 비어 있지 않은 error 객체가 있으면 PD 평가 불가로 구분합니다.
정상 Decision과 error 키가 함께 있는 응답은 거부합니다.

반환값은 정확히 다음 세 필드입니다.

| 필드 | 의미 |
| --- | --- |
| `kind` | 정상 판단은 `"decision"`, PD 판단 미생성은 `"pd_error"` |
| `tool_call` | 검증한 원본 `request_id/session_id/call_id` |
| `pd_response` | PD 응답 전체의 깊은 복사본 |

`kind="decision"`은 실행 허용이나 실행 사실을 뜻하지 않습니다. DENY도 정상 정책 판단입니다.
여기의 kind는 EN 내부 분류이며 PD의 과거 ESCALATE 세부 유형과 다릅니다.

PD의 session_id/call_id 메타데이터로 원본 ID를 덮어쓰지 않으며, 이 함수 자체는 두 값의
일치를 검사하지 않습니다. 제공된 reason/policy는 Mapping인지, evaluation_digest는
문자열 또는 None인지 확인하지만 세부 의미를 재해석하거나 없는 필드를 보충하지 않습니다.
decision_id/evaluation_id를 이 함수의 새 공통 필수 조건으로 요구하지 않습니다.

입력을 변경하지 않고 PD 응답의 중첩 필드와 추가 필드를 보존합니다. 과거 중복·상충
Decision 감지, 재시도, timeout, 감사 이력 저장은 수행하지 않습니다.

### build_allow_deny_result()

내부에서 `link_decision()`을 호출하고 다음 정확한 3필드 결과를 반환합니다.

```python
{
    "tool_call": {"request_id": "...", "session_id": "...", "call_id": "..."},
    "decision": "ALLOW",
    "directive": "CONTINUE"
}
```

DENY이면 `decision="DENY"`, `directive="BLOCK"`입니다.
CONTINUE는 후속 진행 지시이며 실행 성공을, BLOCK은 차단 지시이며 실제 차단 완료를
확인하는 값이 아닙니다. ESCALATE/TRANSFORM은 이 builder의 지원 범위 밖 예외로 구분합니다.
기존 3필드 결과를 5필드로 변경하지 않았습니다. PD session_id/call_id의 생략은 계속 허용하지만,
명시되면 유효성과 원본 일치를 검사합니다. 이전에 명시적 충돌을 허용하던 동작은 보안상 수정했습니다.
decision_id/evaluation_id는 이 내부 builder에서 요구하거나 반환하지 않습니다.

### build_allow_deny_adapter_result()

`build_allow_deny_result()`의 연결·Decision·Directive 매핑을 재사용하여 다음 정확한 5필드 결과를 생성합니다.

```python
{
    "tool_call": {"request_id": "...", "session_id": "...", "call_id": "..."},
    "decision_id": "...",
    "evaluation_id": "...",
    "decision": "ALLOW",
    "directive": "CONTINUE"
}
```

DENY이면 `decision="DENY"`, `directive="BLOCK"`입니다. 원본 세 ID와 정상 PD 응답의
request/session/call ID·decision_id/evaluation_id가 모두 필수입니다. 세 연결 ID는 원본과 정확히 비교합니다.
유효한 문자열을 보존하며 새 ID 생성, 매핑, 이전 평가·캐시 조회 또는 누락 ID 보완을 하지 않습니다.
입력을 함께 깊은 복사한 스냅샷으로 내부 검증과 추적 ID 반환을 수행합니다.
반환 `tool_call`에는 원본 세 ID만 담고 PD 감사 정보와 Tool·인자는 노출하지 않습니다.

추가 필수 ID 검사보다 내부 builder를 먼저 호출하므로 유효하게 연결된 PD 실패는
`PDDecisionError`로 유지합니다. 원본 세 ID와 PD request_id 검사는 기존 linker 순서를 따릅니다.
잘못된 정상 입력은 `DecisionLinkError`, 정상 ESCALATE/TRANSFORM은 기존
`UnsupportedEnforcementDecision`으로 거부하며 대체 ALLOW/DENY를 만들지 않습니다.

### build_escalate_result()

`link_decision()`을 재사용하여 정상 ESCALATE인지 확인하고 다음 내부 결과를 반환합니다.

```python
{
    "tool_call": {"request_id": "...", "session_id": "...", "call_id": "..."},
    "decision": "ESCALATE",
    "message": {"title": "...", "risks": ["..."], "unchecked": []}
}
```

사용자 허용·거부 판단 전 원본 Call을 진행하면 안 된다는 의미입니다.
이 함수에서 PD session_id/call_id가 명시적으로 제공되면 유효성과 원본 일치를 확인하고
충돌을 거부합니다. 생략은 허용하며 최종 ID 매핑 계약을 확정하는 검증은 아닙니다.
다른 Decision은 거부합니다.

message는 다음 조건으로 검증합니다.

- title: 필수 문자열, 길이 1 이상.
- risks/unchecked: 필수 리스트, 원소는 길이 1 이상인 문자열.
- 각 리스트는 빈 배열일 수 있지만 동시에 비어 있을 수 없음.
- 공백만 있는 문자열과 추가 필드는 허용.

PD가 완성한 문구·배열 순서·추가 필드를 보존하고 reason_code, reason, policy, detail로
문구를 다시 만들지 않습니다. 입력·반환 결과·별도 호출 결과의 중첩 데이터 변경을 격리합니다.
이 내부 함수에는 외부 응답의 추적 ID 필수화나 최상위 transform 혼재 거부를 추가하지 않았습니다.

### build_escalate_adapter_result()

`build_escalate_result()`의 연결·Decision·message 검증을 재사용하여 EN→Adapter
ESCALATE 통제 응답을 생성합니다. **현재 EN 구현에서 사용하는 응답 형식이며
팀 최종 Interface 승인 여부는 확인되지 않았습니다.**

반환하는 Python dictionary의 최상위 필드는 정확히 다음 6개입니다.

```python
{
    "tool_call": {"request_id": "...", "session_id": "...", "call_id": "..."},
    "decision_id": "...",
    "evaluation_id": "...",
    "decision": "ESCALATE",
    "directive": "REQUEST_USER_DECISION",
    "message": {"title": "...", "risks": ["..."], "unchecked": []}
}
```

- decision_id/evaluation_id는 ALLOW/DENY·ESCALATE·TRANSFORM 외부 응답 builder와 공통 진입점에서 필수이며,
  내부 builder의 공통 필수 조건은 아닙니다. 정확한 문자열 타입이 아닌 값·빈 값·공백만 있는 값·
  UTF-8 인코딩 불가능한 값은 거부하고 검증한 PD 원래 문자열을 그대로 반환합니다.
- 원본 세 ID와 PD 응답의 스냅샷을 사용하여 추적 ID와 message를 일관된 입력에서 가져옵니다.
  ID를 생성·치환·정규화하지 않습니다.
- 최상위 transform 키가 있으면 값이 None 또는 빈 객체여도 거부합니다.
- message는 기존 내부 함수의 검증·깊은 복사를 거치며 원문을 유지합니다.
- 논리적 JSON 구조를 생성하지만 HTTP 송신이나 전체 추가 필드의 JSON 직렬화 검사는
  수행하지 않습니다. 전송 경계의 직렬화·인코딩 및 오류 처리는 후속 연동 사항입니다.

REQUEST_USER_DECISION은 원본 Call을 즉시 실행하지 않고 사용자 판단을 요청하라는
통제 지시입니다. 결과 생성 자체가 실제 보류 완료나 승인 절차 구현을 뜻하지 않습니다.

### build_transform_result()

`link_decision()`의 연결·PD 오류 구분·깊은 복사를 재사용하여 다음 정확한 내부 3필드 결과를
생성합니다. 아래 50/150은 시험용 Fixture·프로필의 예시 값이며 운영 기준이나 성능 목표가 아닙니다.

```python
{
    "tool_call": {"request_id": "...", "session_id": "...", "call_id": "..."},
    "decision": "TRANSFORM",
    "transform": {
        "operation": "TARGETS_REDUCE", "target": "message_ids", "max": 50, "current": 150,
        "instruction": "..."
    }
}
```

- original_call과 pd_response는 Mapping이어야 하며 원본 세 ID·PD request_id 검증을 재사용합니다.
  두 request_id가 같다는 가정은 현재 linker의 임시 제약이며 최종 매핑 계약이 아닙니다.
- 정상 입력은 decision="TRANSFORM"만 허용합니다. 다른 세 Decision을 변환하지 않습니다.
  정상 Decision과 error 키 혼재는 linker에서 거부합니다.
- PD session_id/call_id가 명시되면 `_identifier()`로 검증하고 원본과 정확히 비교합니다.
  생략 시 원본 ID를 유지합니다. 이는 이 내부 계약의 선택이며 정식 PD Schema 필수조건의
  완화가 아닙니다. ID를 생성·정규화·치환하지 않습니다.
- 최상위 message 키는 값이 None 또는 빈 객체여도 거부합니다.
- decision_id/evaluation_id를 요구하거나 반환하지 않습니다. directive도 추가하지 않습니다.

`_validate_transform()`과 `_is_nonnegative_json_integer()`로 현재 PD transform 구조의
최소 조건을 검증합니다. 전체 DecisionResult Schema validator는 아닙니다.

| transform 필드 | 검증·보존 규칙 |
| --- | --- |
| transform 자체 | Mapping 필수. 누락·null·비객체 거부 |
| operation | 필수. 정확한 문자열 TARGETS_REDUCE만 허용 |
| target | 필수. 문자열 또는 null. 빈 문자열·공백 문자열 허용 |
| max | 필수. 0 이상 정수값. 정수 상한 제한 없음 |
| current | 선택. 생략·null·0 이상 정수값 허용 |
| instruction | 필수. 길이 1 이상 문자열. 공백 문자열 허용, 원문 보존 |
| 추가 필드 | 중첩 데이터까지 제거하지 않고 보존 |

JSON Schema의 integer 의미에 맞춰 Python int와 소수 부분이 없는 유한 float(예: 1.0)를
허용하며 원래 타입·값을 보존합니다. bool, 음수, 소수 부분이 있는 값, NaN·무한대는 거부합니다.
current와 max의 대소관계는 검사하지 않습니다. reason_code, reason, policy, detail로
transform을 새로 만들거나 instruction을 번역·재작성하지 않습니다.

반환값은 linker가 깊은 복사한 transform을 사용하므로 입력·반환값·별도 호출 결과가
중첩 객체를 공유하지 않습니다. 잘못된 입력은 DecisionLinkError로 실패하며,
유효하게 연결된 decision=None + 비어 있지 않은 error 객체는 PDDecisionError로 전달합니다.
오류를 ALLOW 또는 정상 DENY로 바꾸지 않습니다.

이 내부 결과는 원본 Call을 변경 없이 실행하면 안 된다는 의미입니다. 실제 Tool 차단,
인자 수정, 새 Call 생성, Agent/LLM 호출, 정책 재평가나 EN→Adapter 전달을 수행하지 않습니다.

### build_transform_adapter_result()

`build_transform_result()`의 연결·Decision·transform·message 검증을 재사용하여
TRANSFORM 통제 응답을 생성합니다. **현재 EN 구현에서 사용하는 응답 형식이며
팀 최종 Interface 승인 여부는 확인되지 않았습니다.**
REQUEST_REVISION은 현재 구현 기준이며 이 문자열에도 추가 합의가 필요합니다.

최상위 필드는 정확히 다음 6개입니다. transform 객체의 예시는 위 내부 결과와 같습니다.

```python
{
    "tool_call": {"request_id": "...", "session_id": "...", "call_id": "..."},
    "decision_id": "...",
    "evaluation_id": "...",
    "decision": "TRANSFORM",
    "directive": "REQUEST_REVISION",
    "transform": {"operation": "TARGETS_REDUCE", "target": "message_ids",
                  "max": 50, "current": 150, "instruction": "..."}
}
```

- Mapping 입력의 원본 세 ID와 PD 응답을 함께 deepcopy한 뒤 그 snapshot을 내부 builder에 전달합니다.
  동일한 snapshot에서 decision_id/evaluation_id를 가져와 `_identifier()`로 검증합니다.
- 두 추적 ID는 PD 응답 값이 필수입니다. 정확한 문자열 타입, 비어 있지 않음·공백만이 아님,
  UTF-8 인코딩 가능 여부를 검증하며 유효한 앞뒤 공백을 보존합니다. 새 ID를 생성·치환하지 않습니다.
- 내부 builder의 선택적 PD session_id/call_id 검증·생략 처리를 유지합니다.
  transform 검증을 중복하지 않으며 추가 필드도 독립 복사본으로 보존합니다.
- tool_call에는 원본 세 ID만 담고 tool/arguments나 PD 감사·진단 필드를 외부 최상위로 복사하지 않습니다.
- 잘못된 입력·ID·payload·처리한 복사 실패는 DecisionLinkError입니다.
  deepcopy의 TypeError/ValueError/RecursionError를 해당 예외로 바꿉니다.
  PD 판단 미생성의 PDDecisionError는 그대로 전달하며 추적 ID 부족을 이유로 정상 Decision을 만들지 않습니다.

이 TRANSFORM builder는 기존 내부 3필드·외부 6필드 계약을 유지합니다.
REQUEST_REVISION은 원본의 변경 없는 실행을 허용하지 않고 수정을 요청하는 지시이지만,
반환 자체가 Adapter의 실제 실행 제한을 증명하지 않습니다. HTTP 송신, 전체 추가 필드의 JSON
직렬화 검사, 저장, Runtime State 갱신, 재시도, 승인 처리, Agent/LLM 호출은 수행하지 않습니다.

### build_adapter_result() — 권장 신규 진입점

```python
def build_adapter_result(
    *,
    original_call: Mapping[str, Any],
    pd_response: Mapping[str, Any],
) -> dict[str, Any]:
    ...
```

입력 Mapping에서 원본 세 ID와 PD 응답을 함께 깊은 복사합니다. 같은 입력 스냅샷을 기준으로
`link_decision()`의 연결·PD 실패 구분, 정상 응답의 필수 ID 검사와 Decision 분기를 수행합니다.
정상 응답 생성 및 payload 검증은 아래 개별 Adapter builder에 위임합니다.

| Decision | 재사용 함수 | Directive | 정확한 반환 구조 |
| --- | --- | --- | --- |
| ALLOW | `build_allow_deny_adapter_result()` | CONTINUE | 공통 5필드 |
| DENY | `build_allow_deny_adapter_result()` | BLOCK | 공통 5필드 |
| ESCALATE | `build_escalate_adapter_result()` | REQUEST_USER_DECISION | 공통 5필드 + message |
| TRANSFORM | `build_transform_adapter_result()` | REQUEST_REVISION | 공통 5필드 + transform |

공통 5필드는 `tool_call`, `decision_id`, `evaluation_id`, `decision`, `directive`입니다.
`tool_call`에는 원본 `request_id`, `session_id`, `call_id`만 포함합니다.

| 검사 대상 | 공통 진입점의 정상 응답 계약 |
| --- | --- |
| original_call | request_id/session_id/call_id 모두 필수 |
| pd_response | request_id/session_id/call_id/decision_id/evaluation_id 및 decision 필수 |
| 세 연결 ID | PD 값과 원본 값이 정확히 일치해야 함 |
| 모든 필수 ID | 정확한 str 타입, 비어 있지 않음, 공백만이 아님, UTF-8 인코딩 가능 |
| 추적 ID | 현재 PD decision_id/evaluation_id를 원문 그대로 반환 |
| payload | 기존 ESCALATE message·TRANSFORM transform 검증 재사용, 내용 재작성 없음 |

기존 ESCALATE/TRANSFORM builder 직접 호출에서는 PD session/call 생략을 허용하지만
공통 진입점에서는 필수입니다. 기존 builder의 입력·반환 계약을 일괄 변경한 것은 아닙니다.
입력·반환값·별도 호출 결과는 중첩 데이터까지 격리하며 reason/reason_code/policy/detail 등
내부 감사 정보를 응답 최상위에 복사하지 않습니다. 외부 payload의 추가 필드는 기존 규칙대로 보존합니다.

EN은 독립적인 D1 원본 evaluation_id나 Adapter 저장 기록을 인자로 받지 않습니다.
따라서 PD evaluation_id의 존재·유효성은 검사하지만 **이번 D1 평가 ID와의 직접 대조는 하지 못합니다.**
전달받은 두 입력의 ID 비교를 넘어 원본 대응을 추측하거나 ID를 보충하지 않습니다.
EV D1 생성 경로는 저장된 PRE request_id를 전달하지만, 다른 ID의 재매핑 기능은 EN에 없습니다.

알 수 없는 Decision 문자열은 linker 호출 전에 `UnsupportedEnforcementDecision`으로 거부합니다.
Decision 누락·잘못된 타입은 `DecisionLinkError`입니다. linker가 분류한 PD 실패는
정상 응답용 session/call·추적 ID 검사 전에 `PDDecisionError`로 전달합니다.
이 경우에도 원본 세 ID와 PD request_id 검사는 선행하며 연결 오류는 그대로 거부합니다.
정책 평가, 실제 실행·차단, 승인·재개, 수정 요청 전송, Runtime State Commit은 수행하지 않습니다.

## Decision별 처리 범위

| Decision | 현재 EN 처리 | 실행·후속 처리의 경계 |
| --- | --- | --- |
| ALLOW | 내부 3필드 또는 Adapter·공통 함수의 5필드 `ALLOW/CONTINUE` | 후속 실행 주체가 진행. EN은 직접 실행하지 않음 |
| DENY | 내부 3필드 또는 Adapter·공통 함수의 5필드 `DENY/BLOCK` | 실제 차단 적용은 후속 실행 경계의 책임 |
| ESCALATE | 내부 3필드는 `ESCALATE`와 message, 외부 6필드는 `ESCALATE/REQUEST_USER_DECISION` | 사용자 판단 전 원본 Call 미실행. 사용자 허용 시 원본을 PD 재평가 없이 실행하고 거부 시 미실행한다는 원칙과 실제 Lifecycle 구현은 별개 |
| TRANSFORM | 내부 3필드는 TRANSFORM과 transform, 외부 6필드는 TRANSFORM/REQUEST_REVISION | 원본의 변경 없는 실행을 허용하지 않는 지시. 실제 실행 제한·수정 안내 전달·새 Call 재평가 연결은 미검증. 기존 ALLOW/DENY builder는 미지원 예외 유지 |
| PD 판단 미생성 | `pd_error` 분류 또는 builder의 `PDDecisionError` | 정상 DENY·ALLOW로 바꾸지 않음 |

ESCALATE의 과거 kind 세부 유형을 승인·실행 분기에 사용하지 않습니다.
사용자 승인·거절 결과를 EN이 결정하거나 재개 기능을 제공하는 것은 아닙니다.

## 오류 및 예외 처리

| 예외 | 의미·발생 범위 |
| --- | --- |
| `DecisionLinkError(ValueError)` | 잘못된 원본/PD 입력, 연결 ID 오류, 모순된 Decision/error, 필수 추적 ID·payload 오류 및 처리한 복사 실패. 공통 진입점에서는 정상 PD session/call 누락도 거부 |
| `PDDecisionError(RuntimeError)` | linker가 `pd_error`로 분류한 PD 판단 미생성을 builder가 전달. 정상 DENY가 아님 |
| `UnsupportedEnforcementDecision(RuntimeError)` | ALLOW/DENY 내부·외부 builder에 정상 ESCALATE/TRANSFORM을 전달하거나, 공통 진입점에 알 수 없는 Decision 문자열을 전달한 경우. `.decision`으로 종류 구분 |

예상하지 못한 내부 연결 kind 등은 RuntimeError로 실패할 수 있습니다.
실패를 정상 DENY/BLOCK 또는 기본 ALLOW/CONTINUE로 바꾸지 않습니다.
`DecisionLinkError`와 `PDDecisionError`는 원본 ID·Tool 인자·PD 오류 원문을 오류 문구에 삽입하지 않습니다.
`UnsupportedEnforcementDecision`의 문자열에는 전달된 Decision 값이 포함됩니다.
기존 `link_decision()` 직접 호출은 알 수 없는 Decision도 `DecisionLinkError`로 거부하며,
공통 진입점의 별도 지원 범위 예외와 구분합니다.

[policy-decision/enforce.py](../policy-decision/enforce.py)의 `DecisionUnavailable`은 **PD가 정의한**
`PDDecisionError` 하위 예외입니다. PD 연결부가 EN 호출 전에 실패를 판정하고 이번 PD 결과의
`.code`, `.retryable`, 추적 ID, `.pd_result`를 보존합니다. EN의 일반 `PDDecisionError`는 이 속성을
제공하지 않으며 PD 오류 정보나 없는 ID를 생성·보완하지 않습니다.
공통 EN 함수 전환 후에도 PD의 실패 선행 처리와 `DecisionUnavailable` 계약을 유지해야 합니다.

예외는 내부 Python 호출 계약입니다. 외부 HTTP Failure JSON, 상태 코드, 재시도·복구
정책을 정의하거나 구현한 것이 아닙니다.

## 테스트 실행 방법과 검증 결과

### EN 단위 테스트 실행

저장소 루트에서 시작하여 다음 명령을 각각 실행합니다. 표준 라이브러리 unittest를 사용하며
아래 EN 단위 시험에는 FastAPI/Pydantic/httpx/OPA나 외부 서비스가 필요하지 않습니다.
실제 PD+OPA 호환 시험은 별도 디렉터리·실행 환경으로 아래에서 구분합니다.

```bash
cd enforcement

PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -B -m unittest discover \
  -s tests -p 'test_escalate_adapter_result.py' -v

PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -B -m unittest discover \
  -s tests -p 'test_escalate.py' -v

PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -B -m unittest discover \
  -s tests -p 'test_allow_deny.py' -v

PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -B -m unittest discover \
  -s tests -p 'test_link_decision.py' -v

PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -B -m unittest discover \
  -s tests -p 'test_transform.py' -v

PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -B -m unittest discover \
  -s tests -p 'test_transform_adapter_result.py' -v

# 신규 ALLOW/DENY Adapter 응답과 공통 진입점
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover \
  -s tests -p 'test_allow_deny_adapter_result.py' -v

PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover \
  -s tests -p 'test_adapter_result.py' -v

# 위 개별 시험을 포함하는 전체 단위 회귀
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover \
  -s tests -p 'test_*.py' -v
```

이 작업 디렉터리에서는 `ctrlai_enforcement`를 독립 모듈로 참조합니다.
EV Core의 동명 `enforcement` 패키지와 구분하며, 위 EN 시험에는 sys.path 변경이
필요하지 않습니다.

### 이번 EN 전체 단위 검증 — 2026-11-02

이번 문서 작성 후 기존 `python3` 3.14.4 환경에서 위 전체 단위 회귀 명령을 실제 실행했습니다.
**241 PASS / FAIL 0 / ERROR 0 / SKIP 0, 종료 코드 0**입니다.

| 테스트 파일 | PASS | FAIL | ERROR | SKIP |
| --- | ---: | ---: | ---: | ---: |
| [test_link_decision.py](tests/test_link_decision.py) | 20 | 0 | 0 | 0 |
| [test_allow_deny.py](tests/test_allow_deny.py) | 18 | 0 | 0 | 0 |
| [test_allow_deny_adapter_result.py](tests/test_allow_deny_adapter_result.py) | 31 | 0 | 0 | 0 |
| [test_escalate.py](tests/test_escalate.py) | 33 | 0 | 0 | 0 |
| [test_escalate_adapter_result.py](tests/test_escalate_adapter_result.py) | 36 | 0 | 0 | 0 |
| [test_transform.py](tests/test_transform.py) | 39 | 0 | 0 | 0 |
| [test_transform_adapter_result.py](tests/test_transform_adapter_result.py) | 31 | 0 | 0 | 0 |
| [test_adapter_result.py](tests/test_adapter_result.py) | 33 | 0 | 0 | 0 |
| **합계** | **241** | **0** | **0** | **0** |

1차 보완의 208개와 공통 함수 33개를 포함한 전체 회귀이며 별도 실행 수를 중복 합산하지 않습니다.
정확한 3/5/6필드 응답, 필수 ID·연결 오류, PD 실패 구분, 기존 builder 재사용·직접 호출 호환,
payload 원문·추가 필드 보존, 스냅샷·중첩 복사 격리와 이전 성공 결과 혼입 방지를 검증했습니다.
부작용 감시는 패치한 Tool·파일·네트워크·프로세스·UUID 생성·서비스 동적 import 진입점에 한정됩니다.
실제 PD/OPA 통합 회귀, HTTP·Adapter·Hermes 연동 또는 승인·재개·Runtime State Commit의 검증은 아닙니다.
이번 작업에서는 기존 EN 구현·테스트 및 PD·EV·Adapter·Receiver 파일을 수정하지 않았습니다.

### 과거 EN 단위 검증 기록 — 172개

**사용자가 제공한 CTRLAI-69 선행 Codex 실행 결과**입니다. 실행 환경은 기존
`/usr/bin/python3` 3.14.4이며 위 전체 단위 회귀 명령으로 검증했습니다.
이번 README 갱신에서 재실행한 결과가 아닙니다.

| 테스트 파일 | PASS | FAIL | ERROR | SKIP |
| --- | ---: | ---: | ---: | ---: |
| [test_link_decision.py](tests/test_link_decision.py) | 20 | 0 | 0 | 0 |
| [test_allow_deny.py](tests/test_allow_deny.py) | 13 | 0 | 0 | 0 |
| [test_escalate.py](tests/test_escalate.py) | 33 | 0 | 0 | 0 |
| [test_escalate_adapter_result.py](tests/test_escalate_adapter_result.py) | 36 | 0 | 0 | 0 |
| [test_transform.py](tests/test_transform.py) | 39 | 0 | 0 | 0 |
| [test_transform_adapter_result.py](tests/test_transform_adapter_result.py) | 31 | 0 | 0 | 0 |
| **합계** | **172** | **0** | **0** | **0** |

기존 102개 + TRANSFORM 내부 39개 + TRANSFORM 외부 응답 31개입니다.
이 당시 합계는 과거 102개 결과를 포함한 전체 회귀이며 개별 실행 수를 중복 합산하지 않습니다.
Call 연결·분리, 정확한 반환 필드, ID·payload 검증, PD 오류 구분, snapshot 일관성,
추가 필드·원문 보존, 입력·반환·호출 간 중첩 데이터 격리와 합성 I/O 감시를 검증합니다.
이 단위 시험은 실제 PD·OPA, HTTP 전달, Adapter 수신 또는 Tool 실행 제한을 검증하지 않습니다.

### 과거 실제 PD+OPA 호환 검증 기록 — 2개

별도 파일 [test_transform_pd_compat.py](integration_tests/test_transform_pd_compat.py)의
실제 정책 평가를 사용하는 시험입니다. **사용자가 제공한 선행 Codex 실행 결과**이며
이번 README 갱신에서 재실행하지 않았습니다.

| 실행 환경 | EN 단위 시험 | 실제 PD 호환 시험 |
| --- | --- | --- |
| Python | `/usr/bin/python3` 3.14.4 | 기존 `/home/yeong/.venvs/ctrlai-pd-uv/bin/python` 3.14.4 |
| OPA | 불필요 | 기존 `/home/yeong/.local/opt/ctrlai/opa/v1.21.2/opa_linux_amd64` 사용 |
| 정책·입력 | 합성 PD 응답 | 기존 PD 정책, bulk_relabel_150, standard.json |
| 시험 위치 | enforcement/tests | enforcement/integration_tests |

저장소 루트에서 사용하는 재현 명령입니다. 기존 환경을 사용하며 새 설치를 전제로 하지 않습니다.

```bash
PYTHONDONTWRITEBYTECODE=1 \
CTRLAI_PD_OPA_BIN=/home/yeong/.local/opt/ctrlai/opa/v1.21.2/opa_linux_amd64 \
/home/yeong/.venvs/ctrlai-pd-uv/bin/python -B \
enforcement/integration_tests/test_transform_pd_compat.py -v
```

| 호환 테스트 메서드 | PASS | FAIL | ERROR | SKIP |
| --- | ---: | ---: | ---: | ---: |
| test_real_bulk_relabel_transform_matches_internal_result | 1 | 0 | 0 | 0 |
| test_real_bulk_relabel_transform_matches_adapter_result | 1 | 0 | 0 | 0 |
| **합계** | **2** | **0** | **0** | **0** |

각 시험은 기존 [extra_calls.json](../policy-decision/tests/fixtures/arsf/extra_calls.json)의
bulk_relabel_150과 [standard.json](../policy-decision/tests/fixtures/profiles/standard.json)을
그대로 읽습니다. `DecisionService.decide_for_enforcement()` → 실제 OPA 평가 → PD 결과 →
해당 EN builder를 직접 호출하며 PD 결과를 합성 Dictionary로 대체하지 않습니다.

실제 결과는 TRANSFORM / ADJUSTABLE_LIMIT_EXCEEDED이며 transform은
TARGETS_REDUCE, target=message_ids, max=50, current=150입니다.
**50/150은 시험용 프로필·Fixture 값이며 정식 운영 기준 또는 성능 목표가 아닙니다.**
내부 3필드와 외부 6필드의 정확한 구조, 원본 Call ID 대응, PD transform의 동일성·독립 복사,
외부 응답의 실제 decision_id/evaluation_id 보존, REQUEST_REVISION 및 입력 불변성을 확인합니다.

공통 준비 함수 `_real_pd_transform()`이 각 시험의 실제 PD 평가와 외부 호출 감시를 유지합니다.
서비스 초기화의 임시 정책 JSON은 시험 소유 `/tmp/ctrlai-transform-pd-*` 디렉터리에 격리하며,
제공 실행 기록에서는 두 시험의 정책 파일과 디렉터리가 정리됐음을 확인했습니다.
감시한 Python HTTP·socket·합성 Tool 진입점은 호출되지 않았으며 실제 Agent/LLM이나
Hermes·외부 Tool을 실행하지 않습니다. OPA CLI 프로세스와 시험용 파일 생성은 수행합니다.
감시는 패치한 진입점에 한정되며 모든 외부 호출을 포괄하는 검증은 아닙니다.

이 결과는 지정된 실제 PD 출력과 두 EN builder의 호환 근거입니다. 기존 dispatcher 분기를
사용한 시험이나 정규 Guard·HTTP·Adapter 통합, 실제 원본 실행 제한, 새 Call 재평가 경로,
팀 최종 Interface 승인 여부를 입증하지 않습니다.

### 과거 EN 검증 기록 — 102개

**2026-10-30 사용자가 WSL Ubuntu 터미널에서 직접 검증했다고 제공한 결과**입니다.
이번 문서 갱신에서 재실행한 결과가 아닙니다.

| 테스트 파일 | PASS | FAIL | ERROR | SKIP |
| --- | ---: | ---: | ---: | ---: |
| [test_link_decision.py](tests/test_link_decision.py) | 20 | 0 | 0 | 0 |
| [test_allow_deny.py](tests/test_allow_deny.py) | 13 | 0 | 0 | 0 |
| [test_escalate.py](tests/test_escalate.py) | 33 | 0 | 0 | 0 |
| [test_escalate_adapter_result.py](tests/test_escalate_adapter_result.py) | 36 | 0 | 0 | 0 |
| **합계** | **102** | **0** | **0** | **0** |

주요 검증 범위는 Call 연결·분리, 기존 결과 형식과 예외, 추적 ID·message 경계값,
추가 필드·배열 순서 보존, 입력/반환/별도 결과의 격리 및 합성 I/O 감시입니다.
감시는 패치한 Tool 진입점·네트워크·프로세스 호출에 한정되며 모든 I/O를 차단하는
샌드박스 검증은 아닙니다.

이 기록은 **EN 합성 단위 및 회귀 검증**입니다. 실제 PD·OPA, CONTRULER API,
Adapter·Hermes의 통합이나 실제 Tool 실행 보류를 검증한 결과가 아닙니다.
정책 판단의 정확성 및 TRANSFORM의 실제 생성도 이 시험의 보장 범위가 아닙니다.

## 시스템 연동 현황 및 제약

### PD→EN 기본 연결과 ESCALATE·TRANSFORM 분기

로컬 확인 기준에서
[DecisionService.decide_and_enforce()](../policy-decision/service.py)는
[enforce.decide_and_enforce()](../policy-decision/enforce.py)에 위임합니다.
연결 함수는 `decide_for_enforcement()`로 PD 결과를 받고 D1 body의 세 ID로
original_call을 구성한 뒤 `BUILDERS.get(result["decision"], build_allow_deny_result)`로 선택합니다.
현재 ALLOW/DENY는 `build_allow_deny_result()`의 3필드 결과를, ESCALATE/TRANSFORM은
각각 `build_escalate_adapter_result()`/`build_transform_adapter_result()`의 6필드 결과를 사용합니다.
반환은 `{"pd_result": result, "en_result": ...}`이며 PD 실패는 EN 호출 전에
`DecisionUnavailable`로 전달합니다. **기존 Decision별 분기는 이미 구현되어 있고 신규
`build_adapter_result()`로의 전환만 미연결입니다.** 과거 README의 두 분기 미연결 설명은
이전 소스 확인 시점의 관찰이며 현재 코드에는 적용하지 않습니다.

후속 변경은 PD 담당자가 `enforce.decide_and_enforce()`에서 개별 선택 대신
`_en.build_adapter_result(original_call=original_call, pd_response=result)`를 호출하는 것입니다.
PD 평가는 계속 한 번만 수행하고 기존 실패 처리·반환·멱등 재시도를 유지해야 합니다.
`tests/test_demo_integration.py::run()`은 BUILDERS를 직접 사용하므로 함께 검토해야 합니다.
이 문서 작업에서는 PD 소스·테스트·README를 수정하거나 실제 PD/OPA 회귀를 수행하지 않았습니다.

`pd_result`는 서버 내부 감사·기록용이며 Adapter·Agent 또는 EV 평가 입력으로 전달하지 않습니다.
EN은 해당 정보를 영구 저장하지 않습니다. PD의 메모리 기록·재시도 캐시와 영구 감사 저장도 구분합니다.
이번 EN 단위 검증은 공통 응답 함수의 합성 입력 검증이며 실제 Guard 연결과 최종 응답 전달의 증거가 아닙니다.

내부 Python 연결 함수와 PD HTTP API도 구분해야 합니다.
[policy-decision/server.py](../policy-decision/server.py)의 `POST /v1/decisions/evaluate`는
`svc.evaluate()`를 호출하고 `Outcome.body`를 반환합니다. 정상 평가는 202 접수 확인 응답이며
Decision을 담은 EN 통제 결과가 아닙니다. 이 HTTP 경로가 EN builder를 자동 호출하지는 않습니다.
내부 연결 함수가 존재한다는 사실과 Guard가 이를 실제로 사용한다는 사실은 다릅니다.
실제 Guard 운영 호출 경로에서 해당 내부 함수가 사용되는지는 확인되지 않았습니다.

### PD message·TRANSFORM 생성의 현재 상태와 과거 관찰

**과거 `feat/ctrlai-63@28d86fc` 시점의 관찰:** 해당 로컬 소스의
[resolver/response.py](../policy-decision/resolver/response.py)는
`success()`에서 사용자 안내 message를 생성하지 않으며 `_message()`도 없습니다.
이는 당시 소스에 대한 조사 이력이며 현재 기능 부재를 뜻하지 않습니다.

**현재 로컬 확인:** `fix/en-pd-contract@1bc012c`의
`policy-decision/resolver/response.py`에는 `_message()`,
`_transform()`, `success()`의 ESCALATE message·TRANSFORM 생성 코드가 반영되어 있습니다.
PD의 `DecisionService._decide()`는 decision_id와 session_id/call_id를 추가하고,
`decide_for_enforcement()`가 EN 호출자에게 DecisionResult를 반환합니다.

과거 README에 기록한 별도 GitHub main의 message 구현 확인과 당시 EN 작업 브랜치의
미통합 설명은 이전 시점의 기록입니다. 현재 작업 브랜치에 PD 생성 코드가 없다는 설명으로
적용하지 않습니다. `feat/ctrlai-69@dafe511`에서 이 생성 코드를 확인했던 기록도 과거 관찰입니다.
TRANSFORM 내부·외부 builder의 실제 PD 직접 호환은 위 과거 제공 결과로 구분합니다.
현재 PD dispatcher의 두 분기는 소스에 존재하지만, 신규 공통 함수 연결 및 네 Decision의
실제 PD/OPA 통합 회귀는 이번 작업에서 검증하지 않았습니다.
이번 문서 작업에서는 EN 단위 시험만 재실행했고 원격 조회·Fetch는 하지 않았습니다.
실시간 원격 최신성이나 추가 시스템 연동 검증을 주장하지 않습니다.

### CONTRULER API·Adapter 경계

EN의 통제 응답 dictionary 생성과 CONTRULER API가 이를 Adapter에 반환하는 정규 경로는
서로 다른 구현 범위입니다. 정규 최종 응답 전달은 아직 미검증입니다.
개발용 [guard_api/receiver.py](../guard_api/receiver.py)의 processor 시험 연결점을
완성된 정규 CONTRULER API와 동일하게 취급하지 않습니다.

현재 개발용 Receiver·Adapter 파서·Hook은 기존 ALLOW/DENY 3필드 경로를 사용합니다.
`guard_api/receiver.py::_validate_control_result()`,
`adapter/hermes_plugin/ctrlai_adapter/policy_transport.py::_parse_policy_response()`와
`allow_hook.py::run_terminal_allow()`/`run_mcp_allow()`는 정확한 3필드를 검사합니다.
따라서 새 5필드 ALLOW/DENY도 기존 외부 경로에 그대로 전달하면 거부됩니다.
5/6필드 파서 전환 및 HTTP 통합 검증은 Receiver·Adapter 담당자와 별도 협의할 사항이며,
PD 담당자가 이 모듈까지 일괄 수정하는 작업으로 인계하지 않습니다.
Adapter의 정상 ESCALATE 수신·사용자 판단 요청 분기는 미구현·미검증 상태이며,
후속 연동에서 관련 담당자가 다시 확인해야 합니다. 기존 오류 차단을 정상 ESCALATE
대기 처리 완료로 간주하지 않습니다.
TRANSFORM 통제 응답의 실제 HTTP 전달, Adapter 정상 수신, Agent/LLM 수정 안내 전달,
원본 Tool Call 실행 제한과 수정된 새 Tool Call의 재평가 연결 역시 미완료·미검증입니다.
EN Dictionary 생성과 실제 PD 직접 호환 시험은 이 실행 경계의 완료 근거가 아닙니다.

### 남은 협의·검증 사항

- **request_id 동일성 가정:** `link_decision()`은 전달받은 `original_call.request_id`와
  `pd_response.request_id`의 일치를 요구합니다. 현재 PD 연결 함수는 D1 평가 요청에서
  original_call을 구성하므로 실제 Adapter 최초 Tool Call과 독립적으로 대조됐다는 의미는 아닙니다.
  EV의 `runtime_api/d1.py::build_d1()`은 저장된 PRE request_id/session_id/call_id를 D1에 사용합니다.
  실제 최초 요청과의 대응은 별도 통합 검증이 필요합니다. 이 동일성은 현재의 임시 제약이며
  최종 팀 계약이 아닙니다. 서로 다른 ID의 매핑 규칙도 확정·구현되어 있지 않습니다.
- **실제 원본 Call 대응:** PD 연결 함수의 original_call은 D1 body에서 구성됩니다.
  독립적으로 보관한 Adapter 원본과의 대응 및 평가 ID/digest 대조 책임을 확인해야 합니다.
- **평가 ID 대응:** 공통 EN 함수는 PD evaluation_id의 유효성만 검사합니다. D1의 evaluation_id와
  PD 결과의 대응 검사 필요 여부 및 위치는 PD 담당자가 후속 연동에서 확인합니다.
- **형식 공존:** 기존 ALLOW/DENY 3필드와 신규 Adapter 5필드, ESCALATE·TRANSFORM 6필드를 유지합니다.
  네 Decision 공통 응답 생성은 구현됐지만 PD 호출·외부 소비자 전환은 별도 작업입니다.
- **연결:** PD의 신규 공통 EN 함수 호출, 네 Decision의 실제 PD/OPA 회귀, CONTRULER API 최종 응답 경로, Adapter 정상 수신·
  사용자 판단 요청·Agent/LLM 수정 안내 전달의 구현·검증이 필요합니다. 외부 Failure 계약도 별도 협의 대상입니다.
- **Lifecycle 범위 외:** 실제 Tool 보류 적용, 원본 요청 보관, 승인·거절·무응답 처리,
  허용 후 PD 재평가 없는 재개·취소는 이 EN 결과 생성 함수가 수행하지 않습니다.
- **TRANSFORM 후속 범위:** 전용 내부 결과·외부 통제 응답 생성은 구현됐으나 Agent/LLM의 실제 수정,
  새 Tool Call 생성, 원본·신규 Call 연결 및 새 Call의 재평가 경로·원본 실행 제한은 구현·통합 검증 범위 밖입니다.
  CTRLAI-69는 원본 Tool Call과 TRANSFORM 결과의 연결 및 원본의 변경 없는 실행을 허용하지 않는
  통제 응답 생성·전달 의미를 다룹니다. 실제 Adapter 전달·수신과 원본 실행 제한은 아직 미검증입니다.
  CTRLAI-70은 팀에서 확정한 후속 흐름에 따라 변경·재요청 정보를 대상 Call에 연결하고,
  확정된 절차와 Interface에 따른 후속 통제 결과를 전달하는 범위입니다.
  변경 수행 주체와 재평가 여부·절차는 별도 합의 사항이며, CTRLAI-70이 실제 Agent 수정이나
  정책 재평가 자체를 반드시 수행한다고 확정하지 않습니다.
- **최종 Interface:** EN→Adapter 응답 형식과 REQUEST_REVISION은 현재 개발 기준입니다.
  팀 최종 승인 여부는 미확인이며 추가 합의가 필요합니다.

EN 단위 기능의 구현·검증과 전체 시스템 통합을 구분하며 CTRLAI-65·CTRLAI-69의 Jira 완료 상태는
이 문서에서 판정하지 않습니다. 공통 인터페이스 변경은 [CONTRIBUTING.md](../CONTRIBUTING.md)에
따라 관련 모듈 담당자와 영향 범위를 공유합니다.

## 과거 구현 이력

아래는 이전 README에 남아 있던 조사·검증 기록입니다. 현재 코드의 동작이나 최신 계약으로
읽지 않도록 버전·시점을 구분합니다.

### 내부 함수 호출 방식으로 전환

2026-10-18 팀 잠정 합의에서는 2026-10-20까지의 최소 연결을 CONTRULER 내부
EV→PD→EN Python 함수 호출로 정했습니다. Adapter↔CONTRULER 외부 HTTP 방향을 유지했으며
최종 배포 아키텍처를 확정한 것은 아닙니다.

이 전환 과정에서 기존 EN FastAPI REST 수신부, PendingCallStore, 관련 전용 테스트·
의존성 선언·기존 패키지의 __init__.py를 제거하고 독립 모듈을 도입했습니다.
enforcement/.gitkeep은 유지했고 당시 Mock Receiver·Adapter/Hermes/EV/PD는 변경하지 않았습니다.
당시의 PD 미통합·호출 경로 미확정 기록은 그 시점의 상태이며 현재의 기본 PD→EN 호출
구현과 구분합니다.

### 삭제된 REST 구현의 검증 기록

2026-10-18 이전 구현에서 보고한 결과입니다.

- PendingCallStore 13개 통과, FastAPI API 14개 Skip.
- 총 27개 발견, 13 PASS / 14 SKIP / FAIL 0. Skip 사유는 fastapi/pydantic/httpx 미설치.
- Python 소스 5개 구문 검사 통과. FastAPI 런타임 검증을 대신하지 않음.
- 초기 스레드 시험의 종료 정체로 중단(exit 130)한 뒤 해당 검사를 수정했고 최종 실행은 정상 종료.

삭제된 구현의 이력이며 현재 실행 가능한 시험이나 과거 102개·172개 단위 검증 결과에 포함하지 않습니다.
이후 REST 정리 작업 자체에서는 테스트를 실행하지 않았다는 기록도 유지합니다.

### 최초 Call 연결 함수 검증과 PD 프로토타입 조사

2026-10-18의 연결 함수 기록은 /usr/bin/python3 3.14.4에서 20개 통과,
실패·Skip 0개 및 새 Python 소스 2개 구문 검사 통과입니다.
ID 불일치·두 Call 분리·PD 실패·선택 메타데이터·중첩 복사 격리·I/O 감시를 검증했으며
실제 PD·OPA·HTTP·Hermes 연동 시험은 아니었습니다.

당시 저장된 `origin/feat/policy-decision-engine`의
`d4c894f3bbdd2a36a4278b1c6a1267b23b2d1878`를 조사했습니다.
진입점은 `policy-decision/engine.py::decide()`, 응답 구성은
`policy-decision/resolver/response.py`였고 dict를 반환했습니다.
별도 DecisionResult 모델은 확인되지 않았습니다.
최초 연결 테스트의 fixture는 이 Commit의 성공·실패 응답 형태를 본뜬 합성 데이터였습니다.

| 당시 PD 조사 항목 | 당시 관찰 |
| --- | --- |
| decision_id | 프로토타입 반환에 없음 |
| reason_code | 최상위 대신 reason.code |
| policy_version / matched_rule_ids | policy 객체에 중첩 |
| evaluation_digest | None 가능 |
| 판단 미생성 | decision=None + error |

당시 Draft의 evaluation_digest는 권장 문자열이었고 null 규칙은 명시되지 않았습니다.
이 차이에 맞춰 전체 Draft 모델 복제나 임의 평탄화·ID 생성을 피하고 실제 응답의
연결·보존에 필요한 검증을 도입했습니다. 이후 PD 서비스가 제공하는 필드와 혼동하지 않습니다.

당시 제공받은 **PD DecisionResult 초안** 발췌의 상태 기록은 다음과 같습니다.
앞서 설명한 **EN→Adapter 응답 계약**과는 다른 문서·경계이며 현재 최종 승인 상태를 뜻하지 않습니다.

| 당시 Draft 항목 | 당시 표시 |
| --- | --- |
| request_id, decision_id, decision, reason_code | 필수 / CONFIRMED |
| evaluation_id, policy_version | 필수 / PROPOSED |
| evaluation_digest, matched_rule_ids | 권장 / PROPOSED |
| transform | TRANSFORM 조건부 필수 / CONFIRMED |
| approval | 객체 내부 미확정 / OPEN |

TransformSpec의 target/operation 필수·evidence_refs 선택, REDACT 예시와
SCOPE_TRUNCATE/FIELD_MASK/PARAM_DEFAULT의 관계, null 허용·approval 구조는 당시 협의 대상으로
기록했습니다. 삭제된 REST 구현의 명시적 null·추가 필드 거부도 임시 선택이었으며
최종 계약으로 채택된 기록이 아닙니다. 새 ESCALATE 경로는 현재의 message 조건을 따릅니다.

### ESCALATE 기능 추가

- `894376b`: CTRLAI-65 내부 ESCALATE 결과 생성과 합성 단위 테스트 추가.
- `28d86fc`: CTRLAI-65 ESCALATE 통제 응답 생성과 합성 단위 테스트 추가.

두 Commit은 EN 함수와 테스트의 이력입니다. PD dispatcher·CONTRULER API·Adapter 연결,
실제 승인·실행 보류·재개 통합 완료를 뜻하지 않습니다.
