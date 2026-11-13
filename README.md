# CTRL+AI

> **Runtime DB 이관 (2026-11-11):** Core의 세션 상태·실행 대기·PD 이력·결과 ACK를 PostgreSQL에 보존하는 backend와 Migration 001을 추가했습니다. [적용·실행 안내](docs/RUNTIME_POSTGRES_MIGRATION.md)를 참고하세요. 기존 메모리 서버는 재시작 전까지 자동 전환되지 않습니다.

KISIA **S-개발자 4기**에서 4인 팀으로 진행하는 **업무용 AI Agent의 Tool 실행 평가 및 통제** 프로젝트입니다.

> **명칭 및 범위:** 이 저장소는 CTRL+AI 프로젝트의 코드를 관리합니다. `guard`는 GitHub Repository 이름입니다. 프로젝트 설계 설명을 유지하고, 저장소 구성과 Metadata 공급 연동 안내는 2026-11-05 기준으로 갱신했습니다.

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
- **현재 Hermes 연동:** `profile-management/`에 수정된 Hermes 소스, Metadata 공급 Module, Static Capability Server를 함께 관리합니다. Tool Metadata 공급 연동과 Guard의 전체 실행 통제 연동은 구분합니다.
- **추가 작업:** Guard와 Adapter의 전체 통제·실행 결과 보고 연결, 기업·직원·기기별 구분 및 운영 배포 검증. Admin Console 세부 구성은 미정입니다.

Gmail MCP의 전체 Tool은 **분석 대상**이지만 모든 Tool 조합을 전수 테스트한다는 뜻은 아닙니다.

## 저장소 구조 및 현재 코드 상태

```text
contruler/
├── adapter/                    # Hermes 사용자 Plugin
├── execution-evaluation/       # Runtime 평가 Core·API·테스트
├── policy-decision/            # Decision Engine·OPA 정책·테스트
├── enforcement/                # Decision에 따른 실행 통제 처리
├── guard_api/                  # 개발용 수신부
├── profile-management/
│   ├── README.md
│   ├── Static Capability Server/  # HTTP Push·Profile API·PostgreSQL
│   ├── Metadata Module for Hermes/ # Outbox·전송·재시도
│   └── Hermes_0.22.2/
│       └── hermes-agent/       # Metadata 공급을 추가한 Hermes 소스
└── admin-console/              # 세부 구성 미정
```

`execution-evaluation/`에는 기존 ARSF Evaluation Core와 Runtime API가 있습니다. `policy-decision/`에는 Decision Engine과 OPA 정책이 있으며, Adapter와 Enforcement 코드도 각 디렉터리에서 관리합니다. 개별 모듈의 구현은 전체 운영 연동 완료를 의미하지 않습니다.

`profile-management/`는 이제 빈 디렉터리가 아닙니다. Hermes의 내장/MCP Tool Metadata를 Module이 전송하고, Capability Server가 PostgreSQL에 저장해 Profile 조회를 제공하는 코드가 포함되어 있습니다. **구성·설정·실행 순서는 [Profile Management README](profile-management/README.md)를 먼저 확인하세요.**

| 안내 | 내용 |
| --- | --- |
| [Adapter](adapter/README.md) | Hermes Plugin 설치와 개발용 통제 경로 |
| [Execution Evaluation](execution-evaluation/README.md) | Runtime 평가·API |
| [Policy & Decision](policy-decision/README.md) | 정책 평가와 최종 판단 |
| [Enforcement](enforcement/README.md) | 실행 통제 결과 처리 |
| [Metadata 공급 연동](profile-management/README.md) | 수정된 Hermes + Module + Capability Server |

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

## 로컬 통합 안내 (2026-11-11)

수정된 Hermes와 main의 Adapter·Core를 함께 실행하는 설정 및 지원 범위는 [로컬 통합 안내](docs/LOCAL_INTEGRATION.md)를 참고합니다.
