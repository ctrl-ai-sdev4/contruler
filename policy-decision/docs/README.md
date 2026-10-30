# Policy Decision Engine 문서

Policy Rule을 구현·수정할 때 읽는 문서. Decision Engine 담당 문서이며 팀 공용 문서(아키텍처, API, 모듈 구성)는 여기 두지 않는다.

상태 표기: CONFIRMED / CURRENT(합의된 작업 기준) / PROPOSED / OPEN. **문서 본문과 ADR이 다르면 ADR(`decisions.md`)을 따른다.** 구현 현황(어떤 Rule이 구현됐는지)은 모듈 README의 "구현 범위"가 기준이다.

## 읽는 순서

1. Rule 하나를 구현할 때: `policy/Policy_Rule_원본.md`(그 Rule 정의) → `policy/Policy_Rule_메타데이터_v0.md`(입력 경로·설정·INDETERMINATE 조건) → `contract/필드_사전_v1.1.md`(입력 필드 의미) → `decisions.md`(관련 ADR)
2. 설정(`data/*.json`)을 바꿀 때: `policy/Decision_Engine_입력_명세_v0.1.md` 6.3·6.4
3. 기대 Decision을 확인할 때: `policy/시나리오_기대_결과표_v0.md`, 실제 동작은 `../tools/trace_scenario.py`

## 문서 목록

### 결정·미결

| 문서 | 내용 | 상태 |
|---|---|---|
| [decisions.md](decisions.md) | Policy·Decision Engine ADR (ADR-004~051 중 42개). 시스템 전체 ADR은 제외 | 항목별 |
| [open-questions.md](open-questions.md) | Policy 관련 미결 질문 (OQ-05~27 중 19개, OQ-23 종료) | ACTIVE |

### Policy 설계 (`policy/`)

Notion 페이지 사본. 원본 링크와 사본 시점은 각 파일 머리말에 있다. 2026-10-17에 상태·경로를 갱신한 곳은 머리말에 표시했다.

| 문서 | 내용 | 언제 읽나 | 상태 |
|---|---|---|---|
| [Policy_Rule_원본.md](policy/Policy_Rule_원본.md) | Rule 20개(AUTH/TRJ/INV/UNC)의 Match 의미, 후보 Decision, 충돌 처리, Resolver 원칙 | Rule 구현 전 항상 | 원본 (본문 수정 안 함) |
| [Policy_Rule_메타데이터_v0.md](policy/Policy_Rule_메타데이터_v0.md) | Rule별 입력 경로, 필요한 설정, 비적용·INDETERMINATE 조건, `decisive_inputs`, 구현 상태 | Rule 구현할 때 | PROPOSED, 3.5절 확정 (ADR-020) |
| [Decision_Engine_입력_명세_v0.1.md](policy/Decision_Engine_입력_명세_v0.1.md) | 입력 세 갈래(PEI / 추가 요청 / ctx·policy), 근거 등급, `data.policy` 형식, Core 기본값 | 설정·입력을 다룰 때 | PROPOSED, 일부 확정 (ADR-016~019. ADR-015는 ADR-054로 폐기) |
| [시나리오_기대_결과표_v0.md](policy/시나리오_기대_결과표_v0.md) | 시나리오 S1~S17 기대 Decision, 과잉·누락 발견 F1~F9 | 테스트 기대값 정할 때 | PROPOSED |
| [OWASP_KISA_보안_요구사항.md](policy/OWASP_KISA_보안_요구사항.md) | 보안 요구사항 SR-01~10(+02B)과 Policy 계열 매핑. Rule 설계의 근거 | 왜 이 Rule이 있는지 볼 때 | PROPOSED (참고) |
| [Core_Enterprise_Policy_구조_설계안.md](policy/Core_Enterprise_Policy_구조_설계안.md) | Core Bundle + Enterprise 설정 + Runtime Authorization Context 구조와 이유 | 설정 구조를 바꿀 때 | 채택 방향 (참고) |
| [설정_구조_설계_v0.md](policy/설정_구조_설계_v0.md) | Core·Enterprise 결합 유형, 항목 단위 floor, `relax` 완화, 필수 선언(OQ-20/21), 현재 결합 코드의 문제 G1~G7 | 설정 결합·스키마를 구현할 때 | DRAFT |
| [Rule_카탈로그_분류_및_일정_초안.md](policy/Rule_카탈로그_분류_및_일정_초안.md) | Rule 분류(context 수준·근거 단계), 변형 Rule 후보, ESCALATE 처리 합의, 작업 일정 | 작업 순서·남은 Rule을 볼 때 | DRAFT |
| [EV_요청서_TRJ_v1.md](policy/EV_요청서_TRJ_v1.md) | EV(ARSF) 요청서 v3: trajectory observation, carries_origin, destination_targets, built-in D1, recurrences | EV 필드 요청 이력을 볼 때 | 요청 문서 |

### PEI 계약 (`contract/`)

ARSF(Execution Evaluation)가 보내는 PEI의 형태와 의미. ARSF 담당에게 전달한 문서이며, ARSF는 4절 필드를 PEI v1.1로 이미 내보낸다.

| 문서 | 내용 | 상태 |
|---|---|---|
| [Evidence_Contract_v1.1.md](contract/Evidence_Contract_v1.1.md) | 신규 필드(`execution`, `returned_cardinality`, `returned_sensitivity`, `static_action`, `static_cardinality`)의 JSON 형태·의미와 Decision Engine 해석, 버전 규칙, ARSF 확인 질문(8절) | PROPOSED (ARSF 검토 전) |
| [필드_사전_v1.1.md](contract/필드_사전_v1.1.md) | Rule이 실제로 읽는 PEI 필드의 값 형태, 의미, 쓰는 Rule, 없을 때 동작 | PROPOSED |
| [pei-1.1.schema.json](contract/pei-1.1.schema.json) | D1 요청 JSON Schema (2020-12) | PROPOSED |
| [decision-result.schema.json](contract/decision-result.schema.json) | DecisionResult(PD → EN) JSON Schema (2020-12). 팀 Notion "Enforcement Engine에 넘길 인터페이스" 초안 기준 + PD 추가 필드 + 평가 불가 결과 | PROPOSED |
| [examples/d1_send_external.json](contract/examples/d1_send_external.json) | schema를 통과하는 D1 요청 예시 (외부 전송) | 예시 |
| [Decision_API_계약_v0.1.md](contract/Decision_API_계약_v0.1.md) | Decision API 계약: Request·Response·Error, 서버가 만드는 `ctx`, 세션 기록·동시성, 소비자 요구사항. 1차는 Guard 내부 함수 호출(`decide_for_enforcement`)에 적용, HTTP 계층(엔드포인트·인증·제한)은 1차 단독 테스트용 서버에 적용 | PROPOSED (OPEN-4 확인 대기) |

## 이 폴더에 두지 않은 것

| 문서 | 이유 / 위치 |
|---|---|
| 물리 모듈 구성 v4.0, 시퀀스 다이어그램 | 팀 공용 문서 (Notion). ADR-025에 Decision Engine 관련 부분만 요약 |
| Decision Engine API Requirements v0.1, API 시퀀스 정합 수정안 v0.2 | Engine API 문서. 팀 합의 대상(OPEN-1~9)이라 개인 작업 폴더에서 관리 |
| Decision Engine Architecture Improvement v0.1 + review | 결과는 ADR-023에 있음 |
| ARSF PEI 요청사항, ARSF 통합 안내 | 전달 끝남. 계약 v1.1과 `../tests/test_pei_v11_integration.py`가 대체 |

## 관리 규칙

- 결정이 바뀌면 같은 커밋에서 `decisions.md`, 관련 `policy/`·`contract/` 문서, 모듈 README를 함께 고친다.
- `policy/Policy_Rule_원본.md` 본문은 고치지 않는다. 바뀐 해석은 ADR로 남긴다.
- Notion과 이 폴더 중 어느 쪽을 기준으로 편집할지는 OPEN (OQ-26). 추천: 이 폴더가 기준, Notion은 링크만.
