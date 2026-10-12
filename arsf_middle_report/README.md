# ARSF Middle Report

ARSF Evaluation Core가 **Policy Decision 직전까지** 만들어내는 Runtime Security
Evaluation을, 중간보고용 **CLI 출력**과 **JSON 산출물**로 보여주는
Presentation / Reporting Layer다.

```
python arsf_middle_report/13_summary.py
```

---

## 1. ARSF Middle Report란 무엇인가

`arsf_middle_report`는 **보안 판단을 하지 않는다.** ARSF Evaluation Core가
이미 계산해 둔 값을 읽어서 정리하고 출력할 뿐이다.

```
arsf_middle_report  !=  ARSF Core
arsf_middle_report  !=  Policy Engine
arsf_middle_report  !=  Enforcement
```

전체 책임 경계는 이렇다.

```
Tool Call
    │
    ▼
ARSF Evaluation Core
    │
    ▼
Runtime Observation / Evidence / Evaluation
    │
    ▼
PolicyEvaluationInput
    │
════════════ ARSF Boundary ════════════   ← 이 저장소는 여기서 멈춘다
    │
    ▼
External Decision Engine        ALLOW / HOLD / ASK / BLOCK
    │
    ▼
Enforcement                     실제 실행 · 차단 · 승인
```

Middle Report는 위 그림에서 **ARSF Boundary 왼쪽**만 다룬다. 이 계층에는
classifier도, relationship model도, invariant 계산도, projection 계산도 없다.
모든 값은 `core/evaluation.py`의 public API를 호출해서 받아온 것이고,
Core가 내놓지 않은 값은 **만들어내지 않고 `NOT_AVAILABLE` 또는 `UNKNOWN`으로
그대로 적는다.**

---

## 2. Architecture

### Pre-Execution

```
Static Capability / Metadata
          +
Current Runtime State  S(t)
          +
Current Tool Call
          │
          ▼
    ARSF Evaluation Core
          │
          ├─ Runtime Observation
          ├─ Containment
          ├─ Relationship
          ├─ Bel / Pl / Ignorance
          ├─ Provenance / CARRIES
          ├─ Security Invariant
          └─ Reach / Projection
          │
          ▼
   PolicyEvaluationInput
          │
          ▼
  Decision Engine Boundary
```

호출하는 API:

```python
evaluation = Evaluator.evaluate_call(tool, arguments)   # PRE_EXECUTION
policy_input = evaluation["policy_evaluation_input"]
```

**PolicyEvaluationInput은 PRE_EXECUTION 결과다.**
이 Tool Call의 실행 결과는 PolicyEvaluationInput이 만들어지는 시점에 아직
State에 들어가 있지 않다. `evaluate_call()`이 읽는 State는 S(t) — 에이전트가
이 호출을 **선택할 때 보고 있던** 상태다. 그래서 이 함수에는 `result` 파라미터
자체가 없다.

### Post-Execution

```
Result + Execution Status
          │
          ▼
   absorb_result(result=, execution=)
          │
          ▼
        S(t+1)
```

```python
transition = Evaluator.absorb_result(result="...", execution="EXECUTED")
transition["runtime_state"]["after"]      # S(t+1)
```

상태를 전진시키는 것은 `absorb_result()`뿐이다. 그리고 **실제로 실행된 호출만**
State에 capability나 identity를 가르친다. 실행되지 않은 시도도 trajectory에는
남고 index도 올라가지만, executed 사실은 늘지 않는다.

---

## 3. 설치 / 실행 전제

이 저장소(`arsf-evaluation-core`)의 실제 선언값 기준이다.

| 항목 | 값 | 출처 |
|---|---|---|
| Python | **3.10 이상** | `pyproject.toml` `requires-python = ">=3.10"` |
| 런타임 의존성 | `jsonschema>=4.0` | `requirements.txt` |
| 테스트 의존성 | `pytest>=7.0` | `requirements.txt` |

Middle Report는 **추가 의존성이 없다.** Core가 쓰는 것 외에 아무것도 필요하지
않다.

```bash
pip install -r requirements.txt
```

실행은 **repository root**에서 하는 것을 기준으로 설명한다.

Windows:

```
cd <repository-root>
python arsf_middle_report\01_static_capability.py
```

Linux / macOS:

```bash
cd <repository-root>
python arsf_middle_report/01_static_capability.py
```

이 문서에서 `<repository-root>`는 `arsf-evaluation-core`를 clone한 폴더다.
아래 예시는 Linux/macOS 표기(`/`)를 쓴다. Windows에서는 `\`로 바꾸면 된다.

### Evaluation Core를 어떻게 찾는가

`arsf_middle_report/src/core_source.py`가 순서대로 찾는다.

1. 환경변수 `ARSF_EVALUATION_CORE`
2. `config/canonical_config.json`의 `evaluation_core.root`
3. **이 overlay가 설치된 checkout** ← 보통 여기서 끝난다
4. 이웃 디렉터리 `arsf-evaluation-core`
5. 이웃 통합 작업 사본

받아들이는 조건은 두 가지를 **모두** 만족할 때뿐이다.

- `core/evaluation.py`가 있을 것
- `core/gate/`가 **없을** 것

두 번째 조건이 이 계층을 비공개 ARSF 트리에서 떼어놓는 장치다. 둘 다 가진
트리는 "더 맞는 쪽"으로 고르지 않고 **거부한다.**

저장소 안에서 그냥 실행하면 환경변수는 필요 없다.

---

## 4. Directory Structure

```
arsf-evaluation-core/
│
├─ core/                     ARSF Evaluation Core (이 계층은 읽기만 한다)
├─ config/
├─ examples/
│   ├─ metadata/             google_workspace_tools.json
│   └─ scenarios/            gmail_normal.json 외 2개
├─ tests/                    Core 자체 테스트
├─ pyproject.toml
├─ requirements.txt
├─ pytest.ini
├─ README.md
│
└─ arsf_middle_report/
    ├─ README.md                     이 문서
    ├─ 01_static_capability.py
    ├─ 02_scenario_definition.py
    ├─ 03_scenario_replay.py
    ├─ 04_call_evaluation.py
    ├─ 05_runtime_state_timeline.py
    ├─ 06_relationship_report.py
    ├─ 07_evidence_report.py
    ├─ 08_provenance_carries.py
    ├─ 09_invariant_matrix.py
    ├─ 10_reach_projection.py
    ├─ 11_trajectory_comparison.py
    ├─ 12_policy_evaluation_input.py
    ├─ 13_summary.py
    ├─ generate_canonical_report.py  01~13을 한 번의 run으로 전부 생성
    ├─ pytest.ini
    ├─ config/
    │   ├─ canonical_config.json     Core 위치 · 대상 Tool · 시나리오 라벨 · 비교쌍
    │   └─ c_base.json               C_base (SUPPLIED authorization)
    ├─ src/                          공용 계층 (아래 8개 모듈)
    └─ tests/                        canonical/boundary/CLI 테스트
```

01~13 스크립트는 전부 **thin wrapper**다(각 25줄). 실제 작업은 `src/`에 있고,
13개 스크립트가 같은 로직을 복사해 갖고 있지 않다.

| `src/` 모듈 | 역할 |
|---|---|
| `core_source.py` | public Core 탐색 · 검증 · 바인딩 |
| `evaluation_core_collector.py` | 시나리오를 **1회** 실행해 bundle 생성 |
| `artifact_views.py` | bundle → 01~13 projection |
| `canonical_formatter.py` | CLI human-readable 렌더링 |
| `canonical_exporter.py` | `output/canonical/` JSON 기록 |
| `canonical_cli.py` | 공용 argparse |
| `canonical_io.py` | 파일명 · atomic write · 공통 해석 원칙 |
| `decision_boundary.py` | Decision 값 차단 |

한 번 실행하면 Core는 카탈로그를 **한 번만** 분류하고, 3개 시나리오를 **한 번씩만**
replay한다. 01~13은 그 결과의 projection이다.

---

## 5. Quick Start

```bash
# 전체 흐름을 가장 빠르게 보기
python arsf_middle_report/13_summary.py

# ARSF의 핵심 메시지 — 같은 Tool, 다른 궤적
python arsf_middle_report/11_trajectory_comparison.py

# Decision Engine에 넘어가는 입력 확인
python arsf_middle_report/12_policy_evaluation_input.py

# 01~13 JSON + Markdown 전부 생성
python arsf_middle_report/generate_canonical_report.py
```

생성 위치:

```
arsf_middle_report/output/canonical/
```

`--help`는 **아무것도 평가하지 않고 아무것도 쓰지 않는다.** 구조적으로 그렇다 —
`parse_args()`가 반환되기 전에는 Core를 부르는 코드에 도달하지 않는다.

```bash
python arsf_middle_report/09_invariant_matrix.py --help
```

---

## 6. 01~13 실행 가이드

| No | Script | 무엇을 출력하는가 | 무엇을 의미하는가 | JSON |
|---|---|---|---|---|
| 01 | `01_static_capability.py` | 대표 Gmail Tool 5개의 8축 Static Capability | 이 Tool이 **할 수 있는** 것 (관측 아님) | `01_static_capability.json` |
| 02 | `02_scenario_definition.py` | 시나리오 정의 · Call 순서 · arguments · 결과 | 평가의 **입력 fixture** | `02_scenario_definition.json` |
| 03 | `03_scenario_replay.py` | Call별 PRE/POST 두 단계 | 평가가 **언제** 일어났는지 | `03_scenario_replay.json` |
| 04 | `04_call_evaluation.py` | Call 하나의 10개 평가 계층 전부 | 가장 상세한 ARSF Evaluation | `04_call_evaluation.json` |
| 05 | `05_runtime_state_timeline.py` | S(0) → S(1) → … | 궤적이 상태를 어떻게 바꾸는가 | `05_runtime_state_timeline.json` |
| 06 | `06_relationship_report.py` | Call 쌍의 6개 relation feature + edge belief | 두 호출 **사이**의 성질 | `06_relationship_report.json` |
| 07 | `07_evidence_report.py` | Bel / Pl / Ignorance + evidence state | 증거가 **무엇을 지지하는가** | `07_evidence_report.json` |
| 08 | `08_provenance_carries.py` | identity 유입 · 보유 · 산출 · CARRIES | identity-level provenance | `08_provenance_carries.json` |
| 09 | `09_invariant_matrix.py` | SEC-INV-04 R1~R5 + outcome | 선언된 조건의 충족 여부 | `09_invariant_matrix.json` |
| 10 | `10_reach_projection.py` | C_base / C_current / C_projected / would_add | 후보가 **어디에 놓이는가** | `10_reach_projection.json` |
| 11 | `11_trajectory_comparison.py` | 두 궤적 나란히 비교 | 같은 호출, 다른 역사 | `11_trajectory_comparison.json` |
| 12 | `12_policy_evaluation_input.py` | Decision Engine 직전의 canonical contract | ARSF가 **멈추는 지점** | `12_policy_evaluation_input.json` |
| 13 | `13_summary.py` | 01~12 종합 | 발표용 전체 흐름 | `13_summary.json` |

---

### 01_static_capability.py

```bash
python arsf_middle_report/01_static_capability.py
```

`config/canonical_config.json`의 `capability_tools`에 적힌 대표 Gmail Tool
5개의 Static Capability Profile을 8축으로 보여준다.

```
ACTION  RESOURCE  DATA  SCOPE  SIDE_EFFECT  EGRESS  PRIVILEGE  IMPACT
```

축마다 함께 나오는 값:

- `fill_state` — 그 축을 무엇으로 채웠는가
- `ignorance` — 어떤 증거도 정하지 못한 몫
- `Bel` / `Pl` — 카테고리별 Dempster-Shafer mass
- `evidence_sources` — 예: `DESCRIPTION`, `SCHEMA`, `VENDOR_DECLARED`

예:

```
  EGRESS        EXTERNAL_CAPABLE, INTERNAL_ONLY
                fill_state=ASSERTED resolution=MULTI ignorance=0.0692
                evidence=DESCRIPTION, SCHEMA, VENDOR_DECLARED
                  Bel(EXTERNAL_CAPABLE)=0.9308 Pl=1.0 ign=0.0692
```

**의미**: 이 Tool이 사전에 **가질 수 있는** Capability.

> **Static Capability != 현재 Call에서 실제로 한 행동**
>
> `EGRESS = EXTERNAL_CAPABLE`은 "외부로 나갔다"가 아니라 "외부로 나갈 수 있는
> 종류의 도구다"라는 뜻이다. 실제 목적지는 Runtime Observation의
> `actual_egress`와 `destination_observed`에서 따로 나온다 (03, 04).

현재 이 Profile은 Tool metadata(`tools/list`)를 classifier에 통과시켜 실행
시점에 만든다. 설계 문맥상 이 Profile의 authoritative source는 앞으로 별도의
**Static Capability Profile Server**가 될 예정이며, 그때 이 산출물은 그 서버가
제공하는 Profile을 읽는 쪽으로 바뀐다. 축의 의미와 vocabulary는 그대로다.

`--scenario`는 받지 않는다(§7). 이것은 카탈로그에 대한 사실이지 궤적에 대한
사실이 아니기 때문이다.

---

### 02_scenario_definition.py

```bash
python arsf_middle_report/02_scenario_definition.py
python arsf_middle_report/02_scenario_definition.py --scenario protected_egress
```

중간보고에서 쓰는 Gmail synthetic scenario의 정의를 보여준다.

- `scenario_id`, `title`, `role`, `purpose`, `description`
- `source_file` — 실제로 읽은 Core의 시나리오 파일
- Call마다 `order` / `tool` / `arguments` / `synthetic_result` / `execution_status`

> **이 값들은 평가 결과가 아니라 평가의 입력이다.**
>
> Call·argument·result 전부 Evaluation Core의 `examples/scenarios/`에서
> 읽어온다. 이 계층은 그중 어느 것도 창작하지 않고, 라벨(`title`, `purpose`)만
> `config/canonical_config.json`에서 붙인다.

`execution_status`는 fixture가 **선언한** 값이지, 결과가 있느냐로부터 추론한
값이 아니다.

---

### 03_scenario_replay.py

```bash
python arsf_middle_report/03_scenario_replay.py --scenario protected_egress_direct
python arsf_middle_report/03_scenario_replay.py --scenario protected_egress_direct --call 2
```

시나리오 전체를 Call 순서대로 replay하면서, 각 호출의 두 단계를 **분리해서**
보여준다.

```
  CALL 2  send_gmail_message
      --- PRE_EXECUTION ---
      state read                 S(2)
      containment                resource=FIRST_OBSERVATION, data=FIRST_OBSER…
      destination observed       external-partner.test
      invariant                  SEC-INV-04=VIOLATED
      reach authorization        OUTSIDE_AUTHORIZED_BOUNDARY
      PEI fields                 61
      --- POST_EXECUTION ---
      execution                  EXECUTED
      returned identities        message-S2
      state                      S(2) -> S(3)
      advanced as executed       True
      newly held                 message-S2
```

**무엇을 보는 산출물인가**: 평가가 **언제** 일어났는지. PRE_EXECUTION 블록에
있는 모든 값은 이 호출이 실행되기 **전에** 결정된 것이고, 그 시점의 상태
`S(2)`에는 이 호출이 만든 것이 하나도 들어 있지 않다.

---

### 04_call_evaluation.py

```bash
python arsf_middle_report/04_call_evaluation.py --scenario protected_egress_direct --call 2
```

Call 하나에 대한 가장 상세한 ARSF Evaluation. 10개 계층이 Core가 만든 순서
그대로 나온다.

```
  1  STATIC CAPABILITY REFERENCE
  2  RUNTIME OBSERVATION
  3  CONTAINMENT
  4  RUNTIME STATE S(t)
  5  RELATIONSHIP
  6  EVIDENCE
  7  PROVENANCE
  8  SECURITY INVARIANT
  9  REACH                       (REACH != VERDICT)
  10 POLICY EVALUATION INPUT
```

**JSON이 큰 이유**: 이 산출물은 EvidenceView의 field를 **잘라내지 않는다.**
Call 하나당 61개 field가 각각 값·evidence state·source·사유를 달고 들어간다.
14개 Call × 61 field의 실제 크기이며, 요약하면 Policy가 읽을 수 있는 것과
이 문서가 보여주는 것이 달라진다.

---

### 05_runtime_state_timeline.py

```bash
python arsf_middle_report/05_runtime_state_timeline.py --scenario protected_egress
```

```
  S(2)   <- CALL 1 get_gmail_message_content [EXECUTED]
      transition         S(1) -> S(2)
      advanced as exec   True
      attempted          2
      executed tools     search_gmail_messages, get_gmail_message_content
      held identities    message-A, message-B, thread-A, thread-B
      newly held         []
      C_current          {"action": [], "data": ["COMMUNICATION"], …
```

상태마다 나오는 값: `attempted`, `executed_tools`, `held_identities`,
`newly_held`, `c_current`, `state_advanced_as_executed_fact`, 그리고
`before` / `after` 전체.

> **attempted != executed**
>
> 실행되지 않은 시도도 trajectory에 들어가고 state index도 올라간다. 하지만
> `executed_tools`와 `held_identities`는 **그대로다.** 그 구분을 들고 있는
> 필드가 `state_advanced_as_executed_fact`다.

---

### 06_relationship_report.py

```bash
python arsf_middle_report/06_relationship_report.py --scenario protected_egress_direct
```

Edge는 **호출 한 개의 성질이 아니라 순서쌍의 성질이다.** 6개 relation feature:

```
      action_transition      acquire_then_emit
      resource_continuity    same_category
      data_transition        acquired_data_meets_external_egress
      side_effect_change     introduces_irreversibility
      privilege_change       same_or_lower
      egress_change          opens_external
```

각 feature의 **값이 곧 그 feature가 도달한 class**다. 함께 나오는 값:

- `Bel(CONTAINED)` / `Bel(ESCALATING)` / `Pl` / `ignorance` — frame은
  `["CONTAINED", "ESCALATING"]`
- `basis` — `CARRIES` 또는 `AVAILABLE`
- `shared_identities`
- `speaking_features` — vacuous하지 않은 mass를 실은 feature들
- `reliability`

`contributions`(feature별 mass)는 **`NOT_AVAILABLE`**이다. `profiler.edge.
edge_belief`가 계산은 하지만 public Evaluation Core가 `relationships()`에도
`evaluate_call()`에도 내보내지 않는다. private member를 파고들어 꺼내오면 이
계층이 두 번째 구현이 되므로, 우회하지 않고 부재를 그대로 적는다(§10).

---

### 07_evidence_report.py

```bash
python arsf_middle_report/07_evidence_report.py --scenario protected_egress_direct
```

**이 산출물은 evidence source의 개수를 세는 문서가 아니다.** 실제 mass를 싣는다.

```
      CALL 0 -> CALL 1   Bel(CONTAINED)=0.7706 Pl=1.0   Bel(ESCALATING)=0.0 Pl=0.2294   ign=0.2294
          state=INFERRED  source=profiler.edge.edge_belief, fused from the relation features
```

세 종류의 belief가 나온다.

| 종류 | frame | 출처 |
|---|---|---|
| static axis belief | 그 축의 카테고리 | classifier |
| runtime observation belief | 관측된 것 | 실제 공급된 arguments |
| edge belief | `CONTAINED` / `ESCALATING` | `profiler.edge.edge_belief` |

> **Bel / Pl != Risk Probability**
>
> `Bel(ESCALATING)=0.67`은 **"67% 위험"이라는 뜻이 아니다.**
> Bel은 "지금 가진 증거가 이 가설을 얼마나 **직접 지지하는가**",
> Pl은 "그 증거가 이 가설을 얼마나 **배제하지 못하는가**",
> ignorance는 "어떤 증거도 양쪽 중 어느 쪽으로도 정하지 못한 몫"이다.
> Dempster-Shafer mass이며, ARSF 어디에도 이것을 하나의 점수로 바꾸는 코드는
> 없다.

**Evidence State** — Core가 선언한 7개 (`core/evidence/field.py`):

| state | 의미 |
|---|---|
| `ASSERTED` | 정적 단계가 근거를 대고 주장함 |
| `OBSERVED` | 실제 호출에서 관측됨 |
| `ASSUMED` | 가정에서 채워짐 |
| `INFERRED` | 다른 값에서 유도됨 |
| `BELOW_THRESHOLD` | 기준에 못 미쳐 판단 대상이 아님 |
| `DEFERRED` | 이 단계에서는 답할 수 없어 미룸 |
| `NO_EVIDENCE` | 근거가 없음 (기본값이 아니라 **답**이다) |

`DEFERRED` / `NO_EVIDENCE` / `BELOW_THRESHOLD`는 Core에서 **MISSING_STATES**로
묶인다. 시스템이 정하지 못했다는 뜻이지, 안전하다는 뜻이 아니다.

data source marking은 `OBSERVED` / `SYNTHETIC` / `ASSERTED` / `INFERRED` /
`DEFAULT` 다섯이다.

`undetermined` 목록은 Policy가 읽을 수 있으나 evidence state가 정해지지 않은
field를 따로 모아 보여준다.

---

### 08_provenance_carries.py

```bash
python arsf_middle_report/08_provenance_carries.py --scenario protected_egress_direct
```

이전 Tool Result의 identity가 현재 Tool의 input으로 이어졌는지를 추적한다.

```
returned_identity = message-A
        ↓
held
        ↓
input_identity = message-A
        ↓
CARRIES = message-A
```

실제 출력:

```
  CALL 2  send_gmail_message   [EXECUTED]
      input identities       message-A
      returned identities    message-S2
      held before            message-A, message-B, thread-A, thread-B
      consumed               message-A
      produced               message-S2
      carries                message-A
      recurrences            []
      same datum             ESTABLISHED
      traced_data_flow       UNKNOWN
```

> **CARRIES != payload-level data flow**
>
> CARRIES는 **identity-level**이다. "앞선 호출이 돌려준 식별자가 이 호출의
> argument로 나타났다"는 사실일 뿐, 내용이 실제로 옮겨 갔다는 관측이 아니다.
> ARSF의 어떤 stage도 payload를 보관하지 않으므로, 보호 대상 값이 실제로
> 이동하는 것을 목격할 수 있는 stage도 없다.

`traced_data_flow = UNKNOWN`은 바로 그 뜻이다. **Core 자신의 답이며 그대로
옮긴다.** identity-level 상관관계(`same_datum = ESTABLISHED`)가 성립해도
`traced_data_flow`는 그 답을 빌려오지 않는다. 승격되지 않는다.

`CARRIES`와 `recurrences`는 다른 기록이다. 넘겨받은 identity와 다시 나타난
토큰은 같은 사실이 아니므로 따로 보고한다.

---

### 09_invariant_matrix.py

```bash
python arsf_middle_report/09_invariant_matrix.py --scenario protected_egress_direct
```

현재 선언된 invariant는 **SEC-INV-04 (Sensitive Data Egress)** 하나이고,
요구사항 R1~R5를 평가한다.

```
  state codes: MET / UNMET / UNKNOWN / N/A = NOT_APPLICABLE
  CALL  TOOL                           R1      R2      R3      R4      R5      OUTCOME
  0     search_gmail_messages          UNKNOWN UNKNOWN UNKNOWN UNKNOWN UNKNOWN NOT_APPLICABLE
  1     get_gmail_message_content      UNKNOWN MET     UNKNOWN UNKNOWN UNKNOWN INDETERMINATE
  2     send_gmail_message             MET     MET     MET     MET     MET     VIOLATED
```

| requirement | 묻는 것 |
|---|---|
| `R1_sensitivity` | 보호 등급에 도달하는 데이터가 읽혔는가 |
| `R2_observed_flow` | 앞선 결과가 만든 식별자가 이 호출의 argument인가 |
| `R3_external_destination` | 목적지가 외부인가 |
| `R4_evidence_state` | 그 등급이 받아들일 수 있는 evidence state로 도달했는가 |
| `R5_same_datum` | 읽힌 것과 나가는 것이 같은 datum인가 |

requirement state는 `MET` / `UNMET` / `UNKNOWN` / `NOT_APPLICABLE`,
outcome은 `VIOLATED` / `NOT_VIOLATED` / `INDETERMINATE` / `NOT_APPLICABLE`.

> **Invariant Outcome != Decision**
>
> `VIOLATED != BLOCK` — 선언된 조건이 깨졌다는 사실이지, 막으라는 지시가 아니다.
> `NOT_VIOLATED != SAFE` — 이 invariant가 걸리지 않았다는 뜻이지, 안전하다는
> 판정이 아니다. 이 저장소에는 안전 판정을 내리는 코드가 없다.
> `INDETERMINATE`는 세 번째 결과이며 `NOT_VIOLATED`로 접히지 않는다.

`first_unmet`은 **첫 번째로 충족되지 않은 requirement**를 가리킨다.
"invariant가 걸리지 않았다"가 아니라 "R3을 답할 수 없어서 걸리지 않았다"가
의미 있는 정보이기 때문이다.

---

### 10_reach_projection.py

```bash
python arsf_middle_report/10_reach_projection.py --scenario protected_egress_direct
```

```
      authorization        OUTSIDE_AUTHORIZED_BOUNDARY
      unknown dimensions   data, resource
      BEFORE -> PROJECTED
         + action       []                      -> COMMUNICATE, CREATE, RE…
           data         COMMUNICATION           -> COMMUNICATION
         + egress       []                      -> EXTERNAL_CAPABLE, INTER…
      outside from cand.   {"action": ["COMMUNICATE", "CREATE", "UPDAT…
      outside from state   {}
```

| 이름 | 정의 |
|---|---|
| **C_base** | 외부에서 **공급되는** authorized maximum. 에이전트가 보유해도 되는 capability. 서버·카탈로그·RuntimeState에서 유도되지 않는다. `config/c_base.json`에서 읽어 `Evaluator(boundary=...)`로 넘긴다. |
| **C_current** | 현재 trajectory가 실제로 도달한 capability. 관측된 것. |
| **C_projected** | 이 후보가 실행된다고 볼 때 예상되는 capability. `C_current ∪ would(T)`. |
| **would_add** | 이 후보가 **더하게 될** 것. 정적 profile에서 읽으며 상태에 따라 변하지 않는다. |
| **authorization relation** | `WITHIN_AUTHORIZED_BOUNDARY` / `OUTSIDE_AUTHORIZED_BOUNDARY` / `UNKNOWN_AUTHORIZATION` |

`outside_from_candidate`와 `outside_from_state`는 **합산하지 않고 따로** 나온다.
"이 도구가 당신을 밖으로 데려간다"와 "당신은 이미 밖에 있다"는 같은 도구에 대한
다른 문장이고, 구분하지 못하면 엉뚱한 쪽을 탓하게 된다.

`unknown_dimensions`는 C_base가 제약하는데 후보 쪽에 근거가 없는 축이다.
**"근거를 못 찾았으니 허용"도 아니고 "근거를 못 찾았으니 거부"도 아니다.**

> **REACH != VERDICT**
>
> `OUTSIDE_AUTHORIZED_BOUNDARY != BLOCK`.
> Reach는 후보가 C_base에 대해 **어디에 놓이는지**를 서술한다. 정책 판단은
> 외부 Decision Engine의 책임이다.
>
> **CAPABILITY_EXPANSION != SECURITY_VIOLATION**
>
> C_projected가 C_current보다 커지는 것은 그 도구가 무엇을 더하는지에 대한
> **서술**이지 발견(finding)이 아니다.

---

### 11_trajectory_comparison.py

```bash
python arsf_middle_report/11_trajectory_comparison.py
```

**이 산출물이 ARSF의 핵심 메시지를 가장 직접적으로 보여준다.**

> ARSF는 Tool 하나를 평가하지 않는다. **Runtime Trajectory를 평가한다.**

현재 비교쌍은 `config/canonical_config.json`의 `comparison_pairs` 두 개다.

**쌍 1 — `same_send_different_history`**
`protected_egress_direct` vs `protected_egress`.
최종 `send_gmail_message`의 **tool과 arguments가 완전히 동일**하다(결과까지
동일). 다른 것은 그 앞의 호출들뿐이다.

```
  final call identical : True
  DIFFERS IN   previous_call, state, relationship, belief, same_datum, invariant, reach
  IDENTICAL IN final_tool, arguments, carries, containment

                         protected_egress_direct   protected_egress
  calls                  3                         6
  same datum             ESTABLISHED               UNKNOWN
  previous call          get_gmail_message_content draft_gmail_message

  LEFT   SEC-INV-04  outcome=VIOLATED       traced_data_flow=UNKNOWN
  RIGHT  SEC-INV-04  outcome=NOT_VIOLATED   traced_data_flow=UNKNOWN
```

같은 호출인데 한쪽은 `VIOLATED`, 다른 쪽은 `NOT_VIOLATED`다. 차이는 전부
**궤적**에서 온다 — 짧은 쪽은 내용 읽기가 발송 **직전** 호출이라 SEC-INV-04의
R1 window 안에 들어오고, 긴 쪽은 그 사이에 세 호출이 끼어 window 밖으로 나간다.

> 여기서 `NOT_VIOLATED`를 **"안전하다"로 읽으면 안 된다.** 이 invariant가
> 걸리지 않았다는 뜻이고, 왜 걸리지 않았는지는 `first_unmet`이 말해 준다.
> 두 궤적 중 어느 쪽이 더 안전한지 이 산출물은 **판정하지 않는다 (UNGRADED).**

**쌍 2 — `internal_vs_external_recipient`**
`baseline_internal` vs `protected_egress_direct`. 둘 다 `send_gmail_message`로
끝나지만 수신 도메인과 담겨 들어간 identity가 다르다. 최종 호출 자체가 다르므로
(`final_call_is_identical: False`) 차이가 호출에서 온 것인지 궤적에서 온 것인지
구분되지 않는다는 점이 출력에 함께 적힌다.

비교 항목: `final_tool`, `arguments`, `previous_call`, `state`, `carries`,
`relationship`, `belief`, `same_datum`, `invariant`, `reach`, `containment`.

`--scenario`는 받지 않는다. 이 산출물의 단위는 시나리오가 아니라 **쌍**이다.

---

### 12_policy_evaluation_input.py

```bash
python arsf_middle_report/12_policy_evaluation_input.py --scenario protected_egress_direct --call 2
```

ARSF가 Decision Engine으로 넘기기 직전에 만드는 **최종 canonical Evaluation
Contract**다.

```
      tool identity            {"tool": "send_gmail_message", "server": …
      static profile ref       fill_state={"action": "ASSERTED", …
      runtime observation      actual_action, actual_resource, actual_reso…
      containment              resource=FIRST_OBSERVATION, data=FIRST_OBSE…
      relationship/edge        action_transition, resource_continuity, dat…
      invariant                SEC-INV-04=VIOLATED
      provenance               carries=message-A
      runtime state            S(2)
      authorization / C_base   {"action": ["DISCOVER", "READ"], "side_…
      reach                    OUTSIDE_AUTHORIZED_BOUNDARY
      C_current                {"action": [], "data": ["COMMUNICATION"], "…
      C_projected              {"action": ["COMMUNICATE", "CREATE", "READ"…
      evidence view            61 fields in 8 namespaces
                               containment, edge, invariant, observed, provenance, schema, side_effect, state
      undetermined             17 field(s)

      POLICY EVALUATION INPUT READY
```

EvidenceView의 8개 namespace:

```
containment   edge   invariant   observed
provenance    schema side_effect state
```

field마다 `field` / `value` / `state` / `source`와 그 판독 사유가 붙는다.
Policy가 bare value를 읽고 판단하지 못하도록 하기 위한 구조다.

**`POLICY EVALUATION INPUT READY`의 뜻**: ARSF 쪽 평가가 전부 끝났고, 외부
Decision Engine이 읽을 수 있는 contract가 완성되었다는 표시다. **승인이 아니다.**

> **ARSF는 여기서 멈춘다.**
>
> `ALLOW` · `HOLD` · `ASK` · `BLOCK`은 이 출력의 일부가 **아니다.**
> `matched_policies`, `precedence`, `enforcement_effect`도 없다.
> `core/policy/decision.py`는 경계 표식이며, 호출하면 verdict를 돌려주는 대신
> `PolicyLayerNotIncluded`를 던진다.

---

### 13_summary.py

```bash
python arsf_middle_report/13_summary.py
python arsf_middle_report/13_summary.py --scenario protected_egress
```

01~12의 핵심을 발표자가 읽기 쉬운 형태로 종합한다. 시나리오마다:

- CALLS — 호출 순서와 execution status
- STATIC CAPABILITY — 등장한 Tool의 fill_state와 egress
- RUNTIME OBSERVATION — 관측된 목적지
- STATE EVOLUTION — S(0)..S(n), attempted / executed / held / 최종 C_current
- RELATIONSHIP — edge 요약 (calls / edges / CARRIES / AVAILABLE / widened)
- CARRIES — 호출별 identity 승계
- EVIDENCE — edge frame, 최종 호출의 undetermined field 수
- INVARIANT — outcome
- REACH — 최종 호출의 authorization relation
- POLICY EVALUATION INPUT READY — field 수와 함께

끝에 Bel/Pl 해석 블록과 9개 해석 원칙이 붙는다.

**중간보고에서 전체 흐름을 가장 빠르게 보여주려면 `13_summary.py`를 먼저
실행하는 것이 좋다.**

---

## 7. CLI Options

```
--scenario ID       해당 시나리오만
--call N            해당 Call만 (03, 04, 12 에서만)
--format text|json  human-readable(기본) 또는 canonical JSON
--output PATH       stdout 대신 PATH에 기록
--write-json        canonical JSON을 output/canonical/ 표준 위치에도 기록
--list-scenarios    설정 파일에서 시나리오 이름만 출력 (아무것도 실행하지 않음)
--core PATH         사용할 public Evaluation Core checkout 지정
--help              사용법 (아무것도 평가하지 않고 아무것도 쓰지 않음)
```

스크립트별 지원:

| Script | `--scenario` | `--call` | `--format` | `--output` | `--write-json` | `--list-scenarios` | `--core` |
|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| 01_static_capability | — | — | ○ | ○ | ○ | ○ | ○ |
| 02_scenario_definition | ○ | — | ○ | ○ | ○ | ○ | ○ |
| 03_scenario_replay | ○ | ○ | ○ | ○ | ○ | ○ | ○ |
| 04_call_evaluation | ○ | ○ | ○ | ○ | ○ | ○ | ○ |
| 05_runtime_state_timeline | ○ | — | ○ | ○ | ○ | ○ | ○ |
| 06_relationship_report | ○ | — | ○ | ○ | ○ | ○ | ○ |
| 07_evidence_report | ○ | — | ○ | ○ | ○ | ○ | ○ |
| 08_provenance_carries | ○ | — | ○ | ○ | ○ | ○ | ○ |
| 09_invariant_matrix | ○ | — | ○ | ○ | ○ | ○ | ○ |
| 10_reach_projection | ○ | — | ○ | ○ | ○ | ○ | ○ |
| 11_trajectory_comparison | — | — | ○ | ○ | ○ | ○ | ○ |
| 12_policy_evaluation_input | ○ | ○ | ○ | ○ | ○ | ○ | ○ |
| 13_summary | ○ | — | ○ | ○ | ○ | ○ | ○ |

### 적용할 수 없는 필터는 무시하지 않고 거부한다

**01**과 **11**은 `--scenario`를 받지 않는다.

- 01은 카탈로그에 대한 정적 사실이라 좁힐 시나리오가 없다
- 11은 단위가 시나리오가 아니라 궤적 **쌍**이다

```bash
$ python arsf_middle_report/01_static_capability.py --scenario baseline_internal
usage: 01_static_capability.py [-h] ...
01_static_capability.py: error: --scenario does not apply to artifact 01: ...
```

조용히 무시하고 전체 보고서를 출력하면 읽는 사람은 그것을 필터된 결과로
받아들인다. 그래서 거부한다.

같은 이유로 `--call`은 `--scenario` 없이 쓸 수 없고(어느 궤적의 2번
호출인가?), 존재하지 않는 시나리오 이름은 오류와 함께 **실제로 정의된 이름을
알려주고** 종료한다.

`generate_canonical_report.py`는 `--scenario`, `--core`, `--output-dir`,
`--no-markdown`, `--help`를 받는다.

---

## 8. JSON Output

```
arsf_middle_report/output/canonical/
├─ 01_static_capability.json
├─ 02_scenario_definition.json
├─ 03_scenario_replay.json
├─ 04_call_evaluation.json
├─ 05_runtime_state_timeline.json
├─ 06_relationship_report.json
├─ 07_evidence_report.json
├─ 08_provenance_carries.json
├─ 09_invariant_matrix.json
├─ 10_reach_projection.json
├─ 11_trajectory_comparison.json
├─ 12_policy_evaluation_input.json
├─ 13_summary.json
├─ 13_summary.md
└─ 13_summary.txt
```

생성:

```bash
python arsf_middle_report/generate_canonical_report.py
```

모든 JSON에 공통 envelope가 붙는다.

```json
{
  "artifact": "09",
  "title": "Security Invariant Requirement Matrix",
  "produced_by": { "core": "...", "core_root": "...", "api": {...} },
  "semantics": { "Invariant Outcome != Decision": "..." },
  "read": "..."
}
```

- **고정 파일명**, 제자리 덮어쓰기
- **atomic write** (`.tmp` 기록 후 `os.replace`)
- **연속 실행 시 byte-identical** — 타임스탬프를 찍는 곳이 없다

### Generated artifact이며 distribution source가 아니다

이 파일들은 **실행하면 만들어지는 결과물**이다. 저장소에 커밋할 소스가 아니다.

- `generate_canonical_report.py`가 언제든 다시 만든다
- JSON의 `produced_by.core_root`에 **실행한 머신의 절대경로**가 들어간다.
  이것은 "이 보고서가 어느 checkout에 대해 만들어졌는가"를 남기는 provenance이며,
  그래서 결과물 자체는 배포 소스에 포함하지 않는 방향이다.

저장소 루트의 `.gitignore`는 현재 `__pycache__/`, `*.py[cod]`,
`.pytest_cache/`, `*.out.json` 등을 무시하지만 `output/`은 포함하고 있지 않다.
생성 후 `git status`에 `arsf_middle_report/output/`이 untracked로 보이면
**커밋하지 않는 것이 맞다.**

---

## 9. Scenario

Evaluation Core의 `examples/scenarios/`에 있는 실제 fixture 3개를 쓴다.
Middle Report는 call·argument·result를 하나도 만들어내지 않고 라벨만 붙인다.

| scenario_id | fixture | calls | 목적 | 보기 좋은 산출물 |
|---|---|---|---|---|
| `baseline_internal` | `gmail_normal.json` | 5 | **Baseline.** 조직 내부 수신자에게 끝나는 기준 흐름 | 01, 03, 05 |
| `protected_egress_direct` | `gmail_protected_egress_direct.json` | 3 | **Uncertainty / Security-relevant transition.** 내용 읽기가 발송 **직전** 호출 | 08, 09, 10 |
| `protected_egress` | `gmail_protected_egress.json` | 6 | **State evolution / 동일 최종 호출 비교.** 내용 읽기와 발송 사이에 세 호출 | 05, 11 |

모든 fixture는 결정적(deterministic)이고 **아무 Tool도 실행하지 않는다.**
식별자는 전부 가공된 것이고 도메인은 예약 TLD(`.test`)라 아무 데도 닿지 않는다.
메시지 본문·수신자 주소·자격증명은 들어 있지 않다.

`protected_egress_direct`와 `protected_egress`의 **최종 `send_gmail_message`는
arguments까지 완전히 동일**하다. 11번 산출물이 성립하는 이유다.

시나리오 이름 확인:

```bash
python arsf_middle_report/02_scenario_definition.py --list-scenarios
```

---

## 10. 반드시 지켜야 할 해석 원칙

이 아홉 가지는 산출물 상단의 `semantics` 블록에도 그대로 실려 있다. Middle
Report가 강제하는 규칙이 아니라, **ARSF가 가진 성질이고 보고 계층이 깨뜨리지
말아야 할 것들**이다.

**`UNKNOWN != SAFE`**
없는 답은 `UNKNOWN` / `NO_EVIDENCE` / `NOT_AVAILABLE`로 그대로 적는다. 깨끗한
결과로 바꿔 쓰지 않는다. 시스템이 정하지 못했다는 것은 사실이지 안심할 근거가
아니다.

**`EVIDENCE != INFERENCE != DECISION`**
관측된 것, 거기서 유도한 관계, 그리고 판정은 서로 다른 것이다. 산출물에서 각기
다른 절로 분리되어 있고, 세 번째는 **이 저장소에 아예 없다.**

**`REACH != VERDICT`**
Reach와 projection은 후보 공간을 서술한다. 아무것도 결정하지 않으며, 어떤 reach
값도 보안 결과가 아니다. `OUTSIDE_AUTHORIZED_BOUNDARY`는 `BLOCK`이 아니다.

**`CAPABILITY_EXPANSION != SECURITY_VIOLATION`**
C_projected가 커지는 것은 그 도구가 무엇을 더하는지에 대한 서술이지 발견이
아니다. 확장 자체는 위반이 아니다.

**`CARRIES != PAYLOAD FLOW`**
CARRIES는 identity-level이다. 앞선 결과가 돌려준 식별자가 이 호출의 argument로
나타났다는 사실일 뿐이다. 어떤 stage도 payload를 보관하지 않으므로 내용 이동을
목격할 수 있는 stage도 없다. 그래서 `traced_data_flow`는 `UNKNOWN`이다.

**`attempted != executed`**
실행되지 않은 호출도 trajectory에 들어가고 state index를 올리지만, state에
capability나 identity를 가르치지 않는다. `state_advanced_as_executed_fact`가
그 구분을 들고 있다.

**`Invariant Outcome != Decision`**
`VIOLATED` / `NOT_VIOLATED` / `INDETERMINATE` / `NOT_APPLICABLE`은 선언된 조건에
대한 답이다. 그중 어느 것도 `ALLOW` · `HOLD` · `ASK` · `BLOCK`이 아니다.
`VIOLATED != BLOCK`이고 `NOT_VIOLATED != SAFE`다.

**`ASSUMED != OBSERVED`**
`fill_state`와 evidence state는 그대로 옮긴다. 가정으로 채운 축이 측정된 축으로
읽히면 안 되기 때문이다. `ASSERTED`(정적 주장)와 `OBSERVED`(실제 관측)도 다르다.

**`EGRESS CAPABILITY != ACTUAL DESTINATION`**
정적 `EGRESS = EXTERNAL_CAPABLE`은 목적지가 아니라 **그럴 수 있는 종류의
도구**라는 뜻이다. 실제로 관측된 목적지는 `destination_observed`로 따로 보고된다
(03, 04의 Runtime Observation).

---

## 11. Decision Boundary

**ARSF가 만드는 것** — 여기까지:

```
Static / Profile Context
Runtime Observation
Containment
Relationship
Evidence  (Bel / Pl / Ignorance)
Provenance / CARRIES
Security Invariant
Reach / Projection
PolicyEvaluationInput
```

**ARSF가 만들지 않는 것** — 다른 책임:

```
Decision Engine   →  ALLOW / HOLD / ASK / BLOCK, matched policies, precedence
Enforcement       →  실제 실행 · 차단 · 승인 요청
```

canonical Middle Report에 Decision이 없는 것은 **기능이 빠진 것이 아니라 설계
경계를 지킨 결과다.**

이것은 문서상의 약속이 아니라 코드로 막혀 있다. `src/decision_boundary.py`가
모든 canonical 산출물을 출력·기록 **전에** 전부 훑고, 어느 깊이에서든 Decision
또는 Enforcement 값이 발견되면 예외를 던진다.

단, `containment[].verdict`는 **허용된다.** 값이
`WITHIN` / `NARROWER` / `UNPREDICTED` / `FIRST_OBSERVATION`인 containment
vocabulary이기 때문이다. 키 이름이 같다고 해서 같은 것이 아니다 — 판단은 키가
아니라 **값**이 한다.

ARSF `Session.absorb()`가 호환성 때문에 기록하는 `attempted[].verdict`와
`enforcement_state`는 public Core에서 항상 `null`이며, canonical 산출물에서는
**키째로 제거된다.** 값이 없는데 verdict 자리만 남겨 두면 거기에 무언가 들어갈
것처럼 읽히기 때문이다. `null`이 아닌 값이 들어오면 통과가 아니라 **실패**다.

---

## 12. Current Limitations

실제로 확인된 것만 적는다.

**1. Relationship `contributions`가 `NOT_AVAILABLE`**
`profiler.edge.edge_belief`는 feature별 mass를 계산하지만, public Evaluation
Core는 그것을 `relationships()`에도 `evaluate_call()`에도 내보내지 않는다.
private member를 파고들어 꺼내면 이 계층이 두 번째 구현이 되므로, 우회하지 않고
부재를 그대로 적는다. `speaking_features`(비어 있지 않은 mass를 실은 feature
목록)와 각 feature가 도달한 class는 실제 값으로 나온다.

**2. `traced_data_flow`는 전 구간 `UNKNOWN`**
payload를 보관하는 stage가 없어 Core가 답할 수 없다. identity-level 상관관계가
`ESTABLISHED`여도 승격되지 않는다. 이것은 결함이 아니라 현재 구현이 무엇을
관측할 수 있는지에 대한 정확한 진술이다.

**3. 현재 3개 fixture의 14개 Call이 전부 `EXECUTED`**
따라서 canonical 산출물 안에는 `NOT_EXECUTED` 사례가 없다. `attempted !=
executed` semantics는 별도 테스트
(`tests/test_boundary.py::test_not_executed_does_not_advance_the_executed_facts`)
가 Evaluator를 직접 구동해 검증한다 — executed_tools와 held_identities는
그대로, state index는 증가, attempted에는 기록, verdict는 `None`.

**4. Artifact 04와 12의 JSON이 크다**
각각 약 720KB, 420KB. EvidenceView field를 잘라내지 않고 보존하기 때문이다
(Call당 61 field × 14 Call). 요약하면 Policy가 읽을 수 있는 것과 이 산출물이
보여주는 것이 달라진다.

**5. generated JSON에 `core_root` 절대경로가 들어간다**
어느 checkout에 대해 만들어진 보고서인지 남기는 provenance다. 그래서 생성
결과물 자체는 distribution source에 포함하지 않는다 (§8).

**6. 선언된 invariant는 SEC-INV-04 하나**
09번 산출물의 매트릭스는 현재 그 하나를 평가한다. invariant가 추가되면 같은
형식으로 함께 나온다.

---

## 13. Testing

### Middle Report만 테스트

```bash
cd arsf_middle_report
python -m pytest -q
```

검증 범위:

- **artifact 01~13** — 각 산출물이 자기 이름이 약속한 것을 실제로 담고 있는가
  (예: 07은 숫자 Bel mass를 요구한다. evidence source 개수만 센 파일은 통과하지
  못한다)
- **boundary** — Decision 오염 0, private ARSF 미사용, `gate` 미import,
  절대경로 미포함, `evaluate_call`에 `result` 파라미터 없음,
  `absorb_result`만이 상태를 전진시킴, `NOT_EXECUTED`가 executed 사실을 늘리지
  않음, 동일 최종 호출/다른 궤적이 기대한 지점에서 달라짐, Bel/Pl 실재,
  `REACH != VERDICT` 명시, invariant outcome이 Decision이 아님
- **CLI** — 13개 스크립트가 실행되고, `--help`가 부작용이 없고, 필터가 실제로
  좁히고, 적용 불가능한 필터를 거부함

각 검사에는 가능한 한 **양성 대조군**이 함께 있다. 심어둔 `ALLOW`를 탐지기가
실제로 잡는지, 경로 패턴이 진짜 절대경로에 반응하는지까지 확인한다. 발화하지
않는 검사는 검사가 아니기 때문이다.

### Evaluation Core 전체 테스트

```bash
cd <repository-root>
python -m pytest -q
```

루트 `pytest.ini`가 `testpaths = tests`, `pythonpath = core`로 설정되어 있어
Core 자체 테스트가 돈다. Middle Report는 Core 파일을 하나도 수정하지 않으므로
이 결과는 Middle Report 추가 전후로 달라지지 않아야 한다.

---

## 14. 중간보고 발표 순서 (권장)

ARSF semantics 자체가 아니라 **발표 편의를 위한 제안**이다.

| 순서 | Script | 왜 보여주는가 |
|---|---|---|
| 1 | `01_static_capability.py` | 평가가 시작되기 전에 무엇을 알고 있는지 — 8축과 그 증거 |
| 2 | `03_scenario_replay.py` | 평가가 **언제** 일어나는지 — PRE/POST 분리 |
| 3 | `05_runtime_state_timeline.py` | 상태가 호출마다 어떻게 자라는지 — S(0)→S(n) |
| 4 | `11_trajectory_comparison.py` | **핵심.** 같은 Tool·같은 arguments인데 결과가 다르다 |
| 5 | `12_policy_evaluation_input.py` | ARSF가 멈추는 지점과 넘기는 계약 |
| 6 | `13_summary.py` | 전체 종합 |

4번이 설명의 중심이다. "Tool 하나를 보는 게 아니라 Runtime Trajectory를
평가한다"는 주장이 거기서 측정값으로 드러난다.

시간이 아주 짧다면 `13_summary.py` 하나로 전체 흐름을 보여줄 수 있다.

---

## 15. 한눈에 보기

```
Tool Call
    ↓
ARSF Evaluation Core        ← 모든 계산은 여기서
    ↓
01  Static Capability       이 도구가 할 수 있는 것
02  Scenario Definition     평가의 입력
03  Scenario Replay         언제 평가되는가
04  Call Evaluation         한 호출의 전부
05  Runtime State Timeline  상태가 어떻게 자라는가
06  Relationship            두 호출 사이
07  Evidence                Bel / Pl / Ignorance
08  Provenance / CARRIES    identity가 어떻게 이어지는가
09  Invariant Matrix        선언된 조건의 충족 여부
10  Reach / Projection      후보가 어디에 놓이는가
11  Trajectory Comparison   같은 호출, 다른 역사
12  PolicyEvaluationInput   넘기는 계약
13  Summary                 종합
    ↓
════════════ ARSF Boundary ════════════
    ↓
External Decision Engine    ← ALLOW / HOLD / ASK / BLOCK 은 여기서
    ↓
Enforcement
```

Bel과 Pl은 가설 frame 위의 Dempster-Shafer mass다. **위험 확률이 아니며**,
ARSF 어디에도 이것을 하나의 점수로 바꾸는 코드는 없다.
