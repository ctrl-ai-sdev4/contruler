# CTRL+AI Core Policy / Enterprise Policy 구조 설계안

> 출처: Notion "CTRL+AI Core Policy / Enterprise Policy 구조 설계안" (https://app.notion.com/p/3f8b48e1a2718054ba8ff4f3aebc3fac), 2026-10-13 10:08 UTC 기준 사본.
> 이후 결정: ADR-016(Core 기본값), ADR-022(C_base 출처), ADR-024(Policy Release, PROPOSED) — `../decisions.md`.

> **설계 방향 (2026-10-13 기준)**
> **Core Policy Bundle + Optional Enterprise Policy Configuration + Runtime Authorization Context**를 채택한다. Core에 별도의 복잡한 Policy Selection Engine을 추가하거나 기업별 Custom Rule을 구현하지 않는다. 기존 ARSF Runtime Evaluation과 AUTH/TRJ/INV/UNC Rule을 최대한 재사용한다.
> **주의:** 아래 JSON과 파일 구조는 구현 제안이다. 기존 문서에 없는 필드·Policy ID·Decision Mapping을 확정된 사양으로 간주하지 않는다.

## 1. 결론: 왜 이 구조인가?

- **Core Policy:** CTRL+AI가 기본 제공하는 보안 요구사항, 어떤 Rule을 언제 필수로 평가할지, 기본 통제 기준을 관리한다. **Core Policy는 Rule 그 자체가 아니다.**
- **Enterprise Policy Configuration (Optional):** 기업별 허용 Tool, 금지 목적지, 허용 Action, 최대 Scope 등 **정책 설정값**을 제공한다. 내용상 기업의 보안 정책이지만, 독립적인 Enterprise Policy Rule 또는 Policy Engine을 만들지는 않는다.
- **Runtime Authorization Context:** 현재 실행 주체·Resource·Action에 대한 **검증된 권한 사실**을 제공한다. 기업 IAM/ACL, 신뢰할 수 있는 Adapter, 하위 서비스 등 출처와 유효성이 확인되어야 한다.
- **Rule Matching:** 기존 AUTH/TRJ/INV/UNC Rule의 Match 조건을 Rego(OPA) 등으로 평가한다.
- **Conflict Resolution:** 기존 후보 Decision을 종합하고 미확인 필수 평가를 확인한 후 `ALLOW / DENY / ESCALATE / TRANSFORM` 중 하나를 결정한다.

**Core Policy를 유지하는 이유:** Rule을 어떤 보안 요구사항에 연결하며, 어떤 검사까지 완료되어야 실행 가능한지 운영 관점에서 관리할 수 있기 때문이다. 다만 초기 PoC에서는 이를 **기존 Rule + 메타데이터 + 기본 통제값을 묶은 하나의 Core Policy Bundle**로 구현하고, 별도의 Policy 엔진 계층은 만들지 않는다.

**Enterprise Policy를 따로 만들지 않는 이유:** 현재 필요한 기업별 차이는 대부분 **기존 Rule이 비교할 기준값의 차이**이기 때문이다. 예: A기업 Gmail/Notion 허용, B기업 Gmail/Slack 허용 → 두 기업 모두 AUTH-HB-010 하나를 사용하되 입력 Allowlist만 다르다. 기업별 새로운 판단 논리가 필요해지는 시점에만 Custom Policy/Rule 확장을 검토한다.

## 2. 전체 아키텍처

(구조도 이미지는 Notion 원본 참고)

```text
Agent / Adapter
       ↓
ARSF Runtime Evaluation
 (Capability / State / Relationship / Provenance / Invariant)
       ↓
Decision Engine API
  ├─ Core Policy Bundle Loader
  │   ├─ Rule Registry: AUTH / TRJ / INV / UNC
  │   ├─ Rule Applicability / Required Inputs
  │   └─ Core Boundary Configuration
  ├─ Context Normalizer / Merger
  │   ├─ Enterprise Policy Configuration (optional)
  │   └─ Runtime Authorization Context (verified facts)
  ├─ Rule Evaluator (OPA / Rego)
  ├─ Policy Result Aggregator
  └─ Conflict Resolver
       ↓
Final Decision + Reasons / Evidence / Version
       ↓
Enforcement Engine
       ↓
Tool Execution / Approval / Transform 후 재평가

Admin Console Server (Control Plane)
  → Enterprise 설정 등록·검증·버전 관리
  → Decision Engine에 활성 설정 Snapshot 제공
```

- **ARSF 유지:** Runtime Evidence 분석과 State 갱신 책임 유지. Decision Engine에서 Provenance/Capability를 다시 계산하지 않는다.
- **Decision Engine 신규 책임:** 활성 Core Bundle과 정규화된 기업 입력을 결합하고, 필요한 Rule을 선정·평가·종합한다.
- **OPA 책임:** 기존 Rule 조건 평가. OPA가 기업 설정을 수집하거나 Tool을 실행하지 않는다.
- **Enforcement 책임:** ALLOW 실행, DENY 차단, ESCALATE 승인 절차, TRANSFORM 수행. 변경된 요청은 ARSF 및 적용 Rule로 **반드시 재평가**한다.
- **Admin Console 책임:** 설정의 CRUD·검증·버전·활성화. Tool 호출마다 Admin Console에 동기 질의하지 않고 활성 Snapshot을 사용한다. 초기에는 별도 서비스 분리·IAM 자동 연동을 강제하지 않는다.

## 3. Policy와 Rule을 어떻게 구분하나?

| 구분 | Core Policy | Policy Rule |
|---|---|---|
| 질문 | 어떤 보안 요구사항과 통제를 적용할까? | 현재 Evidence가 특정 조건을 만족했나? |
| 정의 | 보안 목적, 적용 범위, 필수 검사, 기본 기준 | Match 조건, 필요 입력, Evidence, 후보 Decision |
| 관리 | Bundle 내 선언적 메타데이터/설정(JSON) | Rule Registry + Rego(기존 Rule 기준 유지) |
| 결과 | 어떤 Rule을 평가하고 어떤 근거를 필수로 요구하는가 | MATCH / NOT_MATCH / INDETERMINATE / ERROR |

- **하나의 보안 요구사항이 여러 Rule을 참조할 수 있다.** 반대로 Rule을 여러 요구사항에서 재사용할 수 있다.
- 그러나 여러 Rule을 참조한다고 자동으로 `AND` 또는 `OR` 조건을 추가하는 것은 아니다. **각 Rule은 기존 Match 의미를 유지**하고 Decision Engine이 결과와 통제 요구를 종합한다.
- **Core Policy Bundle 권장 구성:** `rule_id`, 보안 요구사항 참조, 적용 범위, 필수 Evidence/필수 평가 여부, 기존 후보 Decision Mapping 참조, Core 기본 설정값/버전.
- **별도 Policy Selection Engine 생략:** 초기에는 Rule Registry의 적용 범위로 필요한 Rule을 선정한다. 고유한 Policy Registry가 실제로 필요해질 때 추가한다.

### 기존 Rule 연결 예

| 보안 목적 | 기존 Rule 예시 | 역할 |
|---|---|---|
| Tool / Action / Resource 경계 | AUTH-HB-010 / 020 / 030 | 적용되는 도구·행동·자원 제한 위반 여부 |
| 외부 전송 | AUTH-HB-050 + TRJ-010 | 목적지 경계 / 과거 데이터 획득과 현재 전송의 관계 |
| 승인 요구 | AUTH-HB-080 | 해당 요청에 유효한 승인이 필요한지 |
| Invariant / Evidence 충분성 | 기존 INV / UNC Rule | 기존 세부 조건과 Mapping 그대로 활용 |

**중요:** 위 연결은 설계상 그룹핑 예시다. TRJ 및 INV/UNC의 실제 Match 조건·Decision 후보는 최신 개별 Rule 문서를 기준으로 하며 임의 변경하지 않는다.

### Core Policy Bundle 메타데이터 예시 (제안)

```json
{
  "bundle_version": "0.1.0",
  "rules": [
    {
      "rule_id": "AUTH-HB-010",
      "category": "AUTH",
      "applies_to": ["tool_request"],
      "requires": ["normalized_tool_identity"],
      "rego_ref": "auth.tool_boundary"
    },
    {
      "rule_id": "AUTH-HB-050",
      "category": "AUTH",
      "applies_to": ["egress_request"],
      "requires": ["normalized_destination"],
      "rego_ref": "auth.egress_boundary"
    }
  ]
}
```

- 위 `applies_to`, `requires`, `rego_ref`는 **신규 계약 후보**다. 특히 `requires`는 Rule 자체의 필요 입력과 별도로 **어떤 기준이 현재 요청에 필수인지**를 확인해야 한다.
- Rule의 후보 Decision은 기존 Rule Registry/정책 명세에서 단일 관리한다. Bundle에 동일한 Match 조건이나 후보 Decision을 중복 정의하지 않는다.

## 4. Enterprise 입력 구조

### 4.1 Enterprise Policy Configuration (설정값)

- Tool Allowlist/Denylist, 허용 Action, Resource Scope, 금지/허용 Egress Domain, 최대 Scope, 승인 필요 조건 등.
- 기업마다 데이터 원본 형식은 달라도 **같은 정규화 스키마**로 Decision Engine에 공급한다.
- 이것은 의미상 기업 정책이다. 다만 **새 Rule이 아니라 기존 Core Rule의 비교 기준**으로 사용한다.
- Core Hard Boundary는 기업 설정으로 완화할 수 없다. 강제 금지 목록은 합집합, 활성 강제 허용 목록은 교집합, 강제 상한은 더 엄격한 쪽을 적용한다. 단, 서로 다른 적용 범위와 활성화 상태를 먼저 정규화해야 한다.

### 4.2 Runtime Authorization Context (권한 사실)

- 요청 주체, 신뢰된 역할, Action/Resource/Tenant에 관한 유효한 허가·불허 근거, 위임/승인 상태 등.
- `role = analyst`라는 문자열만으로 특정 고객정보 READ 권한이 확인된 것은 아니다. ACL/RBAC 매핑 또는 권한 확인 결과 등 **신뢰된 근거가 필요**하다.
- Authorization 확인 책임이 신뢰된 하위 서비스에 있다면 이를 명시하고, CTRL+AI가 실제 ACL까지 확인한 것처럼 Audit에 기록하지 않는다.

### 정규화 입력 예시 (개념 계약 — 확정 아님)

```json
{
  "enterprise_config": {
    "status": "AVAILABLE",
    "version": "enterprise-v1",
    "tool_allowlist": {
      "enforced": true,
      "values": ["gmail.search", "gmail.send"]
    },
    "denied_domains": ["blocked.example"]
  },
  "runtime_authorization": {
    "status": "VERIFIED",
    "subject_id": "user-123",
    "source": "trusted-auth-adapter",
    "grants": [
      {
        "resource": "report/*",
        "actions": ["READ"]
      }
    ]
  }
}
```

- 필드 예시는 계약 초안. 실제 입력에는 `source`, `version`, 조회/검증 시점과 적용 범위를 명시하고, 민감한 자격 증명 원문은 기록하지 않는다.
- Enterprise 설정 없음과 실제 사용자 권한 미확인은 별개 상황이다. `enterprise_config.status`가 비활성이라고 `runtime_authorization`이 자동으로 허가되는 것은 아니다.

## 5. Enterprise Context가 없으면 어떻게 동작하나?

### 5.1 설정/근거의 상태를 섞지 않는다

| 상태 | 의미 | 처리 |
|---|---|---|
| NOT_CONFIGURED | 기업 추가 제한을 사용하지 않기로 한 상태 | Core 기준으로 계속 평가 |
| AVAILABLE | 기업 설정이 유효하게 로드됨 | Core와 결합 후 평가 |
| LOAD_FAILED | 활성 또는 필수 설정을 로드하지 못함 | 오류 / Fail-closed |
| 활성화된 빈 Allowlist | 허용 항목이 명시적으로 0개 | 해당 범위 내 전부 불허 가능 |
| Allowlist 자체 미설정 | 그 제한을 적용하지 않음 | 빈 목록과 동일시하지 않음 |
| 필수 Authorization 미확인 | 현재 주체·자원 권한 증거가 없음 | INDETERMINATE, 실행 불허 |

### 5.2 Rule과 Policy 상태 구분

- **입력 UNKNOWN:** 정보 자체가 미확정 또는 미관측.
- **Policy NOT_APPLICABLE:** 해당 보안 요구사항이 현재 요청에 적용되지 않음.
- **Rule NOT_MATCH:** 필수 정보가 충분하며 Match 조건이 성립하지 않음. **ALLOW와 다름.**
- **Rule INDETERMINATE:** 필요한 기준·권한·Evidence가 부족해 위반 여부를 판단 불가.
- **Rule ERROR:** 평가 처리 실패 또는 필수 설정 조회 실패.
- **Rule MATCH:** 기존 Rule 조건이 실제로 성립함. 이때만 Rule의 기존 후보 Decision을 생성한다.
- **UNC 책임:** Evidence 불충분을 독립적으로 탐지할 수 있으나, AUTH의 판단 불가를 실제 권한 허가로 바꾸거나 해소하지 않는다.

### 5.3 Core-only 실행 원칙

- 기업 설정이 없어도 Core Boundary, 기존 TRJ/INV, UNC 등 **검사 가능한 항목은 정상 평가**한다.
- 기업 금지 목록 부재 자체가 DENY 조건을 성립시키지 않는다. 반대로 목록이 없다는 이유로 실제 접근 권한을 **ALLOW로 추정하지 않는다.**
- **최종 ALLOW 가능 조건:** 지원된 실행 범위에 속함 + 적용 필수 Rule 평가 완료 + 미해결 INDETERMINATE/ERROR 없음 + 확인된 위반/미해결 승인 요구 없음 + 실행에 필요한 유효 권한 확인 또는 책임 있는 하위 권한 검증이 보장됨.
- 활성화된 필수 기업 정책 조회가 실패했거나 Rule 선정 결과가 부적절하게 비어 있으면 **자동 ALLOW 금지**한다.
- 초기 PoC에서 해결 불가능한 필수 판단 부재·평가 실패는 최종 실행을 거부하되, Audit에 `POLICY_VIOLATION`과 `INSUFFICIENT_EVIDENCE`/`EVALUATION_ERROR`를 명확히 구분한다. 단순 조회 누락을 확인된 위반이라고 기록하지 않는다.

## 6. Policy Evaluation / Decision 흐름

```text
1. ARSF Evaluation Input 수신
2. Core Bundle + Optional Enterprise 설정 + 권한 사실 준비
3. Context 정규화 / Core·Enterprise 강제 경계 결합
4. 기존 Rule Metadata 기반 적용 대상·필수 평가 선정
5. OPA Rule Matching
   → MATCH / NOT_MATCH / INDETERMINATE / ERROR
6. Rule 후보 Decision 및 미해결 사항 수집
7. Conflict Resolution / 필수 평가 완료 검사
   → ALLOW / DENY / ESCALATE / TRANSFORM
8. Enforcement
   → TRANSFORM 시 변경 요청 재평가
```

- **정책 적용 대상 선정과 Rule Matching은 논리적으로 구분**한다. 초기에는 별도 서비스나 무거운 엔진 없이 Rule Metadata 기반으로 처리한다.
- **MATCH만 후보 Decision을 생성**한다. NOT_MATCH는 허가가 아니다. INDETERMINATE/ERROR는 별도 미해결 항목으로 Resolver에 전달한다.
- **확인된 강제 DENY는 우회하지 못한다.** 활성 강제 경계를 어긴 요청은 승인이나 TRANSFORM 후보 때문에 ALLOW로 바뀌지 않는다.
- **TRANSFORM은 기존 Rule이 허용하는 통제여야 한다.** Decision Engine은 근거·변경 요구를 Enforcement에 전달하고, 실제 수정은 Enforcement가 수행한 뒤 변경된 요청을 재평가한다.
- **ESCALATE는 승인 가능한 요청일 때 사용**한다. 관리자가 부족한 Evidence를 보완하는 과정과 정식 실행 승인은 구분한다.
- **우선순위만으로 ALLOW 결정하지 않는다.** 먼저 미완료 필수 검사와 실패 상태를 확인한다. 유효 후보 간에는 기존 Resolver 우선순위를 활용한다.
- 최종 결과와 함께 적용 Bundle/기업 설정 버전, Rule별 상태, 후보 Decision, Evidence Ref, 차단 이유를 Audit에 기록한다.

## 7. 대표 시나리오

### A. 기업 설정 없이 Gmail 검색

- `gmail.search` 요청, 기업 설정은 `NOT_CONFIGURED`.
- Core Rule은 필요한 ARSF Evidence를 기반으로 계속 평가.
- 인증된 Gmail 실행 환경의 접근 통제가 신뢰할 수 있고 Core의 필수 검사가 모두 완료되어 위반·미해결 항목이 없으면 **ALLOW 가능**.
- 기업 권한 데이터를 확보하지 못한 경우 이를 확인한 기업 ACL로 기록하지 않는다.

### B. 기업 권한이 READ만 허용하는데 DELETE 요청

- 검증된 기업 설정/권한 근거에 따르면 대상 Resource에서 READ만 허용.
- 현재 Action은 DELETE → 적용 조건 충족 시 `AUTH-HB-020 MATCH`, **DENY 후보**.
- 추가 TRJ 위험이 없어도 실제 권한 경계 위반이므로 최종 DENY.

### C. 민감정보 조회 후 외부 전송 + 기업의 승인 요구

- ARSF가 이전 데이터 획득과 현재 전송의 관계를 확인.
- 기업은 목적지 자체는 허용하지만 해당 데이터 반출에 추가 승인 요구.
- 목적지 제한 AUTH는 NOT_MATCH일 수 있어도, 기존 TRJ 조건과 승인 Rule이 성립하면 **ESCALATE 후보** 생성 가능.
- 별도로 목적지가 명시적 금지 대상이라면 AUTH-HB-050 MATCH → **DENY**가 우선.
- Runtime 위험 신호 자체와 실제 금지·승인 요구를 구분한다.

## 8. 최소 PoC 구현 범위

| 모듈 | 초기 구현 |
|---|---|
| Core Bundle / Rule Registry | 기존 Rule ID와 Rego 연결, 적용 범위·필수 입력 정의 |
| Context Normalizer + Merger | 정규화 JSON 입력, Core 기준과 기업 설정 결합 |
| Rule Evaluator | OPA/Rego로 기존 Rule Matching |
| Result Aggregator / Resolver | 후보·불확실·오류 취합과 최종 Decision |
| Admin Console (최소) | 기업 설정 JSON 등록·검증·활성 버전 제공 |
| Audit | 정책 버전, Rule 평가 상태, Evidence, 결과 사유 기록 |

- Decision Engine은 **단일 API Server**부터 시작한다. OPA는 임베디드 또는 로컬 프로세스로 구성할 수 있으며, 서버 언어 확정 후 결정한다.
- 기업별 Custom Rule Editor, Enterprise Policy 전용 엔진, 복잡한 Policy Selection 마이크로서비스, 전체 IAM/SSO 자동 연동은 **초기 PoC 범위 제외**.
- 권장 테스트: (1) Core-only 정상 평가 (2) 필수 권한 미확인 (3) 기업 Tool 금지 (4) Allowlist 미설정 vs 명시적 빈 값 (5) Context 조회 실패 (6) AUTH DENY + TRJ ESCALATE (7) TRANSFORM 재평가.

## 9. 확정 / 추가 결정 필요

### 현재 채택한 방향

- Core Policy는 **경량 Bundle** 방식. Rule과 Policy를 분리하되 새 독립 Policy Engine은 만들지 않음.
- 기업별 신규 Rule 대신 **Enterprise Policy Configuration**을 기존 Core Rule에 주입.
- **Runtime Authorization Context는 별도 분리**해 검증된 권한 사실만 사용.
- 기존 ARSF 및 AUTH/TRJ/INV/UNC Match 의미·후보 Decision 유지.
- 최종 Decision은 `ALLOW / DENY / ESCALATE / TRANSFORM` 유지.

### 구현 전 추가 결정이 필요한 사항

1. **Core 필수 검사의 범위:** 어떤 Agent/Tool/Action/Resource까지 Core-only ALLOW를 보장할지. 실행 권한 검사 책임이 CTRL+AI인지 하위 서비스인지 명시.
2. **Context 상태·입력 계약:** NOT_CONFIGURED, 빈 설정, UNKNOWN 권한, LOAD_FAILED의 구체적인 JSON 스키마·버전/출처 필드.
3. **Rule Metadata 매핑:** 기존 Rule별 적용 범위·필수 Evidence·후보 Decision을 최신 개별 Rule 문서와 정합화.
4. **실패 처리 및 TRANSFORM:** 필수 입력 부족/평가 오류의 최종 Decision 매핑, TRANSFORM 후보 선택 조건과 재평가 제한을 기존 Resolver 계약에서 확정.

> **설계 원칙:** 새로운 Policy 시스템을 처음부터 만드는 것이 아니라, 기존 ARSF와 Rule을 활용해 기업 설정의 유무와 관계없이 **근거가 있는 일관된 Decision**을 생성한다. 미확인 Authorization은 허가로 간주하지 않는다.
