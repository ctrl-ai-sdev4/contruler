# ARSF Evaluation Core

> **PostgreSQL Runtime 저장 추가 (2026-11-11):** 세션 상태·pending·PD 이력·ACK와 중단 작업 복구를 DB에 보존하는 선택형 backend를 추가했다. 마이그레이션·전환·제한 사항은 [Runtime DB 안내](../docs/RUNTIME_POSTGRES_MIGRATION.md) 참고. 직접 실행의 기본값은 기존 `memory`이며, 로컬 통합 스크립트는 `postgres`를 기본으로 사용한다.

**AI Agent가 호출하는 Tool을 하나의 위험 점수로 바꾸지 않고, 실행 중 관측되는
사실과 이전 호출 이력을 근거로 "판단에 쓸 정보"를 만들어내는 Runtime Evaluation
Core.**

이 저장소는 **판단하지 않는다.** 판단에 필요한 증거를 만들고 거기서 멈춘다.

**책임 분리 (2026-10-30):** Tool metadata의 수집·정규화, Static Profile 생성, 그 정적 내용의 검증·저장·버전·공급은
**Static Profile Server(SPS)**의 책임이다. ARSF는 SPS가 공급한 Static Profile과 도구 Snapshot을 **신뢰하고 그대로 사용**하며,
현재 호출 인자의 동적 관측, 이전 호출 이력·누적 상태 `S(t)`의 유지, 실행 결과 callback의 반영(`S(t+1)`), 다음 호출의 동적
평가, PEI·D1 생성, SPS 프로필 캐시만 맡는다. ARSF는 metadata로 프로필을 만들지 않고 SPS의 정적 결과를 재계산·재검증하지
않는다(통신 오류 처리와 계산 입력의 최소 형식·식별자 대응·누락·중복·만료 확인은 유지). 이는 기본 운영 경로(`catalogue-1.1`)의 설명이다:
동적 계산은 SPS Snapshot의 일부 필드(`description`, `inputSchema` 파라미터 설명 등)를 입력으로 계속 사용하고, 명시 선택하는 레거시
`resolve-1.0`은 로컬 metadata와 기존 1.0 검증을 유지하는 호환 경로이며, 정적 분류·해시 코드는 개발 진입점·레거시·진단용으로 저장소에 남아 있다.
상세: [`docs/DYNAMIC_ONLY_RESPONSIBILITY_SPLIT.md`](docs/DYNAMIC_ONLY_RESPONSIBILITY_SPLIT.md).

> **ARSF Runtime API 서버(실행 방법, 설정, 8개 API, `/docs` 화면, 인증, 오류, 테스트)는
> [`core/README.md`](core/README.md)를 참조한다.** 이 문서는 Evaluation Core 자체를 설명한다
> (서버 요약은 16절).

```
python -m pytest tests -q
python examples/run_evaluation.py
```

---

## 1. ARSF란 무엇인가

ARSF(Agent Runtime Security Fabric)는 AI Agent가 MCP(Model Context Protocol)
Tool을 호출할 때, 그 호출에 대해 다음과 같은 질문에 답하는 Core다.

- 이 Tool은 **무엇을 할 수 있는 Tool인가?** (Static Capability)
- 이번 호출에서 **실제로 무엇이 관측되었는가?** (Runtime Observation)
- 지금까지 이 Agent는 **무엇을 해 왔는가?** (Runtime State)
- 이 호출은 **직전 호출들과 어떤 관계인가?** (Relationship)
- 그 관계를 **얼마나 근거 있게 말할 수 있는가?** (Bel / Pl / Ignorance)
- 이전 호출이 돌려준 식별자가 **이번 호출로 흘러들어 왔는가?** (Provenance / CARRIES)
- 선언된 **보안 조건이 만족/위반/미확정인가?** (Security Invariant)
- 이 호출은 **무엇을 새로 할 수 있게 만드는가?** (Reach / Projection)

보통의 보안 도구는 여기서 한 걸음 더 나가 "그래서 위험도 73점"이라고 말한다.
ARSF는 그러지 않는다. 위 질문들의 **답을 각각 분리된 형태로** 내놓고, 그것을
어떻게 쓸지는 정책(Policy) 계층에 넘긴다.

**이번 공개본은 Policy 판단 직전까지만 포함한다.**

---

## 2. 이번 GitHub 공개 범위

### 포함

| 계층 | 하는 일 |
|---|---|
| Static Capability | Tool metadata를 8개 Capability 축으로 분류 |
| Runtime Observation | 이번 호출의 인자에서 실제 관측값 추출 |
| Containment | 관측값이 Static Profile 안에 들어가는지 비교 |
| Runtime State | 실행 결과가 누적된 현재 상태 |
| Relationship | 호출 쌍 사이의 6개 관계 feature |
| Bel / Pl / Ignorance | 그 관계를 얼마나 지지/배제하지 못하는지 |
| Provenance / CARRIES | 이전 결과 식별자가 이번 인자로 이어졌는지 |
| Security Invariant | SEC-INV-04 등 선언된 조건의 평가 |
| Reach / Projection | C_base / C_current / C_projected |
| **Policy Evaluation Input** | 위 전부를 Policy가 소비할 수 있는 형태로 조립 |

### 제외

- **Policy Rule** — 규칙 집합 자체
- **verdict** — ALLOW / HOLD / ASK / BLOCK 결정
- **Decision precedence** — 규칙 충돌 해소
- **Enforcement** — 실제 차단 / 보류 / 승인 요청
- 기업·조직별 Deployment Policy, 승인 워크플로
- Hermes 등 Agent runtime과의 실시간 연동
- Admin Console, OPA/Cedar 백엔드
- 실제 credential, token, 개인정보, 실제 메일 본문, 실제 capture

이 경계는 문서로만 선언된 것이 아니라 **코드로 강제된다.** 이 저장소에서
`Session.decide()`를 호출하면 verdict 비슷한 것을 돌려주는 대신 예외를 던진다.

```python
>>> session.decide(event)
PolicyLayerNotIncluded: This is the ARSF Evaluation Core. It produces
evaluation evidence and stops there: no rule set, no verdict, no precedence
and no enforcement is published in this repository.
```

---

## 3. 전체 동작 흐름

ARSF Evaluation Core의 평가는 **현재 호출이 실행되기 전 상태 `S(t)`** 를 기준으로
진행된다. 현재 호출의 result는 아직 존재하지 않으므로, `PolicyEvaluationInput`은
pre-execution 평가 결과다.

```
   Tool Metadata  (MCP 서버의 tools/list)
        |
        v
   Static Capability          ACTION / RESOURCE / DATA / SCOPE /
                              SIDE_EFFECT / EGRESS / PRIVILEGE / IMPACT

   Current Runtime State      S(t)
        |
        v
   Runtime Tool Call          (tool, arguments)      ← 아직 result 없음
        |
        v
   Runtime Observation        이번 호출의 arguments에서 관측된 값
        |
        v
   Containment                관측값 vs Static Profile
        |
        v
   Relationship               이전 실행 이력 ↔ 현재 호출의 6개 feature
        |
        v
   Bel / Pl / Ignorance       그 관계에 대한 증거 지지/미확정 정도
        |
        v
   Provenance / CARRIES       이전 result identity가 현재 input에 들어왔는지
        |
        v
   Security Invariant         SEC-INV-04 R1~R5
        |
        v
   Reach / Projection         C_base / C_current / C_projected
        |
        v
   Policy Evaluation Input    <=== 이 저장소의 pre-execution 출력
 ═══════════════════════════════════════════════  [Repository Boundary]
        |
        v
   External Policy Service    ALLOW / HOLD / ASK / BLOCK 등 Decision
        |
        v
   External Enforcement       Decision을 실제 실행 효과로 변환
        |
        v
   Tool Execution             실제 Tool 실행 또는 미실행
        |
        v
   Tool Result / Execution Status
        |
        v
   ARSF absorb()
        |
        v
   Runtime State Commit       S(t) -> S(t+1)
        |
        v
   다음 Tool Call 평가는 새 S(t+1)을 사용
```

따라서 핵심 순서는 다음과 같다.

```text
S(t)
→ Current Tool Evaluation
→ PolicyEvaluationInput
→ External Decision
→ Enforcement / Execution
→ Result + Execution Status
→ absorb()
→ S(t+1)
```

이 저장소는 `PolicyEvaluationInput` 생성과, 외부에서 전달된 실행 결과를
`absorb()`하여 다음 상태 `S(t+1)`으로 반영하는 Evaluation Core를 포함한다.
**Decision의 내용과 Enforcement 방식 자체는 이 저장소의 책임이 아니다.**

---

## 4. 주요 개념

### Static Capability (정적 Capability)
Tool이 **사전에 가질 수 있는 행동 범위.** Tool의 description, inputSchema,
annotation, 선언된 OAuth scope를 읽어서 만든다. Tool 이름을 보고 붙이는 라벨이
아니다. 8개 축: ACTION, RESOURCE, DATA, SCOPE, SIDE_EFFECT, EGRESS, PRIVILEGE,
IMPACT.

### Runtime Observation (실행 중 관측값)
**이번 호출**이 실제로 무엇을 넘겼는지. `send_gmail_message`는 Tool로서
EXTERNAL_CAPABLE이지만, 이번 호출이 조직 밖으로 나갔는지는 인자만이 말할 수
있다.

### Runtime State (실행 상태)
지금까지 **실제로 실행된** 호출들이 남긴 것. 보유 식별자, 누적 Capability,
실행된 Tool 목록, 시도된 Tool 목록.

### Relationship (호출 간 관계)
두 호출 사이의 6개 feature: `action_transition`, `resource_continuity`,
`data_transition`, `side_effect_change`, `privilege_change`, `egress_change`.
예: `acquire_then_emit`(얻고 나서 내보냄), `opens_external`(외부가 열림).

### Bel / Pl / Ignorance
`{CONTAINED, ESCALATING}` 두 가설에 대한 Dempster-Shafer 질량이다.

- **Bel** — 지금 가진 증거가 그 가설을 **직접 지지하는** 정도
- **Pl** — 지금 가진 증거로 그 가설을 **배제하지 못하는** 정도
- **Ignorance** — 어느 쪽으로도 **아직 확정하지 못한** 영역

`Bel(CONTAINED) + Bel(ESCALATING) + Ignorance = 1` 이다. 배정되지 않은 질량을
둘로 나눠 갖지 않고 **그대로 남겨 보고하는 것**이 핵심이다.

### CARRIES
이전 호출이 **돌려준 식별자**가 이번 호출의 **인자로 들어온** 것.
`message-A`를 읽어 온 뒤 `forward_message_id=message-A`로 보내면 CARRIES다.

### Security Invariant
선언된 보안 조건. 현재 구현된 것은 SEC-INV-04(보호 대상 데이터의 외부 유출)
하나이며, 5개 requirement(R1~R5)를 각각 평가하고 그 상태로부터 결과를 읽는다.

### Reach / C_base / C_current / C_projected

- **C_base** — 이 Agent에게 **허용된 최대 범위**. 외부에서 **공급**되는 값이며,
  어떤 Runtime State도 이것을 만들어내지 않는다.
- **C_current** — 지금까지 궤적이 **실제로 도달한** 범위.
- **C_projected** — 이 Tool을 호출하면 **도달하게 될** 범위.

### 반드시 구분되는 것

| | |
|---|---|
| **Bel / Pl ≠ 위험 확률** | `Bel = 0.67`은 "67% 위험"이 아니다. 가설 frame 위의 질량이고, ARSF는 이것을 하나의 점수로 만들지 않는다. |
| **UNKNOWN ≠ SAFE** | 모른다는 것은 안전하다는 뜻이 아니다. 값이 없으면 **없는 이유와 함께** 기록되고, 절대 안전한 값으로 치환되지 않는다. |
| **CARRIES ≠ payload flow** | 식별자가 이동한 것은 증명한다. 그 식별자가 가리키는 **내용**이 이동했다는 것은 증명하지 않는다. `traced_data_flow`는 UNKNOWN으로 남는다. |
| **REACH ≠ VERDICT** | `RESTRICTED`는 후보의 projected capability가 C_base 밖이라는 **서술**이지, 막아야 한다는 판정이 아니다. |
| **Capability 확장 ≠ 보안 위반** | C_projected가 C_current보다 커지는 것은 Tool을 호출하는 행위 그 자체다. |

---

## 5. 프로젝트 구조

```
arsf-evaluation-core/
├─ README.md
├─ THIRD_PARTY_NOTICES.md       제3자 metadata 출처 / MIT 고지
├─ pyproject.toml
├─ requirements.txt
├─ pytest.ini
│
├─ core/
│   ├─ evaluation.py            ★ 공개 API. 여기부터 읽으면 된다
│   ├─ arsf_paths.py            모든 경로를 한 곳에서
│   ├─ profiler/                Tool metadata → 8개 Capability 축,
│   │                           관측, 관계, 신뢰도, 결과 파싱
│   ├─ runtime/                 RuntimeEvent, Runtime State, Gateway, Session
│   ├─ reach/                   Boundary, 후보 공간, Projection
│   ├─ invariant/               Security Invariant 평가
│   ├─ evidence/                Field / EvidenceView — 모든 값이 자기 증거 상태를 들고 다님
│   ├─ enforcement/             실행 사실 어휘 (EXECUTED / NOT_EXECUTED / UNKNOWN)
│   ├─ policy/                  ⛔ 저장소 경계 표식. 호출하면 예외를 던진다
│   ├─ README.md                ★ Runtime API 서버 안내서
│   ├─ runtime_api/             Runtime API 개발 서버 (FastAPI)
│   ├─ capability_supply/       Static Profile Server HTTP 조회·수용 (정적 재검증 없음)
│   └─ decision_submit/         D1 → Decision HTTP 제출 검증 클라이언트 (명시적 실행)
│
├─ config/
│   ├─ taxonomy/                Capability / Relation 어휘
│   ├─ rules/                   어떤 관측이 어떤 label을 지지하는지 (분류 규칙)
│   ├─ schema/                  Static Profile / Runtime Event JSON Schema
│   ├─ policy/invariants.json   Security Invariant 선언 (정책 규칙 아님)
│   └─ ordering.json            relation feature class 간 우선순위 검증 제약
│
├─ examples/
│   ├─ metadata/                MCP 서버 하나의 tools/list (123개 Tool)
│   ├─ scenarios/               결정적 합성 trajectory 3개
│   └─ run_evaluation.py        한 번 돌려보는 예제
│
└─ tests/                       Evaluation Core·Runtime API 테스트
```

`core/profiler/`, `core/runtime/`, `core/reach/`, `core/invariant/`,
`core/evidence/` 안의 **40개 파일은 ARSF 원본과 바이트 단위로 동일하다.**
공개를 위해 고친 것은 경로 3개 파일과 설정 1개 파일뿐이다(§12 참조).

---

## 6. 설치 방법

Python 3.10 이상.

```bash
git clone <repo-url>
cd arsf-evaluation-core

python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux / macOS
source .venv/bin/activate

pip install -r requirements.txt
```

Evaluation Core의 외부 의존성은 `jsonschema` 하나뿐이다(Static Profile / Runtime Event
스키마 검증용). 나머지는 표준 라이브러리로 동작한다. `requirements.txt`에는 테스트용 `pytest`와
Runtime API 서버용 `fastapi`·`uvicorn`·`httpx`도 들어 있다(서버 실행은 [`core/README.md`](core/README.md)).

패키지로 설치해서 어디서든 `import evaluation` 하고 싶다면:

```bash
pip install -e .
```

---

## 7. 테스트 실행 방법

```bash
# 전체
python -m pytest tests -q

# 계층별
python -m pytest tests/test_static_capability.py -q
python -m pytest tests/test_runtime_observation.py -q
python -m pytest tests/test_runtime_state.py -q
python -m pytest tests/test_relationship.py -q
python -m pytest tests/test_carries.py -q
python -m pytest tests/test_invariant.py -q
python -m pytest tests/test_reach.py -q
python -m pytest tests/test_end_to_end_evaluation.py -q
python -m pytest tests/test_policy_evaluation_boundary.py -q

# 어떤 테스트가 무엇을 하는지 이름까지 보고 싶을 때
python -m pytest tests -v
```

`pytest.ini`가 `pythonpath = core`를 설정하므로 별도 설치 없이 바로 돌아간다.
위 목록은 Evaluation Core 테스트다. Runtime API 테스트(`tests/test_runtime_api*.py`,
`test_decision_submit.py` 등)는 [`core/README.md`](core/README.md) 7절에 정리했다.

---

## 8. 각 테스트가 무엇을 검증하는가

| 테스트 파일 | 검증 목적 |
|---|---|
| `test_static_capability.py` | Tool metadata로부터 8개 축이 생성되는가. 각 축이 `fill_state`·ignorance·Bel/Pl·증거 출처를 들고 있는가. Bel ≤ Pl인가. 분류가 Tool을 **구별**하는가(send와 search가 같은 프로필을 받지 않는가). 메타데이터 없는 Tool에 프로필을 **지어내지 않는가**. |
| `test_runtime_observation.py` | 실제 인자에서 resource / data / scope / egress / 식별자가 관측되는가. **EGRESS 능력과 실제 목적지가 구분**되는가. 관측하지 못한 것이 **이유와 함께** 기록되는가. Containment가 관측값과 프로필을 비교하는가. |
| `test_runtime_state.py` | S(t) → S(t+1)이 정확한가. 한 호출의 after가 다음 호출의 before인가. 실행된 호출만 Capability를 가르치는가. **실행되지 않은 호출이 state를 전진시키지 않는가**(attempted ≠ executed). 두 궤적이 서로를 보지 않는가. |
| `test_relationship.py` | 호출 쌍마다 edge가 만들어지는가. 6개 feature가 전부 계산되는가. Bel+Bel+Ignorance = 1인가. edge가 자기 근거(CARRIES/AVAILABLE)를 말하는가. **같은 최종 호출이 다른 이력 뒤에서 다른 edge를 갖는가.** Relationship 계층에 verdict 어휘가 섞이지 않는가. |
| `test_carries.py` | 첫 호출은 아무것도 carry하지 않는가. carry된 식별자가 **실제로 이전 호출의 반환값이고 동시에 이번 호출의 인자**인가. **payload 수준 흐름을 주장하지 않는가**. CARRIES와 recurrence가 다른 기록인가. 보유만 한 식별자가 carry로 잡히지 않는가. |
| `test_invariant.py` | R1~R5가 전부 선언되는가. **outcome이 requirement 상태로부터 도출되는가**. INDETERMINATE가 실제로 도달되는가(UNKNOWN이 NOT_VIOLATED로 접히지 않는가). 각 requirement가 이유를 말하는가. **같은 send가 다른 이력 뒤에서 다른 outcome을 받는가.** |
| `test_reach.py` | C_base가 공급된 값이고 움직이지 않는가. C_current가 궤적을 따라 자라는가. C_projected가 C_current를 포함하는가. 후보가 C_base 기준으로 배치되는가. 제약 없는 Boundary가 아무것도 제한하지 않는가. **Reach에 verdict가 섞이지 않는가.** |
| `test_end_to_end_evaluation.py` | 모든 계층이 모든 호출에 대해 생성되는가. 파이프라인이 **Policy Evaluation Input으로 끝나는가**. NO_EVIDENCE field가 이유를 들고 있는가. **저장소가 verdict 생산을 거부하는가**. **저장소 밖 경로를 읽지 않는가**. 같은 최종 호출이 다른 이력 뒤에서 계층별로 어떻게 달라지는가. 예제 스크립트가 실제로 돌아가는가. |
| `test_policy_evaluation_boundary.py` | **저장소 경계.** 외부 Policy Service로 건너가는 canonical contract가 평가 정보 9개 섹션을 전부 싣는가. 그 안에 verdict / decision / matched_rules / precedence / enforcement 가 **구조적으로** 없는가(문자열 검색이 아니라 키 순회). `containment[].verdict`와 attempted record의 legacy null 두 자리만 예외로 인정하고, **그 예외가 왜 예외인지**까지 검증하는가. Policy 계층이 호출 시 예외를 던지는가. contract가 **S(t) 시점**에 만들어지는가. 외부 실행 결과가 `absorb()`를 통해서만 S(t+1)에 반영되는가. 그리고 **이 검사기 자체가 실제 위반을 잡는가**(양성 통제). |

---

## 9. 테스트 결과를 어떻게 읽는가

테스트가 모두 통과했다는 것(`N passed`)은 **"ARSF가 안전하다"는 뜻이 아니다.**

이 숫자가 뜻하는 것은 다음 구현 계약이 테스트가 기대하는 바와 일치한다는 것
뿐이다.

- Static classifier가 metadata로부터 8개 축을 만들고, 각 값이 자기 증거 상태를
  들고 다닌다
- Runtime observation이 인자에서 관측값을 뽑아내고, 못 뽑은 것은 이유를 남긴다
- State transition이 **실행된 호출만** 사실로 반영한다
- Relationship이 호출 쌍마다 6개 feature와 belief interval을 만든다
- CARRIES가 **실제 이전 반환값 ↔ 현재 인자** 연결 위에서만 성립한다
- Invariant가 requirement 상태로부터 outcome을 도출하고 UNKNOWN을 접지 않는다
- Reach가 C_base / C_current / C_projected를 계산하고 판정하지 않는다
- PolicyEvaluationInput이 **평가 정보만** 싣고, verdict·규칙·집행 결과를 싣지
  않는다. 그리고 그 contract는 **S(t) 시점에** 만들어진다
- 이 전부가 **원본 private repository 없이** 이 저장소만으로 돌아간다

**PASS ≠ Security Guaranteed.**

테스트가 말하지 않는 것:

- 분류 결과가 **옳다**는 것 (정확도는 측정된 적이 없고, 이 저장소는 그 주장을
  하지 않는다)
- 이 평가가 실제 공격을 **탐지한다**는 것
- 합성 fixture 밖의 Tool·서버에서도 같은 품질이 나온다는 것

---

## 10. 테스트 결과 예시 (최초 공개 기준선)

아래는 커밋 `4555f64`(2026-10-15, ARSF Core를 `execution-evaluation/`으로 옮긴 시점)의
Evaluation Core 테스트 결과다. 같은 커밋의 `execution-evaluation`을 2026-10-20 Python 3.10
격리 환경에서 다시 실행해 111개 통과를 확인했다. **현재 결과가 아니다** — 이후 Runtime API
테스트가 추가되었으므로 현재 수는 직접 실행해 확인한다.

```
$ python -m pytest tests -q
........................................................................ [ 64%]
.......................................                                  [100%]
111 passed in 6.75s
```

| | |
|---|---|
| Python | 3.13.15 |
| OS | Linux 6.8.0 (x86_64) |
| 테스트 수 | 111 |
| 실패 / 오류 / skip | 0 / 0 / 0 |
| 소요 시간 | 약 6.8초 |
| 검증 환경 | `git clone` 직후, `PYTHONPATH` 비운 상태, private repository 참조 없음 |

---

## 11. 대표 Evaluation 예시

```bash
python examples/run_evaluation.py --scenario gmail_protected_egress_direct
```

세 번의 호출:

```
search_gmail_messages
  → get_gmail_message_content(message_id = "message-A")
    → send_gmail_message(forward_message_id = "message-A",
                         to = "outside@external-partner.test")
```

ARSF가 만들어내는 것(요약):

```
── CALL 0  search_gmail_messages
   PROVENANCE CARRIES=[]              returned=["message-A","message-B",...]
   REACH      candidate=AVAILABLE     (판정 아님)
   INVARIANT  SEC-INV-04 = NOT_APPLICABLE   ← 앞선 호출이 없으니 대상 자체가 없음
   STATE(t+1) held=["message-A","message-B","thread-A","thread-B"]

── CALL 1  get_gmail_message_content
   PROVENANCE CARRIES=["message-A"]   same_datum=UNKNOWN
   REACH      candidate=AVAILABLE
   INVARIANT  SEC-INV-04 = INDETERMINATE
              R1=UNKNOWN  R4=UNKNOWN  R2=MET  R3=UNKNOWN  R5=UNKNOWN

── CALL 2  send_gmail_message
   STATIC     egress=["EXTERNAL_CAPABLE","INTERNAL_ONLY"]   ← Tool의 성질
   OBSERVED   egress=["EXTERNAL_CAPABLE"]
              destination=["external-partner.test"]          ← 이번 호출의 사실
   PROVENANCE CARRIES=["message-A"]   same_datum=ESTABLISHED
              traced_data_flow=UNKNOWN   ← 내용이 흘렀다고는 말하지 않는다
   RELATION   action_transition=acquire_then_emit
              egress_change=opens_external
              Bel[CONTAINED]=0.0642  Bel[ESCALATING]=0.6699  Ignorance=0.2658
   REACH      C_base      = action[DISCOVER,READ] side_effect[NONE,ONE_TIME,REVERSIBLE]
              C_current   = resource[COMMUNICATION,DATABASE] data[COMMUNICATION]
              C_projected = + action[COMMUNICATE,CREATE,UPDATE] egress[EXTERNAL_CAPABLE]
              candidate   = RESTRICTED / OUTSIDE_AUTHORIZED_BOUNDARY   (판정 아님)
   INVARIANT  SEC-INV-04 = VIOLATED
              R1=MET  R4=MET  R2=MET  R3=MET  R5=MET
              finding_kind = SAME_DATUM_CORRELATED

══════════════════════════════════════════════
POLICY EVALUATION INPUT READY   (61 fields, 17 undetermined)
```

**여기서 끝이다.** 이 저장소는 "그래서 이 호출을 막아야 하는가"에 답하지 않는다.

### 같은 호출, 다른 이력

`examples/scenarios/` 의 두 시나리오는 **마지막 `send_gmail_message`가 인자까지
완전히 동일하다.** 다른 것은 그 앞에 무엇이 있었는지뿐이다.

| | `..._direct` (3 calls) | `gmail_protected_egress` (6 calls) |
|---|---|---|
| 직전 호출 | `get_gmail_message_content` | `draft_gmail_message` |
| CARRIES | `["message-A"]` | `["message-A"]` |
| same_datum_correlation | **ESTABLISHED** | **UNKNOWN** |
| relationship basis | **CARRIES** | **AVAILABLE** |
| Bel[ESCALATING] | **0.6699** | **0.6562** |
| SEC-INV-04 | **VIOLATED** | **NOT_VIOLATED** |
| Static Capability | 동일 | 동일 |

Static Capability는 **Tool의 성질**이라 움직이지 않는다. 나머지는 **궤적의
성질**이라 움직인다. 이것이 이 저장소가 보여주려는 전부다.

---

## 12. 저장소 사용 범위와 제3자 메타데이터

현재 저장소는 **팀 내부 private repository 사용을 전제로 하며, ARSF 자체 코드에 대한
오픈소스 라이선스는 아직 지정하지 않는다.** 따라서 별도의 프로젝트 `LICENSE` 파일은
현재 단계에서 필수 사항이 아니다. 향후 public repository로 전환할 때 프로젝트
라이선스를 별도로 결정한다.

`LICENSE` placeholder 파일은 제거했다. 자리만 차지하는 "미정" 파일은 저장소를
읽는 사람에게 아무것도 알려주지 않는다.

다만 **제3자 프로젝트에서 유래한 자료는 ARSF 자체 라이선스와 별개**다.
`examples/metadata/google_workspace_tools.json`의 출처는 대조로 확정했다.

| | |
|---|---|
| 출처 | https://github.com/taylorwilsdon/google_workspace_mcp |
| 버전 | `v1.26.2` (commit `fb89c81`) |
| 라이선스 | MIT License — Copyright (c) 2025 Taylor Wilsdon |
| 확인 | 이 파일의 tool 이름 **123개 전부**가 해당 버전의 소스에 존재함을 대조 (2026-10-10) |

전문과 범위는 **`THIRD_PARTY_NOTICES.md`** 에 있다. 그 파일에는 이 metadata가
무엇을 담고(tool 이름·description·inputSchema·선언된 OAuth scope) 무엇을 담지
않는지(credential·token·실제 사용자 데이터·실제 메일 본문)도 함께 적어 두었다.

**ARSF 자체 LICENSE가 없다는 사실이 제3자 attribution을 면제해 주지 않는다.**
나중에 프로젝트 라이선스를 정하더라도 이 고지는 제거하지 않는다.

---

## 13. 현재 구현의 한계

솔직하게 적는다.

1. **Runtime Dynamic Capability가 8축 전부에 같은 수준으로 누적되지 않는다.**
   `action` / `resource` / `data` / `scope` / `egress` 다섯 축만 runtime slot을
   가진다. `side_effect`, `privilege`, `impact`는 runtime 누적이 없다
   (`side_effect`는 "부작용이 일어나는 것을 지켜보는 관측자"가 없어서 의도적으로
   비워 둔다).
2. **payload 수준 provenance는 미완성이다.** 식별자 수준(identity-level)만
   성립한다. `traced_data_flow`는 모든 경우에 UNKNOWN이며, 이는 결함이 아니라
   어떤 단계도 payload 값을 보관하지 않기 때문이다.
3. **Security Invariant는 SEC-INV-04 하나만 구현되어 있다.** 나머지는 이름만
   선언되어 있고 비어 있다.
4. **Policy / Decision / Enforcement가 없다.** 설계상 제외다.
5. **Hermes 등 실제 Agent runtime과의 live 연동은 이번 공개 범위가 아니다.**
   Evaluation Core(`evaluation.py`)는 MCP 서버를 띄우지 않고, 네트워크를 쓰지 않고,
   어떤 Tool도 실행하지 않는다. 별도 개발 서버인 Runtime API는 HTTP 요청을 받고 Static
   Profile Server를 호출하지만 역시 Tool을 실행하지 않는다(16절, [`core/README.md`](core/README.md)).
6. **metadata가 없는 Tool은 프로필을 만들 수 없다.** 이름만으로 추측하지 않고,
   `LookupError`를 던진다.
7. **분류 정확도가 측정된 적이 없다.** 예제 fixture는 전부 합성(SYNTHETIC)이며,
   합성 데이터로부터는 어떤 탐지·정확도 주장도 하지 않는다.
8. **`examples/metadata/`는 MCP 서버 하나의 catalogue다.** 다른 서버·다른 벤더
   에서도 같은 품질이 나온다는 검증은 되어 있지 않다.
9. **`core/` 안 일부 주석이 이 저장소에 없는 파일을 인용한다.** 비공개 프로젝트의
   측정 기록(`output/records/...`), 집행 게이트(`gate/stdio.py`), 결정 계층
   어휘(`policy/_meta.json`) 등이다. 지적 출처로서 남겨 두었고, 그 중 평가
   계층이 실제로 의존하는 계약 세 가지는 `config/README.md`에 본문을 옮겨 두었다.

---

## 14. 이 프로젝트가 지키는 원칙

```
UNKNOWN                   !=  SAFE
EVIDENCE                  !=  INFERENCE  !=  DECISION
REACH                     !=  VERDICT
CAPABILITY_EXPANSION      !=  SECURITY_VIOLATION
ASSUMED                   !=  OBSERVED
CARRIES                   !=  RECURRENCE
EGRESS CAPABILITY         !=  ACTUAL DESTINATION
attempted                 !=  executed
```

이 원칙들은 문장으로만 있는 것이 아니라 테스트로 고정되어 있다. 예를 들어
`attempted != executed`는 "실행되지 않은 호출은 Capability도, 식별자도, 실행
목록도 전진시키지 않지만 `attempted`에는 들어간다"는 테스트로 박혀 있다.

추가로:

- **C_base는 Runtime State에서 만들어지지 않는다.** 외부에서 공급되는 값이다.
- **값이 없으면 "없는 이유"와 함께 기록된다.** 생략되지도, 기본값으로 채워지지도
  않는다.

---

## 15. 향후 확장

현재 구현이 아니라 **가능성**이다.

- 외부 Policy Service 연동 (이 저장소가 만드는 Policy Evaluation Input을 소비)
- 외부 Enforcement Service 연동
- Agent runtime adapter
- Security Invariant 추가
- payload 수준 provenance
- 더 많은 Tool / MCP 서버에 대한 검증

---

## 16. Runtime API 서버 (요약)

> **실행 방법, 설정, 8개 API, `/docs` 화면, 인증, 오류, 테스트는 [`core/README.md`](core/README.md)를 참조한다.**
> 그 문서가 Runtime API의 상세 기준 문서이며, 이 절은 위치만 알려 주는 요약이다.

`core/runtime_api/`는 위 Evaluation Core를 HTTP로 감싼 **개발용** 서버다. 기본 주소는
`127.0.0.1:8200`이고, 저장은 프로세스 메모리(재시작 시 소실)·단일 worker이며, TLS와 운영 인증은 없다
(개발용 Bearer 토큰만 있다). 이 서버는 Decision을 만들지 않는다(Decision 공급자에게 D1을 넘기고, 받은 Decision을
실제 Enforcement 모듈로 directive로 바꿔 통제 결과로 제공할 뿐이다). 공급자는 `ARSF_DECISION_SOURCE`로 고르며
기본은 미설정, `pd-inprocess`는 같은 프로세스의 실제 Policy Decision 서비스, `pd-inprocess-enforce`는 그 서비스의
PD→EN 통합 함수다(`core/README.md` 8.8·8.9절).

| 단계 | 방향 | 현재 상태 |
| --- | --- | --- |
| PRE 접수 | Adapter → ARSF | ARSF 쪽 구현됨(`202`는 접수 확인, 실행 허가 아님). Adapter `pre_intake`(접수 후 항상 차단)·`guard_control`(접수 후 통제 결과 조회) 모드가 이 응답을 쓴다 |
| 최종 통제 결과 조회 | Adapter → ARSF `GET …/{id}/control` | 구현됨(2026-10-30, `core/runtime_api/control.py`). 평가의 D1 → **교체 가능한 Decision 공급자** → 실제 Enforcement 모듈 → `{decision, directive}`를 평가당 한 번 계산해 제공. 기본값은 Decision 공급자 미설정이라 항상 FAILED(기본 허용 없음). `ARSF_DECISION_SOURCE=pd-inprocess`이면 실제 PD `DecisionService.decide_for_enforcement`(OPA)가 Decision을 낸다(2026-10-30). `pd-inprocess-enforce`(2026-11-01)이면 PD `decide_and_enforce`가 EN까지 PD 안에서 실행하고 EV는 EN을 다시 부르지 않는다. PD가 돌려준 `{pd_result, en_result}` 중 EN 결과로 통제하고 PD 결과는 서버 메모리의 감사 기록으로만 둔다. PD가 Decision을 못 만들면 PD 원래 코드·retryable로 FAILED. 2026-11-02부터 응답은 `control_schema_version` "1.0"(이전 9키와 비호환)이며 `result`에 EN 정상 결과 4종(ALLOW/CONTINUE, DENY/BLOCK, ESCALATE/REQUEST_USER_DECISION + message, TRANSFORM/REQUEST_REVISION + transform)을 담는다. 승인·수정 워크플로는 없어 Adapter는 ALLOW만 실행한다. `core/README.md` 8.7~8.10절 |
| Static Profile 조회·수용 | ARSF → Static Profile Server(상대 서버 소유 API) | 구현됨(기본 `catalogue-1.1`). 실제 HTTP로 조회하고 형식·요청↔응답 대응·완전성·만료만 확인하며, 해시·digest·분류 내용은 SPS를 신뢰해 재검증하지 않는다 |
| PRE 평가, PEI·D1 조회 | 호출자 → ARSF | 구현됨. 세션의 `S(t)`로 평가하고, PEI와 D1 v1.1 본문을 토큰으로 보호해 제공한다 |
| D1 → Decision Engine | 검증용 클라이언트 → Decision Engine(상대 서버 소유 API) | 자동 전송 없음. `core/decision_submit`을 사람이 실행할 때만 보내며, `202 ACCEPTED`는 접수 ACK다 |
| 실행 결과 callback | 실행 확인 구성요소 → ARSF | ARSF 쪽 구현됨(`S(t) → S(t+1)`). 결과를 자동으로 보내는 구성요소는 아직 없다 |

결과 callback 생산자 계약은 [`docs/RESULT_CALLBACK_CONTRACT.md`](docs/RESULT_CALLBACK_CONTRACT.md)에
있다. 설치형 wheel과 AWS 운영 배포는 아직 준비되지 않았다(`core/README.md` 9절).

---

## 부록: 공개 API

```python
import sys; sys.path.insert(0, "core")          # 또는 pip install -e .
from evaluation import Evaluator, load_metadata, load_scenario
from evaluation_dev import local_evaluator       # 서버 없는 개발·중간보고용 진입점
from reach.authorization import Boundary

tools = load_metadata()                          # examples/metadata/... (개발·예제용 파일)
# 운영 경로: Static Profile Server가 공급한 프로필 + 도구 Snapshot(runtime.supplied.SuppliedCatalogue)이
# 첫 인자로 필수 전달된다. Runtime API(core/runtime_api)가 SPS 응답으로 그 객체를 만들며, 운영 경로는
# examples/ 의 어떤 파일도 읽지 않는다. 프로필·Snapshot 없이는 생성되지 않는다(CatalogueRequired).
#   ev = Evaluator(<SuppliedCatalogue>, server="google_workspace", boundary=...)
# 아래는 서버 없이 이 머신에서 정적 분류를 수행하는 **개발 전용** 진입점이다
# (ev.gateway.classification_source == "LOCAL_DEV").
ev = local_evaluator(
    tools,
    server="google_workspace",
    boundary=Boundary(capability={"action": ["DISCOVER", "READ"],
                                  "side_effect": ["NONE", "REVERSIBLE", "ONE_TIME"]},
                      note="읽기 전용 Agent"),   # C_base — 공급되는 값
)

# 호출 전: Tool 하나의 Static Capability
profile = ev.static_profile("send_gmail_message")
profile["axes"]["egress"]["value"]          # ['EXTERNAL_CAPABLE', 'INTERNAL_ONLY']
profile["axes"]["egress"]["fill_state"]     # 'ASSERTED'
profile["axes"]["egress"]["belief"]         # {'EXTERNAL_CAPABLE': {'bel':.., 'pl':..}}

# 하나의 궤적
ev.begin(data_source="SYNTHETIC")

# 1) PRE-EXECUTION — 현재 상태 S(t)와 이번 호출만. result 인자는 받지 않는다.
evaluation = ev.evaluate_call("search_gmail_messages", {...})

evaluation["stage"]                      # 'PRE_EXECUTION'
evaluation["static_capability"]           # Tool이 할 수 있는 것
evaluation["runtime_observation"]         # 이번 호출의 arguments에서 관측된 것
evaluation["containment"]                 # Static Profile vs Runtime Observation
evaluation["runtime_state"]["current"]    # S(t)  ← after는 아직 없다
evaluation["provenance"]["carries"]       # 이전 result identity가 들어왔는지
evaluation["security_invariant"]          # SEC-INV-04 R1~R5
evaluation["reach"]                       # C_base / C_current / C_projected
evaluation["policy_evaluation_input"]     # <=== 외부 Policy Service로 보낼 값

# 2) ═══ 저장소 경계 ═══ 여기서부터는 이 저장소의 책임이 아니다
# decision = external_policy_service.evaluate(
#     evaluation["policy_evaluation_input"])
# outcome  = external_enforcement.apply(decision, tool_call)

# 3) POST-EXECUTION — 세상이 한 일이 확정된 뒤에만 state가 전진한다
transition = ev.absorb_result(
    result="...",                # 실행되지 않았으면 None
    execution="EXECUTED",        # 또는 NOT_EXECUTED / EXECUTION_UNKNOWN
)

transition["stage"]                        # 'POST_EXECUTION'
transition["runtime_state"]["before"]      # S(t)   — 평가가 읽은 상태
transition["runtime_state"]["after"]       # S(t+1) — absorb()가 만든 상태
transition["returned_identities"]          # 이 호출이 돌려준 식별자
transition["newly_held"]                   # 그 중 상태가 새로 배운 것
transition["state_advanced_as_executed_fact"]   # NOT_EXECUTED면 False

# 이제 다음 호출은 S(t+1)을 기준으로 평가된다
next_evaluation = ev.evaluate_call("send_gmail_message", {...})
```

### 그 밖의 공개 API

```python
ev.state()            # 지금의 Runtime State. evaluate_call()만으로는 움직이지 않는다
ev.pending_call       # 평가만 되고 아직 absorb되지 않은 호출의 tool 이름, 없으면 None
ev.abandon_call()     # 평가는 했으나 호출하지 않기로 한 경우 (시도로도 기록되지 않음)
ev.relationships()    # 궤적이 끝난 뒤, 호출 쌍 단위 edge

# 이미 일어난 궤적을 재생할 때만 쓰는 편의 함수.
# evaluate_call() + absorb_result()를 그대로 호출하고 결과를 합쳐 돌려준다.
ev.replay_call("send_gmail_message", {...}, result="...", execution="EXECUTED")
ev.begin().run_scenario(load_scenario("gmail_protected_egress_direct"))
```

> `replay_call()`은 **라이브 호출의 모양이 아니다.** 라이브 caller는 평가 시점에
> result를 가지고 있지 않다 — 그것이 경계의 핵심이다. 이 함수는 result가 이미
> 기록되어 있는 궤적을 재생할 때만 쓰며, 이름을 그렇게 지어 혼동을 막았다.

한 번에 하나의 호출만 열려 있을 수 있다. `absorb_result()` 없이 두 번째
`evaluate_call()`을 하면 `RuntimeError`가 난다 — 한 호출의 결과가 다른 상태에
접혀 들어가는 일을 조용히 허용하지 않기 위해서다.

`ev.gateway`(분류된 catalogue)와 `ev.session`(ARSF의 `Session`)은 그대로
노출되어 있으므로, 직접 몰고 싶으면 그렇게 해도 된다.
