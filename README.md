# CTRL+AI

KISIA **S-개발자 4기**에서 4인 팀으로 진행하는 **업무용 AI Agent의 Tool 실행 평가 및 통제** 프로젝트입니다.

> **명칭 및 범위:** 이 저장소는 CTRL+AI 프로젝트의 코드를 관리합니다. `guard`는 GitHub Repository 이름입니다. 아키텍처 설명은 2026-10-14 기준 팀 설계 합의를 유지하며, 코드·통합 테스트 현황은 2026-10-22의 `test/guard-integration` 로컬 작업 트리를 기준으로 보완했습니다. Hermes 연동 코드와 PD Schema 의존성을 시험 브랜치 공유 대상으로 준비 중이며, Commit·Push는 아직 완료하지 않았습니다.

## 프로젝트 개요

업무용 AI Agent는 내장 Tool 또는 **MCP(Model Context Protocol)** 기반 Tool을 호출해 실제 업무를 수행할 수 있습니다. 개별 Tool 호출이 허용 가능하더라도, 이전 실행 결과와 결합되면 과도한 접근·변경·외부 전송 등 위험한 실행으로 이어질 수 있습니다.

CTRL+AI는 공격 원인(예: Prompt Injection)을 완벽하게 탐지하는 대신, **현재 Tool 요청의 실행 가능 여부를 Static Capability Profile, 실제 Runtime 정보, 이전에 확인된 실행 사실과 실행 흐름을 바탕으로 평가하고, 실제 실행 전에 정책에 따라 판단·통제**하는 것을 목표로 합니다. 기존 조직의 인증·권한 및 접근 통제 체계를 대체하는 시스템은 아닙니다.

- **Static Capability Profile:** Tool이 수행할 수 있는 행동을 실행 전 Metadata 기반으로 표현한 정보
- **Runtime State:** 실제로 실행된 Tool의 관측 결과와 실행 이력 등을 반영하는 상태
- **Execution Evaluation:** 현재 요청과 Runtime State 등을 바탕으로 정책 적용 전에 평가 정보를 구성하는 과정
- **Policy Decision:** 평가 정보에 CTRL+AI Policy Rule을 적용하여 내리는 최종 판단

현재 개발 범위에서는 **User Request / Business State를 직접 판단에 반영하는 기능** 및 **Plan 사전 검증**을 핵심 기능으로 구현하지 않으며, 향후 확장 대상으로 검토합니다.

## 시스템 구성

현재 확정된 주요 **6개 물리 모듈**은 다음과 같습니다. 물리 모듈은 개발·구현 책임을 나누는 단위이며, 반드시 각각 별도의 서버 또는 프로세스에서 실행된다는 뜻은 아닙니다.

| 모듈 | 역할 |
| --- | --- |
| **Agent Integration Layer / Adapter** | Agent의 Tool 실행 전 요청과 실행 후 관측 정보를 Guard에 연결하고, 통제 결과를 Agent의 실행 경로에 반영 |
| **Execution Evaluation Module** | Runtime Context/State 유지·갱신, Capability 및 실행 관계·근거 등을 이용한 구조화된 평가 결과 생성 |
| **Policy Decision Engine** | 평가 결과에 CTRL+AI Policy Rule을 적용하여 최종 Decision 생성 |
| **Enforcement Module** | Decision을 현재 Tool Call의 실행 통제 결과로 처리하고 Adapter와 연계 |
| **Capability / Profile Management Server** | Static Capability Profile 조회·반환 및 신규 Tool Metadata 기반 분류·Profile 생성·저장 |
| **Admin Console Server** | 정책·관리 기능을 담당하며 세부 기능 및 감사(Audit) 범위는 추가 설계 필요 |

**Agent Execution Guard**는 Agent Application/Host와 분리된 외부 서버에 배포하는 방향으로 확정되었으며, Guard 내부에는 **Execution Evaluation / Policy Decision / Enforcement**의 세 모듈이 있습니다. **Adapter**, **Capability / Profile Management Server**, **Admin Console Server**는 Guard 외부의 모듈입니다. Control Plane의 구체적인 물리 배치는 확정되지 않았습니다.

Guard는 Tool을 직접 실행하거나 MCP Proxy로 중계하지 않습니다. **허용된 Tool 호출은 Agent의 기존 실행 경로를 사용합니다.**

### Tool 실행 평가 흐름

1. 현재 Tool Request가 실제 실행 전에 관찰됩니다.
2. Execution Evaluation Module이 **매 Tool Call마다** Capability / Profile Management Server에 Static Capability Profile을 요청합니다. 기존 Profile이 없으면 서버가 Tool Metadata를 기반으로 생성·저장한 뒤 반환합니다.
3. 현재 요청의 Runtime 정보와 이전에 확인된 실행 사실·Runtime State를 바탕으로 구조화된 평가 결과를 생성합니다.
4. Policy Decision Engine이 정책을 적용하여 `ALLOW / DENY / ESCALATE / TRANSFORM` 중 하나의 Decision을 생성합니다.
5. Enforcement Module과 Adapter가 해당 Decision을 Tool 실행 경로에 반영합니다.
6. Tool이 실행된 경우, 실행 후 관측된 결과를 바탕으로 **실제 실행 사실이 확인되면 Runtime State를 갱신(Commit)**하고 이후 Tool 요청 평가에 사용합니다.

**확정:** 위 책임 분리, Profile 매 호출 요청 원칙, Runtime State 갱신 시점, 최종 Decision 4종.

**추가 결정 필요:** 모듈 간 상세 API/Schema, CTRL+AI Policy Rule, ESCALATE/TRANSFORM의 세부 처리, 실패 처리 계약, 데이터베이스 및 실제 배포 구성. 현재 ARSF에 포함된 시험용 Policy/Decision(`ALLOW / HOLD / ASK / BLOCK`)은 CTRL+AI 최종 Policy/Decision으로 채택된 것이 아닙니다.

## 초기 검증 범위

- **우선 대상:** [`taylorwilsdon/google_workspace_mcp`](https://github.com/taylorwilsdon/google_workspace_mcp)의 Gmail MCP Tool
- **최초 검증:** LLM 없이 사전에 정의된 Gmail Tool 실행 시나리오로 Runtime Observation → Evaluation → Decision → Enforcement 흐름 확인
- **후속 구현·과거 실증:** 시험용 Bridge를 통해 Hermes의 내장 `read_file` 허용과 `terminal` 차단을 확인했고, 일반 Hermes와 Guard 적용 Hermes의 `free -h` 비교 데모를 촬영했습니다. 상세 근거와 한계는 [Hermes 재현 안내](integration_tests/HERMES_REPRODUCTION.md)를 참고하세요.
- **추가 확인 필요:** 다른 팀원 PC에서의 재현, 운영용 Profile·Boundary·출처 인증, 실행 후 POST 및 Runtime State Commit, 다른 Tool로의 통제 범위 확장

Gmail MCP의 전체 Tool은 **분석 대상**이지만 모든 Tool 조합을 전수 테스트한다는 뜻은 아닙니다.

## 저장소 구조 및 현재 코드 상태

```text
guard/
├── README.md
├── CONTRIBUTING.md
├── .gitignore
├── adapter/
│   ├── README.md
│   ├── hermes_plugin/ctrlai_adapter/
│   └── tests/
├── guard_api/
│   └── receiver.py
├── integration_tests/
│   ├── README.md
│   ├── HERMES_REPRODUCTION.md
│   └── ...
├── execution-evaluation/
│   ├── README.md
│   ├── .gitignore
│   ├── core/
│   ├── config/
│   ├── examples/
│   ├── tests/
│   └── ...
├── profile-management/
│   └── Static Capability Server/
├── policy-decision/
│   ├── README.md
│   ├── engine.py
│   ├── policy/
│   ├── tests/
│   └── ...
├── enforcement/
│   ├── README.md
│   ├── ctrlai_enforcement.py
│   └── tests/
└── admin-console/
    └── .gitkeep
```

`execution-evaluation/`에는 기존 **ARSF Evaluation Core** 코드와 설정, 예제, 테스트가 이전되어 있습니다. 기존 Git 이력과 ARSF 자체 문서는 유지합니다. **이 코드가 CTRL+AI 전체 시스템 또는 최종 통합된 Execution Evaluation Module의 구현 완료를 의미하지는 않습니다.** [`policy-decision/`](policy-decision/README.md)에는 Decision Engine 프로토타입과 정책·테스트가 있습니다. [`adapter/`](adapter/README.md)에는 Hermes Plugin·HTTP Transport·테스트, [`enforcement/`](enforcement/README.md)에는 내부 Decision 연결과 ALLOW/DENY 통제 결과 생성 코드가 있습니다. [`profile-management/Static Capability Server/`](profile-management/Static%20Capability%20Server/README.md)에는 Profile 서버 코드가 있으며, `admin-console/`은 기본 구조입니다. `guard_api/`와 `integration_tests/`의 개발용 연결 코드는 정식 운영 Guard 서비스나 확정된 추가 물리 모듈을 의미하지 않습니다. 위 트리에는 현재 미커밋 공유 후보도 포함됩니다.

### Hermes Agent 실행 전 통제 통합 테스트

현재 로컬 구현은 Hermes `pre_tool_call` → Adapter → HTTP Receiver → 시험용 TwoToolPreBridge → 실제 EV → D1 Schema 검증 → 실제 PD/OPA → EN → Adapter 응답·ID 검증을 연결합니다. 시험용 terminal 차단 Policy에서 `read_file`은 `NO_MATCHING_RULE / ALLOW / CONTINUE`, `terminal`은 `TOOL_DENYLISTED / DENY / BLOCK`을 확인한 과거 기록이 있습니다. `free -h` 자체의 위험성을 판정해 차단한 것은 아닙니다.

**재현 전제:** PD의 `ASSUMED` Schema 지원 변경과 관련 코드가 함께 필요합니다. Hermes 소스 루트는 기본 `Path.home() / ".hermes" / "hermes-agent"` 또는 import 전에 지정한 `CTRLAI_HERMES_SOURCE_ROOT`를 사용합니다. 설정·세션 홈인 `HERMES_HOME`과는 별개입니다. HEAD `e763c438`만으로 최신 공유 후보가 포함된다고 가정하지 않습니다.

**경로 변경 후 검증:** 경로 회귀 13 PASS + Bridge 재검증 51 PASS + 독립 Dispatch 3 PASS = 67개 사례 통과. HTTP Dispatch 2 PASS는 별도 실행 기록으로 구분하며, HTTP 관련 최초 샌드박스 소켓 권한 오류와 승인 후 재실행 이력도 보존합니다. 변경 후 Adapter 전체 회귀는 미실행입니다. 다른 팀원 PC 전체 재현을 완료했다는 의미는 아닙니다.

PD 변경 근거는 [PD 변경 이력](integration_tests/PD_ASSUMED_EVIDENCE_CHANGELOG.md), 경로 규칙과 실제 회귀 결과는 [경로 변경 이력](integration_tests/HERMES_SOURCE_PATH_CHANGELOG.md), 상세 준비·실행·비교 방법은 **[Hermes 재현 안내](integration_tests/HERMES_REPRODUCTION.md)**를 참고하세요. 기존 [합성 MCP 통합 안내](integration_tests/README.md)도 유지합니다. 이번 최종 문서 갱신에서는 추가 테스트를 실행하지 않았습니다.

### 기존 ARSF 코드 테스트 예시

아래는 **Windows Git Bash + Python 3.12** 환경에서 확인한 방법입니다. 실행 위치는 `execution-evaluation/`입니다.

```bash
cd execution-evaluation
py -3.12 -m venv .venv
source .venv/Scripts/activate
python -X utf8 -m pip install -r requirements.txt
PYTHONUTF8=1 python -m pytest tests -q
```

위 명령은 **현재 `execution-evaluation/tests/`에 포함된 테스트**를 실행합니다. 모든 ARSF 기술 문서상의 검증이나 CTRL+AI 전체 시스템의 통합 테스트를 의미하지 않습니다. 상세 사용법은 [`execution-evaluation/README.md`](execution-evaluation/README.md)를 참고해 주세요.

## 개발 및 협업

- `main`: 팀원이 함께 사용하는 기본 개발 브랜치입니다. 필요한 경우 각자 작업 브랜치를 생성하여 Pull Request(PR)로 통합할 수 있습니다. 고정된 모듈별 장기 브랜치는 운영하지 않습니다.
- 개발: `main` 직접 Commit/Push를 허용합니다. 작업 전 최신 변경을 확인하고, 공통 Interface 변경 등 다른 모듈에 영향을 주는 작업은 관련 담당자와 공유합니다.
- 저장소 설정: PR을 사용할 때 **Merge Commit 사용**, **Squash/Rebase Merge 비활성화**, **병합 후 브랜치 자동 삭제 비활성화**
- Commit Type 6종 및 Scope, 영어 Commit/PR 작성, Jira 이슈 키 표기, PR 설명·자율 리뷰, 테스트 원칙: **[CONTRIBUTING.md](CONTRIBUTING.md)** 참고

이 문서는 프로젝트와 저장소의 진입점입니다. 미확정 세부 설계를 확정사항으로 해석하지 않으며, 설계 기준은 팀의 최신 상태·설계 문서를 따릅니다.
