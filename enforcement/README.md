# CTRLAI-60 (E1-1): 내부 Decision 연결

## 현재 상태와 팀 잠정 합의

2026-10-18 팀 잠정 합의에 따라 **2026-10-20까지의 최소 구현은 Guard 내부
EV → PD → EN을 Python 함수 호출로 연결**합니다. 이후 필요하면 HTTP 방식으로
변경할 수 있으며, 이번 결정은 최종 배포 아키텍처 확정이 아닙니다.

Adapter ↔ Guard의 외부 HTTP 통신 방향은 유지합니다.
Guard는 실제 Tool을 직접 실행하지 않습니다.

기존 Enforcement FastAPI REST 수신부와 PendingCallStore는 위 내부 호출 방식에
불필요하여 이번 단계에서 정리했습니다. 관련 전용 테스트, 의존성 선언과
기존 enforcement 패키지의 __init__.py도 제거했습니다.
enforcement/.gitkeep은 유지합니다. 기존 Mock Receiver와 Adapter/Hermes/EV/PD
코드는 변경하지 않았습니다.

REST 정리 이후 ctrlai_enforcement.py의 link_decision()과 새 단위 테스트를 추가했습니다.
원본 Tool Call과 PD 응답을 함께 받아 식별자를 대조하고 연결 정보를 반환하는
독립 함수입니다. HTTP, 대기 저장소, 실제 Tool 실행/차단 기능은 없습니다.
현재 함수·반환 형태는 최소 연동용 내부 인터페이스이며 최종 외부 API 계약이 아닙니다.
실제 EV → PD → EN 연동이나 ALLOW/DENY E2E의 완료를 뜻하지 않습니다.

## 이전 REST 구현의 검증 이력

2026-10-18 이전 REST 기반 구현에서 보고한 최종 테스트 결과는 다음과 같습니다.

- PendingCallStore 단위 테스트 13개 통과.
- FastAPI API 테스트 14개 Skip: fastapi/pydantic/httpx 의존성 미설치.
- 전체 27개 발견, 13개 통과, 14개 Skip, 실패 0개.
- Python 소스 5개 구문 검사 통과. FastAPI 런타임 검증을 대신하지 않음.
- 초기 스레드 기반 테스트의 종료 정체로 실행을 중단한 이력(exit 130)이 있었으며,
  해당 검사를 수정한 뒤 위 최종 실행은 정상 종료함.

이것은 **삭제된 이전 구현의 이력**입니다. 새 내부 함수 호출 방식의 통과 결과나
현재 남아 있는 실행 가능한 테스트를 뜻하지 않습니다.
이전 정리 작업에서는 테스트를 실행하지 않았습니다. 새 구현의 검증은 아래와 별개로 기록합니다.
실제 PD/Hermes 연동, Tool 실행·차단 및 ALLOW/DENY E2E도 미검증입니다.

## 계속 유지하는 미확정 가정

**DecisionResult.request_id는 Adapter가 생성한 원본 request_id와 동일하다고
임시 가정합니다. 팀에서 확정된 계약은 아닙니다.**

함수 설명에도 이 가정을 명시했습니다. 원본 request_id/session_id/call_id는
비공백 UTF-8 문자열인지 검증하고 앞뒤 공백을 포함해 원문 그대로 반환합니다.
PD 응답의 request_id와 정확히 일치해야 하며, 다른 두 ID는 원본 Call에서만 가져옵니다.
누락된 식별자를 임의 생성하거나 다른 Call의 값으로 대체하지 않습니다.

## PD 프로토타입과 Draft v0.2의 차이

PD 프로토타입은 feat/policy-decision-engine 브랜치에 있습니다.
앞선 읽기 전용 조사에서는 로컬 작업 브랜치 대신 저장된
origin/feat/policy-decision-engine 참조의 다음 커밋을 확인했습니다.

- 조사 커밋: d4c894f3bbdd2a36a4278b1c6a1267b23b2d1878
- 실제 진입점: policy-decision/engine.py의 engine.decide()
- 실제 성공/실패 응답 구성: policy-decision/resolver/response.py
- 반환 타입은 dict이며 별도 DecisionResult 모델은 확인되지 않음.

이는 조사한 프로토타입의 상태이며 최종 팀 계약이나 원격 최신 상태를 보장하지 않습니다.

| 항목 | 제공받은 DecisionResult Draft v0.2 | 조사한 PD 프로토타입 |
| --- | --- | --- |
| Decision 식별자 | decision_id 필수 | decision_id 누락 |
| 대표 사유 | 최상위 reason_code | reason.code에 중첩 |
| 정책 버전 | 최상위 policy_version | policy.policy_version에 중첩 |
| 매칭 규칙 | 최상위 matched_rule_ids | policy.matched_rule_ids에 중첩 |
| evaluation_digest | 권장 string, null 규칙 미명시 | None 가능 |
| 평가 불가 | 정상 Decision 입력과 구분 필요 | decision: None + error 반환 |

**decision: None + error는 정상 DENY가 아니라 평가 불가 실패입니다.**
이를 정상 Decision이나 실행 허용으로 간주하지 않습니다.
실패 시 실제 실행 통제 책임과 전달 형식은 후속 계약에서 정해야 합니다.

기존 EN 검증 모델은 Draft v0.2에 맞춰 작성되어 PD 프로토타입 반환값과
그대로 호환되지 않았습니다. 이번 구현은 사용자 지시에 따라 조사 커밋의 실제
응답 구조를 2026-10-20 최소 연동용으로 잠정 사용합니다. 모델을 복제하거나
reason/policy 등을 평탄화하지 않으며, 없는 decision_id를 생성하지 않습니다.
이는 Draft 변경이나 최종 팀 계약 확정을 뜻하지 않습니다.

### Draft v0.2 원문 상태 기록

아래 구분은 사용자가 제공한 Draft v0.2 발췌의 기록입니다.
이번 정리로 PROPOSED/OPEN 항목을 최종 확정하거나, 프로토타입을 최종 계약으로
승격하지 않았습니다.

| 필드 | Draft 요구 | Draft 상태 |
| --- | --- | --- |
| request_id, decision_id, decision, reason_code | 필수 | CONFIRMED |
| evaluation_id, policy_version | 필수 | PROPOSED |
| evaluation_digest, matched_rule_ids | 권장 | PROPOSED |
| transform | TRANSFORM일 때 필수 | CONFIRMED |
| approval | object, 내부 구조 미확정 | OPEN |

Decision 4종은 ALLOW / DENY / ESCALATE / TRANSFORM입니다.
TransformSpec의 target/operation은 필수, evidence_refs는 선택입니다.
REDACT 예시와 SCOPE_TRUNCATE/FIELD_MASK/PARAM_DEFAULT의 관계,
null 허용 규칙, approval 내부 구조는 여전히 별도 합의가 필요합니다.
삭제된 REST 구현의 명시적 null·추가 필드 거부 규칙은 임시 구현 선택이었으며
최종 계약으로 채택된 것이 아닙니다.

## 내부 함수와 반환 구조

`link_decision(*, original_call, pd_response)`는 두 mapping을 받습니다.
원본 Call에는 request_id/session_id/call_id가 필요하고 PD 응답에는
일치하는 request_id와 decision이 필요합니다. 그 외의 응답 필드를 새로 필수화하지 않습니다.

반환 dictionary는 다음 세 항목으로 구성됩니다.

- kind: 정상 4종 Decision은 "decision", decision=None + 유효 error 객체는 "pd_error".
- tool_call: 원본 request_id/session_id/call_id만 담은 새 dictionary.
- pd_response: 중첩 구조와 원래 필드를 보존한 응답의 deepcopy.

kind="decision"은 Tool 실행 허용이나 실행 사실이 아닙니다.
DENY도 정상 정책 판단에 해당하므로 kind="decision"입니다.
kind="pd_error"는 정책 판단을 할 수 없었던 PD 실패이며 DENY로 바꾸지 않습니다.
평가 실패의 실제 실행 통제는 이번 함수의 책임이 아닙니다.

형식 오류와 request_id 불일치는 DecisionLinkError(ValueError)로 거부합니다.
오류 문구는 알려진 필드명/원인만 담고 입력 ID/PD 오류 원문을 포함하지 않습니다.
정상 Decision에 error 키가 함께 있는 모순된 응답도 거부합니다.

error는 비어 있지 않은 객체인지 확인합니다. reason/policy는 제공될 경우 객체인지,
evaluation_digest는 제공될 경우 문자열 또는 None인지 검사합니다.
reason.code/policy.policy_version의 세부 의미나 전체 PD Schema를 재검증하는 모델은
만들지 않습니다. unknown 필드를 제거하지 않으며 임의 필드 변환/보충도 하지 않습니다.
TRANSFORM/ESCALATE의 수신만 구분하고 transform/approval을 새 필수 필드로 요구하지 않습니다.
이것은 현재 프로토타입 연동 경계이며 최종 null/오류 계약으로 확정한 규칙이 아닙니다.

입력에 쓰지 않으며 반환 응답은 깊은 복사본입니다. 입력과 반환값을 나중에 변경해도
다른 쪽의 중첩 데이터가 바뀌지 않습니다. 결과를 기억하지 않는 함수이므로
과거 중복/상충 Decision 감지, 재시도, timeout, 감사 이력 기능은 없습니다.

## 새 내부 함수 검증

표준 라이브러리만 사용하며 FastAPI/Pydantic/httpx와 OPA가 필요하지 않습니다.
동일 이름의 EV Core enforcement 패키지를 import하지 않고 고유 이름의 독립 모듈을
테스트하기 위해 아래 작업 디렉터리에서 실행합니다. 테스트나 구현에서 sys.path를
변경하지 않습니다.

```bash
cd /home/yeong/projects/guard/enforcement
python3 -B -m unittest discover -s tests -p 'test_link_decision.py' -v
```

실제 검증 결과 (2026-10-18, /usr/bin/python3 3.14.4):

- 위 새 테스트 명령으로 20개 실행: **20개 통과 / 실패 0개 / Skip 0개**.
- 원본 ID 검증·불일치 거부, ALLOW/DENY 연결, 역순 두 Call 구분,
  PD 실패 구분, 미지원 Decision 및 모순된 응답 거부를 검증했습니다.
- 중첩 응답·None digest 보존, 새 필수 메타데이터를 요구하지 않음,
  입력/반환/별도 결과의 데이터 격리를 검증했습니다.
- subprocess/os.system/socket 호출 감시와 반환 구조 검사에서
  Tool 실행·네트워크 호출·EN 통제 결과를 생성하지 않음을 확인했습니다.
- 신규 Python 소스 2개를 compile()로 구문 검사했고 통과했습니다.
- 이 결과는 새 독립 함수의 합성 단위 검증이며, 이전 REST 테스트와 별개입니다.

fixture는 PD 커밋 d4c894f3bbdd2a36a4278b1c6a1267b23b2d1878의
resolver/response.py 성공·실패 반환 형태를 본뜬 합성 데이터입니다.
실제 PD·OPA·Hermes·HTTP를 호출하지 않으며 정책 판단의 정확성을 검증하는 테스트가 아닙니다.
TRANSFORM의 합성 수신 테스트는 현재 PD가 해당 최종 Decision을 실제 생성한다는 증거가 아닙니다.

## 완료 판단과 남은 연동

이번 요청의 E1-1 최소 기준인 원본 Call과 응답의 검증·연결 및 합성 단위 테스트는
충족했습니다. Jira 상태를 변경한 것은 아닙니다. 실제 팀 연동까지 Jira 완료 기준에
포함한다면 아래 미검증 항목을 별도로 완료해야 하므로 통합 완료로 판정할 수 없습니다.

- 현재 브랜치에는 실제 PD 프로토타입 코드가 통합되어 있지 않습니다.
- 독립 테스트에서는 enforcement/를 작업 디렉터리로 사용하므로 모듈을 찾을 수 있습니다.
  실제 Guard 호출 조정 계층에서 고유 모듈을 import하는 경로/패키징은 아직 미확정입니다.
  EV Core의 enforcement와 같은 이름을 만들거나 sys.path를 임의 변경하지 않았습니다.
- 실제 EV/PD와 동일 프로세스의 import·호출, 원본 Adapter ID 전달 및 PD 연동은 미검증입니다.
- request_id 동일성, 최종 PD 응답 계약, evaluation_id/digest 대조 책임과
  PD 실패 전달 방식은 팀 협의가 남아 있습니다.
- E1-2는 연결된 정상 Decision과 PD 실패를 구분하여 통제 결과를 생성해야 합니다.
  E1-3/Guard 호출 조정 계층이 이후 Adapter 반환을 연결해야 합니다.

EV/PD/Adapter/Hermes/Mock Receiver는 변경하지 않았고 실제 Tool 실행/차단,
패키지 설치, 서버 실행, E1-2/E1-3 구현은 수행하지 않았습니다.


## CTRLAI-61 (E1-2): ALLOW/DENY 내부 통제 결과

위 E1-1 개발 이력과 당시 미구현 기록은 유지합니다. E1-2에서는 기존
`link_decision()`의 계약을 변경하지 않고 다음 전용 함수를 추가했습니다.

`build_allow_deny_result(*, original_call, pd_response)`는 두 mapping을 받아
내부에서 반드시 `link_decision()`으로 검증·Call 연결을 수행합니다.
임의의 연결 결과 dictionary를 직접 받는 입력 경로는 없습니다.

아래 결과는 **임시 내부 계약이며 최종 외부 HTTP Schema가 아닙니다.**
반환값에는 다음 세 필드만 있습니다.

| 필드 | 의미 |
| --- | --- |
| tool_call | 원본 request_id/session_id/call_id를 그대로 보존한 dictionary |
| decision | 정상 ALLOW 또는 DENY |
| directive | ALLOW는 CONTINUE, DENY는 BLOCK |

CONTINUE는 후속 실행 진행 지시이며 Tool 실행 완료·성공을 뜻하지 않습니다.
BLOCK은 후속 실행 차단 지시이며 실제 차단 완료 사실을 뜻하지 않습니다.
PD의 session_id/call_id 메타데이터는 원본 ID를 덮어쓰지 않습니다.
입력을 변경하지 않으며 반환 결과와 입력, 별도 호출 결과 사이에 변경을 공유하지 않습니다.

실패와 집행 미지원 상태는 정상 통제 결과를 생성하지 않고 구분합니다.

- `DecisionLinkError`: 기존 연결 검증 예외를 그대로 전달합니다.
- `PDDecisionError`: `kind="pd_error"`인 PD 판단 실패입니다. 정상 DENY가 아닙니다.
- `UnsupportedEnforcementDecision`: ESCALATE/TRANSFORM은 유효한 정책 Decision이지만
  E1-2 집행 범위 밖입니다. 예외의 `decision` 속성으로 둘을 구별합니다.
- 예상하지 못한 연결 kind 또는 Decision은 `RuntimeError`로 실패합니다.
  기본 ALLOW나 CONTINUE로 대체하지 않습니다.

이 예외들은 내부 Python 호출용이며 외부 HTTP Error Schema, Error Code 또는
Failure 복구 정책을 정의하지 않습니다. 기존 request_id 동일성 가정과
최종 PD/외부 인터페이스 계약의 미확정 상태도 유지합니다.

E1-3 HTTP 응답 구성·전송, Hermes 실제 실행·차단, ESCALATE 승인·재개,
TRANSFORM 변경 처리는 범위 밖입니다. 실제 EV/PD/Adapter 통합 및
ALLOW/DENY E2E는 미검증이며, 내부 함수 구현·합성 단위 검증과 구분합니다.
