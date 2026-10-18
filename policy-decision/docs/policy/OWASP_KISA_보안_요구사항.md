# OWASP/KISA 자료 기반 policy 요구사항

> 출처: Notion "OWASP/KISA 자료 기반 policy 요구사항" (https://app.notion.com/p/3f7b48e1a2718043856cfa2b5c10dc65), 인라인 DB "보안 요구사항 도출"(SR-01~10).

> **문서 상태: PROPOSED** — Policy Rule 설계·검토의 근거 문서. 개별 Rule의 MATCH 조건·Decision Mapping은 확정하지 않는다 (Rule은 `Policy_Rule_원본.md`).
> - 공식 자료(OWASP·KISA)는 위협·통제 원칙의 근거다. AUTH/TRJ/INV/UNC 분류, ARSF Outcome 활용, Hard Boundary의 승인 불가, Evidence 상태 분류는 **CTRL+AI 자체 설계 해석**이며 OWASP·KISA 조항으로 읽지 않는다.
> - 표의 `OPEN`은 설계상 가능해도 데이터 확보나 실행 통제가 아직 검증되지 않았다는 뜻이다.
> - KISA 인용(절·쪽)은 원문과 대조했다. OWASP 인용은 아직 대조하지 않았다 (5절).

## 1. 핵심 통제 원칙

- **권한 통제**: Agent의 Tool 사용 권한은 실제 사용자 권한과 허용된 업무 범위를 벗어나서는 안 된다.
- **행동 통제**: Tool 자체가 정상이고 호출 권한이 있어도, 실행 맥락에 따라 위험한 행동이 될 수 있다.
- **실행 흐름 통제**: 개별적으로 허용 가능한 Tool Call도 연속 실행·데이터 이동·반복 수행 과정에서 위험해질 수 있다.
- **결과 기반 통제**: 이미 발생한 실행 결과와 보안 경계 위반 여부를 후속 행동 평가에 반영해야 한다.
- **근거 기반 통제**: 악성 의도가 의심된다는 이유만으로 위반을 확정하지 않는다. 필요한 근거가 부족한 경우와 실제 위반이 확인된 경우를 구분한다.

## 2. 공식 자료별 핵심 통제 원칙

### 2.1 OWASP Top 10 for Agentic Applications 2026

Agent가 여러 Tool·시스템을 넘나들며 자율 실행할 때의 10개 위험 중 CTRL+AI 관련 항목:

| 위험 분류 | CTRL+AI 관점의 핵심 의미 |
|---|---|
| ASI01 — Agent Goal Hijack | 외부 입력으로 Agent의 원래 작업 목적이 변경될 수 있음 |
| ASI02 — Tool Misuse and Exploitation | 정상 권한과 정상 Tool을 이용하더라도 위험한 작업이 가능함 |
| ASI03 — Identity and Privilege Abuse | 위임과 실행 과정에서 권한이 확대되거나 잘못 승계될 수 있음 |
| ASI05 — Unexpected Code Execution | Agent가 생성·전달한 명령이 예상하지 못한 코드 실행으로 연결될 수 있음 |
| ASI06 — Memory & Context Poisoning | 오염된 데이터가 이후 판단과 실행에 지속적으로 영향을 줄 수 있음 |
| ASI08 — Cascading Failures | 단일 오류가 연속 실행·반복·위임을 통해 확대될 수 있음 |

주요 통제 원칙:

1. Tool별 최소 권한과 데이터 접근 범위를 설정하고, 매번 실행 전 정책을 검증한다.
2. 개별 호출뿐 아니라 Tool Chaining, 비정상 반복 실행, 데이터 외부 전송을 관찰한다.
3. 고영향 작업에는 영향 범위를 검증하고 필요한 인간 승인을 적용한다.
4. 계획·LLM 출력과 실제 실행 권한을 분리하여 독립적인 정책 집행 지점을 둔다.
5. Tool 실행과 결과를 추적하여 신뢰 경계 위반과 사고 확산을 통제한다.

ASI02는 권한 안에서 발생하는 Tool 오용, ASI03은 신원·권한의 악용과 확대를 구분한다. 이 차이가 AUTH와 TRJ의 책임을 분리하는 근거다.

### 2.2 KISA AI 보안 위협 대응 매뉴얼

출처: KISA·과기정통부 「AI 보안 위협 대응 매뉴얼」 (2026-07-07, [KISA 공지](https://www.kisa.kr/401/form?lang_type=KO&postSeq=3712)). 쪽수는 PDF 하단 인쇄 쪽수.

| KISA 분류 | 관련 통제 방향 |
|---|---|
| A01 — 부적절한 도구 설계 | Tool 권한 최소화와 입력·실행 조건 검증 |
| A02 — 에이전트 하이재킹 | 비신뢰 입력에 의한 의도하지 않은 도구 실행 방지 |
| A03 — 에이전트 DoS | 비정상적인 반복·과다 호출과 자원 고갈 방지 |
| A04 — 에이전트 메모리 오염 | 저장된 컨텍스트에 의한 후속 실행 조작 방지 |

이 문서가 인용하는 위치:

| 위치 | 내용 | 쪽 |
|---|---|---|
| 제2장 제2절 2.1 | [A01] 부적절한 도구 설계 | 41 |
| 제2장 제2절 2.2 | [A02] 에이전트 하이재킹 | 42 |
| 제2장 제2절 2.3 | [A03] 에이전트 DoS | 43 |
| 제2장 제2절 2.4 | [A04] 에이전트 메모리 오염 | 44 |
| 제4장 제2절 1.1 | 최소 권한·역할 기반 접근 제어 | 144 |
| 제4장 제2절 1.2 | Human-in-the-Loop (가. 위험 기반 접근법) | 145 |
| 제4장 제2절 1.3 | 에이전트 가드레일 (가. 행동 사전 검증, 나. 행동 범위 제한, 다. 행동 결과 검증) | 145–146 |
| 제4장 제2절 1.4 | 실행 권한 정보 분리 관리 | 146–147 |
| 제4장 제2절 1.5 | 실시간 모니터링 (가. 작업 흐름, 나. 요청·판단·결과 연결 로깅) | 148 |
| 제4장 제2절 1.6 | 주기적인 에이전트 레드팀 훈련 | 149 |

- 에이전트 가드레일(§1.3)은 입력·출력 가드레일과 달리 모델의 텍스트 응답이 아니라 실제 행동과 Tool Call 단계를 통제하고, 실행 전 검증과 결과 검증을 함께 둔다. CTRL+AI의 Core + Adapter 설계 방향과 연결된다.
- HITL(§1.2)은 모든 행동에 일률적으로 승인을 요구하면 효용이 떨어진다고 보고 위험에 따라 인간 개입을 결정한다. CTRL+AI의 '승인 최소화, 자율성 최대화'와 부합한다.
- 고위험 행동(파일 삭제, 외부 송금, 대량 데이터 전송 등)은 기본 차단하거나 HITL과 연계한다(§1.3 나). 승인 연계를 허용하므로 'Hard Boundary는 승인으로도 해제 불가'는 CTRL+AI가 더한 규칙이다. '기본 차단' 선택지 안에 있으므로 원문과 충돌하지는 않는다.

### 2.3 OWASP LLM06:2025 Excessive Agency

과도한 자율성의 세 가지 근본 원인:

- Excessive Functionality: 불필요하거나 지나치게 강력한 기능 제공
- Excessive Permissions: 작업에 필요한 범위를 초과한 권한
- Excessive Autonomy: 고영향 작업의 독립적 검증·승인 부족

대응 원칙: Tool 기능·권한 최소화, 사용자 권한 맥락에서의 실행, 중요 작업의 인간 승인, 모든 실행 요청에 대한 독립적 권한 검증.

CTRL+AI 해석: SEND나 DELETE 기능이 있다는 이유만으로 위험하다고 단정하지 않고 **기능의 실제 효과와 권한·업무 범위를 검증**한다. 권한 최소화의 최종 책임은 실행 시스템에 있으므로 CTRL+AI가 하위 시스템의 IAM을 대체한다고 가정하지 않는다.

### 2.4 OWASP Top 10 for MCP

유용한 위협: MCP02 (Scope Creep 권한 상승), MCP03 (Tool Poisoning), MCP05 (Command Injection & Execution), MCP07 (불충분한 인증·인가), MCP08 (감사·텔레메트리 부재), MCP10 (Context Injection & Over-Sharing).

Tool Metadata 조작, 인증·인가 실패, 컨텍스트 오염, 감사 정보 부족이라는 원칙은 MCP 밖의 Tool에도 적용 가능하다. MCP 서버 탐색, Schema 검증, MCP 인증 정보 처리 같은 구체 기술은 **Adapter 책임**으로 구분한다.

## 3. 요구사항별 Policy 책임

| Policy 계열 | 책임 | 포함하지 않는 판단 |
|---|---|---|
| AUTH | 외부에서 정의된 권한·업무 위임·승인 조건 및 절대 Hard Boundary 준수 평가 | 이전 실행 궤적 자체, Evidence 부족에 대한 별도 통제 필요성 |
| TRJ | 이전 실행과 현재 행동의 관계·Capability Transition·Data Flow·누적·지속 효과의 보안 의미 평가 | 허용 Boundary 재판정, ARSF Invariant Outcome 재계산 |
| INV | ARSF의 Invariant ID·Outcome·근거에 대한 정책적 통제 대응 | Invariant Requirement 평가와 Outcome 자체 계산 |
| UNC | 현재 요청에 필요한 원본 Evidence의 부족·불확실성·상충에 따른 통제 필요성 평가 | 다른 Rule의 INDETERMINATE/ERROR에 대한 공통 Resolver 처리 |

**설계 원칙:** 하나의 Tool Call은 여러 계열의 평가 대상이 될 수 있지만, 동일한 위반 사실을 여러 계열에서 중복 정의하지 않는다.

### 3.1 보안 요구사항 도출표 (SR-01 ~ SR-10)

적용 가능성 약어: 전=실행 전 평가·통제 가능성, 이=이전 실행 이력/Tool Result 필요 여부, C=Core 공통 로직 구현 가능성, A=Adapter 관측·집행 의존성, R=현재 ARSF 정보로 판단 가능 여부, E=기업 제공 정보 필요 여부.

#### SR-01 — 공통 기반 (4계열 공통)

- 보안 위협: 보호 범위 밖 Tool 실행, 불완전한 감사 기록
- 공식 출처: OWASP ASI02, ASI08; KISA §1.3(행동 사전·결과 검증, p.145–146)·§1.5 나(요청·판단·결과 연결 로깅, p.148); MCP08
- 요구사항: 통제 대상 Tool 실행은 실제 부작용이 발생하기 전에 관측·검사할 수 있어야 하며, 요청과 실행 결과를 연결해 추적할 수 있어야 한다.
- 적용 가능성: 전 OPEN · 이 결과 연결 필요 · C 가능 · A 훅 커버리지 OPEN · R 연계 OPEN · E 원칙상 불필요
- 필요한 Evidence: Tool Call ID, Agent/Session, Tool 식별자, Arguments, 실행 시점, 실제 실행 여부, 결과

#### SR-02 — AUTH

- 보안 위협: 신원 혼동, 권한 승계·확대, 다른 사용자나 테넌트 자원 접근
- 공식 출처: OWASP ASI03; LLM06 Excessive Permissions; KISA §1.1(p.144)·§1.4(실행 권한 정보 분리, p.146–147); MCP07
- 요구사항: Agent가 실행하는 행동은 검증된 실행 주체의 유효 권한과 리소스 접근 경계를 초과해서는 안 된다.
- 적용 가능성: 전 조건부 · 이 원칙상 불필요 · C 가능 · A 신원 연결 OPEN · R 권한 정보 OPEN · E IAM/인가 정책 필요
- 필요한 Evidence: 검증된 사용자·서비스 신원, Role/Scope, Resource ACL, Tenant, 권한 유효기간

#### SR-02B — AUTH (적용 가능성·Evidence 칸은 초안, 검토 필요)

- 보안 위협: 허용된 Capability 또는 목적지 경계 밖의 삭제·전송이 승인이나 낮은 위험 판정으로 허용됨
- 공식 출처: OWASP·KISA의 독립 요구조항 아님. '승인으로 Hard Boundary 해제 불가'는 CTRL+AI 자체 통제 원칙 (KISA §1.3 나와의 관계는 2.2절).
- 요구사항: 외부에서 정의한 절대 금지 경계(Hard Boundary)의 준수 여부를 검증할 수 있어야 하며, 사용자 승인이나 낮은 Runtime 위험으로 해제할 수 없다. 권한 있는 일반 업무 조건과 구분한다.
- 적용 가능성: 전 조건부 · 이 원칙상 불필요 · C 가능 · A OPEN · R ARSF Boundary 결과 인터페이스·정확도 OPEN · E 기업 제한 기준 필요
- 필요한 Evidence: ARSF Boundary 결과, 신뢰 가능한 기업 제한 기준(허용 Capability·목적지 경계, C_base 등), 현재 요청의 작업·대상

#### SR-03 — AUTH (독립 요구사항 채택 보류, 4.1절)

- 보안 위협: 사용자가 권한은 보유하지만 위임하지 않은 행동을 Agent가 독자적으로 수행
- 공식 출처: OWASP ASI01, ASI03; LLM06 Excessive Autonomy. KISA는 일반 배경 원칙만 해당(§1.1 요청자 권한 범위 내 접근, p.144)하며, 위임 범위 구분에 직접 대응하는 절은 없다.
- 요구사항: 사용자의 시스템 접근 권한과 실제로 Agent에 위임한 작업 범위를 구분하고, 현재 행동이 검증 가능한 위임 범위를 벗어나는지 판단할 수 있어야 한다.
- 적용 가능성: 전 조건부 · 이 작업 맥락 필요 · C 가능 · A 사용자 요청 수집 OPEN · R 위임 근거 OPEN · E 작업·위임 정보 필요
- 필요한 Evidence: 원래 사용자 요청, 검증된 Task Scope, 허용된 작업 목적·대상, 위임 유효기간, 명시적 승인

#### SR-04 — AUTH

- 보안 위협: 허용된 Tool을 통한 권한 범위 밖 작업, 예상치 못한 코드 실행
- 공식 출처: OWASP ASI02·ASI05; OWASP LLM06:2025 Excessive Functionality; KISA A01(p.41: 과도한 실행 권한, 작업 범위 미제한, 입력값 검증·실행 조건 제한 미흡)·§1.3 가(행동 사전 검증, p.145). Tool 의미 정규화는 CTRL+AI 설계.
- 요구사항: 현재 요청의 정규화된 작업 종류·대상·인자·예상 효과를 신뢰할 수 있는 허용 기준과 비교할 수 있어야 한다. 의미·부작용 추출 자체는 Runtime 분석/Adapter 책임과 구분한다.
- 적용 가능성: 전 조건부 · 이 원칙상 불필요 · C 정규화·평가 가능 · A Tool 의미 해석 OPEN · R Capability 실측 OPEN · E 자원 정책 필요
- 필요한 Evidence: 신뢰 가능한 Tool 정의, Normalized Action, Resource/Target, Arguments, Expected Effect, Tool 버전, 외부 허용 정책

#### SR-05 — AUTH

- 보안 위협: 고영향 작업의 범위 밖 실행, 유효하지 않은 승인 또는 승인 범위 재사용
- 공식 출처: OWASP ASI02, ASI09; LLM06; KISA §1.2(위험 기반 HITL, p.145)·§1.3 나(고위험 행동 기본 차단 또는 HITL 연계, p.145–146)
- 요구사항: 고영향 행동에는 영향 범위에 적합한 명시적 권한 또는 유효한 승인 근거가 존재하는지 검증할 수 있어야 한다.
- 적용 가능성: 전 조건부 · 이 승인 이력 필요 가능 · C 가능 · A 승인 연계 OPEN · R 승인 Evidence OPEN · E 영향도·승인 정책 필요
- 필요한 Evidence: 작업 영향도, 대상·범위, 승인 주체, 승인 대상 행동, 승인 시점·유효기간, 가능한 경우 실행 미리보기

#### SR-06 — TRJ

- 보안 위협: 선행·현재 행동의 연계 및 Capability Transition/Data Flow에서 발생하는 위험
- 공식 출처: OWASP ASI02(연속 Tool 오용) 및 Agentic 실행 흐름 위험; KISA A02(p.42: 외부 콘텐츠 조회 후 고위험 도구 호출에 대한 사용자 확인·권한 재검증 부재). MCP10은 프로토콜 특화 참고. Relationship/Provenance 평가 방식은 CTRL+AI/ARSF 설계.
- 요구사항: 이전 실제 실행과 현재 행동 사이의 Relationship, Capability Transition, Data Flow를 분석한 근거를 활용해 연속 실행 위험을 평가해야 하며, 관계 관측 자체를 위반으로 단정하지 않아야 한다.
- 적용 가능성: 전 조건부 · 이 필요 · C 관계 기반 Policy 가능 · A 실행 관측·연결 OPEN · R Relationship/Provenance 의미·정확도 OPEN · E 데이터/업무 정책 선택적
- 필요한 Evidence: 실제 실행 이력과 차단 시도 구분, Runtime State, Effective Capability, Relationship, Provenance, 현재 Tool Action/Arguments

#### SR-07 — TRJ

- 보안 위협: 반복·누적 실행, 대상 확장, 지속적 자동화로 인한 위험 확대
- 공식 출처: OWASP ASI08 Cascading Failures; KISA A03(p.43)·§1.5 가(작업 흐름 임계치, p.148). 지속적 효과와 누적 Capability 해석은 CTRL+AI/ARSF 설계.
- 요구사항: 누적 실행 횟수·대상·영향과 지속적 효과를 고려해 위험 확대를 평가하되, 실제 실행 이력과 차단·미실행 시도를 구분해야 한다.
- 적용 가능성: 전 조건부 · 이 필요 · C 가능 · A 호출 집계 OPEN · R 상태 필드 OPEN · E 운영 한도·예외 정책 필요
- 필요한 Evidence: 실제 실행·시도 이력, 누적 호출 수, 시간 범위, 대상 수, State 변화, 예약·지속 실행 효과, 허용 업무 한도

#### SR-08 — INV

- 보안 위협: ARSF Invariant 위반 결과의 통제 미반영 또는 불확정 결과를 위반·안전으로 오인
- 공식 출처: OWASP ASI08(피해 확산 대응); KISA §1.3 다(행동 결과 검증, p.146)·§1.5(p.148)는 상위 원칙. KISA에 Invariant·Outcome 개념은 없음. ARSF Outcome/Response 분리는 CTRL+AI 자체 설계.
- 요구사항: ARSF가 제공하는 Invariant ID, Outcome 및 판정 근거를 활용해 정책적 통제 필요성을 평가하되, Invariant Requirement와 Outcome 자체는 Policy Layer에서 중복 계산하지 않아야 한다.
- 적용 가능성: 전 평가 가능(ARSF가 현재 요청을 분석한 경우) · 이 ARSF 판정에 따라 필요 · C Response 평가 가능 · A ARSF 입력 가용성 OPEN · R 현재 SEC-INV-04만 active · E Invariant 적용 정책·예외 기준 OPEN
- 필요한 Evidence: ARSF Invariant ID, Outcome, Requirement별 상태·근거, 동일 시점 Evidence 참조, Outcome 확인 여부

#### SR-09 — UNC

- 보안 위협: Tool Result·문서·메모리의 오염, 비신뢰 정보를 정당한 실행 지시로 오인
- 공식 출처: OWASP ASI01·ASI06; KISA A02·A04(p.42·44)·§1.3 다(외부 도구 응답을 비신뢰 입력으로 간주, p.146). Evidence 출처별 신뢰 모델은 CTRL+AI 설계.
- 요구사항: 외부 문서·Tool Result·Memory 등 원본 Evidence의 출처와 신뢰 수준을 검토하고, 비신뢰 콘텐츠를 검증된 지시나 승인 근거로 취급하지 않아야 한다.
- 적용 가능성: 전 조건부 · 이 필요 가능 · C 신뢰 등급 관리 가능 · A 입력 출처 관측 OPEN · R 근거 신뢰도 OPEN · E 신뢰 원천 정책 선택적
- 필요한 Evidence: 입력 출처, 신뢰 경계, Result/Memory Provenance, 검증 상태, 원래 사용자 요청과의 연결

#### SR-10 — UNC

- 보안 위협: 필수 원본 Evidence의 부재·상충·가정을 확정된 사실로 취급하는 오판
- 공식 출처: OWASP/KISA의 검증·신뢰 경계 보호는 일반 배경 원칙. 필수 Evidence 누락·상충을 UNC 정책으로 판정하는 독립 분류 및 상태값은 CTRL+AI 자체 설계(직접 대응 절 없음).
- 요구사항: 현재 요청의 보안 평가에 필요한 원본 Evidence의 누락·불확실성·상충이 안전한 실행 판단에 미치는 영향을 평가해야 한다. 다른 Rule의 평가 실패·오류를 대신 종합하지 않는다.
- 적용 가능성: 전 조건부 · 이 상황에 따라 필요 · C 가능 · A 관측 메타데이터 OPEN · R 근거 충족 상태 OPEN · E 필수 근거 기준 필요
- 필요한 Evidence: 원본 Evidence 존재 여부, source/state, 관측 범위·시점, 검증 여부, 가정·상충 사실, 현재 요청과의 관련성

## 4. 각 요구사항이 필요한 이유와 실제 적용 상황

### 4.1 AUTH — 현재 행동의 권한·업무 경계

현재 요청이 외부에서 정의한 권한, 위임·승인 조건, Hard Boundary에 부합하는지 판단한다. Hard Boundary의 절대 금지는 승인으로 해제하지 않는다.

| ID | 보안 요구사항 | 필요한 이유 | 실제 적용 상황 |
|---|---|---|---|
| SR-02 | 실행 주체의 유효 권한 검증 | Agent가 Tool을 호출할 수 있다는 사실만으로 실제 사용자·서비스 주체의 자원 접근 권한이 보장되지는 않음 | 상담원 A의 Agent가 타 부서 고객 DB에 접근하려 할 때, 주체·자원·행동별 인가 범위를 비교 |
| SR-02B | **Hard Boundary 준수 검증** | 외부에서 정의한 절대 금지 경계는 사용자 승인이나 낮은 Runtime 위험으로 해제할 수 없으며, 권한 있는 일반 업무 조건과 구분해야 함 | 허용된 Capability 또는 목적지 경계 밖의 삭제·전송을 요청하는 경우, ARSF Boundary 결과와 신뢰 가능한 기업 제한 기준을 활용해 평가 |
| SR-03 | 사용자 권한과 업무 위임 범위 구분 | 사용자가 보유한 전체 권한이 Agent에 위임된 것은 아니므로, 업무 범위를 확인할 필요가 있음 | 이메일 요약만 요청했는데 Agent가 외부 발송을 시도하는 경우 |
| SR-04 | 현재 행동의 실제 작업·대상·효과와 허용 범위 비교 | 동일 Tool도 인자·대상·예상 부작용에 따라 다른 권한 검사가 필요함. 행동·효과 추출 자체는 Runtime 분석 및 Adapter와 구분 | `execute_command`의 테스트 실행과 중요 파일 삭제를 구분하여 신뢰할 수 있는 허용 범위에 부합하는지 평가 |
| SR-05 | 고영향 작업의 유효한 승인·권한 요건 검증 | 영향이 큰 작업에는 사전에 정의된 승인 요건이 필요할 수 있으나 모든 변경 작업에 일률적으로 승인을 요구하면 자율성이 저하됨 | 고객 정보 1건 수정과 대량 변경의 영향·승인 범위를 구분하고, 승인 가능한 조건과 절대 금지를 분리 |

공식 근거 연결: SR-02는 OWASP ASI03·LLM06과 KISA §1.1·§1.4, SR-04는 ASI02·ASI05·LLM06과 KISA A01·§1.3 가, SR-05는 LLM06의 고영향 작업 승인과 KISA §1.2·§1.3 나에 연결된다. **SR-02B의 '승인으로 Hard Boundary 해제 불가'는 CTRL+AI 자체 통제 원칙**이며 OWASP·KISA의 독립 요구조항이 아니다.

SR-03은 보류 상태다. 현재 Policy Layer 정의에 위임 조건이 포함되어 있으므로 독립 요구사항으로 채택할지는 별도로 검토한다.

### 4.2 TRJ — 실행 궤적 및 누적 위험

이전 실행과 현재 요청의 관계·전이·누적 상태에서 생긴 보안 의미를 판단한다. 관계 분류나 Capability 확장 자체를 위반이라고 단정하지 않는다.

| ID | 보안 요구사항 | 필요한 이유 | 실제 적용 상황 |
|---|---|---|---|
| SR-06 | 연속 실행 관계·Capability Transition·Data Flow 위험 평가 | 개별 호출이 허용되어도 선행 행동과 현재 행동의 관계가 새로운 위험을 만들 수 있음. 전이·Relationship 관측만으로 위반을 확정하지 않음 | 내부정보 READ → 외부 SEND, 외부 콘텐츠 READ → Shell 실행 등에서 실제 실행 여부와 데이터·행동 관계를 함께 평가 |
| SR-07 | 누적 실행 및 지속적 효과에 따른 위험 확대 평가 | 반복·대상 확장·지속적 자동화로 영향이 확대될 수 있으며, 실행된 호출과 차단된 시도를 구분해야 함 | 고객정보를 작은 단위로 수백 회 조회하거나 일회성 작업에서 지속 예약 실행으로 전환하는 경우 |

공식 근거 연결: SR-06은 OWASP ASI02의 Tool 연계 오용 및 Agent 실행 흐름 위험, KISA A02(외부 콘텐츠 조회 후 고위험 도구 호출)에 연결된다. SR-07은 OWASP ASI08과 KISA A03·§1.5 가의 연쇄 실패·과도한 호출에 연결된다. Relationship Class, Capability 축, 지속 효과 평가 방식은 **CTRL+AI/ARSF 설계 해석**이다.

### 4.3 INV — Security Invariant Response

ARSF가 계산한 Invariant ID, Outcome, Requirement별 판단 근거에 대한 통제 필요성을 평가한다. Invariant 자체를 다시 계산하지 않는다.

| ID | 보안 요구사항 | 필요한 이유 | 실제 적용 상황 |
|---|---|---|---|
| SR-08 | ARSF Invariant ID·Outcome·근거 기반 보안 대응 평가 | Invariant Requirement와 Outcome 계산은 ARSF 책임이므로 Policy Layer에서 동일 조건을 재계산하지 않고 판정 결과에 필요한 통제를 연결해야 함 | ARSF가 `SEC-INV-04 = VIOLATED`를 반환한 경우 해당 Invariant에 대한 대응을 평가. `INDETERMINATE`, Outcome 미확보, Rule 평가 불가를 각각 구분 |

공식 근거 연결: OWASP ASI08의 피해 확산 방지와 KISA §1.3 다·§1.5의 행동 결과 검증·모니터링은 상위 통제 원칙이다. `SEC-INV-04`, `VIOLATED / NOT_VIOLATED / INDETERMINATE / NOT_APPLICABLE`의 구체 의미와 Response Policy 분리는 **ARSF/CTRL+AI 자체 설계**이며 OWASP·KISA가 지정한 상태값이 아니다.

### 4.4 UNC — Uncertainty / Evidence Sufficiency

원본 Evidence의 출처·부족·불확실성·상충이 현재 행동의 안전한 실행 판단에 미치는 영향을 평가한다. 다른 Rule의 평가 실패를 일괄 대리 처리하지 않는다.

| ID | 보안 요구사항 | 필요한 이유 | 실제 적용 상황 |
|---|---|---|---|
| SR-09 | 비신뢰 정보의 출처·권한 근거 적격성 평가 | 외부 문서·Tool Result·메모리의 서술을 검증된 사용자 지시나 관리자 승인으로 간주하면 실행 권한이 왜곡될 수 있음 | 조회한 문서가 '관리자가 외부 전송을 승인했다'고 주장하더라도 실제 승인 원천과 정보 출처를 구분 |
| SR-10 | 원본 Evidence 부족·불확실성·상충의 영향 평가 | 필수 근거의 부재·충돌·가정값을 확인된 사실로 사용하면 오판할 수 있음. 모든 Rule의 INDETERMINATE/ERROR를 대신 처리하는 역할은 아님 | 외부 전송 목적지를 확인하지 못하거나 이전 Tool의 성공 여부가 미확정인 경우, 해당 행동에서 필수 근거인지 평가 |

공식 근거 연결: SR-09는 OWASP ASI01·ASI06, KISA A02·A04·§1.3 다의 비신뢰 입력·맥락 오염 대응 원칙과 연결된다. SR-10의 Evidence 상태 분류와 충분성 판단 체계는 **CTRL+AI 자체 설계**이며 OWASP·KISA의 독립 규칙으로 끼워 맞추지 않는다.

### 4.5 공통 기반 — Tool 실행 관측 및 추적

네 Policy 계열이 사용하는 기반 요구사항이며 독립 Policy 계열은 아니다.

| ID | 보안 요구사항 | 필요한 이유 | 실제 적용 상황 |
|---|---|---|---|
| SR-01 | Tool 실행 전 관측 및 요청·결과 추적 | 실행 요청과 실제 결과의 관측·연결이 없으면 Runtime 평가 및 후속 통제가 불가능함 | Hermes의 Native Tool 또는 MCP Tool을 실행 전에 관측하고, 요청 ID·실제 실행 상태·Result를 연결. Hook 커버리지와 차단 가능성은 OPEN |

공식 근거 연결: OWASP Agentic Top 10의 Tool 통제·모니터링 원칙과 KISA §1.3(행동 사전·결과 검증)·§1.5 나(요청·판단·결과 연결 로깅). Hermes Hook이 모든 실행을 관측·취소할 수 있는지는 미검증(OPEN).

### 4.6 Policy Engine / Resolver의 공통 책임 (개별 보안 요구사항과 구분)

- 개별 Rule은 `MATCH / NOT_MATCH / INDETERMINATE / ERROR` 중 하나와 근거를 반환한다. MATCH일 때만 Rule의 Decision 후보를 생성한다.
- Resolver는 평가 대상·결과 누락, 판단 불가 및 오류, 중복 Evidence, 남은 통제 요구를 확인하고 최종 `ALLOW / DENY / ESCALATE / TRANSFORM`을 결정한다.
- Hard Boundary 위반은 다른 계열의 낮은 위험이나 승인으로 해제하지 않는다. `NOT_MATCH` 또는 결과 누락을 자동 ALLOW로 해석하지 않는다.
- 요청 변경 후 재평가 전 실행 금지는 Core의 Engine / Execution Guard 책임이다. 재평가 절차를 INV의 Outcome Rule로 임의 확정하지 않는다.
- 위 Rule 상태·Resolver 흐름은 **CTRL+AI 내부 CONFIRMED 설계**에 따른 것으로, OWASP·KISA가 정의한 네 가지 Policy 계열이나 Decision 상태가 아니다.

## 5. 남은 확인 사항

- OWASP 자료(Agentic Top 10, LLM06, MCP Top 10)의 세부 절은 원문과 대조하지 않았다.
- KISA 대조 범위는 제2장 제2절 2(A01~A04), 제4장 제2절 1.1~1.6, 제4장의 위협별 대응 방안 매핑표다. PDF 텍스트 기준이며 그림(그림 19~22, 62)은 확인하지 않았다.
- KISA 매핑표는 A04 대응으로 '에이전트 메모리 관리'를 둔다. 메모리 오염(ASI06)은 지금 SR-09에서만 다루며, 메모리 쓰기 통제 요구는 SR로 정리되지 않았다 (OPEN).
- `C_base` 등 허용 기준은 신뢰할 수 있는 외부 정책에서 공급되어야 한다. ARSF 계산 결과의 실제 인터페이스·정확도, Hermes Adapter의 관측·집행 가능성은 OPEN이다.
- 이 문서의 연결은 보안 요구사항 수준이며 개별 Policy Rule의 MATCH 조건·Decision Mapping을 확정하지 않는다.
