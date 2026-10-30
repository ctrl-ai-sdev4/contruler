# CTRL+AI Enforcement Module

## 개요 및 역할

Enforcement Module(EN)은 CONTRULER에서 Policy Decision(PD)의 결과를 원본 Tool Call과
연결하고, 후속 실행 제어에 사용할 통제 결과를 생성합니다. 구현은
[ctrlai_enforcement.py](ctrlai_enforcement.py)의 독립 Python 함수이며 표준 라이브러리만 사용합니다.

EN은 정책을 다시 판단하거나 Tool을 직접 실행하지 않습니다. HTTP 송신, 원본 요청 보관,
사용자 승인·거절 UI, 실행 재개·취소도 수행하지 않습니다. 통제 결과 생성과 실제 실행
제어·시스템 통합 완료를 구분해야 합니다.

이 문서의 로컬 소스 확인 기준은 `feat/ctrlai-63@28d86fc`입니다.
아래 검증 결과는 별도로 명시한 사용자 제공 실행 기록이며, 이번 문서 갱신에서
테스트를 실행하지 않았습니다. 이 문서는 Jira 완료 상태를 선언하지 않습니다.

## 현재 구현 현황

| 기능 | 관련 이슈 | 현재 상태 | 통합 경계 |
| --- | --- | --- | --- |
| 원본 Call과 PD 결과의 검증·연결 | CTRLAI-60 | 구현 완료·합성 단위 검증 완료 | request_id 동일성은 임시 제약 |
| ALLOW/DENY 내부 통제 결과 | CTRLAI-61 | 구현 완료·단위 및 회귀 검증 완료 | 정확한 3필드 결과 유지 |
| ESCALATE 내부 결과 | CTRLAI-65 | 구현 완료·단위 및 회귀 검증 완료 | 사용자 판단 필요 의미와 PD message 보존 |
| ESCALATE EN→Adapter v0.2 논리 응답 | CTRLAI-65 | 현재 개발 기준으로 구현·단위 및 회귀 검증 완료 | 정확한 6필드 dictionary 생성. 실제 전달·수신 통합은 미완료 |
| PD→EN 기본 Python 호출 | PD 연결 코드 | 호출 경로 존재 | 현재 ALLOW/DENY builder 사용. ESCALATE 전용 분기는 미연결 |
| CONTRULER API·Adapter·Hermes 연동 | 타 모듈 협업 | 추가 구현·협의 및 검증 필요 | 정규 최종 응답, 정상 ESCALATE 수신, 실제 보류·재개 완료를 뜻하지 않음 |

검증의 실행 환경·대상·개수는 아래 테스트 절을 기준으로 합니다.

## 주요 함수 및 인터페이스

네 함수 모두 keyword-only 인자 `original_call`, `pd_response`를 받습니다.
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
기존 3필드 결과를 v0.2 공통 5필드로 변경하지 않았습니다.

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
이 내부 함수에는 v0.2 추적 ID 필수화나 최상위 transform 혼재 거부를 추가하지 않았습니다.

### build_escalate_adapter_result()

`build_escalate_result()`의 연결·Decision·message 검증을 재사용하여 EN→Adapter v0.2
ESCALATE 응답을 생성합니다. **v0.2는 사용자 결정에 따라 채택한 현재 개발 기준이며
팀 최종 승인 계약은 아닙니다.**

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

- decision_id/evaluation_id는 이 함수에서만 필수입니다. 비문자열·빈 값·공백만 있는 값·
  UTF-8 인코딩 불가능한 값은 거부하고 검증한 PD 원래 문자열을 그대로 반환합니다.
- 원본 세 ID와 PD 응답의 스냅샷을 사용하여 추적 ID와 message를 일관된 입력에서 가져옵니다.
  ID를 생성·치환·정규화하지 않습니다.
- 최상위 transform 키가 있으면 값이 None 또는 빈 객체여도 거부합니다.
- message는 기존 내부 함수의 검증·깊은 복사를 거치며 원문을 유지합니다.
- 논리적 JSON 구조를 생성하지만 HTTP 송신이나 전체 추가 필드의 JSON 직렬화 검사는
  수행하지 않습니다. 전송 경계의 직렬화·인코딩 및 오류 처리는 후속 연동 사항입니다.

REQUEST_USER_DECISION은 원본 Call을 즉시 실행하지 않고 사용자 판단을 요청하라는
통제 지시입니다. 결과 생성 자체가 실제 보류 완료나 승인 절차 구현을 뜻하지 않습니다.

## Decision별 처리 범위

| Decision | 현재 EN 처리 | 실행·후속 처리의 경계 |
| --- | --- | --- |
| ALLOW | 기존 3필드 `ALLOW/CONTINUE` | 후속 실행 주체가 진행. EN은 직접 실행하지 않음 |
| DENY | 기존 3필드 `DENY/BLOCK` | 실제 차단 적용은 후속 실행 경계의 책임 |
| ESCALATE | 내부 3필드는 `ESCALATE`와 message, v0.2 6필드는 `ESCALATE/REQUEST_USER_DECISION` | 사용자 판단 전 원본 Call 미실행. 사용자 허용 시 원본을 PD 재평가 없이 실행하고 거부 시 미실행한다는 원칙과 실제 Lifecycle 구현은 별개 |
| TRANSFORM | linker에서 정상 Decision으로 구분. 전용 EN 결과 생성은 미구현 | 기존 ALLOW/DENY builder는 미지원 예외. ESCALATE 전용 함수도 입력 거부 |
| PD 판단 미생성 | `pd_error` 분류 또는 builder의 `PDDecisionError` | 정상 DENY·ALLOW로 바꾸지 않음 |

ESCALATE의 과거 kind 세부 유형을 승인·실행 분기에 사용하지 않습니다.
사용자 승인·거절 결과를 EN이 결정하거나 재개 기능을 제공하는 것은 아닙니다.

## 오류 및 예외 처리

| 예외 | 의미·발생 범위 |
| --- | --- |
| `DecisionLinkError(ValueError)` | 잘못된 원본/PD 입력, request_id 연결 오류, 모순된 Decision/error. ESCALATE 함수에서는 명시적 session/call 충돌·다른 Decision·message 오류도 포함. v0.2 함수에서는 추적 ID 오류·transform 혼재·처리한 복사 실패도 포함 |
| `PDDecisionError(RuntimeError)` | linker가 `pd_error`로 분류한 PD 판단 미생성을 builder가 전달. 정상 DENY가 아님 |
| `UnsupportedEnforcementDecision(RuntimeError)` | 기존 `build_allow_deny_result()`에 정상 ESCALATE/TRANSFORM이 전달된 경우. `.decision`으로 종류 구분 |

예상하지 못한 내부 연결 kind 등은 RuntimeError로 실패할 수 있습니다.
실패를 정상 DENY/BLOCK 또는 기본 ALLOW/CONTINUE로 바꾸지 않습니다.
오류 문구에는 고정된 필드명·원인을 사용하며 원본 ID·Tool 인자·PD 오류 원문을 삽입하지 않습니다.

예외는 내부 Python 호출 계약입니다. 외부 HTTP Failure JSON, 상태 코드, 재시도·복구
정책을 정의하거나 구현한 것이 아닙니다.

## 테스트 실행 방법과 검증 결과

저장소 루트에서 시작하여 다음 명령을 각각 실행합니다. 표준 라이브러리 unittest를 사용하며
이 EN 시험에는 FastAPI/Pydantic/httpx/OPA나 외부 서비스가 필요하지 않습니다.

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
```

이 작업 디렉터리에서는 `ctrlai_enforcement`를 독립 모듈로 참조합니다.
EV Core의 동명 `enforcement` 패키지와 구분하며, 위 EN 시험에는 sys.path 변경이
필요하지 않습니다.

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

### PD→EN 기본 연결과 ESCALATE 분기

로컬 확인 기준에서
[DecisionService.decide_and_enforce()](../policy-decision/service.py)는
[enforce.decide_and_enforce()](../policy-decision/enforce.py)에 위임합니다.
연결 함수는 `decide_for_enforcement()`로 PD 결과를 받고 D1 body의 세 ID로
original_call을 구성한 뒤 `build_allow_deny_result()`를 호출합니다.

따라서 **PD→EN 직접 Python 호출 경로는 존재**하지만, 확인한 코드에는
`build_escalate_adapter_result()`로 보내는 ESCALATE 분기가 연결되어 있지 않습니다.
현재 이 경로의 ESCALATE는 기존 builder의 미지원 예외로 전달됩니다.
CONTRULER 호출 계층의 실제 원본 Call 출처·패키징과 최종 응답 전달은 별도 확인 사항입니다.

### PD message의 버전 구분

로컬 `28d86fc`의
[resolver/response.py](../policy-decision/resolver/response.py)는
`success()`에서 사용자 안내 message를 생성하지 않으며 `_message()`도 없습니다.
이는 해당 로컬 버전의 관찰입니다.

별도로 확인한 GitHub main의 policy-decision/resolver/response.py에는 _message()와 success()의 ESCALATE message 생성 코드가 반영되어 있습니다. 다만 현재 EN 작업 브랜치에는 해당 최신 변경 사항이 통합되지 않았으며, 실제 PD→EN ESCALATE 연동은 검증하지 않았습니다.
이번 문서 갱신에서는 원격 조회나 Fetch를 하지 않았으므로 그 원격 Commit·본문 및
현재 EN과의 실제 호환성은 직접 재확인하지 않았습니다.
로컬 상태를 근거로 PD 전체의 최신 message 구현이 없다고 단정하지 않습니다.

### CONTRULER API·Adapter 경계

EN의 v0.2 dictionary 생성과 CONTRULER API가 이를 Adapter에 반환하는 정규 경로는
서로 다른 구현 범위입니다. 정규 최종 응답 전달은 아직 미검증입니다.
개발용 [guard_api/receiver.py](../guard_api/receiver.py)의 processor 시험 연결점을
완성된 정규 CONTRULER API와 동일하게 취급하지 않습니다.

현재 개발용 Receiver·Adapter 파서·Hook은 기존 ALLOW/DENY 3필드 경로를 사용합니다.
Adapter의 정상 ESCALATE 수신·사용자 판단 요청 분기는 미구현·미검증 상태이며,
후속 연동에서 관련 담당자가 다시 확인해야 합니다. 기존 오류 차단을 정상 ESCALATE
대기 처리 완료로 간주하지 않습니다.

### 남은 협의·검증 사항

- **request_id 동일성 가정:** PD request_id와 Adapter 원본 request_id가 같아야 현재
  linker를 통과합니다. 최종 팀 계약이 아니며 서로 다른 ID를 매핑하는 규칙은 없습니다.
- **실제 원본 Call 대응:** PD 연결 함수의 original_call은 D1 body에서 구성됩니다.
  독립적으로 보관한 Adapter 원본과의 대응 및 평가 ID/digest 대조 책임을 확인해야 합니다.
- **임시 형식 공존:** ALLOW/DENY 3필드와 ESCALATE 6필드를 유지합니다.
  v0.2의 정상 4종 공통 응답 전환은 미완료이며 호환성 협의 없이 일괄 변경하지 않습니다.
- **연결:** ESCALATE PD→EN 분기, CONTRULER API 최종 응답 경로, Adapter 수신·판단 요청
  분기의 구현·검증이 필요합니다. 외부 Failure 계약도 별도 협의 대상입니다.
- **Lifecycle 범위 외:** 실제 Tool 보류 적용, 원본 요청 보관, 승인·거절·무응답 처리,
  허용 후 PD 재평가 없는 재개·취소는 이 EN 결과 생성 함수가 수행하지 않습니다.
- **TRANSFORM 별도 작업:** 전용 통제 결과·변경·재평가 흐름을 이번 구현에 포함하지 않습니다.

EN 단위 기능의 구현·검증과 전체 시스템 통합을 구분하며 CTRLAI-65의 Jira 완료 상태는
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

삭제된 구현의 이력이며 현재 실행 가능한 시험이나 102개 검증 결과에 포함하지 않습니다.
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

당시 제공받은 **PD DecisionResult Draft v0.2** 발췌의 상태 기록은 다음과 같습니다.
앞서 설명한 **EN→Adapter v0.2 응답**과는 다른 문서·경계이며 현재 최종 승인 상태를 뜻하지 않습니다.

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
- `28d86fc`: CTRLAI-65 v0.2 ESCALATE 응답 생성과 합성 단위 테스트 추가.

두 Commit은 EN 함수와 테스트의 이력입니다. PD dispatcher·CONTRULER API·Adapter 연결,
실제 승인·실행 보류·재개 통합 완료를 뜻하지 않습니다.
