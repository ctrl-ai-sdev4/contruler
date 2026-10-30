# ARSF Runtime API 서버 안내

이 문서는 `core/runtime_api/`의 **ARSF Runtime API 개발 서버**에 관한 상세 기준 문서다.
`core/` 폴더별 역할은 0절, 처음 실행하는 팀원은 1~7절, 동작 세부는 8절을 본다. Evaluation Core(분류·관측·관계·Invariant·
Reach, PEI 필드) 자체의 설명은 저장소 루트 [`README.md`](../README.md)에 있고, 루트 README에는
이 서버의 짧은 요약만 둔다. 내용이 다르면 **코드가 기준**이다.

> **요약.** ARSF는 tool 호출을 **실행 전에** 평가해 증거(PEI)를 만들고, 실행 결과가
> 오면 상태를 갱신한다. 판단(Decision)과 집행(Enforcement)은 하지 않는다. `202`,
> `PROFILE_READY`, `PEI_READY`, `RESULT_RECORDED`, D1 본문 어느 것도 **실행 허가나
> Decision이 아니다.**

---

## 0. `core` 폴더 구성과 역할

`core/` 바로 아래 하위 폴더 10개가 맡은 책임이다(2026-10-28 코드 기준). 구체적인 파일 위치는 9절에
있다. ARSF는 증거를 만들고 상태를 갱신할 뿐 **판단(Decision)과 집행(Enforcement)을 하지 않는다.** 이름이
같은 `policy/`·`enforcement/`도 판단·집행 코드가 아니며, CTRL+AI의 Decision Engine과 Enforcement는
`guard` 저장소의 다른 팀 폴더(`policy-decision/`, `enforcement/`)에 있다.

| 폴더 | 담당 역할 | 현재 사용 방식·주의점 |
| --- | --- | --- |
| [`capability_supply/`](capability_supply/) | Static Profile Server가 만든 정적 프로필을 **받아 와서 검증**한다(1.0 단건 resolve, 1.1 Catalogue P9·P8). 해시·바인딩·만료를 ARSF가 직접 다시 계산한다. | Runtime API의 프로필 공급(P1)이 사용한다. 검증에 실패하면 거부하며 로컬 분류로 대신하지 않는다. 프로필을 **만들지는 않는다**. |
| [`profiler/`](profiler/) | Tool metadata를 **분류해 정적 프로필을 만드는** 분류기, 그리고 실행 전 인자 관측·실행 결과 읽기·호출 간 관계 계산을 담는다. | Runtime API 경로는 정적 분류를 돌리지 않고 서버에서 검증된 프로필을 쓴다. 로컬 분류는 테스트·예제·보고서 도구처럼 `Evaluator`를 프로필 없이 직접 쓰는 경로에서 돈다. 인자 관측([`runtime.py`](profiler/runtime.py))·결과 읽기([`result.py`](profiler/result.py))·관계([`flow.py`](profiler/flow.py))는 Runtime API 평가에도 쓰인다. [`verify.py`](profiler/verify.py)는 실험용이며 평가 경로가 import하지 않는다. |
| [`runtime/`](runtime/) | 세션 상태 `S(t)`를 보관하고 현재 Tool 입력과 `S(t)`로 증거 필드(PEI)를 조립한다. 실행 결과가 오면 `S(t+1)`로 갱신한다. | [`state.py`](runtime/state.py)가 `S(t)`와 증거 조립, [`session.py`](runtime/session.py)가 결과 반영을 맡는다(반영 범위는 표 아래). [`pei_d1.py`](runtime/pei_d1.py)는 PEI를 D1 형식으로 바꾸기만 한다. `Session.decide()`는 판정 경계라 예외를 낸다. |
| [`evidence/`](evidence/) | 모든 증거 값의 공통 형식(`Field`: 값·증거 상태·출처)을 정한다. | 관측·추론·가정·모름을 값과 함께 구분해 PEI에 싣는 데 쓴다. 이 폴더는 아무것도 판단하지 않는다. |
| [`invariant/`](invariant/) | 보안 불변식을 평가한다. 현재 정의된 것은 SEC-INV-04 하나다(나머지는 이름만 있다). | PRE마다 PEI의 `invariant.*`로 실린다. `VIOLATED`도 차단 결정이 아니라 증거다. 선언은 [`../config/policy/invariants.json`](../config/policy/invariants.json)에 있다. |
| [`reach/`](reach/) | 아직 호출하지 않은 Tool이 상태에 더할 범위(`c_current`, `c_projected`, `would_add`)와, 호출자가 준 허용 범위 `C_base` 대비 위치를 계산한다. | PRE마다 PEI의 `reach`로 실린다. 위험 점수나 판정이 아닌 서술이다. [`selection.py`](reach/selection.py)·[`visibility.py`](reach/visibility.py)는 현재 평가 경로가 import하지 않는다. |
| [`runtime_api/`](runtime_api/) | Adapter 같은 외부 구성요소가 부르는 **HTTP 경계**(개발 서버)다. PRE 접수(`202`), 프로필 공급, 세션별 평가, `/pei`·`/d1` 조회, `/result` callback을 제공한다. | 1~8절이 이 폴더의 사용법이다. 어떤 응답도 Decision이나 실행 허가가 아니고, Decision Engine으로 아무것도 보내지 않는다. 저장소는 메모리뿐이다. |
| [`decision_submit/`](decision_submit/) | `/d1`에서 받은 D1 본문을 Decision Engine HTTP API(`POST /v1/decisions/evaluate`)에 한 번 제출하고 접수 응답을 확인하는 **별도 검증 클라이언트**다. | Runtime API에 연결되어 있지 않다. 사람이 `python -B -m decision_submit`로 직접 실행할 때만 보낸다. 접수(`ACCEPTED`)는 Decision이 아니다. |
| [`policy/`](policy/) | **경계 표시**다. 정책 판단 코드는 이 저장소에 없고, [`decision.py`](policy/decision.py)는 호출되면 예외를 낸다. | `runtime/session.py`의 import를 원본과 같게 유지하려고 남긴 자리다. CTRL+AI Decision Engine(`guard` 저장소 `policy-decision/`, 다른 팀 담당)과 무관하다. |
| [`enforcement/`](enforcement/) | 실행 상태 **어휘**만 둔다. `EXECUTED`/`NOT_EXECUTED`/`EXECUTION_UNKNOWN`과 실행 전 통제 상태 이름이다. | ARSF는 이 상수로 callback의 실행 여부를 기록한다. 실제 실행·차단은 하지 않으며, 판정→상태 매핑 함수(`intended()`)는 현재 호출자가 없다. 실제 집행 모듈은 `guard` 저장소 `enforcement/`(다른 팀 담당)이다. |

**`runtime/`의 결과 반영 범위.** `/result`에 유효한 callback이 오면 `EXECUTED`·`NOT_EXECUTED`·`EXECUTION_UNKNOWN`
모두 그 호출의 시도 이력(trajectory)에 실행 상태와 함께 기록되고 세션은 `S(t+1)`로 넘어간다. capability·보유 ID 같은
학습에는 실제 실행이 확인된 `EXECUTED` 호출의 결과만 쓴다. `NOT_EXECUTED`·`EXECUTION_UNKNOWN`에 결과 객체가 붙어 와도
실행 결과 증거로 읽지 않는다([`runtime_api/engine.py`](runtime_api/engine.py) `apply_result()` →
[`evaluation.py`](evaluation.py) `absorb_result()` → [`runtime/session.py`](runtime/session.py) `absorb()`). 이것은 ARSF의
상태 갱신이며 정책 결정이나 집행이 아니다.

`core/` 바로 아래 파일: [`evaluation.py`](evaluation.py)의 `Evaluator`가 PRE 평가(`evaluate_call()`)와 결과
반영(`absorb_result()`)의 진입점이며 Runtime API가 세션마다 하나씩 만든다. [`arsf_paths.py`](arsf_paths.py)는
저장소 안의 설정·예제 경로를 한곳에서 정한다.

```
PRE      runtime_api(접수 202) → capability_supply(프로필 검증) → evaluation.py
         → runtime·profiler·invariant·reach가 S(t)+현재 입력으로 증거 생성 → PEI 저장 → /d1(runtime/pei_d1.py)
결과     runtime_api /result → Evaluator.absorb_result() → runtime이 S(t+1) 갱신
별도     decision_submit(사람이 실행) → Decision Engine HTTP      ※ 판단·집행은 이 흐름에 없다
```

---

## 1. 서버의 책임과 경계

| ARSF가 하는 일 | ARSF가 하지 않는 일 |
| --- | --- |
| PRE(실행 전) 요청 접수·검증, 평가 ID 발급 | ALLOW/DENY 같은 Decision, verdict, directive |
| Static Profile Server에서 Static Capability Profile을 HTTP로 받아 검증 | tool 실행 허가, 실행 차단(Enforcement) |
| 세션의 이전 상태 `S(t)`로 PEI(Policy Evaluation Input) 생성 | Decision Engine으로 자동 전송 |
| PEI와 D1 v1.1 요청 본문 조회 제공 | 실행 결과 수집(결과는 외부가 보내 줘야 함) |
| 확인된 실행 결과로 `S(t) → S(t+1)` 갱신 | 영속 저장, 다중 인스턴스 운영 |

**다른 구성요소와의 연결 상태 (2026-10-29 실제 설치본 검증 반영)**

| 상대 | 방향 | 현재 상태 |
| --- | --- | --- |
| Hermes Adapter | Adapter → ARSF | `pre_intake` 모드는 실제 Hermes Hook에서 PRE를 전송하고 202의 식별자와 evaluation_id를 보관한다. 실제 MCP 단일 호출의 PEI/D1 생성까지 확인했다. Hook은 항상 실행을 차단하며 최종 정책 판단을 기다리는 구현은 아니다. 기존 `policy` 모드는 여전히 HTTP 200 + 결정 응답만 받는다. |
| Static Profile Server | ARSF → SP Server | **ARSF 쪽 조회·검증 구현됨.** `profile_server_url`을 설정하면 실제 HTTP로 조회·검증한다. 1.0은 검증된 catalogue를 유효기간 동안 재사용하고, 1.1은 새 평가마다 ACTIVE(P9)를 조회한다(8.2절). |
| Decision Engine | D1 조회 → 검증용 클라이언트 → DE | Runtime API는 아무것도 보내지 않는다. [`decision_submit`](decision_submit/)을 **사람이 명시적으로 실행**할 때만 D1이 전송된다. |
| Enforcement / 실행 결과 생산자 | 실행 확인 구성요소 → ARSF | callback endpoint는 구현됨. **이 callback을 자동으로 보내는 구성요소는 아직 없다.** 계약: [`../docs/RESULT_CALLBACK_CONTRACT.md`](../docs/RESULT_CALLBACK_CONTRACT.md) |

---

## 2. 요청 흐름

```
Adapter ──POST /v1/runtime/evaluations──▶ ARSF        202 접수 (실행 허가 아님)
                                            │ RECEIVED → RESOLVING_PROFILE
ARSF ──Profile 공급 (모드별, 상대 서버 소유 API)──▶ Static Profile Server
     ├ 기본 resolve-1.0  : POST /v1/capability-profiles/resolve
     │                     (ARSF가 보유한 metadata 스냅샷의 tool마다 1회)
     └ 선택 catalogue-1.1: GET …/catalogues/active (P9) → GET …/catalogues/{catalogue_id} (P8)
     (어느 모드든 전체 검증 성공 시에만 진행, 로컬 정적 분류로 대신하지 않음)
                                            │ PROFILE_READY → EVALUATING
                         세션의 S(t)로 PRE 평가 → PEI 저장
                                            │ PEI_READY
호출자 ──GET …/{id}/pei, GET …/{id}/d1──▶ ARSF        PEI / D1 v1.1 본문 조회 (Bearer)
   └─(별도 실행) decision_submit ──POST /v1/decisions/evaluate──▶ Decision Engine (상대 서버 소유)
실행 확인 구성요소 ──POST …/{id}/result──▶ ARSF        S(t) → S(t+1), RESULT_RECORDED
```

- 상태: `RECEIVED → RESOLVING_PROFILE → PROFILE_READY → EVALUATING → PEI_READY →
  RESULT_RECORDED`, 실패 시 어느 단계에서든 `FAILED`(고정 오류 코드).
- `POST /v1/capability-profiles/resolve`와 Catalogue 조회(P9·P8)는 **Static Profile Server 소유**,
  `POST /v1/decisions/evaluate`는 **Decision Engine 소유** API다. ARSF 서버
  (`127.0.0.1:8200`)에는 없다.
- 같은 세션에서 결과 callback이 오기 전에 다음 PRE가 오면 `SESSION_BUSY`로 거부된다.
  callback이 적용된 뒤의 PRE는 같은 세션의 `S(t+1)`로 평가된다.
- Profile 공급 모드는 `ARSF_PROFILE_SUPPLY_MODE`로 고른다(4절). 1.1이 실패해도 1.0으로 자동 전환하지 않는다.
  - **기본 `resolve-1.0`:** ARSF가 보유한 metadata 스냅샷이 기준이다. 첫 PoC의 스냅샷은 `google_workspace`
    하나(123개 tool, `examples/metadata/`)이며, 스냅샷이 없는 MCP 서버는 접수 직후 `METADATA_UNAVAILABLE`로
    `FAILED`가 된다.
  - **선택 `catalogue-1.1`:** Static Profile Server의 ACTIVE Catalogue(P9)와 전체 Snapshot·Profile(P8)을 받아
    검증하며 로컬 metadata 파일에 묶이지 않는다. 그 MCP의 Catalogue가 없으면 `CATALOGUE_UNAVAILABLE`, 서버 장애는
    `PROFILE_SERVER_UNAVAILABLE`, 검증 불일치는 `CATALOGUE_BINDING_MISMATCH` 등 1.1 실패 코드로 `FAILED`가 된다(8.1절).
  - 두 모드 모두 검증된 Profile로 PRE 평가와 PEI/D1을 만든다. `origin: built_in`은 두 모드 모두
    `UNSUPPORTED_TOOL_ORIGIN`으로 접수 직후 `FAILED`가 된다.

---


### 2.1 정적 프로필 생성과 수신 검증의 책임

- SPS는 metadata를 분류해 Static Profile을 발행하고 저장한다. ARSF Runtime API는 공급 모드 1.0/1.1 모두 SPS의 HTTP 응답에서 프로필을 받는다.
- 권장 신규 연결 경로는 `ARSF_PROFILE_SUPPLY_MODE=catalogue-1.1`을 명시하는 방식이다. 현재 코드의 기본값은 여전히 `resolve-1.0`이며 이 문서 변경으로 바뀌지 않는다.
- 1.0의 로컬 JSON은 비교용 metadata Snapshot이지 로컬에서 발행한 Profile이 아니다. 1.1은 그 로컬 파일도 사용하지 않고 SPS의 Snapshot과 Profile을 함께 검증한다.
- `capability_supply`의 검증기는 운영 경로에도 필요하다. 해시·버전·식별자·전체 개수·만료를 검증하는 것은 정적 Capability를 새로 분류하는 작업이 아니다.
- 서버에서 검증한 Catalogue의 메모리 캐시는 같은 서버 발행 프로필의 재사용이다. 로컬 fixture나 분류 결과를 대체 공급원으로 사용하는 경로와 구분한다.
- **운영 Core는 로컬 분류를 하지 않는다(2026-10-29 분리 완료).** `evaluation.Evaluator`·`runtime.gateway.Gateway`는
  `profiles=`로 `runtime.profiles.ProfileSet`(공급 계층이 서버 응답을 검증해 만든 집합, 출처 `SPS_CATALOGUE_1_1` 또는
  `SPS_RESOLVE_1_0`)을 **반드시** 받는다. `None`·bare list·빈 집합·metadata와 1:1로 맞지 않는 집합은 `ProfilesRequired`로
  거부되며, 그 자리에서 `classify_tools()`를 부르는 폴백은 없다. `runtime/`, `runtime_api/`, `capability_supply/`는
  정적 분류기 `profiler.classifier`를 import하지 않는다(공용 identity·belief 처리는 `profiler.identity`·
  `profiler.profile_forms`·`profiler.models`로 분리). Runtime API의 저장소(`store.complete_profile_supply`)는
  ProfileSet만 받고 `LOCAL_DEV` 집합은 거부한다. HTTP 요청·Tool 인자·설정 파일로 프로필 본문·fixture 경로·로컬 모드를
  지정할 수 있는 옵션은 없다.
- **로컬 정적 분류는 명시적 개발 진입점에만 있다.** 서버 없이 Core를 돌리는 예제(`examples/run_evaluation.py`),
  중간보고(`arsf_middle_report`), 시험은 `evaluation_dev.local_evaluator(tools, server=...)`
  (내부적으로 `profiler.local_dev.classify_locally` → `ProfileSet(source=LOCAL_DEV)`)를 쓴다. 이름과
  `evaluator.gateway.classification_source == "LOCAL_DEV"`가 "이 프로필은 이 머신에서 분류됐다"를 드러낸다.
  `ProfileSet`은 코드 경계이지 암호학적 증명이 아니다. 서버 응답의 진위는 `capability_supply`의 검증 범위(해시·바인딩·개수·만료)까지만 보장된다.
- 운영 Evaluator의 기본 설정은 `profiler.loader.runtime_config()`로, 동적 관측이 읽는 taxonomy·schema·규칙 파일
  (`_defaults`, `data`, `resource`, `egress`, `annotation`)만 로딩한다. 정적 분류 전용 규칙 파일
  (`action.rules.json`, `side_effect.rules.json`, `derivation.json`)은 운영 경로에서 읽지 않는다. 공유 taxonomy·invariant·schema는 그대로 공유 자산이다.
- 옛 호출 방식에서의 이행: `Evaluator(tools, server=s)`(암묵적 로컬 분류) → 서버가 없는 개발·중간보고 코드는
  `local_evaluator(tools, server=s)`; 검증된 entries를 쥔 코드는 `Evaluator(tools, server=s,
  profiles=verified_profile_set(entries, source=SPS_CATALOGUE_1_1 | SPS_RESOLVE_1_0))`;
  `Evaluator(..., classified=entries)`는 더 이상 받지 않는다(TypeError). 변경 전/후 인터페이스와 이행 표:
  [`../docs/SPS_PROFILE_REQUIRED_INTERFACE_CHANGE.md`](../docs/SPS_PROFILE_REQUIRED_INTERFACE_CHANGE.md)

**실제 연결 확인 범위(2026-10-29):** Hermes v0.22.2의 설치된 Adapter에서 MCP 호출 한 건을 전송하고, 로컬 ARSF/SPS와 기존 AWS PostgreSQL을 통해 PEI/D1 및 D1 스키마 적합성을 확인했다. 계측상 로컬 분류·Legacy resolve는 0회이고 Evaluator 입력은 서버 core_result와 일치했다. 시험 조건은 `pre_intake`와 `tools.tool_search.enabled: "off"`이며 Tool 실행은 차단했다. DE 판단·결과 callback·연속 호출 loop는 이 확인 범위에 포함하지 않는다.


## 3. 로컬 실행 (Windows PowerShell)

Python 3.10 이상. 아래 명령은 저장소 폴더 `C:\guard\execution-evaluation` 기준이다.

**① 환경 준비와 의존성 설치 (처음 한 번)**

```powershell
cd C:\guard\execution-evaluation
python -m venv .venv                                  # python이 없으면 py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

`.venv/`는 `.gitignore`로 제외된다. `requirements.txt`에는 FastAPI·uvicorn·httpx·
jsonschema·pytest가 들어 있다.

**② 설정 파일 (선택)**

```powershell
Copy-Item config\runtime_api.example.json config\runtime_api.local.json
notepad config\runtime_api.local.json
```

```json
{ "host": "127.0.0.1", "port": 8200, "docs_enabled": true,
  "profile_server_url": "http://127.0.0.1:8000", "profile_timeout_seconds": 10 }
```

- `config/runtime_api.local.json`은 개발자별 파일이며 Git에서 제외된다(`.gitignore`).
  **토큰 등 비밀값을 넣지 않는다** — 허용 키는 위 다섯 개뿐이고 나머지는 시작 오류다.
- 서버는 실행 위치와 관계없이 이 프로젝트의 `config/runtime_api.local.json`을 찾는다.
  다른 파일은 `--config <경로>`로 지정한다.
- **파일이 없으면 기본값:** `127.0.0.1:8200`, Swagger 꺼짐, Profile Server 미설정.

**③ 설정 확인 → 시작 → 종료**

```powershell
cd C:\guard\execution-evaluation\core
..\.venv\Scripts\python.exe -B -m runtime_api --print-config   # 검증만, 서버는 띄우지 않음
..\.venv\Scripts\python.exe -B -m runtime_api                  # 시작
# 종료: 그 창에서 Ctrl+C
```

**설정 우선순위 (항목별):** 명령행 > 환경 변수 > JSON 파일 > 기본값. 빈 환경 변수는 없는 것으로 본다.

| 항목 | 명령행 | 환경 변수 | JSON 키 | 기본값 |
| --- | --- | --- | --- | --- |
| 주소 | `--host` | `ARSF_RUNTIME_HOST` | `host` | `127.0.0.1` |
| 포트 | `--port` | `ARSF_RUNTIME_PORT` | `port` | `8200` |
| 문서 화면 | `--docs` / `--no-docs` | `ARSF_API_DOCS` | `docs_enabled` | 꺼짐 |
| Static Profile Server | `--profile-server-url` | `ARSF_PROFILE_SERVER_URL` | `profile_server_url` | 없음 |
| 조회 시간 제한(초) | `--profile-timeout` | `ARSF_PROFILE_TIMEOUT_SECONDS` | `profile_timeout_seconds` | `10` |

잘못된 값(JSON 문법, 중복·모르는 키, 범위 밖 포트, 잘못된 URL·시간 제한, 같은 두 토큰)은
**포트를 열기 전에** 종료 코드 2로 거부되고, 메시지에는 항목 이름만 나온다(값은 출력 안 함).
설정 파일 밖의 기존 환경 변수(`ARSF_SUPPLY_MAX_JOBS`, `ARSF_CATALOGUE_TTL_SECONDS`,
`ARSF_CBASE_JSON`/`ARSF_CBASE_PATH`, `ARSF_MAX_SESSIONS`, `ARSF_MAX_SESSION_CALLS`)도 그대로 쓰인다.
내용 재등장 증거는 `ARSF_CONTENT_EVIDENCE`(환경 변수만, 기본 꺼짐)로 켠다 — 8.3절 참고.
Profile 공급 방식은 `ARSF_PROFILE_SUPPLY_MODE`(환경 변수만)로 고른다. 비우거나 `resolve-1.0`이면
기존 1.0 단건 resolve 경로(기본값, 실제 서버 검증 완료)이고, `catalogue-1.1`이면 Catalogue/Profile
Schema 1.1 소비 경로다(8.2.1절). 실제 Hermes → 로컬 ARSF → 로컬 SPS·기존 AWS DB → PEI/D1 단일 호출을 확인했다. ARSF/SPS의 AWS 배포 및 전체 실행 loop 완료를 뜻하지 않는다. 다른 값은 종료 코드 2.
`--print-config`의 `profile_supply.mode`에 표시된다. 1.1 실패 시 1.0으로 자동 전환하지 않는다.

**Static Profile Server 없이 vs 실제 PRE 평가**

| | 문서만 보기 | 실제 PRE 평가 |
| --- | --- | --- |
| 필요한 것 | 이 서버 (`docs_enabled: true`) | 이 서버 + 실행 중인 Static Profile Server(`profile-management/Static Capability Server`)와 그 DB |
| PRE 결과 | `202` 접수 후 `FAILED` — URL 미설정이면 `PROFILE_SUPPLY_UNCONFIGURED`, 주소는 있으나 서버가 꺼져 있으면 `PROFILE_SERVER_UNAVAILABLE` | `PROFILE_READY` → `PEI_READY` |
| `/readyz`의 `profile_supply` | `UNCONFIGURED` | `CONFIGURED`(주소 설정 여부일 뿐, 연결 가능 여부 아님) |

---

## 4. API 사용 안내 (ARSF가 실제 제공하는 7개 작업)

경로의 `{id}`는 접수 응답의 `evaluation_id`(예: `eval-…`)다. 예시는 모두 합성값이다.
전체 스키마·예시는 문서 화면(5절)의 Swagger와 `/openapi.json`을 본다.

| 호출 주체 | 작업 | 용도 | 토큰 | 주요 응답 |
| --- | --- | --- | --- | --- |
| Adapter | `POST /v1/runtime/evaluations` | PRE 요청 접수 | 없음 | `202` 접수 확인(본문 `status`는 그 시점 상태, `FAILED`일 수도 있음). `400` 형식 오류, `409 IDEMPOTENCY_CONFLICT`(같은 `session_id`+`call_id`, 다른 본문), `413` 256 KiB 초과, `503 STATE_STORE_UNAVAILABLE` |
| Adapter·운영 | `GET /v1/runtime/evaluations/{id}` | 상태·안전한 진단 | 없음 | `200` 상태(인수·PEI 없음), `404` |
| 운영·내부 검증 | `GET /v1/runtime/evaluations/{id}/pei` | PEI 원본 조회 | 읽기 토큰 | `200` PEI, `401`, `404`, `409 PEI_NOT_READY`(재시도), `409 EVALUATION_FAILED`, `503`(토큰 미설정) |
| Decision 전달 준비 | `GET /v1/runtime/evaluations/{id}/d1` | D1 v1.1 요청 본문 그 자체 | 읽기 토큰 | `200` `{request_id, policy_evaluation_input}`, `409 D1_CONTEXT_INCOMPLETE` 외 `/pei`와 같음 |
| 실행 확인 구성요소 | `POST /v1/runtime/evaluations/{id}/result` | 실행 결과 callback | 결과 토큰 | `200 RESULT_RECORDED`(같은 본문 재전송도 같은 응답), `400` 형식 오류, `409 IDENTITY_MISMATCH`/`PEI_NOT_READY`/`EVALUATION_FAILED`/`STATE_CONFLICT`, `401`, `404`, `413`, `503` |
| 운영 | `GET /healthz` | 프로세스 생존 | 없음 | `200 {"status":"UP"}` |
| 운영 | `GET /readyz` | 새 PRE를 지금 받을 수 있는지 | 없음 | `200 READY` / `503 NOT_READY`(저장소 포화) |

**PRE 요청 (최상위 6개 필드, 정확히 일치)**

```json
{
  "request_id": "req-example-1", "session_id": "sess-example-1", "call_id": "call-example-1",
  "tool": {"origin": "mcp", "mcp_server_id": "google_workspace", "tool_name": "search_gmail_messages"},
  "arguments": {"query": "SYNTHETIC"},
  "context": {"data_source": "SYNTHETIC"}
}
```

PowerShell 예 (복사해 그대로 실행 가능. 실행할 때마다 새 세션 ID를 만든다):

```powershell
$base = "http://127.0.0.1:8200/v1/runtime/evaluations"
$run  = Get-Date -Format "yyyyMMddHHmmss"
$body = @{
    request_id = "req-local-$run"; session_id = "sess-local-$run"; call_id = "call-1"
    tool       = @{ origin = "mcp"; mcp_server_id = "google_workspace"; tool_name = "search_gmail_messages" }
    arguments  = @{ query = "SYNTHETIC" }
    context    = @{ data_source = "SYNTHETIC" }
} | ConvertTo-Json -Depth 5 -Compress

$receipt = Invoke-RestMethod -Method Post -Uri $base -ContentType "application/json" -Body $body
$evalId  = $receipt.evaluation_id
$receipt                                         # status: 접수 시점 상태 (FAILED일 수도 있음)
Invoke-RestMethod "$base/$evalId"                # 상태 조회: PEI_READY / FAILED(failure.code) 등

# PEI_READY이고 읽기 토큰을 설정한 경우에만 (6절)
$read = @{ Authorization = "Bearer $env:ARSF_PEI_AUTH_TOKEN" }
Invoke-RestMethod "$base/$evalId/d1" -Headers $read

# 결과 callback (결과 토큰 설정 시). NOT_EXECUTED 예 — 결과에서 아무것도 학습하지 않는다
$write = @{ Authorization = "Bearer $env:ARSF_RESULT_AUTH_TOKEN" }
$cb = @{ request_id = "req-result-$run"; session_id = $receipt.session_id; call_id = $receipt.call_id
         execution = "NOT_EXECUTED"; result = $null } | ConvertTo-Json -Compress
Invoke-RestMethod -Method Post -Uri "$base/$evalId/result" -ContentType "application/json" -Headers $write -Body $cb
```

- 같은 `session_id`·`call_id`를 같은 본문으로 다시 보내면 새 평가가 아니라 처음의 `evaluation_id`가
  돌아온다(idempotent replay). 본문이 다르면 `409 IDEMPOTENCY_CONFLICT`.
- `Invoke-RestMethod`는 2xx가 아니면 예외를 던진다. 오류 본문은 PowerShell 7의
  `-SkipHttpErrorCheck`로 볼 수 있다.
- Static Profile Server가 없으면 상태 조회 결과가 `FAILED`(`PROFILE_SUPPLY_UNCONFIGURED` 등)이고,
  `/d1`은 `409`, callback은 `409 EVALUATION_FAILED`가 된다(3절 표).

**결과 callback (정확히 5개 필드)**

```json
{"request_id": "req-result-1", "session_id": "sess-example-1", "call_id": "call-example-1",
 "execution": "EXECUTED", "result": {"result": "Email sent! Message ID: message-example-1"}}
```

- `EXECUTED`: 실행 사실로 상태가 전진하고, `result`가 있으면 그 결과에서 보유 ID 등을
  읽는다. `result: null`이면 "실행됐으나 결과가 전달되지 않음"이며 빈 결과로 취급하지 않는다.
- `NOT_EXECUTED`, `EXECUTION_UNKNOWN`: **시도 기록만** trajectory에 남는다(상태 번호는
  진행). 결과에서 capability·보유 ID를 학습하지 않으며, 함께 보낸 `result`는 **읽지도 않는다.**
  응답의 `result_summary.state_advanced_as_executed_fact`는 `false`다.
- `session_id`·`call_id`는 PRE와 같아야 하고, 한 평가에 한 번만 적용된다. 생산자 계약과
  지원하는 결과 형식: [`../docs/RESULT_CALLBACK_CONTRACT.md`](../docs/RESULT_CALLBACK_CONTRACT.md).

**D1 → Decision Engine (선택, 명시적 실행)**

```powershell
cd C:\guard\execution-evaluation\core
$env:ARSF_PEI_AUTH_TOKEN = "<ARSF 읽기 토큰>"
$env:ARSF_DECISION_API_TOKEN = "<Decision 서비스 토큰, 다른 값>"
..\.venv\Scripts\python.exe -B -m decision_submit --evaluation-id <evaluation_id> --decision-url http://127.0.0.1:8002
```

`/d1` 응답 바이트를 그대로(재직렬화·필드 추가 없음) Decision Engine의 `POST /v1/decisions/evaluate`에
한 번 보내고, ACK의 네 ID(`request_id`, `evaluation_id`, `session_id`, `call_id`)가 제출한 D1과 같은지
검사한다. Decision의 `202 ACCEPTED`는 **접수 ACK**이며 Decision 결과나 실행 허가가 아니다
(Decision은 Enforcement로만 간다). Runtime API가 이 경로를 자동으로 호출하지는 않는다.

- 두 토큰은 따로 받으며 같으면 거부한다. 평문 http는 loopback 주소로만 보낸다
  (`--allow-insecure-http`로 명시 해제). 연결 2초·읽기 5초 기본 시간 제한, 자동 재시도 없음.
- 결과는 `ACCEPTED`, `AUTH_REJECTED`(401), `INPUT_REJECTED`(400/422), `CONFLICT`(409),
  `TOO_LARGE`(413), `SERVICE_UNAVAILABLE`(503·계약 밖 응답), `DECISION_TIMEOUT`(504),
  `TRANSPORT_TIMEOUT`, `CONNECTION_FAILED`, `INVALID_ACK`, `CORRELATION_MISMATCH`로 구분된다.
  종료 코드: 0 접수, 1 Decision 쪽 거부·장애, 2 `/d1`을 읽지 못함(아무것도 보내지 않음), 64 설정 오류.
- 재전송이 필요하면 같은 `evaluation_id`의 같은 바이트를 다시 보낸다(Decision 서버가 같은 ACK를 돌려준다).

---

## 5. 문서 화면

문서를 켠 경우(`docs_enabled`, `ARSF_API_DOCS=1`, `--docs`)에만 열린다. 끄면 아래 경로가 모두 404다.

| URL | 내용 |
| --- | --- |
| `http://127.0.0.1:8200/docs` | **목차** (Swagger 아님) |
| `/docs/Adapter` | Swagger: PRE 접수, 상태 조회 |
| `/docs/SPServer` | **읽기 전용 통합 안내.** ARSF가 호출하는 Static Profile Server API 설명이며 ARSF가 제공하는 Swagger API가 아니다 |
| `/docs/DE` | Swagger: `/d1` + Decision Engine 전달 경계 설명 |
| `/docs/Enforcement` | Swagger: 결과 callback |
| `/docs/Internal` | Swagger: `/pei`, `/healthz`, `/readyz` |
| `/openapi.json` | 전체 OpenAPI(7개 작업, 그대로 유지) |

- 문서를 나눈 것은 **접근 제한이 아니다.** 각 API의 인증은 바뀌지 않았다.
- Swagger 화면의 JS·CSS는 CDN(`cdn.jsdelivr.net`)에서 받는다. 인터넷이 막히면 Swagger 페이지가
  빈 화면이 된다(목차와 `/docs/SPServer`는 외부 자산 없이 보인다). 이때는 `/openapi.json`이나
  `/docs/<페이지>/openapi.json`을 받아 다른 도구로 연다.
- `http://127.0.0.1:8200/`(루트)는 화면이 없어 **404가 정상**이다. 문서는 `/docs`다.

---

## 6. 인증과 실행 제한

| 환경 변수 | 용도 | 미설정 시 |
| --- | --- | --- |
| `ARSF_PEI_AUTH_TOKEN` | `/pei`, `/d1` 읽기 | 두 endpoint가 `503`(꺼짐) |
| `ARSF_RESULT_AUTH_TOKEN` | `/result` 쓰기 | `/result`가 `503`(꺼짐) |

- 두 토큰은 **용도가 다르고 값도 달라야 한다**(같으면 서버가 시작하지 않는다). 요청 헤더는
  `Authorization: Bearer <토큰>`. 토큰은 ID 조회보다 먼저 확인되므로 틀린 토큰으로는 평가
  존재 여부도 알 수 없다.
- **토큰이 없는 작업:** PRE 접수, 상태 조회, `/healthz`, `/readyz`, (켜져 있으면) 문서 화면.
- 이 Bearer 토큰은 **개발용 가드**다. 운영 인증(mTLS 등)과 TLS는 없다.
- 기본 `127.0.0.1`(loopback). `0.0.0.0`·LAN 주소도 설정할 수 있지만 경고가 출력되며, 같은
  네트워크에서 토큰 없는 작업에 누구나 접근할 수 있게 된다.
- 저장은 프로세스 **메모리**, **단일 worker**, **재시작 시 모든 평가·세션 소실**. 상한: 평가 10,000건
  · 저장 본문 256 MiB · 세션 1,000개 · 세션당 호출 1,000개 · 동시 profile 조회 작업 4개.

---

## 7. 확인과 문제 해결

```powershell
Invoke-RestMethod http://127.0.0.1:8200/healthz     # status: UP
Invoke-RestMethod http://127.0.0.1:8200/readyz      # status: READY, dependencies 확인
Start-Process http://127.0.0.1:8200/docs            # 문서를 켰을 때 목차
```

| 증상 | 의미 |
| --- | --- |
| `runtime_api: configuration error: …`, 종료 코드 2 | 설정 값 오류. 메시지의 항목 이름을 고친다. 포트는 열리지 않았다 |
| `/` 가 404 | 정상. 루트 화면은 없다. `/docs` 사용 |
| `/docs` 가 404 | 문서가 꺼져 있다(`docs_enabled`/`--docs`) |
| Swagger 화면이 비어 있음 | CDN 차단. `/openapi.json` 사용 |
| PRE 후 `FAILED PROFILE_SUPPLY_UNCONFIGURED` | `profile_server_url` 미설정 |
| PRE 후 `FAILED PROFILE_SERVER_UNAVAILABLE` | Profile Server가 꺼짐·응답 없음·5xx (새 요청으로 재시도 가능) |
| `PROFILE_BINDING_MISMATCH` / `PROFILE_INTEGRITY_MISMATCH` / `PROFILE_RESPONSE_INVALID` | Profile 응답의 형식 또는 식별자·해시 바인딩이 유효하지 않음. 1.0은 ARSF가 보유한 metadata 스냅샷, 1.1은 서버의 P9·P8 Snapshot 및 Profile 간 일치가 검증 기준 |
| `/pei`·`/d1`·`/result` 가 503 | 해당 토큰 환경 변수가 없다 |
| `409 PEI_NOT_READY` | 아직 평가 중. 잠시 후 다시 조회 |
| `FAILED SESSION_BUSY` | 같은 세션의 이전 호출 결과 callback이 아직 없다 |
| `CATALOGUE_UNAVAILABLE` / `CATALOGUE_BINDING_MISMATCH` (1.1 모드) | ACTIVE Catalogue가 없거나 ACTIVE·P8·Snapshot이 서로 맞지 않음 |
| `FAILED SESSION_CATALOGUE_CHANGED` (1.1 모드) | 세션이 만들어진 뒤 ACTIVE Catalogue가 바뀜. 새 세션으로 시작 |

기능 변경 시 별도 검증 환경에서 PRE 접수, 프로필 거부 경로, PEI/D1 계약, 결과 callback과 다음 PRE의 회귀를 확인한다. 시험 자산과 실행 산출물은 서버 실행에 필요하지 않다.

---

## 8. 상세 동작 (P0~P3, D1)

루트 README에 있던 단계별 구현 기록 중 서버 사용자가 알아야 할 내용을 현재 코드 기준으로 모았다.

### 8.1 상태 전이와 실패 코드

```
RECEIVED → RESOLVING_PROFILE → PROFILE_READY → EVALUATING → PEI_READY → RESULT_RECORDED
                   (어느 단계에서든)  → FAILED (고정 코드, retryable 여부 포함)
```

| 단계 | `FAILED` 코드 |
| --- | --- |
| 접수 직후 | `UNSUPPORTED_TOOL_ORIGIN`(built_in, 두 모드), `METADATA_UNAVAILABLE`(1.0 모드: ARSF가 스냅샷을 보유하지 않은 MCP), `TOOL_NOT_IN_METADATA`(1.0 모드: 보유 스냅샷에 없는 tool — Profile Server 조회 0회), `PROFILE_SUPPLY_UNCONFIGURED`, `SUPPLY_OVERLOADED`(동시 공급 작업 한도, retryable) |
| profile 공급 | `PROFILE_SERVER_UNAVAILABLE`(장애·시간 초과·5xx, retryable), `PROFILE_RESPONSE_INVALID`, `PROFILE_BINDING_MISMATCH`, `PROFILE_INTEGRITY_MISMATCH`, `PROFILE_EXPIRED`, `PROFILE_CATALOGUE_INCOMPLETE`, `PROFILE_SUPPLY_ERROR` |
| PRE 평가 | `PROFILE_EXPIRED`(평가 직전 재확인, retryable), `SESSION_BUSY`(retryable), `SESSION_CAPACITY`(retryable), `SESSION_CONTEXT_MISMATCH`, `SESSION_CATALOGUE_CHANGED`(1.1), `SESSION_TRAJECTORY_LIMIT`, `EVALUATION_ERROR` |
| profile 공급 (1.1 모드 추가) | `CATALOGUE_UNAVAILABLE`, `CATALOGUE_BINDING_MISMATCH`. 1.1에서 `TOOL_NOT_IN_METADATA`는 검증된 서버 Snapshot 기준이며 조회 후 판정 |

- `retryable`은 "**새** 요청이면 성공할 수 있다"는 뜻이다. 같은 `(session_id, call_id)`의 같은
  본문 재전송은 처음 기록(FAILED 포함)을 그대로 돌려주며 다시 처리하지 않는다.
- `PEI_READY`의 유일한 다음 상태는 `RESULT_RECORDED`다. 어떤 상태도 실행 허가가 아니다.

### 8.2 Static Profile 공급 (P1)

아래는 기본 `resolve-1.0` 모드의 동작이다. `catalogue-1.1` 모드에서 달라지는 점은 8.2.1에 있다.

- 새로 생성된 MCP 기록마다 공급 작업을 **한 번** 시작한다. 보유한 metadata 스냅샷의 모든 tool을
  Static Profile Server에 하나씩 조회하고(재시도 없음), 스키마 바인딩·전체 metadata 해시·
  `profile_id`/`profile_version`/`profile_digest` 재계산·만료를 검증한다. **완전한 catalogue가
  검증될 때만** `PROFILE_READY`이며, 로컬 정적 분류로 대신하거나 일부만 쓰지 않는다.
- 동시 공급 작업은 `ARSF_SUPPLY_MAX_JOBS`(기본 4)개. 넘치면 기다리지 않고 `SUPPLY_OVERLOADED`.
- 검증된 catalogue는 `(서버 주소, mcp_server_id, metadata_hash)` 키로 최대 8개까지 공유 캐시된다.
  유효기간은 `ARSF_CATALOGUE_TTL_SECONDS`(기본 300초)와 프로필의 가장 이른 `expires_at` 중
  빠른 쪽. `0`이면 재사용하지 않는다. NaN·무한대는 시작 시 거부된다.
- Profile Server가 보낸 **원본** `profile_id`/`profile_version`/`profile_digest`를 보관해 `/pei`의
  `profile_ref`와 D1의 `static_profile_ref`로 그대로 돌려준다.
- 요청·응답 형식과 검증 항목의 자세한 표는 서버를 켜고 `/docs/SPServer`에서 본다.

#### 8.2.1 Catalogue / Profile Schema 1.1 모드 (`ARSF_PROFILE_SUPPLY_MODE=catalogue-1.1`)

- 새 평가마다 `GET /v1/capability-profiles/catalogues/active?tool_origin=MCP&mcp_server_id=…`로
  `catalogue_id`를 고정하고, 그 id로만 `GET …/catalogues/{catalogue_id}`(P8)를 조회한다.
- 정규화 Snapshot의 `metadata_hash`, 모든 Profile의 `tool_schema_hash`·`profile_id`·`profile_version`·
  `profile_digest`·바인딩·만료를 ARSF가 다시 계산·검증한다. 하나라도 틀리면 Catalogue 전체를 거부한다.
- Evaluator 입력은 **검증된 `snapshot.tools`**이다. 저장소의 로컬 metadata JSON은 쓰지 않는다.
- 검증된 Catalogue는 `catalogue_id` 단위로 캐시한다(`ARSF_CATALOGUE_TTL_SECONDS`). ACTIVE 조회는 캐시하지 않는다.
- 세션은 처음 만든 `catalogue_id`에 묶인다. ACTIVE가 바뀐 뒤 같은 세션의 호출은
  `SESSION_CATALOGUE_CHANGED`로 거부되고(재생성·혼합 없음), 새 세션이 새 Catalogue로 시작한다.
- `/pei`의 `profile_ref`에 `catalogue_id`·`snapshot_id`·`profile_schema_version`이 추가된다(1.1만). D1은 그대로다.
- 서버 계약: P9는 평면 응답이고, Catalogue 헤더는 `classifier_name`·`classifier_version`, Profile은 `classifier{name,version}`을 쓴다(정확 비교).
- 1.1 전용 실패 코드: `CATALOGUE_UNAVAILABLE`(P9 428·P8 404/410/409), `CATALOGUE_BINDING_MISMATCH`
  (ACTIVE·P8·Snapshot 불일치, 재계산 `metadata_hash` 불일치, 같은 id의 내용 변경).
- 서명이 없는 상태의 Digest 일치는 내부 일관성일 뿐 발행 주체 인증이 아니다. 서명된 Profile은 거부한다.
- 자세한 계약·가정·미해결 사항: [`../docs/CATALOGUE_V11_CONSUMER.md`](../docs/CATALOGUE_V11_CONSUMER.md)

### 8.3 PRE 평가와 세션 (P2)

- `PROFILE_READY` 기록은 검증된 catalogue(`runtime.profiles.ProfileSet`)로 `Evaluator(..., profiles=...)`를 만들어
  `evaluate_call()`을 실행하고, `policy_evaluation_input`을 **변형 없이** 저장한다
  (`PEI_READY`). 로컬 `classify_tools()`는 호출되지 않으며, 호출할 코드 경로 자체가 없다(2.1절).
- 세션마다 `S(t)`를 가진 Evaluator 하나, 미해결 호출 하나. 결과 callback 전의 같은 세션 다음 호출은
  `SESSION_BUSY`. callback 뒤의 호출은 같은 Evaluator의 `S(t+1)`로 평가된다. MCP 서버·metadata
  해시·프로필 버전 집합·`data_source` 주장이 세션과 다르면 `SESSION_CONTEXT_MISMATCH`.
- 상한: 세션 `ARSF_MAX_SESSIONS`(기본 1000, 초과 `SESSION_CAPACITY`), 세션당 호출
  `ARSF_MAX_SESSION_CALLS`(기본 1000, 초과 `SESSION_TRAJECTORY_LIMIT`). 세션은 만료·영속되지 않는다.
- C_base(권한 경계)는 신뢰된 설정 `ARSF_CBASE_JSON` 또는 `ARSF_CBASE_PATH`에서만 받는다. 없으면
  "아무것도 제한하지 않음"을 명시한 경계를 쓰며, 제한이 있는 것처럼 표시하지 않는다.
- `context.data_source: "LIVE"`는 형식상 받지만 출처 인증이나 실행 증거로 쓰지 않는다.

**내용 재등장 증거 (`provenance.recurrences`, EV 요청 5, PROPOSED)**

- 켜기: 환경 변수 `ARSF_CONTENT_EVIDENCE`에 `1`/`true`/`yes`/`on`(대소문자 무관). 비어 있거나
  `0`/`false`/`no`/`off`면 꺼짐(기본). 그 밖의 값은 **포트를 열기 전에** 종료 코드 2로 거부하며 값은
  출력하지 않는다. `--print-config`의 `evaluation.content_evidence`가 `on`/`off`를 보여 준다.
  Core를 직접 쓸 때는 `Evaluator(..., content_evidence=True)`이며 기본은 `False`다.
- 무엇을 보나: 앞선 `EXECUTED` 결과에 있던 특징적인 토큰(숫자나 내부 대문자를 가진 8자 이상,
  `config/taxonomy/runtime.json content_evidence`)이 이번 호출의 인자 값에 **정확히** 다시 나오는지.
  PRE 시점 `S(t)`에서 한 번 계산하므로 이번 호출의 결과는 들어가지 않는다. 실행되지 않았거나 실행 여부가
  불명인 호출의 결과에서는 배우지 않고, 앞서 **실행된** 호출의 인자에 이미 있던 토큰은 증거로 치지 않는다.
- 값: 꺼짐 → `NO_EVIDENCE`/`null`(이유 포함). 켜졌고 일치 없음 → `OBSERVED`/`[]` — 이 채널이 못 찾았다는
  뜻일 뿐 복사가 없었다는 증명이 아니다. 일치 → `OBSERVED`와 행 배열
  `{parameter, role, routing, token_length, from_index, from_tool}`. `from_index`는 `state.trajectory[].index`.
  행은 (인자, 서로 다른 토큰)마다 하나이며 인자 → `from_index` → 토큰 길이 순이다.
- 공개하지 않는 것: 토큰 원문, 내부 비교용 keyed digest, 인자 길이(`argument_length`), 세션 키.
  키는 세션(trajectory)마다 OS 난수로 새로 만들고 저장·직렬화하지 않으므로 세션끼리 비교되지 않는다.
  digest는 Core 내부에만 있다(`RuntimeState`의 비교 표, 흡수된 결과의 `content_digests`,
  `evaluate_call()` 반환값의 `provenance.recurrences` 행). Runtime API는 PEI만 저장하므로 이 값들이
  `/pei`·`/d1`·상태·callback 응답·로그로 나가지 않는다.
- 한계: 같은 문자열을 우연히 따로 만든 경우도 일치로 나오고, 말을 바꿔 옮긴 내용은 잡지 못한다.
  ARSF는 이 증거로 판정하지 않으며 불변식(R2)에도 넣지 않는다.

### 8.4 결과 callback (P3)

- 실행 여부는 `execution`으로 **명시**해야 하며 `result`로 추정하지 않는다. 한 평가에 정확히 한 번,
  세션 잠금 안에서 `absorb_result()`가 적용된다.
- 같은 본문 재전송은 같은 `200`을 돌려주고 상태를 다시 올리지 않는다. 다른 본문은
  `409 STATE_CONFLICT`, PRE 완료 전은 `409 PEI_NOT_READY`, 실패한 평가는 `409 EVALUATION_FAILED`,
  `session_id`·`call_id` 불일치는 `409 IDENTITY_MISMATCH`.
- 응답의 `result_summary.result_present`는 callback에 `result`가 있었다는 사실이고,
  `result_used_as_evidence`는 ARSF가 그것을 증거로 읽었는지다(`EXECUTED` + 비어 있지 않은 결과일 때만 true).
- `EXECUTED` + `result: null`은 "반환 여부를 알 수 없음"으로 읽는다(SEC-INV-04 R2 = UNKNOWN). 실제로
  빈 결과였다면 `""`를 보낸다.
- 식별자는 `Message ID:`·`Thread ID:` 같은 **라벨 텍스트**에서만 배운다. 맨 JSON `{"id": ...}`에서는
  배우지 않는다. 지원 형식(텍스트, `{"result": 텍스트}`, `get_gmail_thread_content`의 `content` 형식,
  MCP 텍스트 블록 목록)은 [결과 callback 계약](../docs/RESULT_CALLBACK_CONTRACT.md)을 본다.
- 본문은 PRE와 별도 계약(정확히 5필드)으로 원시 JSON 검증하며 256 KiB를 넘으면 `413`이다(잘라내지
  않음, 상태 변경 없음, `Content-Length`만 믿지 않고 수신 스트림에서 센다). 상한은 결과에서 배운 식별자가 세션에 남는 메모리를 기준으로 정했다.
- 응답·로그·저장소에는 결과 원문이 남지 않는다(중복 판정용 SHA-256 지문과 응답 본문만).

### 8.5 D1 v1.1 본문 (`/d1`)

`200` 본문은 Decision Engine에 그대로 보낼 수 있는 `{request_id, policy_evaluation_input}` 자체다.

| D1 위치 | 출처 |
| --- | --- |
| `request_id` | PRE 요청의 `request_id` |
| `evaluation_id`, `session_id`, `call_id`, `tool` | 평가 기록 |
| `static_profile_ref` | Profile Server가 보내고 ARSF가 검증한 원본 값 |
| `evidence_view` | 저장된 PEI `fields[]`를 영역별로 중첩한 것(필드 내용은 바이트 단위로 동일) |
| `trajectory_index` | PRE 시점 `call_index` |
| `authorization.boundary_id`·`boundary_version` | `null`(신뢰 설정이 아직 주지 않음) |
| `authorization.c_base`, `reach.authorization_result` | C_base가 신뢰 설정에서 왔을 때만 |
| `reach.c_current`·`would_add`·`c_projected`·`unknown_dimensions` | 선택된 후보의 PRE 시점 projected transition |
| `subject`, `integrity` | **생략**(Host 인증 subject 없음, digest 규칙 미합의) |

- 이 값들은 `PEI_READY` 때 보관되므로 callback 뒤에 다시 조회해도 바이트가 같다(`S(t+1)`로 다시 계산하지 않음).
- 미합의 사항: Evidence Contract는 `request_id`를 "요청마다 새 값"이라 하지만 ARSF는 PRE의
  `request_id`를 쓴다. `would_add`는 "이번 호출이 더하는 범위"(`would − current`)로 정의했다.

### 8.6 메모리

PEI(기록당 약 16 KB)는 `PEI_READY`·`RESULT_RECORDED` 기록에 계속 보관되며 저장 본문 예산
(256 MiB, 요청 본문만 계산)에 포함되지 않는다. 세션 Evaluator는 catalogue 사본과 trajectory 전체를
가지며 세션 수·호출 수 상한으로만 제한된다.

---

## 9. 코드 위치와 배포 제한

폴더별 책임은 0절에 있다. 아래 표는 Runtime API 경로를 따라 주요 코드 위치만 적는다.

| 경로 | 내용 |
| --- | --- |
| [`runtime_api/__main__.py`](runtime_api/__main__.py), [`settings.py`](runtime_api/settings.py) | 시작·설정 |
| [`runtime_api/app.py`](runtime_api/app.py), [`validation.py`](runtime_api/validation.py) | 라우트, 원시 JSON 검증 |
| [`runtime_api/store.py`](runtime_api/store.py) | 메모리 평가 저장소·상태 전이 |
| [`runtime_api/supply.py`](runtime_api/supply.py), [`capability_supply/`](capability_supply/) | Static Profile 조회·검증 |
| [`runtime_api/catalogue_supply.py`](runtime_api/catalogue_supply.py), [`capability_supply/catalogue_v11.py`](capability_supply/catalogue_v11.py) | Catalogue 1.1 모드(opt-in) 조회·검증 |
| [`runtime_api/engine.py`](runtime_api/engine.py) | PRE 평가, 세션, 결과 반영 |
| [`evaluation.py`](evaluation.py) | `Evaluator`: `evaluate_call()`(PRE), `absorb_result()`(결과 반영) |
| [`runtime/state.py`](runtime/state.py), [`runtime/session.py`](runtime/session.py) | `S(t)` 보관·증거 필드 조립, `S(t+1)` 반영 |
| [`runtime_api/d1.py`](runtime_api/d1.py) | D1 v1.1 본문 조립 |
| [`runtime/pei_d1.py`](runtime/pei_d1.py) | PEI `fields[]` → D1 `evidence_view` 변환 (`d1.py`가 사용) |
| [`runtime_api/openapi_docs.py`](runtime_api/openapi_docs.py), [`docs_views.py`](runtime_api/docs_views.py) | OpenAPI 설명, 문서 화면 |
| [`decision_submit/`](decision_submit/) | D1 → Decision HTTP 제출 검증 클라이언트 |
| [`../config/runtime_api.example.json`](../config/runtime_api.example.json) | 설정 예시 |

**배포 제한 (현재):** 이 서버는 **소스 폴더에서 `python -m`으로 실행하는 개발용**이다.

- 설치형 wheel: `pyproject.toml`의 패키지 목록에 `decision_submit`이 없고, `httpx`가 실행 의존성이
  아니다(테스트 extra에만 있음). `config/`·`examples/` 데이터가 패키지에 들어가지 않는데 코드는 소스
  폴더 기준 경로로 찾으므로, wheel 설치본에서는 Core 분류와 profile 공급이 동작하지 않고 기본 설정
  파일도 찾지 못한다(`--config`는 동작).
- AWS 등 운영 배포: 영속·공유 저장소, 운영 인증(mTLS 등)과 TLS, PRE 접수 인증, 다중 worker 지원이
  없다. Adapter의 PRE 접수 연동은 확인했지만, 최종 DE 판단·Enforcement 지시 전달·실행 결과 callback의 자동 연결은 아직 없다.
