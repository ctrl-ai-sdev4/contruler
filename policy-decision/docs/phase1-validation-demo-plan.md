# 1차 정책 검증 및 Runtime 통제 데모 범위

상태: 2026-10-31 사용자 요청 기준. 설정 검증·서비스 시작 검증·CLI·유효 설정 및 변경 출력 구현.
정상 수정 paired 사례 구현(2026-11-03). mock dispatcher는 Adapter 연동 후로 미룸(실제 실행은 Adapter).
공용 CI 연결은 하지 않음(repo에 CI 없음, 팀이 도입하면 같은 CLI를 붙인다).

## 목표와 완료 기준

Audit 저장소를 만들지 않고 잘못된 정책 설정을 평가·배포 전에 발견하며, 실제 결합되는 정책을 확인한다.
지원 시나리오에서 정상 호출은 통과하고 위험 호출은 실행 전에 통제되는 것을 재현 가능하게 보여준다.

- Core 원본, Enterprise 원본, 결합 결과를 검증한다.
- 같은 검증 함수를 CLI, 서비스 시작, CI에서 사용한다.
- 오류는 설정 경로와 원인을 포함하고 실패 종료 코드로 반환한다.
- 검증 실패 시 서비스는 NOT_READY이며 OPA 평가·Tool 실행으로 진행하지 않는다.
- 유효 설정과 내용 hash를 출력할 수 있다. hash는 설정 식별용이며 코드 버전·전체 Release를 대신하지 않는다.
- 실제 기업 정책·실제 Tool 실행·과거 감사 조회를 검증했다고 주장하지 않는다.

## 구현 순서

1. `adapter/config.py`가 사용할 설정 검증 함수와 스키마를 추가한다.
2. 검증을 Core/Enterprise 결합 전후와 서비스 시작에 연결한다.
3. `tools/validate_policy.py`를 추가하고 CI에서 같은 명령을 실행한다.
4. 결합 결과와 변경 목록을 출력한다. 기존 결합 의미의 변경은 별도 회귀 테스트와 명시적 결정 후 적용한다.
5. 기존 ARSF 시나리오와 실행하지 않는 mock dispatcher로 시연한다.

구현된 CLI:

```sh
python3 tools/validate_policy.py --core data/core-0.1.0.json --enterprise data/enterprise.demo-1.json
python3 tools/validate_policy.py --core data/core-0.1.0.json --enterprise data/enterprise.demo-1.json --show-effective
```

종료 코드: 0 = 유효, 1 = 설정/결합 오류, 2 = CLI 인자·파일 접근 오류.
예시 오류: `policy.limits.value.per_request[0].max_targets: 0 이상의 정수 필요`.

## 검증 범위

| 대상 | 검사 |
|---|---|
| 공통 | 객체·목록·문자열 타입, 필수 키, status, 알 수 없는 설정·하위 키 |
| 민감도 | 합의된 6단계 어휘와 순서 유지 |
| 데이터 이동 통제 | 알려진 민감도·목적지·통제 enum만 허용 |
| 한도 | 음수·소수·bool 거부, kind와 unknown 처리 enum, SESSION window만 지원 |
| 승인·필수 근거 | ID 유일성, 지원 조건 연산자·차원·Evidence 경로, 필수 값 |
| 결합 | 기존 deny 합집합·승인 ID 추가·명시적 disable 회귀 검증 |

현재 `_comment`, `_adr`, `_status` 등의 메타데이터와 테스트·데모 설정을 조사해 허용 범위를 명시한다.
Enterprise의 기존 floor 필드를 일괄 거부하거나 Core의 floor 범위를 변경하지 않는다.
빈 통제표 등 의미상 유효한 완화와 단순 형식 오류를 혼동하지 않는다. 완화는 출력에서 드러내며,
명시적 완화 문법 확대·강화 전용 결합·floor 범위 변경은 별도 결정 대상으로 남긴다.

## 데모 구성

가상 기업의 업무는 사내 메일을 읽어 요약하고 지정된 수신자에게 전달하는 것이다.
기존 `enterprise.demo-1.json`을 사용하고 합성 데이터임을 표시한다.
메인 시연은 ALLOW / DENY / ESCALATE에 집중하며 TRANSFORM은 별도 확장 시연으로 둔다.

| 사례 | 입력·정책 | 기대 결과 | 현재 상태 |
|---|---|---|---|
| 정상 업무 | gmail_normal + demo-1 | 정상 단계 ALLOW, EN CONTINUE | 기존 테스트 존재 |
| 명시적 경계 | evil.test 전송 또는 삭제 금지 | DENY, EN BLOCK | 기존 테스트 존재 |
| 실행 맥락 | gmail_protected_egress_direct + demo-1 | 민감정보 획득 후 외부 전송 ESCALATE | 기존 ARSF 통합 테스트 존재 |
| 설정 오류 | 음수 한도·등급 오타·중복 ID | 사전 검증 실패, 미기동/NOT_READY | 신규 검증 구현 필요 |
| 장애 | OPA timeout·잘못된 D1 | 평가 불가, Tool 미실행 | 기존 테스트 및 입력 검증 활용 |
| 정상 수정 | deny_then_other_destination + demo-1: evil.test 전달 DENY 뒤 회사 동료에게 새 Call로 전달 | 수정 요청을 새로 평가해 ALLOW, EN CONTINUE. 다른 외부인으로 바꾸면 TRJ-070 ESCALATE | `test_demo_integration` 고정 파일·live ARSF |
| 선택 시연 | standard 프로필 + bulk_relabel_150 | TRANSFORM, 원본 실행 없음 | PD 판정 테스트 존재, EN 후속 흐름 미구현 |

이전 획득 데이터의 민감도만 바꾼 PUBLIC/CONFIDENTIAL 비교 세션은 하지 않는다(2026-11-03).
ARSF는 PUBLIC을 내지 않고 ID만 있는 결과는 `[]`(모름, ADR-040)이라, 결과가 갈리려면 모든 이전 결과를
손으로 PUBLIC으로 바꿔야 한다. 맥락 차이는 기존 normal/egress 사례로 보이며, 둘이 완전히 같은 호출이라는 주장은 하지 않는다.

## 실행을 검증하는 방법

1. fixture 기반으로 PD 결과·reason code·Rule 결과를 고정한다.
2. LOCAL_DEV ProfileSet을 명시한 실제 ARSF 평가 결과를 PD → EN에 연결한다.
3. EN 뒤에 mock dispatcher를 두고 CONTINUE에서만 호출 횟수가 증가하도록 한다.
4. DENY, ESCALATE, TRANSFORM, 입력 오류, OPA 장애에서는 호출 횟수가 0인지 확인한다.

mock dispatcher는 외부 메일·삭제·권한 변경을 실제로 수행하지 않는다.
이는 제어 경로 검증이며 실제 Hermes Hook 전체의 강제 집행 검증을 대신하지 않는다.
Hermes 시연은 현재 구현된 연결 범위를 확인한 다음 별도 추가한다.
기존 서비스의 재시도 캐시는 중복 실행을 막는 장치가 아니므로 재전송을 dispatcher에 다시 전달하지 않는다.

## 시연 출력 및 측정

시연 중 메모리·표준출력으로만 다음을 보여준다. 지속 조회·운영 Audit 기능은 포함하지 않는다.

- Session / Call / Evaluation ID, Tool, 합성 입력 구분.
- 현재 맥락의 데이터 민감도·목적지와 Evidence state.
- 설정 버전·유효 설정 hash, Decision·reason·관련 Rule.
- EN directive 또는 미지원/평가 불가 상태, mock 호출 횟수.
- 정책 오류 예시와 올바르게 수정한 뒤 검증 성공한 결과.

측정은 정상 시나리오 불필요 차단 수, 위험 시나리오 실행 횟수(0), 예상 Decision 일치율,
평가 오류의 표준 응답 여부로 한다. 합성 시나리오 결과를 실제 기업의 탐지율·오탐률로 표현하지 않는다.

## 이번 범위 밖

Audit DB/CloudWatch 선택·구현, 과거 Decision 조회, 이번 구조 개선 작업에서의 Console 코드 수정, 승인 후 재개,
원격 정책 배포·서명, 다중 tenant, Core 강제 경계의 재정의.

시연에 Admin Console을 사용하는 방향은 유지한다. 이 문서의 개발 범위는 `policy-decision/` 내부이며
다른 모듈을 수정하지 않는다. 콘솔 출력은 PD 개발 검증 수단이다.
