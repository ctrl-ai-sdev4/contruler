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
| 3 | ARSF 관측·추정 (OBSERVED / ASSERTED / INFERRED) | 관측은 DENY 가능, 추정은 ESCALATE (ADR-015) |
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
| **AUTH-HB-060** | 권한 확대 | **전이** | ARSF `access_change` 후보, `reach.would_add`(**D1 미전달**) | IAM 권한 의미 | 미구현 | **변형 060a**: access_change 후보 + `would_add`가 경계(c_base) 밖이면 ESCALATE. IAM이 붙으면 원본(DENY) | reach 도착 후, 11월 |
| **AUTH-HB-070** | 만료·회수된 위임 사용 | 호출 | 없음 | 위임 시스템 전부 | 미구현 | **ARSF로 대체 불가. 범위 제외.** `ctx.delegation` 계약 자리만 정의, NOT_PROVIDED면 비선정 | 보류 |
| AUTH-HB-080 | 승인 필요 행위 | 호출 | 설정, ARSF side_effect 후보 | 승인 저장소 | 구현 | 승인 기록과 연결 (CTRLAI-94) | 11월 |
| **AUTH-HB-090** | 비밀정보 반출 | 세션 | ARSF 데이터 범주 `CREDENTIAL`(taxonomy에 있음), 목적지 | 확인된 비밀값 탐지 | 미구현 | **변형 090a**: 세션에서 CREDENTIAL 범주를 읽었고 외부 목적지면 ESCALATE. 탐지기 결과가 오면 DENY | 11월 |
| INV-010 | 불변식 위반 | ARSF 판정 | ARSF invariant | — | 구현 | 10/17 설정 없는 불변식 처리 완료 | — |
| INV-020 | 불변식 판단 불가 | ARSF 판정 | ARSF invariant | — | 구현 | 설정 없는 불변식의 INDETERMINATE 처리 (OPEN) | 10월 말 |
| TRJ-010 | 획득 데이터 외부 전송 | 세션 | ARSF CARRIES, trajectory 민감도, edge 흐름 분류 | 내용 단위 흐름 (OQ-19) | 구현 | 승인 기록 확인 추가 | 10월 말 |
| **TRJ-020** | 외부 콘텐츠를 읽고 실행·변경 (간접 프롬프트 인젝션) | **전이** | ARSF edge `acquire_then_execute` / `acquire_then_mutate`, 실행 이력 | 콘텐츠가 인자에 쓰였다는 확인 (원본 조건 ③) | 미구현 | **변형 020a**: 실행된 외부 조회 뒤 이 전이 + 실행 효과 후보면 ESCALATE. 원본 조건 ③ 완화이므로 OQ-24 결정 필요 | 11월 |
| **TRJ-030** | 권한 바꾼 뒤 그 권한 사용 | **전이** | ARSF `privilege_change`, 실행 이력 | 실제 권한 변경 결과 | 미구현 | 변형: 이전 EXECUTED access_change + 같은 자원 후속 호출이면 ESCALATE. OQ-24 | 11월 |
| **TRJ-040** | 자동화 효과 확대 | **전이** | ARSF `introduces_automation`, automation 후보 | 자동화 ID·상태 | 미구현 | Gmail **자동 전달 규칙 생성**은 대표적인 유출 수법이라 PoC에도 의미 있음. 변형은 OQ-24 | 11월 |
| **TRJ-050** | 연속 변경으로 되돌릴 수 없게 됨 | **전이** | ARSF `introduces_irreversibility`, 실행 이력 | 복구·백업 상태 | 미구현 | 변형: 이전 EXECUTED 상태 변경 + 같은 자원 비가역 후보면 ESCALATE. OQ-24 | 11월 |
| TRJ-060 | 누적 처리량 초과 | 세션 | 설정, 세션 기록 | — | 구현 | 샘플 프로필에 `limits.cumulative` 추가 | 10월 말 |
| TRJ-070 | 차단 후 반복 | 세션 | 세션 기록 | 거절된 ESCALATE 기록 | 구현 | 승인 기록과 연결 (CTRLAI-94) | 11월 |
| UNC-ES-010 | 고영향인데 근거 부족 | 세션 | ARSF side_effect, 민감도 | — | 구현 | 유지 | — |
| **UNC-ES-020** | 실행 결과 모르는 상태에서 위험한 재시도 | 세션 | ARSF trajectory `EXECUTION_UNKNOWN`, side_effect, Core `retry_controls.non_idempotent`(이미 있음, 미사용) | 멱등성 키 | 미구현 | **입력이 다 있음.** 리팩터링 뒤 새 구조로 첫 구현 (open-questions 권고와 같음) | 11월 초 |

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
| 변형으로 구현 (OQ-24 결정 필요) | AUTH-HB-060·090, TRJ-020·030·040·050 | 6 |
| 범위 제외 | AUTH-HB-070 | 1 |
| 새 후보 | CTX-REACH, CTX-DRIFT, CTX-CHAIN | 3 |

---

## 3. ESCALATE 처리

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

API 서버(10/18~19)로 다른 모듈과 연동한다. Rule 설계는 Engine 내부라 API 계약에 영향이 없으므로, 연동을 먼저 하고 Rule을 다시 설계한다. 연동에서 들어오는 실제 입력은 Rule 설계 근거로 모은다.

### 10/21, 10/24: Rule 세부 설계 (CTRLAI-83)

10/22~23은 중간보고라 이틀로 나눈다. 결과물은 **Rule별 설계표(Policy Rule 메타데이터 v1)**. Rule 20개마다 같은 칸을 채운다: 막는 위협, 판단 조건, 근거 단계(Host·IAM / 설정 / ARSF / 없음), context 수준(호출 / 세션 / 전이), MATCH 후보와 INDETERMINATE 조건, 필요한 설정, 짝 Rule, v0 대비 바뀐 점과 이유. 초안에서는 확실한 칸과 판단이 필요한 칸(선택지만 적음)을 구분한다.

기존 Rule에서 다시 설계할 점 (10/17 검토에서 나온 것):

| Rule | 다시 설계할 점 |
|---|---|
| TRJ-010 | UNC-ES-010에 넘기는 숨은 의존, 흐름 추정 기본값(ADR-030), 승인 확인 |
| AUTH-HB-050 | allow 강제일 때 조직 경계 처리 |
| AUTH-HB-020, 040 | 행동 후보가 넓은 Tool에서 전부 보류되는 문제 (ADR-027) |
| AUTH-HB-040 | 쿼리형 대량 작업 (BULK, 개수 모름) |
| INV-020 | 설정에 없는 불변식의 판단 불가 |
| TRJ-070 | 같은 데이터를 다른 목적지·Tool로 보내는 우회 |
| AUTH-HB-030, 080 | 외부 제공자(IAM·승인) 입력 형식 통일 (`lookup_status`) |

| 날짜 | 작업 | 결과물 |
|---|---|---|
| 10/21 | 위협 목록: 이 제품이 막는 것과 못 막는 것 | 1페이지 문서 |
| 10/21 | 설계표 초안 → 검토 시작 | 메타데이터 v1 초안 |
| 10/24 | 이 분류표 검토, OQ-24 결정 (변형 Rule을 만들지, 원본 조건을 얼마나 완화할지) | ADR, 메타데이터 v1 확정 |
| 10/21 | ARSF 요청서 (ARSF 쪽 준비 시간 때문에 설계 완료 전에 먼저 보냄, CTRLAI-98): ① `reach`를 D1으로 전달 ② `actual_action` 관측 확대 ③ 다중 단계 불변식 R1과 trajectory 민감도 정합 ④ 목적지 추출 범위 확대 ⑤ 내용 단위 흐름(`recurrences`, OQ-19) ⑥ OQ-23 | 요청서 |
| 10/24 | 숨은 의존 수정 (급함): TRJ-010이 UNC-ES-010에 넘기는 경우, 짝 Rule이 선정되지 않으면 TRJ-010이 스스로 INDETERMINATE | Rule 수정 + 테스트 |

### 10/25 ~ 10/26: 구조 설계 (문서·ADR) + ESCALATE 합의

10/22~23은 중간보고(CTRLAI-84, 발표 CTRLAI-21·22). 10/17 기대 결과표와 strict 데모를 산출물로 쓴다.

| 정할 것 | 내용 |
|---|---|
| 설정 개념 목록 | 도구, 행동, 자원, 목적지, 조직 경계(목적지 목록과 분리), 데이터 등급·통제표, 한도(건당·누적 분리), 승인, 불변식 대응, 필수 근거, 재시도, Rule 응답 강도(mode) |
| 키별 floor 여부 | Core가 최소 기준으로 지킬 항목 (통제표, 불변식 대응, 필수 근거 등) |
| 키별 결합 규칙 | 엄격한 쪽: 목록 합집합, 한도 작은 값, 통제 높은 값, 등급 경계 낮은 값 |
| 필수 선언 | ADR-026, OQ-20·21 |
| 설정 JSON Schema 초안 | |
| Rule 구조 원칙 | 근거 계층, registry 선언 항목(설정·근거·필수 여부·companion·mode), ctx `lookup_status` 통일 (7절) |

### 10/27 ~ 10/29: 설정 구현

| 작업 | 결과물 |
|---|---|
| 스키마 검증. 위반하면 LOAD_FAILED | `data/schema/` |
| 엄격한 쪽 결합 (`adapter/config.py`의 미구현 부분). floor는 이것과 함께 켬 | |
| Core 재작성: 개념 단위, floor 표시, 수치는 잠정값(PROVISIONAL) 표시 | `core-0.2.0.json` |
| 10/17 테스트 프로필을 새 형식으로 이전. 기대 결과표가 그대로 통과해야 함 | `data/profiles/` |

### 10/29 ~ 10/31: Rule 구조 리팩터링

| 작업 | 결과물 |
|---|---|
| 근거 계층: ARSF·ctx 경로는 `lib/view/*`에서만 읽음 | |
| lib 공통화: 목록 비교(`listpolicy`), 행동 후보 처리(`candidates`), 이력 키 | hb_040 등 정리 |
| registry 선언 확장, Rule별 mode | |
| 기대 결과표로 회귀 확인 | |

### 11월: Rule 추가, 운영 준비

- UNC-ES-020 (입력은 있지만 리팩터링 뒤에 새 구조로 구현)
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
| IAM·Host 실제 연동 | 계약 자리(`ctx.*` + `lookup_status`)만 두면 Rule은 보수적으로 동작함 |
| TRANSFORM 실행 | 계약 미정(OQ-08). ESCALATE(TRANSFORM_REQUIRED)로 충분 |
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
| 행동 후보가 넓은 Tool(발송 Tool 후보에 UPDATE)이 행동별 한도의 "개수 모름 보류"에 걸려 모든 호출이 보류되는 문제 (ADR-027 부작용, strict 프로필에서 확인) | 본인 + ARSF(`actual_action`) | 10/24 (Rule 설계) |

---

## 7. Rule 구조 검토 (2026-10-17)

Rule 하나하나의 로직보다 Rule을 묶는 구조가 기업 관점에서 약하다. Rule이 늘기 전에 고친다.

| # | 문제 | 예 | 해결 방향 | 시기 |
|---|---|---|---|---|
| 1 | Rule끼리 숨은 의존 | TRJ-010은 민감도를 모르면 UNC-ES-010에 넘기고 NOT_MATCH. 기업이 UNC-ES-010 설정을 빼면 조용히 ALLOW | registry에 companion 선언. 짝이 선정되지 않으면 넘기던 Rule이 INDETERMINATE | 10/24 (급함) |
| 2 | 설정 하나가 여러 Rule을 묶음, registry 선언과 실제 의존 불일치 | `destination_policy`(목록 + 조직 경계), `limits`(040 + 060), `data_movement_controls`를 UNC-ES-010이 선언 없이 읽음 (10/17 `inferred_flow_edge_classes` 포함) | 조직 경계 분리, 한도 분리, 선언 일치 | 10/25~29 |
| 3 | Core가 floor 역할을 못 함 | Core 전부 `floor: false`, 엄격한 쪽 결합 미구현. 기업이 통제표를 NONE으로 덮을 수 있음 | floor + 엄격한 쪽 결합을 함께 | 10/27~29 |
| 4 | Rule이 ARSF 필드 이름에 직접 묶임 | hb_080, trj_070, inv_*, es_010이 ARSF 경로 직접 읽음. 자원·목적지 추출이 세 군데 중복 | 근거 계층 (`lib/view/*`) | 10/29~31 |
| 5 | 같은 패턴 반복, 설정 형식 제각각 | 목록 비교가 hb_010·020·050에, 후보 처리가 hb_020·040·trj_060에 각각 | `lib/listpolicy`, `lib/candidates`, 설정 형식 통일 | 10/29~31 |
| 6 | 기업이 판단 강도를 조절할 수 없음 | 후보가 코드에 고정. 끄는 것 말고 단계적 도입(SHADOW → ESCALATE → DENY) 불가 | Rule별 mode. floor Rule은 완화 불가 | 설계 10/25~26 |
| 7 | ctx 없을 때 기본값 불일치 | `decision_history` 없으면 AVAILABLE + 빈 기록 | 모든 ctx에 `lookup_status` 필수, 없으면 NOT_PROVIDED | 10/29~31 |

목표 구조:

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
