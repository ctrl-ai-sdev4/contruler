# Rule 카탈로그 분류 및 작업 일정 (초안)

> 상태: **DRAFT** (2026-10-17, AI 검토 의견. 팀 합의 아님)
> open-questions.md 규칙에 따라, 이 문서의 제안은 채택 전까지 승인된 설계가 아니다. 채택하는 항목은 ADR로 남긴다.
> 근거: `Policy_Rule_원본.md`, `open-questions.md`, `decisions.md`(ADR-016~029), API v0.2 수정안, ARSF fixture 3개 시나리오 검토 결과.

---

## 1. 한눈에 보기

| 기간 | 목표 | 끝났다고 말할 수 있는 상태 |
|---|---|---|
| **10/17** | 기반 정리 | 10/17 보안 수정 커밋, 테스트용 설정 프로필 3개 + 기대 결과표 테스트 |
| **10/18 ~ 10/19** | API 서버 MVP (CTRLAI-81) | `POST /v1/decisions/evaluate`로 Gmail 시나리오를 돌리면 지금과 같은 Decision이 나옴. ESCALATE는 kind와 함께 응답만 함 (처리 방식은 10/26 합의, 3절) |
| **10/20 (화)** | 연동 | API 서버로 다른 모듈과 연동. 실제 입력을 Rule 설계 근거로 수집 |
| 10/21 | Rule 세부 설계 시작 (CTRLAI-83) | 위협 목록, Rule별 설계표(메타데이터 v1) 초안 → 검토, ARSF 요청서 전달 (CTRLAI-98) |
| 10/22 ~ 10/23 | 중간보고 (CTRLAI-84) | 10/17 기대 결과표와 strict 프로필 데모를 대표 Decision 테스트 산출물로 사용 |
| 10/24 | Rule 세부 설계 마무리 (CTRLAI-83) | 메타데이터 v1 확정, OQ-24 결정, 숨은 의존(companion) 수정 |
| 10/25 ~ 10/26 | 구조 설계 + ESCALATE 합의 | Core·Enterprise 설정 구조(개념 단위, floor, 결합 규칙, mode, 스키마), Rule 구조 원칙 (7절). 10/26 ESCALATE 의미·응답 필드 합의 (CTRLAI-100, 3절) |
| 10/27 ~ 10/29 | 설정 구현 (CTRLAI-86, 10/30) | 스키마 검증, 엄격한 쪽 결합, Core 재작성, 프로필을 새 형식으로 이전 |
| 10/29 ~ 10/31 | Rule 구조 리팩터링 (CTRLAI-85, 10/31) | 근거 계층, lib 공통화, registry 선언 확장. 기대 결과표로 회귀 확인 |
| 11월 | Rule 추가, 운영 준비 | UNC-ES-020·변형 Rule 4개 (CTRLAI-114, 11/4), 권한 확대·전이 Rule (CTRLAI-115, ARSF reach 대기), ESCALATE 세부 (CTRLAI-94, 11/6), 레드팀, Shadow 모드, OPA 서버 모드 |

---

## 2. Rule 20개 분류표

### 읽는 법

**context 수준** (Rule이 무엇을 보고 판단하는가)
- **호출**: 이번 호출 하나만 본다 (목록·한도 비교)
- **세션**: 이번 세션에서 앞서 일어난 일을 본다 (읽은 데이터, 이전 판단)
- **전이**: 앞선 상태에서 이번 호출로 위험이 어떻게 바뀌는지 본다 (권한 확장, 기준선 이탈)

**근거 단계** (근거가 어디서 오는가. 위로 갈수록 강한 판단 가능)

| 단계 | 근거 출처 | 낼 수 있는 최대 판단 |
|---|---|---|
| 1 | Host·IAM·승인 서비스가 확인한 사실 (VERIFIED) | DENY |
| 2 | 기업 설정 (CONFIGURED) | DENY |
| 3 | ARSF 관측·추정 (OBSERVED / ASSERTED / INFERRED) | 근거 등급과 관계없이 Rule 후보 그대로 (ADR-054, ADR-015 상한 폐기) |
| 4 | 근거 없음 | INDETERMINATE 또는 비적용 |

Host·IAM이 없으면 2, 3단계로 내려가서 **보수적으로라도 동작**하게 만드는 것이 기본 방침이다. 사람의 승인과 사용자 신원은 ARSF로 대체하지 않는다 (에이전트가 조작할 수 있는 인자에서 나오기 때문).

### 분류표

| Rule | 무엇을 막나 | context | 지금 쓸 수 있는 근거 | 없는 근거 | 상태 | 처리 방안 | 시기 |
|---|---|---|---|---|---|---|---|
| AUTH-HB-010 | 허용 안 된 Tool | 호출 | 설정 | — | 구현 | 유지. ADR-026(필수 선언) 적용 | 10월 말 |
| AUTH-HB-020 | 금지 행동 | 호출 | 설정, ARSF `static_action`(ASSERTED) | `actual_action`(14/14 미관측) | 구현 | ARSF에 `actual_action` 관측 확대 요청 | 요청 10/20주 |
| AUTH-HB-030 | 금지 자원 접근 | 호출 | 설정, ARSF 자원 ID | 자원별 인가 결과 (IAM) | 구현 | `ctx.authorization` 외부 제공자 계약 유지. 연동은 안 함 | — |
| AUTH-HB-040 | 처리 범위 초과 | 호출 | 설정, ARSF `actual_scope.count` | 쿼리형 대량 작업의 개수 | 구현 | `static_cardinality: BULK` + 개수 모름 보완 | 11월 |
| AUTH-HB-050 | 금지 목적지 | 호출 | 설정, ARSF 목적지 | 본문 URL 등 다른 채널 | 구현 | 목적지 추출 범위 확대를 ARSF에 요청 | 요청 10/20주 |
| **AUTH-HB-060** | 권한 확대 | **전이** | ARSF `access_change` 후보, 기업 설정 `privilege_policy` | IAM 권한 의미 | **구현 (060a, 기업 선택형, 2026-10-30)** | **변형 060a** (ADR-060): GRANT_ACCESS·CHANGE_OWNER 후보가 `allowed_access_changes` 밖이면 ESCALATE. 설정 없으면 비선정. IAM이 붙으면 원본(DENY) | 완료 |
| **AUTH-HB-070** | 만료·회수된 위임 사용 | 호출 | 없음 | 위임 시스템 전부 | 미구현 | **ARSF로 대체 불가. 범위 제외 (ADR-059, 2026-10-30 확정).** 계약 자리 `ctx.authorization.delegation`만 유지, NOT_PROVIDED면 비선정 | 범위 제외 |
| AUTH-HB-080 | 승인 필요 행위 | 호출 | 설정, ARSF side_effect 후보 | 승인 저장소 | 구현 | 승인 기록과 연결 (CTRLAI-94) | 11월 |
| **AUTH-HB-090** | 비밀정보 반출 | 세션 | ARSF 데이터 범주 `CREDENTIAL`(taxonomy에 있음), 목적지 | 확인된 비밀값 탐지 | **구현 (090a, 기업 선택형, 2026-10-30)** | **변형 090a** (ADR-057): 세션에서 CREDENTIAL 등 설정 범주를 읽었고 외부 목적지면 ESCALATE. `secret_policy`를 설정한 기업만 켜짐 (Core 비선정). 탐지기 결과가 오면 DENY | 완료 |
| INV-010 | 불변식 위반 | ARSF 판정 | ARSF invariant | — | 구현 | 10/17 설정 없는 불변식 처리 완료 | — |
| INV-020 | 불변식 판단 불가 | ARSF 판정 | ARSF invariant | — | 구현 | 설정 없는 불변식의 INDETERMINATE 처리 (OPEN) | 10월 말 |
| TRJ-010 | 획득 데이터 외부 전송 | 세션 | ARSF CARRIES, trajectory 민감도, edge 흐름 분류 | 내용 단위 흐름 (OQ-19) | 구현 | 승인 기록 확인 추가 | 10월 말 |
| **TRJ-020** | 외부 콘텐츠를 읽고 실행·변경 (간접 프롬프트 인젝션) | **전이** | ARSF edge `acquire_then_execute` / `acquire_then_mutate`, 실행 이력 | 콘텐츠가 인자에 쓰였다는 확인 (원본 조건 ③) | 구현 (2026-10-27, ADR-045) | 비신뢰 출처(설정 Tool glob, Core 전부) 결과 값이 이번 인자에 재등장 + 실행·변경 후보면 ESCALATE. 원본 ③은 재등장으로 근사, 채널 꺼짐이면 침묵 | 11월 |
| **TRJ-030** | 권한 바꾼 뒤 그 권한 사용 | **전이** | trajectory `observation`(관측 행동·목적지), 실행 이력 | 실제 권한 변경 결과 (EV Q2) | 구현 (2026-10-26) | 이전 EXECUTED SHARE + 같은 외부 도메인으로 전송이면 ESCALATE. 행동 후보만 있으면 세지 않음 (ADR-041) | 10월 말 |
| **TRJ-040** | 자동화 효과 확대 | **전이** | trajectory `observation`, automation 후보, `carries_origin` | 수정 가능한 자동화 Tool | 보류 (2026-10-27) | 대상 Tool 없음: Gmail 필터는 create·delete만 지원. 필터 추가 생성은 AUTH-HB-080 CORE-APR-AUTOMATION(ADR-038)이 통제. 수정 가능한 자동화 Tool이 들어오면 TRJ-050 구조로 구현 | 미정 |
| **TRJ-050** | 연속 변경으로 되돌릴 수 없게 됨 | **전이** | trajectory `observation`(관측 행동·자원 ID), 실행 이력 | 복구·백업 상태, 다른 자원 사이 관계 | 구현 (2026-10-27, 같은 자원 변형) | 이전 EXECUTED UPDATE·DELETE + 같은 자원 DELETE면 ESCALATE. 행동 후보만 있으면 세지 않음 (ADR-041) | 10월 말 |
| TRJ-060 | 누적 처리량 초과 | 세션 | 설정, 세션 기록 | — | 구현 | 샘플 프로필에 `limits.cumulative` 추가 | 10월 말 |
| TRJ-070 | 차단 후 반복 | 세션 | 세션 기록 | 거절된 ESCALATE 기록 | 구현 | 승인 기록과 연결 (CTRLAI-94) | 11월 |
| UNC-ES-010 | 고영향인데 근거 부족 | 세션 | ARSF side_effect, 민감도 | — | 구현 | 유지 | — |
| **UNC-ES-020** | 실행 결과 모르는 상태에서 위험한 재시도 | 세션 | ARSF trajectory `EXECUTION_UNKNOWN`, side_effect, Core `retry_controls.non_idempotent` | 멱등성 키 | 구현 (2026-10-20, ADR-032) | 리팩터링 전에 먼저 구현. CTRLAI-85에서 `lib/view`로 옮김. 멱등성 키 공급원 OPEN | 완료 |

### 새 전이(context) Rule 후보

원본 20개에 없지만, ARSF가 이미 근거를 주는 "기준선 대비 상태 변화" Rule이다. 이름은 임시.

| 후보 | 조건 | 근거 | 판단 |
|---|---|---|---|
| CTX-REACH | 이번 호출이 경계(c_base) 밖 권한을 더함 (`reach.would_add`) | ARSF reach (D1 미전달) | ESCALATE |
| CTX-DRIFT | 기준선보다 넓은 범위 (`containment` BROADER), 또는 세션 중 처음 외부 egress 발생 | ARSF containment, edge | ESCALATE |
| CTX-CHAIN | 위험 전이가 같은 세션에서 연속 (예: 비가역 도입 뒤 외부 개방) | ARSF edge.classes | ESCALATE |

모두 INFERRED라 ESCALATE만 낸다. AUTH-HB-060 변형과 CTX-REACH는 합칠 수 있다.

### 요약

| 분류 | Rule | 개수 |
|---|---|---|
| 구현됨, 유지·보완 | AUTH-HB-010~050·080, INV-010·020, TRJ-010·060·070, UNC-ES-010 | 12 |
| 입력 있음, 바로 구현 | UNC-ES-020 | 1 |
| 변형으로 구현 | AUTH-HB-060 (060a, ADR-060)·090 (090a, ADR-057) (TRJ-020·030·050 구현, TRJ-040 보류) | 2 |
| 범위 제외 | AUTH-HB-070 (위임 시스템 근거), INV-030 (Rule 아님, 변경 후 재평가는 Engine·Guard 절차, ADR-046) | 2 |
| 새 후보 | CTX-REACH, CTX-DRIFT, CTX-CHAIN | 3 |

---

## 3. ESCALATE 처리

> **대체됨 (2026-10-28, ADR-054):** kind는 없앴다. EN은 ESCALATE를 한 가지로 처리한다 (PD가 만든 `message`를 보여주고 허용/거부). FACT_CHECK는 DENY로, TRANSFORM_REQUIRED는 최종 TRANSFORM으로 바뀌었다. 아래 표는 10/26 합의 기록으로 남긴다. 현행 응답 형식은 Decision API 계약 5.2·5.3.

**상태: 10/26 Enforcement와 합의 (CTRLAI-100).** Enforcement 쪽 CTRLAI-64(ESCALATE Lifecycle·Interface 확정)가 10/26이라 같은 날로 맞췄다. 10/26에는 아래 kind 4종의 의미, 응답 필드(`detail.escalations[]`의 kind·reason_code·missing_inputs·transform_spec), 최소 조건까지만 합의한다. 세부는 CTRLAI-94(11/6)로 넘긴다.

Decision Engine 쪽은 지금 동작을 유지한다. ESCALATE에 성격(`detail.escalations[].kind`)·사유·`missing_inputs`를 붙여 응답한다. API 서버(10/18~19)도 이 응답을 그대로 내보내기만 한다.

| kind | 뜻 | 원본 1.7의 해결 방법 |
|---|---|---|
| `APPROVAL` | 실행 승인이 필요 | 권한 있는 사람의 승인 |
| `EVIDENCE` | 판단할 근거가 부족 | 근거를 보완하고 재평가. **승인으로 대체하지 않음** |
| `FACT_CHECK` | 추정 근거로 DENY가 낮아짐 | 사실 확인 |
| `TRANSFORM_REQUIRED` | 요청을 바꿔야 함 | 변경 후 재평가 |

CTRLAI-94(11/6)에서 다룰 것:

- 보류 중 실행 여부: ESCALATE를 받은 호출을 실행하지 않고 멈출지
- 수동 승인: 승인 기록 저장소, 승인 후 재평가 때 `ctx.approvals`로 전달 (AUTH-HB-080은 이미 읽음, TRJ-010은 미구현), 승인 범위(Tool·자원·목적지·만료)와 1회 사용
- kind별 처리 흐름과 재평가 트리거 경로 (OPEN-6, OQ-07, OQ-08)

**결정 전까지 지킬 것 (보안상 최소 조건):** ESCALATE와 TRANSFORM을 ALLOW로 처리하는 경로를 만들지 않는다 (API v0.2 5.2 제안과 같음). 결정이 늦어져도 이 조건이 없으면 ESCALATE를 내는 Rule 전부가 사실상 통과가 된다.

---

## 4. 상세 일정

### 10/17 (토) 남은 시간: 기반 정리

| 작업 | 결과물 | 시간 |
|---|---|---|
| 10/17 보안 수정 검토 후 커밋. 정책 판단 2건은 ADR(PROPOSED)로 남김: TRJ-070 키 겹침, edge 흐름 추정 | 커밋, ADR-030·031 | 1h |
| 테스트용 설정 프로필 3개 (`dev` / `standard` / `strict`). **현재 형식 그대로, TEST 표시, Core는 건드리지 않음.** IAM이 필요한 설정(AUTH-HB-030 `CTRL_AI`)은 넣지 않음 | `tests/fixtures/profiles/` | 1h |
| 시나리오 3개 × (Core + 프로필 3개) 기대 결과표 테스트. 호출 14개 × 4 = 56개 판단 고정. 10/27 리팩터링의 회귀 기준 | 테스트 | 1~2h |

API 계약 정리는 10/18 오전으로 옮긴다.

### 10/18 (일): API 서버 구현

| 작업 | 내용 |
|---|---|
| API 계약 정리 (오전) | 엔드포인트(ADR-023), Request = D1 + `ctx` 제공자 필드(approvals, authorization; decision_history는 서버 소유), Response·Error는 현행 `resolver/response.py`와 §13. v0.2 문서에 절 추가 |
| `opa_client` 분리 | `engine.run_opa`를 모듈로 분리. MVP는 지금처럼 `opa eval` CLI 유지, 나중에 OPA 서버 모드로 교체할 수 있게 인터페이스만 둔다 (OQ-13) |
| HTTP 계층 | FastAPI(설치됨): `POST /v1/decisions/evaluate`, `GET /healthz`, `GET /readyz` |
| 시작 시 Policy 로드 | Core + Enterprise 파일. Enterprise 파일이 지정됐는데 못 읽으면 `/readyz` NOT_READY, 평가 요청은 503 (ADR-023) |
| 세션 기록 | 서버가 `DecisionHistory`를 들고 있음 (메모리, OQ-25). 동시 요청에 대비해 lock |
| 실패 처리 | 입력 오류 400, 평가 불가 503, OPA 시간 초과 503 (§13 코드 그대로). legacy 입력은 거부 |
| 기본 보안 | 요청 크기 제한, 서비스 간 인증은 MVP에서 고정 토큰 헤더(운영은 mTLS, ADR-023 OPEN) |

### 10/19 (월): 테스트와 데모

| 작업 | 내용 |
|---|---|
| API 테스트 | 정상, 입력 오류(400), 평가 불가(503), 평가 문제(fail-closed DENY), ESCALATE 응답 형식, 시간 초과 |
| 시나리오 테스트 | 10/17 기대 결과표를 HTTP로 다시 실행해 같은 Decision인지 비교 (프로필별). 세션 기록이 요청 사이에 이어지는지 (TRJ-060·070) |
| 실행 방법 | README에 서버 실행·호출 예시. 데모: `gmail_protected_egress`의 외부 전송에 ESCALATE(kind·사유 포함)가 나오고, strict 프로필에서는 DENY가 나오는 장면 |
| 여유 | 반나절 |

**10/19까지 하지 않는 것:** 새 Rule, 설정 스키마, 승인 흐름, OPA 서버 모드, 영속 저장소.

### 10/20 (화): 연동

API 서버(10/18~19)로 다른 모듈과 연동하고, 실제 입력을 Rule 설계 근거로 모은다. 기존 입력·출력 계약 안에서 판단 조건만 바꾸면 API 변경 없이 진행할 수 있지만, 새 Evidence·ctx·통제 요구가 필요하면 계약 변경이 생길 수 있다. 이런 의존성은 설계 완료 전에 공급 담당자에게 전달한다.

### 10/21, 10/24: Rule 세부 설계 (CTRLAI-83)

10/22~23은 중간보고라 이틀로 나눈다. 결과물은 **Rule별 설계표(Policy Rule 메타데이터 v1)**. Rule 20개마다 같은 칸을 채운다: 막는 위협, 판단 조건, 근거 단계(Host·IAM / 설정 / ARSF / 없음), context 수준(호출 / 세션 / 전이), MATCH 후보와 INDETERMINATE 조건, 필요한 설정, 짝 Rule, v0 대비 바뀐 점과 이유. 초안에서는 확실한 칸과 판단이 필요한 칸(선택지만 적음)을 구분한다.

#### 착수 순서와 완료 기준 (추가 제안)

날짜는 기존 계획이며 현재 완료 상태를 보증하지 않는다. 실제 브랜치의 코드·테스트와 팀 일정을 확인해 조정한다. 아래 항목은 DRAFT 보완이며 기존 CURRENT ADR을 변경하거나 OPEN 사항을 확정하지 않는다.

1. 현재 브랜치·미커밋 변경과 Python·OPA 테스트 결과를 확인한다. 테스트 미실행·실패·통과를 구분한다.
2. **Rule 설계·구현·의존성 현황표**를 먼저 만든다. 원본 설계 → ADR → 실제 구현을 대조하고 PEI, 설정, 외부 사실, 다른 Rule과의 관계를 기록한다. 미구현을 미설계로, 구현을 설계 확정으로 간주하지 않는다.
3. 기존 Rule과 실제 Evaluation fixture로 현재 동작을 확인한다. 현재 Decision과 보안 요구상 기대 Decision을 별도로 기록한다.
4. TRJ-010 / UNC-ES-010부터 의존성 공백과 정상 업무 영향을 검증한다. 결과를 **즉시 보완 / 정책 결정 필요 / 외부 계약 필요 / 보류**로 분류한다.
5. 필요한 설정·외부 사실의 의미를 결정한 뒤 구조를 리팩터링하고 신규·변형 Rule로 확장한다. 재현된 보안 누락은 예정된 리팩터링까지 기다리지 않고 최소 수정과 회귀 테스트로 먼저 대응한다.

완료 기준: 각 Rule의 통제 목적, 확보된 입력, 부족한 입력, 실제 적용 조건, 남은 결정을 설명할 수 있어야 한다. 모든 외부 시스템 연동이나 신규 Rule 구현 완료를 요구하지 않는다.

#### Rule 간 관계와 외부 의존성

| 관계 | 검토 기준 |
|---|---|
| 보완 의존 | 다른 Rule이 대신 통제한다고 가정하는가? 비선정뿐 아니라 선정 후 NOT_MATCH·적용 조건 불일치도 확인한다. companion 선언은 해결 후보이지 보완 완료의 증명이 아니다. |
| 공유 Evidence | 동일 관측을 공유하는 것은 허용하되 독립된 증거로 중복 집계하지 않는다. |
| 공유 설정 | registry 선언, 실제 참조, 선정 조건이 일치하는지 확인한다. |
| 외부 공급원 | Host·IAM·Approval·Decision history의 공급 주체, 신뢰 범위, 부재·조회 실패 처리를 기록한다. |
| 통제 요구 중복·충돌 | Resolver가 금지·승인·보완 요구를 누락하거나 다른 요구로 대신 충족하지 않는지 확인한다. |

Core / Enterprise는 정책 기준, PEI는 실행 근거, Host / IAM / Approval은 신뢰할 사실 공급원으로 구분한다. Core-only 명시 선택, 의도적 제한 없음, 필수 선언 누락, 설정 로드 실패는 별도 상태로 설계한다. IAM 전체 연동을 선행 조건으로 두지 않고 ADR-016의 DOWNSTREAM 기본 책임을 유지하되, CTRL_AI 책임을 선택한 경우 필요한 인가 근거와 부재 처리를 명시한다. Agent 인자의 신원·역할을 인증된 사실로 대체하지 않는다.

#### 기존 Rule 테스트 축

| 축 | 확인 내용 |
|---|---|
| 정상·위험 시나리오 | 정상 업무 과잉 통제와 위험 실행 누락을 함께 확인한다. |
| 근거 유무·충분성 | 알려짐 / 일부 모름 / 전부 모름, NO_EVIDENCE, 조건 판단에 영향을 주는 부족을 구분한다. |
| 근거 등급·통제 상한 | (ADR-054로 상한 폐기. 아래는 당시 계획) 동일한 값의 OBSERVED / INFERRED 등급을 바꿔 ADR-015를 검증한다. DENY 후보의 핵심 입력 중 하나가 INFERRED이면 ESCALATE 상한이 적용되는지, 무관한 필드의 INFERRED가 확정 DENY를 낮추지 않는지 확인한다. |
| 후보·근거 의미 | ASSERTED 행동 후보 전체 금지와 일부 금지를 구분한다. OBSERVED CARRIES는 ID 연결이지 내용 전송의 증명이 아님을 유지한다. 필수 근거의 값 존재와 요구 등급 충족을 구분한다. |
| 실행 상태·이력 | EXECUTED / NOT_EXECUTED / EXECUTION_UNKNOWN, 정상 조회의 빈 이력 / 조회하지 않음 / 조회 실패를 구분한다. |
| 설정·Rule 관계 | Core-only / Enterprise, 설정 미구성 / 로드 실패, 보완 Rule 비선정 / 선정 후 NOT_MATCH 조합을 확인한다. |

OBSERVED 자체가 DENY를, INFERRED 자체가 ESCALATE를 뜻하지 않는다. 먼저 Rule 조건을 평가한다 (근거 등급 상한은 ADR-054로 폐기). 조건 자체를 판단할 수 없으면 INDETERMINATE다. 기존 ESCALATE 후보를 등급 변경만으로 DENY로 올리지 않는다.

각 사례는 **입력·설정 → 선정·비선정 Rule → Rule별 상태·사유 → 현재 Decision → 기대 Decision과 근거**를 기록한다. 실제 PEI fixture는 입력 호환성 검증에, 합성 Host/IAM/승인 입력은 조건 분기 검증에 사용하며 합성 테스트를 실제 외부 연동 검증으로 보고하지 않는다. 테스트가 통과해도 전체 Runtime Security를 보장한다고 해석하지 않는다.

기존 Rule에서 다시 설계할 점 (10/17 검토에서 나온 것):

| Rule | 다시 설계할 점 |
|---|---|
| TRJ-010 | UNC-ES-010에 넘기는 숨은 의존, 흐름 추정 기본값(ADR-030), 승인 확인 |
| AUTH-HB-050 | allow 강제일 때 조직 경계 처리 |
| AUTH-HB-020, 040 | 행동 후보가 넓은 Tool에서 전부 보류되는 문제 (ADR-027) |
| AUTH-HB-040 | 쿼리형 대량 작업 (BULK, 개수 모름) |
| INV-020 | 설정에 없는 불변식의 판단 불가 |
| TRJ-070 | 같은 데이터를 다른 목적지·Tool로 보내는 우회 (다른 Tool: ADR-033, 다른 목적지: ADR-042 구현) |
| AUTH-HB-030, 080 | 외부 제공자(IAM·승인) 입력 형식 통일 (`lookup_status`) |

| 날짜 | 작업 | 결과물 |
|---|---|---|
| 10/21 | 위협 목록: 이 제품이 막는 것과 못 막는 것 | 1페이지 문서 |
| 10/21 | 설계표 초안 → 검토 시작 | 메타데이터 v1 초안 |
| 10/24 | 이 분류표 검토, OQ-24 결정 (변형 Rule을 만들지, 원본 조건을 얼마나 완화할지) | ADR, 메타데이터 v1 확정 |
| 10/21 | ARSF 요청서 (ARSF 쪽 준비 시간 때문에 설계 완료 전에 먼저 보냄, CTRLAI-98): ① `reach`를 D1으로 전달 ② `actual_action` 관측 확대 ③ 다중 단계 불변식 R1과 trajectory 민감도 정합 ④ 목적지 추출 범위 확대 ⑤ 내용 단위 흐름(`recurrences`, OQ-19) ⑥ OQ-23 | 요청서 |
| 10/24 | 숨은 의존 수정 (급함): 비선정 및 선정 후 적용 조건 불일치로 생기는 통제 공백을 재현. TRJ-010 자체 판단 불가 처리 또는 명시적 보완 계약 등 해결책을 비교하고 ADR 영향 확인 후 수정 | 재현·정상 사례 + 결정 근거 + 회귀 테스트 |

### 10/25 ~ 10/26: 구조 설계 (문서·ADR) + ESCALATE 합의

10/22~23은 중간보고(CTRLAI-84, 발표 CTRLAI-21·22). 10/17 기대 결과표와 strict 데모를 산출물로 쓴다.

| 정할 것 | 내용 |
|---|---|
| 설정 개념 목록 | 도구, 행동, 자원, 목적지, 조직 경계(목적지 목록과 분리), 데이터 등급·통제표, 한도(건당·누적 분리), 승인, 불변식 대응, 필수 근거, 재시도, Rule 응답 강도(mode) |
| 키별 floor 여부 | Core가 최소 기준으로 지킬 항목 (통제표, 불변식 대응, 필수 근거 등) |
| 키별 결합 규칙 | 금지 목록·강제 허용 목록·한도·통제표·승인 조건별로 정의. 금지 목록 합집합과 허용 목록 합집합의 효과는 다르다. 미설정·빈 값·floor·완화 가능한 기본값을 구분하고 정상·충돌 사례로 검증 |
| 필수 선언 | ADR-026, OQ-20·21 |
| 설정 JSON Schema 초안 | |
| Rule 구조 원칙 | 근거 계층, registry 선언 항목(설정·근거·필수 여부·companion·mode), ctx `lookup_status` 통일 (7절) |

### 10/27 ~ 10/29: 설정 구현

| 작업 | 결과물 |
|---|---|
| 스키마 검증. 위반하면 LOAD_FAILED | `data/schema/` |
| 엄격한 쪽 결합 (`adapter/config.py`의 미구현 부분). floor는 이것과 함께 켬 | |
| Core 재작성: 개념 단위, floor 표시, 수치는 잠정값(PROVISIONAL) 표시 | `core-0.2.0.json` |
| 10/17 테스트 프로필을 새 형식으로 이전. 동작 보존 변경은 기존 기대값 유지, 승인된 정책 의미 변경은 이유·ADR과 함께 기대값 갱신 | `data/profiles/` |

### 10/29 ~ 10/31: Rule 구조 리팩터링

| 작업 | 결과물 |
|---|---|
| 근거 계층: ARSF·ctx 경로는 `lib/view/*`에서만 읽음 | |
| lib 공통화: 목록 비교(`listpolicy`), 행동 후보 처리(`candidates`), 이력 키 | hb_040 등 정리 |
| registry 선언 확장, Rule별 mode | |
| 기대 결과표로 회귀 확인 | |

### 11월: Rule 추가, 운영 준비

- ~~UNC-ES-020~~ 10/20 선행 구현 (ADR-032). 리팩터링 때 새 구조로 옮김
- 변형 Rule (OQ-24 결정에 따라): AUTH-HB-090a, TRJ-020a, TRJ-050a, TRJ-040a, AUTH-HB-060a(reach 도착 후)
- 전이 Rule 후보: CTX-REACH, CTX-DRIFT, CTX-CHAIN
- 레드팀 시나리오: 의역 유출, 인코딩, 분할 전송, 수신자 우회, Tool 위장, 자동 전달 규칙
- Shadow 모드와 지표: ESCALATE 비율, 오탐, 미탐
- OPA 서버 모드, 세션 기록 영속화(OQ-25)

---

## 5. 하지 않아도 되는 것 (당분간)

| 항목 | 이유 |
|---|---|
| AUTH-HB-070 구현 | 근거가 위임 시스템에만 있고 ARSF로 대체할 수 없음 |
| IAM·Host 전체 연동 | 필요한 공급원 계약·신뢰 범위·부재/실패 처리를 먼저 정하고 해당 Rule 활성화에 필요한 연동부터 진행. 계약 자리만 만든 것으로 안전한 동작이 보장되지는 않으므로 실패 분기 테스트 필요 |
| TRANSFORM 실행 | 구현함 (ADR-054). AUTH-HB-040 `TARGETS_REDUCE`만 |
| ESCALATE 세부 (승인 저장소, 승인 범위, kind별 처리, 재평가) | 10/26에는 의미·필드만 합의, 세부는 CTRLAI-94(11/6). 3절 |
| Core 수치 확정 | Shadow 측정 전에는 근거가 없음. 잠정값으로 표시 |
| 성능 최적화 | MVP 단계에서는 정확성이 우선 |

## 6. 결정이 필요한 것 (누가)

| 항목 | 누구 | 언제까지 |
|---|---|---|
| ESCALATE 의미·응답 필드 (3절, CTRLAI-100) | Enforcement(A) + 본인 | 10/26 |
| OPEN-4: Decision 미수신 시 fail-closed (ESCALATE와 별개, Jira CTRLAI-103) | Enforcement(A) | 10/31 |
| TRJ-070 키 겹침, edge 흐름 추정 (ADR-030·031) | 본인 | 10/17 |
| OQ-24: 변형 Rule 허용 범위 | 본인 + 팀 | 10/24 |
| ARSF 요청서 6건 | ARSF(C) | 10/21 전달 |
| OQ-20·21: 필수 설정 선언 범위와 미선언 시 동작 | 본인 | 10/26 |
| 설정 floor 대상, 결합 규칙, mode | 본인 | 10/26 |
| 목적지 allow 강제일 때 조직 경계(사내 도메인)를 자동 허용할지. 지금은 allow에 직접 넣어야 함 (10/17 strict 프로필에서 사내 메일이 DENY된 원인) | 본인 | 10/24 (Rule 설계) |
| 비교 대상 미관측 + deny 목록 존재를 계속 NOT_MATCH로 둘지 (HB-030 자원, HB-050 목적지 — 현재는 주석으로 문서화된 의도). TRJ-010에 적용한 "모름이 결과를 바꿀 수 있으면 INDETERMINATE" 기준을 확장할지, 과탐 영향 측정 후 결정 | 본인 + 팀 | 10/25~26 (구조 설계) |
| AUTH-HB-080 승인 커버리지에서 자원·목적지 미관측 처리 (위 1b, 승인 우회라 보안 영향 직접적) | 본인 + 팀 | 10/24~26 |
| 행동 후보가 넓은 Tool(발송 Tool 후보에 UPDATE)이 행동별 한도의 "개수 모름 보류"에 걸려 모든 호출이 보류되는 문제 (ADR-027 부작용, strict 프로필에서 확인) | 본인 + ARSF(`actual_action`) | 10/24 (Rule 설계) |

---

## 7. Rule 구조 검토 (2026-10-17)

Rule 하나하나의 로직보다 Rule을 묶는 구조가 기업 관점에서 약하다. Rule이 늘기 전에 고친다.

| # | 문제 | 예 | 해결 방향 | 시기 |
|---|---|---|---|---|
| 1 | Rule끼리 숨은 의존 | TRJ-010은 민감도를 모르면 UNC-ES-010에 넘기고 NOT_MATCH. 보완 Rule의 비선정 또는 적용 조건 불일치로 통제가 누락될 수 있음 | (진행) 재현: `tests/test_known_gaps.py` Gap A·B·C. 수정: TRJ-010이 모름을 NOT_MATCH로 내지 않고 결과를 바꿀 수 있을 때만 INDETERMINATE(`SENSITIVITY_UNKNOWN`/`CARRY_UNKNOWN`). companion 선언은 선정 차단이 아닌 운영 감사 용도로 검토 | 10/24 (급함) |
| 1b | 미관측 범위의 승인 무임승차 (신규 발견) | AUTH-HB-080 `valid_record`는 "요청 자원·목적지 ⊆ 승인 covers"로 검사. 자원·목적지 미관측 → 빈 집합 → 어떤 좁은 승인이든 자동 커버. "Tool에 자원 개념 없음"과 "관측 실패" 미구분 (HB-030·050의 미관측 NOT_MATCH와 같은 뿌리) | 재현: `tests/test_known_gaps.py` Gap D. 미관측 → 승인 불성립 / INDETERMINATE / 계약에 관측 보장 요구 중 결정 (OPEN) | 10/24~26 |
| 2 | 설정 하나가 여러 Rule을 묶음, registry 선언과 실제 의존 불일치 | `destination_policy`(목록 + 조직 경계), `limits`(040 + 060), `data_movement_controls`를 UNC-ES-010이 선언 없이 읽음 (10/17 `inferred_flow_edge_classes` 포함) | 조직 경계 분리, 한도 분리, 선언 일치. **선언 일치는 2026-10-21 완료:** `tests/test_registry_settings.py`가 Rule·lib의 `data.policy` 참조와 registry `settings`·`optional`을 대조 | 10/25~29 |
| 3 | Core가 floor 역할을 못 함 | Core 전부 `floor: false`, 엄격한 쪽 결합 미구현. 기업이 통제표를 NONE으로 덮을 수 있음 | floor + 엄격한 쪽 결합을 함께 | 10/27~29 |
| 4 | Rule이 ARSF 필드 이름에 직접 묶임 | hb_080, trj_070, inv_*, es_010이 ARSF 경로 직접 읽음. 자원·목적지 추출이 세 군데 중복 | 근거 계층 (`lib/view/*`). **진행 2026-10-21 (ADR-036):** `lib/history.rego`로 세션 기록·trajectory 연결·자원 ID 추출 통합, hb_080 목적지 정규화 | 10/29~31 |
| 5 | 같은 패턴 반복, 설정 형식 제각각 | 목록 비교가 hb_010·020·050에, 후보 처리가 hb_020·040·trj_060에 각각 | `lib/listpolicy`, `lib/candidates`, 설정 형식 통일 | 10/29~31 |
| 6 | 기업이 판단 강도를 조절할 수 없음 | 후보가 코드에 고정되어 단계적 도입 방식을 별도 설계해야 함 | Rule별 mode는 원래 통제 의미 안에서만 허용 (ADR-015 상한은 ADR-054로 폐기). INFERRED를 설정만으로 DENY로 승격하지 않음. floor 완화 금지 | 설계 10/25~26 |
| 7 | ctx 없을 때 기본값 불일치 | `decision_history` 없으면 AVAILABLE + 빈 기록 | 외부 조회형 ctx부터 NOT_PROVIDED / 조회 성공 / 조회 실패 구분. 성공한 빈 결과와 조회하지 않음을 구분하고 계약별 상태 정의. **완료 2026-10-21 (ADR-035):** `decision_history` 기본값 NOT_PROVIDED | 완료 |

목표 구조 후보 (필요성과 ADR 영향 확인 후 채택; Rule Layer 책임과 기존 계열을 변경하는 제안은 아님):

```
① 근거 계층 (lib/view/*)  ARSF·ctx를 읽는 유일한 곳. 정규화된 사실 + 근거 등급
② 개념 설정 (policy.*)     기업이 생각하는 단위. Schema + floor + 엄격한 쪽 결합
③ Rule                     ①②만 읽는 판단 로직. 공통 패턴은 lib 함수
④ registry                 설정·근거·필수 여부·companion·기본 후보·mode 범위 선언
⑤ Resolver                 현행 유지
```

---

## 8. Jira 대응 (2026-10-17 반영)

| 일정 | Jira | 마감 |
|---|---|---|
| 보안 수정, 테스트 프로필, 기대 결과표 (완료) | CTRLAI-82 대표 Rule·Resolver v0 | 10/21 |
| 연동 | (10/20) | 10/20 |
| API 서버 | CTRLAI-81 (Subtask 111 계약, 112 서버, 113 테스트·데모) | 10/19 |
| Rule 세부 설계 (메타데이터 v1), 위협 목록, OQ-24, 숨은 의존 | CTRLAI-83 Runtime Evidence 반영 Rule 수정 | 10/24 |
| ARSF 요청서 | CTRLAI-98 동적 Evidence 제공 범위 C 검토 | 10/21 |
| 중간보고 대표 Decision 테스트 | CTRLAI-84 | 10/23 |
| ESCALATE 의미·응답 필드 합의 | CTRLAI-100 (Enforcement CTRLAI-64와 맞춤) | 10/26 |
| 설정 구조 설계·구현 | CTRLAI-86 | 10/30 |
| Rule 구조 리팩터링 | CTRLAI-85 | 10/31 |
| OPEN-4 fail-closed | CTRLAI-103 | 10/31 |
| ESCALATE 세부 (승인 관리) | CTRLAI-94 | 11/6 |
| 신규 Rule (UNC-ES-020, 변형 4개: 090a·020a·040a·050a) | CTRLAI-114 | 11/4 |
| 권한 확대·전이 Rule (AUTH-HB-060a, CTX-REACH·DRIFT·CHAIN) | CTRLAI-115 | ARSF `reach` 도착 후 |
