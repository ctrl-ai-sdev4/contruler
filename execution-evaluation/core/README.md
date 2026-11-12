> **2026-11-12 후속 Core 통합:** 내장 Tool 공급·다중 출처 세션·서버 영수증을 Runtime DB에 연결했습니다. 이 문서의 이전 보류 사항과 구분하며, 최신 범위·저장 형식 2·적용 조건은 [Core 통합 기록](../../docs/CORE_MAIN_SYNC.md)을 확인하세요. Docker 재빌드·실제 Profile 변경은 아직 실행하지 않았습니다.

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
| [`capability_supply/`](capability_supply/) | Static Profile Server(SPS)가 만든 정적 프로필과 도구 Snapshot을 **받아 와서 사용 가능한지 수용**한다(기본 1.1 Catalogue P9·P8; 레거시 1.0 단건 resolve). 통신·형식·대응·완전성·만료만 확인하고, 해시·버전·digest·분류 내용은 **재계산하지 않는다**(SPS를 신뢰). | Runtime API의 프로필 공급(P1)이 사용한다. 수용에 실패하면 거부하며 로컬 분류로 대신하지 않는다. 프로필을 **만들지도, 재검증하지도 않는다**. |
| [`profiler/`](profiler/) | 실행 전 인자 관측([`runtime.py`](profiler/runtime.py))·실행 결과 읽기([`result.py`](profiler/result.py))·관계([`flow.py`](profiler/flow.py))·동적 Bel/Pl 결합([`classify.py`](profiler/classify.py)) 같은 **동적 계산** 모듈과, 개발·시험·중간보고 전용 **정적 분류기**([`classifier.py`](profiler/classifier.py), [`derivation.py`](profiler/derivation.py), [`local_dev.py`](profiler/local_dev.py))를 함께 담는다. | Runtime API 경로는 정적 분류기를 import하지 않고 SPS가 공급한 프로필과 Snapshot으로 동적 계산만 한다(격리 검증: [`../docs/DYNAMIC_ONLY_RESPONSIBILITY_SPLIT.md`](../docs/DYNAMIC_ONLY_RESPONSIBILITY_SPLIT.md)). 로컬 분류는 `evaluation_dev.local_evaluator`로만 돈다. [`verify.py`](profiler/verify.py)·[`impact.py`](profiler/impact.py)·[`scope_enricher.py`](profiler/scope_enricher.py)는 정적 전용이며 평가 경로가 import하지 않는다. |
| [`runtime/`](runtime/) | 세션 상태 `S(t)`를 보관하고 현재 Tool 입력과 `S(t)`로 증거 필드(PEI)를 조립한다. 실행 결과가 오면 `S(t+1)`로 갱신한다. | [`state.py`](runtime/state.py)가 `S(t)`와 증거 조립, [`session.py`](runtime/session.py)가 결과 반영을 맡는다(반영 범위는 표 아래). [`pei_d1.py`](runtime/pei_d1.py)는 PEI를 D1 형식으로 바꾸기만 한다. `Session.decide()`는 판정 경계라 예외를 낸다. |
| [`evidence/`](evidence/) | 모든 증거 값의 공통 형식(`Field`: 값·증거 상태·출처)을 정한다. | 관측·추론·가정·모름을 값과 함께 구분해 PEI에 싣는 데 쓴다. 이 폴더는 아무것도 판단하지 않는다. |
| [`invariant/`](invariant/) | 보안 불변식을 평가한다. 현재 정의된 것은 SEC-INV-04 하나다(나머지는 이름만 있다). | PRE마다 PEI의 `invariant.*`로 실린다. `VIOLATED`도 차단 결정이 아니라 증거다. 선언은 [`../config/policy/invariants.json`](../config/policy/invariants.json)에 있다. |
| [`reach/`](reach/) | 아직 호출하지 않은 Tool이 상태에 더할 범위(`c_current`, `c_projected`, `would_add`)와, 호출자가 준 허용 범위 `C_base` 대비 위치를 계산한다. | PRE마다 PEI의 `reach`로 실린다. 위험 점수나 판정이 아닌 서술이다. [`selection.py`](reach/selection.py)·[`visibility.py`](reach/visibility.py)는 현재 평가 경로가 import하지 않는다. |
| [`runtime_api/`](runtime_api/) | Adapter 같은 외부 구성요소가 부르는 **HTTP 경계**(개발 서버)다. PRE 접수(`202`), 프로필 공급, 세션별 평가, `/pei`·`/d1` 조회, `/result` callback을 제공한다. | 1~8절이 이 폴더의 사용법이다. `/control`(8.7절)을 제외한 어떤 응답도 Decision이나 실행 허가가 아니다. PD HTTP로는 아무것도 보내지 않으며, `ARSF_DECISION_SOURCE=pd-inprocess`·`pd-inprocess-enforce`이면 같은 프로세스에 적재한 PD 서비스를 함수로 호출한다(8.8·8.9절). 저장소는 메모리뿐이다. |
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
PRE      runtime_api(접수 202) → capability_supply(SPS 프로필·Snapshot 수신·수용) → evaluation.py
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
| Hermes Adapter | Adapter → ARSF | `pre_intake` 모드는 실제 Hermes Hook에서 PRE를 전송하고 202의 식별자와 evaluation_id를 보관한 뒤 항상 차단한다(실제 MCP 단일 호출의 PEI/D1 생성까지 확인). **`guard_control` 모드(2026-10-30)**는 같은 접수 뒤 `GET …/{id}/control`을 전체 deadline 안에서 조회해 READY + ALLOW/CONTINUE + ID 4개 일치일 때만 계속을 반환한다(8.7절). 기존 `policy` 모드는 여전히 HTTP 200 + 결정 응답만 받는다. |
| Static Profile Server | ARSF → SP Server | **ARSF 쪽 조회·검증 구현됨.** `profile_server_url`을 설정하면 실제 HTTP로 조회·검증한다. 1.0은 검증된 catalogue를 유효기간 동안 재사용하고, 1.1은 새 평가마다 ACTIVE(P9)를 조회한다(8.2절). |
| Decision Engine | D1 조회 → 검증용 클라이언트 → DE | Runtime API는 PD HTTP로 아무것도 보내지 않는다. [`decision_submit`](decision_submit/)을 **사람이 명시적으로 실행**할 때만 D1이 전송된다(ACK만 돌아옴). 통제 결과(8.7절)의 Decision은 `runtime_api/control.py`의 **Decision 공급자**에서 온다. 기본값은 미설정(모든 통제 결과 FAILED). **`ARSF_DECISION_SOURCE=pd-inprocess`(2026-10-30)**이면 `policy-decision/service.py`의 `DecisionService.decide_for_enforcement(d1)`를 같은 프로세스에서 호출한다(실제 OPA 평가, 8.8절). **`pd-inprocess-enforce`(2026-11-01)**이면 `DecisionService.decide_and_enforce(d1)`가 PD 안에서 EN까지 실행하고 EV는 EN을 다시 부르지 않는다(8.9절). |
| Enforcement (directive) | Contruler 내부: D1 → Decision 공급자 → `enforcement/ctrlai_enforcement.py` | 통제 결과 계산 시 **실제 Enforcement 모듈**(형제 폴더, `ARSF_ENFORCEMENT_PATH`로 위치 지정 가능)을 쓴다. `pd-inprocess-enforce`에서는 PD가 EN 공통 함수 `build_adapter_result`를 부르고 EV는 EN을 부르지 않는다. `pd-inprocess`에서는 EV가 PD 결과를 같은 공통 함수에 넘긴다(2026-11-03). 네 Decision 모두 EN 결과를 그대로 통제 응답 1.0의 `result`로 쓴다(8.10절). |
| Enforcement / 실행 결과 생산자 | 실행 확인 구성요소 → ARSF | callback endpoint는 구현됨. **이 callback을 자동으로 보내는 구성요소는 아직 없다.** 계약: [`../docs/RESULT_CALLBACK_CONTRACT.md`](../docs/RESULT_CALLBACK_CONTRACT.md) |

---

## 2. 요청 흐름

```
Adapter ──POST /v1/runtime/evaluations──▶ ARSF        202 접수 (실행 허가 아님)
                                            │ RECEIVED → RESOLVING_PROFILE
ARSF ──Profile 공급 (모드별, 상대 서버 소유 API)──▶ Static Profile Server
     ├ 기본 catalogue-1.1: GET …/catalogues/active (P9) → GET …/catalogues/{catalogue_id} (P8)
     │                     (SPS의 Snapshot + 전체 Profile을 그대로 수용; 정적 내용 재검증 없음)
     └ 레거시 resolve-1.0: POST /v1/capability-profiles/resolve (명시 선택 시에만; 로컬 metadata 스냅샷 필요)
     (어느 모드든 전체 수용 성공 시에만 진행, 로컬 정적 분류로 대신하지 않음)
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
- Profile 공급 모드는 `ARSF_PROFILE_SUPPLY_MODE`로 고른다(3절). 1.1이 실패해도 1.0으로 자동 전환하지 않는다.
  - **기본 `catalogue-1.1` (2026-10-30부터 기본값):** Static Profile Server의 ACTIVE Catalogue(P9)와 전체
    Snapshot·Profile(P8)을 받아 그대로 사용한다. 로컬 metadata 파일을 전혀 쓰지 않는다. 그 MCP의 Catalogue가 없으면
    `CATALOGUE_UNAVAILABLE`, 서버 장애는 `PROFILE_SERVER_UNAVAILABLE`, 요청과 응답의 대응 불일치는
    `CATALOGUE_BINDING_MISMATCH`/`PROFILE_BINDING_MISMATCH` 등으로 `FAILED`가 된다(8.1절).
  - **레거시 `resolve-1.0` (명시 선택 시에만):** ARSF가 보유한 metadata 스냅샷(`examples/metadata/`)이 기준이며
    스냅샷이 없는 MCP 서버는 `METADATA_UNAVAILABLE`로 `FAILED`가 된다. 운영 경로가 아니고 시작 시 경고를 남긴다(8.2.2절).
  - 두 모드 모두 SPS가 공급한 Profile로 PRE 평가와 PEI/D1을 만든다. `origin: built_in`은 두 모드 모두
    `UNSUPPORTED_TOOL_ORIGIN`으로 접수 직후 `FAILED`가 된다.

---


### 2.1 책임 분리: SPS는 정적 처리, ARSF는 동적 평가 (2026-10-30 확정)

| | Static Profile Server (SPS) | ARSF (이 저장소) |
| --- | --- | --- |
| Tool metadata 수집·정규화·관리 | **담당** | 하지 않음. SPS의 정규화 Snapshot(`snapshot.tools`)을 공급받아 그대로 읽는다 |
| Static Profile 생성(8축 분류) | **담당** | 하지 않음(운영 경로에 분류기 없음) |
| Static Profile의 정적 내용·metadata 정합성 검증(해시·버전·digest·분류기 버전) | **담당** | 하지 않음. 서버 발행 값은 출처 추적용으로 그대로 보존 |
| Profile 저장·버전·공급(P9/P8) | **담당** | 수신 측: 통신 오류·형식·요청↔응답 대응·누락/중복·지원 버전·만료·응답 크기만 확인 |
| 현재 호출 인자의 동적 관측·계산, `S(t)` 유지, callback 반영, 다음 호출 평가, PEI/D1 생성, 프로필 캐시 | 하지 않음 | **담당** |

- **신뢰 모델.** ARSF는 설정된 SPS(`profile_server_url`)의 응답을 신뢰한다. 서명·digest 검증은 하지 않으므로
  "ARSF가 응답 진위를 보장한다"는 뜻이 아니다. TLS 인증서 검증을 끄거나 Tool 인자로 다른 서버를 고르게 하지 않는다.
- **운영 Core 입력은 `runtime.supplied.SuppliedCatalogue` 하나.** `evaluation.Evaluator(catalogue, server=...)`와
  `runtime.gateway.Gateway`는 SPS가 공급한 **프로필(core_result) + 도구 Snapshot(`snapshot.tools`)**을 함께 담은
  `SuppliedCatalogue`(출처 `SPS_CATALOGUE_1_1`; 레거시 `SPS_RESOLVE_1_0`)를 **반드시** 받는다. `None`·bare list·빈 집합·
  프로필과 Snapshot이 1:1로 맞지 않는 집합·비유한 수치는 `CatalogueRequired`로 거부되며, 로컬 분류 폴백은 없다.
  `runtime/`, `runtime_api/`, `capability_supply/`는 `profiler.classifier`를 import하지 않고, 저장소의 `examples/`
  metadata·scenarios·`arsf_middle_report/`·정적 전용 규칙 파일(`action.rules`, `side_effect.rules`, `derivation`)을 읽지 않는다.
  Runtime API의 저장소(`store.complete_profile_supply`)는 `SuppliedCatalogue`만 받고 `LOCAL_DEV`는 거부한다. HTTP 요청·
  Tool 인자·설정 파일로 프로필 본문·fixture 경로·로컬 모드를 지정할 수 있는 옵션은 없다.
- **동적 관측이 Snapshot을 읽는 이유.** 인자 해석(어느 파라미터가 목적지인지, 값이 설정/열거형인지, 도구가 전송한다고 말하는지,
  corpus 전체가 공유하는 파라미터 억제)은 도구의 `description`·`inputSchema`(파라미터 설명·타입·enum)·`title`·`annotations`를
  읽는다(`title`은 호출별 관측에서 비워져 영향이 없고, `outputSchema`·`meta`·`_required_google_scopes`는 동적 경로가 읽지 않는다).
  이것은 현재 호출 인자의 **동적 의미 해석**이며 정적 분류가 아니다. 필요한 필드는 SPS P8의 `snapshot.tools`에
  전부 있으므로(실서버 응답과 Golden Fixture로 확인) 새 SPS 필드는 필요 없다. 필드별 필수·선택·누락 시 동작과 의존성 전수 조사: 
  [`../docs/DYNAMIC_ONLY_RESPONSIBILITY_SPLIT.md`](../docs/DYNAMIC_ONLY_RESPONSIBILITY_SPLIT.md).
- **프로필 캐시와 세션 상태의 구분.** 수용된 Catalogue는 공급 계층이 `catalogue_id` 단위로 캐시하고(TTL·`expires_at`·ACTIVE
  매 평가 조회·세션의 catalogue pin은 **프로필 사용 수명 정책**으로 그대로 유지), 세션은 그 사본 위에 `S(t)`를 Evaluator 안에
  유지한다. 동적 관측이 프로필을 고쳐 쓰거나 세션 상태를 프로필에 반영하는 경로는 없다.
- **출처 추적 값.** `/pei`의 `profile_ref`와 D1의 `static_profile_ref`(`profile_id`·`profile_version`·`profile_digest`,
  1.1에서는 `catalogue_id`·`snapshot_id`·`profile_schema_version`)와 `profile_supply.metadata_hash`는 SPS가 보낸 값
  그대로이며 ARSF가 재계산·대조하지 않는다. 값이 없으면 `PROFILE_RESPONSE_INVALID`로 거부하고 추측하지 않는다.
- **로컬 정적 분류는 명시적 개발 진입점에만 있다.** 서버 없이 Core를 돌리는 예제(`examples/run_evaluation.py`),
  중간보고(`arsf_middle_report`), 시험은 `evaluation_dev.local_evaluator(tools, server=...)`
  (내부적으로 `profiler.local_dev.classify_locally` → `SuppliedCatalogue(source=LOCAL_DEV)`)를 쓴다.
  `evaluator.gateway.classification_source == "LOCAL_DEV"`가 "이 프로필은 이 머신에서 분류됐다"를 드러낸다.
- 운영 Evaluator의 기본 설정은 `profiler.loader.runtime_config()`로, 동적 관측이 읽는 taxonomy·schema·규칙 파일
  (`_defaults`, `data`, `resource`, `egress`, `annotation`)만 로딩한다. 공유 taxonomy·invariant·schema는 그대로 공유 자산이다.
- 이행: `Evaluator(tools, profiles=ProfileSet)`(2026-10-29 형식) → `Evaluator(SuppliedCatalogue)`;
  `verified_profile_set` → `supplied_catalogue(entries, tools, source=...)`; `ProfilesRequired` → `CatalogueRequired`;
  `capability_supply.catalogue_v11.verify_*` → `accept_*`. 전/후 표: [`../docs/DYNAMIC_ONLY_RESPONSIBILITY_SPLIT.md`](../docs/DYNAMIC_ONLY_RESPONSIBILITY_SPLIT.md)
  (2026-10-29의 1차 변경 기록은 [`../docs/SPS_PROFILE_REQUIRED_INTERFACE_CHANGE.md`](../docs/SPS_PROFILE_REQUIRED_INTERFACE_CHANGE.md)).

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
Profile 공급 방식은 `ARSF_PROFILE_SUPPLY_MODE`(환경 변수만)로 고른다. **비우면 `catalogue-1.1`**(2026-10-30부터
기본값; 그 전 기본값은 `resolve-1.0`이었다 — 호환성 변경)이고, `resolve-1.0`을 명시하면 레거시 1.0 단건 resolve 경로다
(8.2.2절, 로컬 metadata 스냅샷 필요, 시작 시 경고 로그). 실제 Hermes → 로컬 ARSF → 로컬 SPS·기존 AWS DB → PEI/D1 단일 호출을
1.1로 확인했다. ARSF/SPS의 AWS 배포 및 전체 실행 loop 완료를 뜻하지 않는다. 다른 값은 종료 코드 2.
`--print-config`의 `profile_supply.mode`에 표시된다. 1.1 실패 시 1.0으로 자동 전환하지 않는다.

**Static Profile Server 없이 vs 실제 PRE 평가**

| | 문서만 보기 | 실제 PRE 평가 |
| --- | --- | --- |
| 필요한 것 | 이 서버 (`docs_enabled: true`) | 이 서버 + 실행 중인 Static Profile Server(`profile-management/Static Capability Server`)와 그 DB |
| PRE 결과 | `202` 접수 후 `FAILED` — URL 미설정이면 `PROFILE_SUPPLY_UNCONFIGURED`, 주소는 있으나 서버가 꺼져 있으면 `PROFILE_SERVER_UNAVAILABLE` | `PROFILE_READY` → `PEI_READY` |
| `/readyz`의 `profile_supply` | `UNCONFIGURED` | `CONFIGURED`(주소 설정 여부일 뿐, 연결 가능 여부 아님) |

---

## 4. API 사용 안내 (ARSF가 실제 제공하는 8개 작업)

경로의 `{id}`는 접수 응답의 `evaluation_id`(예: `eval-…`)다. 예시는 모두 합성값이다.
전체 스키마·예시는 문서 화면(5절)의 Swagger와 `/openapi.json`을 본다.

| 호출 주체 | 작업 | 용도 | 토큰 | 주요 응답 |
| --- | --- | --- | --- | --- |
| Adapter | `POST /v1/runtime/evaluations` | PRE 요청 접수 | 없음 | `202` 접수 확인(본문 `status`는 그 시점 상태, `FAILED`일 수도 있음). `400` 형식 오류, `409 IDEMPOTENCY_CONFLICT`(같은 `session_id`+`call_id`, 다른 본문), `413` 256 KiB 초과, `503 STATE_STORE_UNAVAILABLE` |
| Adapter·운영 | `GET /v1/runtime/evaluations/{id}` | 상태·안전한 진단 | 없음 | `200` 상태(인수·PEI 없음), `404` |
| Adapter (guard_control) | `GET /v1/runtime/evaluations/{id}/control` | **최종 통제 결과**(EN 정상 결과) | 통제 토큰 | `200` `{control_schema_version: "1.0", evaluation_id, control_status: PENDING\|READY\|FAILED, result, failure}`(2026-11-02, 이전 9키와 비호환), `401`, `404`, `503`(토큰 미설정). 8.7·8.10절 |
| 운영·내부 검증 | `GET /v1/runtime/evaluations/{id}/pei` | PEI 원본 조회 | 읽기 토큰 | `200` PEI, `401`, `404`, `409 PEI_NOT_READY`(재시도), `409 EVALUATION_FAILED`, `503`(토큰 미설정) |
| Decision 전달 준비 | `GET /v1/runtime/evaluations/{id}/d1` | D1 v1.1 요청 본문 그 자체 | 읽기 토큰 | `200` `{request_id, policy_evaluation_input}`, `409 D1_CONTEXT_INCOMPLETE` 외 `/pei`와 같음 |
| 실행 확인 구성요소 | `POST /v1/runtime/evaluations/{id}/result` | 실행 결과 callback | 결과 토큰 | `200 RESULT_RECORDED`(같은 본문 재전송도 같은 응답), `400` 형식 오류, `409 IDENTITY_MISMATCH`/`PEI_NOT_READY`/`EVALUATION_FAILED`/`STATE_CONFLICT`, `401`, `404`, `413`, `503` |
| 운영 | `GET /healthz` | 프로세스 생존 | 없음 | `200 {"status":"UP"}` |
| 운영 | `GET /readyz` | 새 PRE를 지금 받을 수 있는지 | 없음 | `200 READY` / `503 NOT_READY`(저장소 포화). `dependencies.profile_supply`·`decision_source`(`UNCONFIGURED`/`READY`/`NOT_READY`)·`session_registry`(`ENABLED`/`DISABLED`, 2026-11-05)는 진단값이며 준비 여부를 바꾸지 않는다 |

**PRE 요청 (최상위 6개 필드, 정확히 일치; `context`는 `data_source`와 `continuity` 두 키)**

```json
{
  "request_id": "req-example-1", "session_id": "sess-example-1", "call_id": "call-example-1",
  "tool": {"origin": "mcp", "mcp_server_id": "google_workspace", "tool_name": "search_gmail_messages"},
  "arguments": {"query": "SYNTHETIC"},
  "context": {"data_source": "SYNTHETIC", "continuity": {"session_start": true}}
}
```

`context.continuity`(2026-11-05, 재시작 보호)는 세션의 연속성 선언이다. 호출자가 아는 상태가 없는 세션의
첫 호출은 `{"session_start": true}`, 그 뒤의 호출은 그 세션 시작의 접수 응답에서 받은 세대로
`{"state_epoch": "<state_epoch>"}`. 접수 응답(202)은 기존 6개 키에 `state_epoch`(응답한 서버의 세대)를 더하고,
접수 시점에 이미 `FAILED`이면 `failure {code, retryable}`을 더한다. 선언이 서버가 들고 있는 상태와 모순되면
평가 전에 거부한다(8.3절). 선언이 없거나 모양이 다르면 `400 INVALID_REQUEST`.

PowerShell 예 (복사해 그대로 실행 가능. 실행할 때마다 새 세션 ID를 만든다):

```powershell
$base = "http://127.0.0.1:8200/v1/runtime/evaluations"
$run  = Get-Date -Format "yyyyMMddHHmmss"
$body = @{
    request_id = "req-local-$run"; session_id = "sess-local-$run"; call_id = "call-1"
    tool       = @{ origin = "mcp"; mcp_server_id = "google_workspace"; tool_name = "search_gmail_messages" }
    arguments  = @{ query = "SYNTHETIC" }
    context    = @{ data_source = "SYNTHETIC"; continuity = @{ session_start = $true } }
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
| `/openapi.json` | 전체 OpenAPI(8개 작업, 그대로 유지) |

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
| `ARSF_CONTROL_AUTH_TOKEN` | `/control` 읽기(Adapter) | `/control`이 `503`(꺼짐) |
| `ARSF_ENFORCEMENT_PATH` | 통제 결과 계산에 쓰는 Enforcement 모듈 파일 경로 | 형제 폴더 `../enforcement/ctrlai_enforcement.py`; 없으면 통제 결과 FAILED(`ENFORCEMENT_UNAVAILABLE`) |
| `ARSF_DECISION_SOURCE` | 통제 결과의 Decision 공급자: `unconfigured` \| `pd-inprocess`(PD 결과 → EV가 EN 호출, 8.8절) \| `pd-inprocess-enforce`(PD `decide_and_enforce` → EN은 PD 안에서, 8.9절) | `unconfigured` — 모든 통제 결과 FAILED(`DECISION_SOURCE_UNCONFIGURED`). 그 밖의 값(`synthetic` 포함)은 시작 오류. 모드 사이 자동 전환 없음 |
| `ARSF_PD_ROOT` | `pd-inprocess`가 적재할 Policy Decision 폴더 | 형제 폴더 `../policy-decision`(저장소 배치 기준, 개인 경로 기본값 없음). `service.py`·`engine.py`가 없으면 시작 오류 |
| `DECISION_*` (PD 소유) | `DECISION_OPA_BIN`, `DECISION_CORE_PATH`, `DECISION_ENTERPRISE_PATH`, `DECISION_OPA_TIMEOUT`, `DECISION_OPA_CONCURRENCY`, `DECISION_OPA_QUEUE_WAIT` — PD의 `Settings.from_env()`가 **프로세스 환경**에서 직접 읽는다 | PD 기본값(`opa`는 PATH에서, Core `data/core-0.1.0.json`, Enterprise 없음, OPA timeout 2 s, 동시 4, 대기 1 s). 이 서버가 값을 바꾸거나 채우지 않는다 |

- 세 토큰은 **용도가 다르고 값도 서로 달라야 한다**(같으면 서버가 시작하지 않는다). Adapter는 통제 토큰만 보유하며
  PEI 읽기·결과 쓰기 권한을 갖지 않는다. 요청 헤더는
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
| profile 공급 | `PROFILE_SERVER_UNAVAILABLE`(장애·시간 초과·5xx, retryable), `PROFILE_RESPONSE_INVALID`(형식·타입·지원 버전·비유한 수치·필수 출처 값 누락), `PROFILE_BINDING_MISMATCH`(요청한 origin/server/tool·catalogue/snapshot과의 대응 불일치), `PROFILE_EXPIRED`, `PROFILE_CATALOGUE_INCOMPLETE`, `PROFILE_SUPPLY_ERROR`. `PROFILE_INTEGRITY_MISMATCH`는 코드 목록에 남아 있으나 **1.1 모드에서는 더 이상 발생하지 않는다**(ARSF가 digest·버전을 재계산하지 않음; 레거시 1.0만 사용) |
| 접수 직후 (세션 연속성, 2026-11-05) | `SESSION_CONTINUITY_LOST`(이 서버가 들고 있지 않은 세대에 묶인 세션, 또는 영속 등록부에 있는 이전 세대의 세션, 또는 시작 선언 없이 온 알 수 없는 세션), `SESSION_CONTINUITY_REQUIRED`(서버가 상태를 들고 있는 세션에 `session_start` 선언), `SESSION_REGISTRY_UNAVAILABLE`(등록부 파일에 적지 못함, retryable). 공급·PEI·D1·Decision 없이 끝난다. 같은 판정을 평가 직전 세션 잠금 안에서 한 번 더 한다 |
| PRE 평가 | `PROFILE_EXPIRED`(평가 직전 재확인, retryable), `SESSION_BUSY`(retryable), `SESSION_CAPACITY`(retryable), `SESSION_CONTEXT_MISMATCH`, `SESSION_CATALOGUE_CHANGED`(1.1), `SESSION_TRAJECTORY_LIMIT`, `EVALUATION_ERROR` |
| profile 공급 (1.1 모드 추가) | `CATALOGUE_UNAVAILABLE`, `CATALOGUE_BINDING_MISMATCH`(P9가 고정한 catalogue_id/snapshot_id/source/개수와 P8 응답의 불일치, 같은 id의 내용 변경). 1.1에서 `TOOL_NOT_IN_METADATA`는 서버 Snapshot 기준이며 조회 후 판정 |

- `retryable`은 "**새** 요청이면 성공할 수 있다"는 뜻이다. 같은 `(session_id, call_id)`의 같은
  본문 재전송은 처음 기록(FAILED 포함)을 그대로 돌려주며 다시 처리하지 않는다.
- `PEI_READY`의 유일한 다음 상태는 `RESULT_RECORDED`다. 어떤 상태도 실행 허가가 아니다.

### 8.2 Static Profile 공급 (P1)

아래는 기본 `catalogue-1.1` 모드의 동작이다. 레거시 `resolve-1.0`은 8.2.2에 있다.

#### 8.2.1 Catalogue / Profile Schema 1.1 모드 (기본값)

- 새 평가마다 `GET /v1/capability-profiles/catalogues/active?tool_origin=MCP&mcp_server_id=…`(P9)로
  `catalogue_id`를 고정하고, 그 id로만 `GET …/catalogues/{catalogue_id}`(P8)를 조회한다.
- **수용 범위(ARSF가 확인하는 것):** 통신 오류·시간 초과·HTTP 상태·응답 크기 상한(64 MiB), JSON 형식(중복 키·NaN 거부),
  필수 필드·타입, `profile_schema_version == 1.1`·지원 snapshot schema, P9가 고정한 `catalogue_id`·`snapshot_id`·`source`·
  `tool_count`·`profile_count`와 P8 헤더의 대응, Snapshot의 `snapshot_id`·`source` 대응, 요청한 origin/server와의 대응,
  Snapshot 도구마다 프로필 하나(누락·중복·초과 거부), 각 프로필이 이 catalogue/snapshot과 자기 도구 identity를 가리키는지,
  `core_result`의 8축·필수 키·비유한 수치, `expires_at`(만료).
- **수용 범위 밖(SPS 책임, ARSF는 하지 않음):** `metadata_hash`·`snapshot_id`·`catalogue_version/id`·`tool_schema_hash`·
  `profile_id`·`profile_version`·`profile_digest`의 재계산, 분류기 버전 비교, `capability`와 `core_result`의 대조, 분류 결과의
  타당성 판단. 서명도 검증하지 않는다(`signature_status`는 출처 값으로 보존).
- Evaluator 입력은 **SPS가 공급한 `snapshot.tools`와 프로필**(`SuppliedCatalogue`)이다. 저장소의 로컬 metadata JSON은 쓰지 않는다.
- 수용된 Catalogue는 `catalogue_id` 단위로 캐시한다(`ARSF_CATALOGUE_TTL_SECONDS`, 가장 이른 `expires_at`을 넘지 않음). ACTIVE 조회는
  캐시하지 않는다. 같은 `catalogue_id`가 다른 snapshot/source/개수로 응답되면 `CATALOGUE_BINDING_MISMATCH`(catalogue pin 정책).
- 세션은 처음 만든 `catalogue_id`에 묶인다. ACTIVE가 바뀐 뒤 같은 세션의 호출은
  `SESSION_CATALOGUE_CHANGED`로 거부되고(재생성·혼합 없음), 새 세션이 새 Catalogue로 시작한다.
- `/pei`의 `profile_ref`(1.1: `catalogue_id`·`snapshot_id`·`profile_schema_version` 포함)와 D1의 `static_profile_ref`,
  `profile_supply.metadata_hash`는 서버가 보낸 값 그대로다. `profile_supply.accepted_at`은 이 평가의 공급 처리가 서버 Catalogue를
  사용 대상으로 받아들인 시각이다(새 P8 조회든 캐시 재사용이든 평가마다 새로 찍히며, 캐시 재사용은 `reused: true`). `verified_at`은
  같은 시각의 옛 이름(기존 HTTP 소비자 호환용)이지만 의미는 바뀌었다 — 2026-10-30 전의 "해시·digest 재계산 통과 시각"이 아니라 수용
  시각일 뿐이며, 정적 내용의 독립 검증 시각을 뜻하지 않는다.
- 자세한 계약·수용 규칙·미해결 사항: [`../docs/CATALOGUE_V11_CONSUMER.md`](../docs/CATALOGUE_V11_CONSUMER.md)

#### 8.2.2 레거시 `resolve-1.0` 모드 (`ARSF_PROFILE_SUPPLY_MODE=resolve-1.0` 명시 시에만)

- 보유한 metadata 스냅샷(`examples/metadata/`, `DEFAULT_METADATA_SNAPSHOTS`)의 모든 tool을
  Static Profile Server에 하나씩 조회하고(재시도 없음), 1.0 계약의 스키마 바인딩·전체 metadata 해시·
  `profile_id`/`profile_version`/`profile_digest` 재계산·만료를 확인한다. **완전한 catalogue일 때만**
  `PROFILE_READY`이며, 로컬 정적 분류로 대신하거나 일부만 쓰지 않는다.
- 이 모드는 로컬 metadata 파일과 1.0 계약의 해시 대조에 의존하므로 운영 경로가 아니다. 선택 시 시작 로그에 LEGACY 경고가
  남고, 자동으로 선택되는 일은 없다. 지원 종료 시에는 조용히 1.1로 바꾸지 않고 설정 오류로 안내할 예정이다(후속 결정).
- 동시 공급 작업은 `ARSF_SUPPLY_MAX_JOBS`(기본 4)개. 넘치면 기다리지 않고 `SUPPLY_OVERLOADED`.
- 검증된 catalogue는 `(서버 주소, mcp_server_id, metadata_hash)` 키로 최대 8개까지 공유 캐시된다.
  유효기간은 `ARSF_CATALOGUE_TTL_SECONDS`(기본 300초)와 프로필의 가장 이른 `expires_at` 중 빠른 쪽. `0`이면 재사용하지 않는다.
- Profile Server가 보낸 **원본** `profile_id`/`profile_version`/`profile_digest`를 보관해 `/pei`의
  `profile_ref`와 D1의 `static_profile_ref`로 그대로 돌려준다.

### 8.3 PRE 평가와 세션 (P2)

- `PROFILE_READY` 기록은 공급된 catalogue(`runtime.supplied.SuppliedCatalogue`: 프로필 + Snapshot)로
  `Evaluator(catalogue, server=...)`를 만들어 `evaluate_call()`을 실행하고, `policy_evaluation_input`을 **변형 없이** 저장한다
  (`PEI_READY`). 로컬 `classify_tools()`는 호출되지 않으며, 호출할 코드 경로 자체가 없다(2.1절).
- 세션마다 `S(t)`를 가진 Evaluator 하나, 미해결 호출 하나. 결과 callback 전의 같은 세션 다음 호출은
  `SESSION_BUSY`. callback 뒤의 호출은 같은 Evaluator의 `S(t+1)`로 평가된다. MCP 서버·metadata
  해시·프로필 버전 집합·`data_source` 주장이 세션과 다르면 `SESSION_CONTEXT_MISMATCH`.
- **다중 출처 세션(2026-11-12 제품 반영).** `ARSF_MULTI_SOURCE_SESSIONS=on`(허용 값 `on`/`off`, `1`/`0`,
  `true`/`false`, `yes`/`no`, 미설정 = off, 그 밖의 값은 시작 시 `ValueError`)이면 한 세션이 여러 출처(MCP 서버,
  Hermes 내장 agent)를 가진다. 출처마다 처음 받은 catalogue에 고정(`pins`)되고, `S(t)`(trajectory, 보유 ID,
  capability)는 세션에 하나다. 새 출처는 미해결 호출이 없을 때만 추가되고(`SESSION_BUSY` 순서 그대로), 이미 고정된
  출처의 ACTIVE가 바뀌면 그 출처 호출만 `SESSION_CATALOGUE_CHANGED`. 프로필 조회 키는 `(출처, Tool 이름)`이라
  서로 다른 서버의 같은 이름 Tool이 섞이지 않고, 관측·목적지·결과 읽기의 corpus suppression도 출처별이다.
  꺼져 있으면 이전 규칙(한 세션 한 서버)과 같다. 팀원 배포 설정은 `on`이다.
- **내장 Tool 공급.** `ARSF_BUILTIN_AGENT_ID=<agent id>`가 설정되고 PRE의 `tool.agent_id`가 같을 때만
  `tool_origin=HERMES_BUILTIN&agent_id=…`로 P9·P8 공급을 받는다. 미설정·불일치·미기재면 이전과 같이
  `UNSUPPORTED_TOOL_ORIGIN`(SPS 호출 없음). 내장 Tool D1의 tool 블록은 `{"origin":"built_in","mcp_server_id":null,…}`,
  MCP D1은 이전과 바이트까지 같다.
- 상한: 세션 `ARSF_MAX_SESSIONS`(기본 1000, 초과 `SESSION_CAPACITY`), 세션당 호출
  `ARSF_MAX_SESSION_CALLS`(기본 1000, 초과 `SESSION_TRAJECTORY_LIMIT`). 세션은 만료·퇴거·영속되지 않는다.
- **세션 연속성(2026-11-05, 재시작 보호).** 세션 상태는 프로세스 메모리뿐이므로, 재시작한 서버는 혼자서는
  "처음 보는 세션"과 "잊어버린 기존 세션"을 구별하지 못하고 후자를 S(0)으로 평가하게 된다. 그래서 (1) 서버는
  세션 저장소를 만들 때 무작위 세대 `state_epoch`(128비트; PID·시각 아님, 설정 불가)를 뽑아 모든 접수 응답에
  넣고, (2) 모든 PRE는 `context.continuity`로 `session_start` 또는 묶인 `state_epoch`를 선언하며, (3) 서버는
  세션 생성과 같은 잠금 안에서 선언을 대조한다: `session_start` + 세션 보유 → `SESSION_CONTINUITY_REQUIRED`;
  `session_start` + 미보유 → 생성(영속 등록부에 있으면 `SESSION_CONTINUITY_LOST`); `state_epoch` 일치 + 보유 →
  S(t) 계속; 그 밖(세대 불일치, 미보유 세션에 세대 선언) → `SESSION_CONTINUITY_LOST`. 거부된 평가는 PEI·D1·
  Decision 없이 FAILED로 끝나며 세션은 만들어지지도 바뀌지도 않는다. 복구가 아니라 거부다.
- **영속 세션 등록부** `ARSF_SESSION_REGISTRY_PATH=<파일>`: 세션을 만들 때마다 `sha256(session_id) <세대>`
  한 줄을 추가(fsync)하고 시작 때 전체를 읽는다. 서버와 호출자(Adapter)가 **둘 다** 재시작한 뒤 들어온 기존
  세션의 `session_start`를 거부하는 유일한 근거다. 미설정이면 `/readyz` `session_registry: DISABLED`, 시작 로그
  WARNING이며 그 경우는 보호되지 않는다. 세션 상태는 담지 않는다. 줄 모양이 틀리면 시작하지 않는다. 추가 전용
  (회전 없음), 전체를 메모리에 올린다.
- 이전 세대의 `evaluation_id`는 새 서버에 없으므로 control 읽기와 callback은 404다(세대별 `uuid4`, 충돌 없음).
  callback은 세션을 만들지 않는다. 단일 프로세스·단일 worker(`workers=1`)만 지원하며, worker가 여럿이면
  세대가 worker마다 달라 세션이 다른 worker에 닿을 때 거부된다(조용한 S(0)은 아니지만 지원 구성이 아니다).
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
가지며 세션 수·호출 수 상한으로만 제한된다. 통제 결과(8.7절)는 평가당 작은 레코드 하나로 같은 수명이다.
`pd-inprocess`이면 PD `DecisionService` 하나가 서버 수명 동안 메모리에 있다: 세션별 Decision 기록(최대 10,000
세션, 세션 안 기록 수 상한 없음), 재시도 캐시·결과 저장(각 최대 10,000건, 오래된 것부터 버림) — PD 코드의 상한이며
이 서버가 바꾸지 않는다. 통제 레코드의 `pd` 사본은 ID·decision·decision_id·reason·policy 정도이며 PD의 `detail`
(전체 Rule 결과)은 보관하지 않는다.

### 8.7 최종 통제 결과 (`/control`, 2026-10-30, `runtime_api/control.py`)

Guard loop 2단계에서 추가된 **Contruler 측 연결 계층**이다. 평가 상태·PEI·D1·`/result`는 바꾸지 않았고,
평가와 **별도의** 통제 레코드(`PENDING → READY | FAILED`)를 평가 옆에 둔다.

- **계산 시점·중복 방지.** `PEI_READY`(또는 `RESULT_RECORDED`) 평가에 대한 **첫 `/control` 읽기**가 평가별
  잠금 아래에서 D1 → Decision 공급자 → 실제 Enforcement 모듈을 **한 번** 실행해 보관하고, 동시·반복 읽기는 같은
  결과를 돌려준다(공급자 호출 1회). PEI/D1이 준비되기 전에는 `PENDING`이며 Decision을 요청하지 않는다. FAILED
  평가(`SESSION_BUSY` 등)는 `FAILED`(`failure.stage: evaluation`, 평가의 실패 코드)이며 ALLOW가 만들어지지 않는다.
  보장 범위는 **메모리·단일 프로세스**다(재시작 뒤에는 평가 자체가 404).
- **Decision 공급자.** `control.DecisionSource` 인터페이스(`decide(d1) -> DecisionResult 형태`). 시작 시
  `ARSF_DECISION_SOURCE`로 고른다(`control_from_environment`): 기본 `unconfigured`는 모든 결과가
  `FAILED/DECISION_SOURCE_UNCONFIGURED`다 — **기본 허용은 없다.** `pd-inprocess`는 실제 PD 서비스(8.8절).
  `SyntheticDecisionSource`는 테스트 코드에서만 생성할 수 있고 설정으로 선택할 수 없으며, 실제 공급자가 실패해도
  합성 공급자로 넘어가지 않는다. 공급자 응답의 `evaluation_id/session_id/call_id`가 평가와 다르면
  `DECISION_CORRELATION_MISMATCH`.
- **Enforcement.** 형제 폴더의 실제 모듈을 바이트코드를 남기지 않고 import해 EN 공통 함수
  `build_adapter_result(original_call, pd_response)`를 호출한다(2026-11-03, PD 508bc62와 같은 함수; Decision별
  builder는 EN이 고른다. 그 전에는 EV가 Decision별 EN 함수를 골랐다). ALLOW→CONTINUE, DENY→BLOCK,
  **ESCALATE→REQUEST_USER_DECISION + message, TRANSFORM→REQUEST_REVISION + transform**(DENY·BLOCK으로 바꾸지 않음),
  네 Decision 모두 `decision_id`·`evaluation_id` 포함.
  PD 오류(`decision: null` + `error`) → `FAILED`(PD 오류 코드), `request_id` 불일치·`decision_id` 누락 등 →
  `DECISION_LINK_ERROR`, 알 수 없는 Decision 문자열 → `ENFORCEMENT_RESULT_INVALID`,
  모듈 부재 → `ENFORCEMENT_UNAVAILABLE`, 다른 파일의 `ctrlai_enforcement`가 이미 적재됨 → `ENFORCEMENT_CONFLICT`(2026-11-01),
  예외 → `ENFORCEMENT_ERROR`.
- **응답.** 2026-11-02부터 `{control_schema_version: "1.0", evaluation_id, control_status, result, failure}`
  (8.10절, `Cache-Control: no-store`). 2026-10-30~11-01의 9키 본문은 더 이상 제공하지 않는다. 계속을 뜻하는 것은
  `READY` + `result`의 ALLOW/CONTINUE뿐이며, 소비자는 `tool_call` 세 ID와 `evaluation_id`가 자신의 PRE와 같을 때만
  믿어야 한다. 인증은 `ARSF_CONTROL_AUTH_TOKEN`(6절), 토큰 확인 뒤 404.
- **PEI/D1과의 차이.** PEI/D1은 증거(통제 읽기 전후로 바이트 동일), 통제 결과는 지시다. 지시는 실행 사실이 아니다:
  `/result` callback은 이 단계에 없으므로 허용된 호출도 **pending**으로 남고 같은 세션의 다음 PRE는 `SESSION_BUSY`다.
- **다음 단계에 필요한 계약.** PD 결과 공급 방식, Adapter의 실행 결과 callback 생산(차단 시 `NOT_EXECUTED`, 실행 시
  근거 수준), 세션별 다음 PRE 직렬화 — `C:\googleWorkSpace\guard_loop_stage1_contract_20261030\GUARD_LOOP_CONTRACT_DRAFT.md`.

### 8.8 실제 PD 연결 (`ARSF_DECISION_SOURCE=pd-inprocess`, 2026-10-30, `runtime_api/pd_inprocess.py`)

EV가 만든 D1을 **같은 프로세스의 실제 Policy Decision 서비스**(`policy-decision/service.py`
`DecisionService.decide_for_enforcement(d1)`, OPA 평가)에 넘기고, 돌아온 DecisionResult를 8.7절의 기존 Enforcement
경로로 넘긴다. PD·EN 코드는 수정하지 않았다. 정책 판단은 PD가 하며 EV 계산·이 연결 계층에는 정책이 없다.

**준비물.** OPA 실행 파일(PD 기준 1.21.x~1.22.0에서 확인; `opa check policy` 통과), PD 폴더(형제 폴더 또는
`ARSF_PD_ROOT`), Enforcement 모듈(8.7절). Policy는 PD의 Core 묶음 + (선택) Enterprise 설정(`DECISION_ENTERPRISE_PATH`).

```bash
# WSL/Linux 예 (execution-evaluation/core에서). 토큰은 6절, 설정 파일은 3절과 같다.
export ARSF_DECISION_SOURCE=pd-inprocess
export DECISION_OPA_BIN="$HOME/.local/opt/opa/v1.22.0/opa"          # PD 설정: 없으면 PATH의 opa
export DECISION_ENTERPRISE_PATH=../../policy-decision/data/enterprise.demo-1.json   # 선택 (시연용 프로필)
python3 -B -m runtime_api --print-config     # control.decision_source.status 가 READY 인지 확인
python3 -B -m runtime_api
```

```powershell
# Windows PowerShell 예
$env:ARSF_DECISION_SOURCE = "pd-inprocess"
$env:DECISION_OPA_BIN = "C:\tools\opa\opa.exe"       # 예시 경로
..\.venv\Scripts\python.exe -B -m runtime_api --print-config
```

**PD 코드 적재.** PD는 패키지가 아니고 모듈끼리 최상위 이름(`engine`, `opa_client`, `service`, `adapter`,
`audit`, `resolver`)으로 import한다. `sys.path`·작업 폴더를 바꾸지 않고, 이 여섯 이름만 PD 폴더에서 찾는
finder를 import 동안에만 `sys.meta_path` 앞에 두었다가 제거한다. 이미 다른 위치에서 같은 이름이 import돼 있으면
`PD_IMPORT_CONFLICT`로 시작을 거부하고 `sys.modules`를 지우거나 바꾸지 않는다. 적재 후 모든 모듈 파일이 PD 폴더
안인지 확인하며, 바이트코드는 쓰지 않는다. 그래서 `C:\guard`에서 시작해 `adapter`(Hermes Adapter 폴더)가
namespace로 보이는 경우에도 PD의 `adapter`가 적재된다. 여섯 이름은 프로세스 수명 동안 PD 모듈을 가리킨다(이
서버의 다른 모듈은 이 이름을 쓰지 않는다).

**서비스 수명.** 서버 인스턴스당 `DecisionService` **하나**(시작 시 생성, Policy 로드·OPA 점검)를 유지해 PD의
세션 Decision 기록과 같은 evaluation 재시도 캐시가 이어진다. 앱(테스트 포함)마다 별도 인스턴스다.

| 상황 | 결과 |
| --- | --- |
| PD 폴더 없음 / PD 이름 충돌 / PD import 실패 / `DECISION_*` 숫자 오류 / 서비스 생성 중 예외 | **시작 오류(exit 2)**: `PD_ROOT_INVALID`, `PD_IMPORT_CONFLICT`, `PD_IMPORT_FAILED`, `PD_SETTINGS_INVALID`, `PD_INIT_FAILED` |
| 시작 시 PD가 NOT_READY(OPA 실행 불가, Core/Enterprise 로드 실패, Policy 설정 선정 오류) | 서버는 시작하고 `/readyz` `decision_source: NOT_READY`, `--print-config`에 checks 표시. **모든 통제 결과 FAILED `DECISION_SOURCE_NOT_READY`**, PD 호출 0(초기화 실패) |
| 실행 중 PD 오류 결과(OPA 실패 `DECISION_SERVICE_UNAVAILABLE`, OPA 시간 초과 `DECISION_TIMEOUT`, 입력 거부 `INVALID_EVALUATION_INPUT` 등) | 통제 FAILED, `stage: decision`, **PD의 오류 코드·retryable 그대로**(평가 실패). DENY·ALLOW로 바꾸지 않는다 |
| PD가 예외를 던짐 / PD가 받은 D1을 변경 | FAILED `DECISION_ENGINE_ERROR` / `DECISION_INPUT_MUTATED` |
| ALLOW / DENY | READY + CONTINUE / BLOCK |
| ESCALATE / TRANSFORM | READY + EN 정상 결과(REQUEST_USER_DECISION + message / REQUEST_REVISION + transform, 8.10절). 승인·수정 워크플로는 없다. EN이 message·transform을 거부하면 FAILED `DECISION_LINK_ERROR` |

- **입력.** `/d1`과 같은 D1 본문을 복사해 그대로 넘긴다(`request_id`, `policy_evaluation_input`). ctx·정책 설정·승인을
  넣지 않는다(PD가 ctx를 직접 만든다: approvals/authorization `NOT_PROVIDED`). 호출 뒤 D1이 바뀌지 않았는지 확인한다.
- **ID.** Adapter PRE의 `request_id/session_id/call_id` → 202 `evaluation_id` → D1(같은 4개) → PD DecisionResult(같은
  4개 + `decision_id`) → EN `original_call`(request/session/call) → `/control`(4개). 불일치는 고치지 않고 FAILED.
  `decision_id`는 통제 레코드와 로그에 보존되고, 2026-11-02부터 `/control`의 `result.decision_id`로도 나간다(8.10절).
  EV D1에는 `integrity`가 없어
  PD의 `evaluation_digest`는 `null`이다.
- **로그.** 계산 시 `pd-inprocess: evaluation <id> -> <decision> decision_id=… policy=… reason=… rules=[…]` 한 줄
  (PEI 값·Tool 결과·토큰 없음). PD 자체 로거(`ctrlai.decision`)도 한 줄을 남긴다.
- **동시성·시간.** `/control` 계산은 threadpool에서 동기 실행되어 ASGI loop를 막지 않는다. 평가별 잠금 → PD 세션
  잠금 순서만 있고 PD는 되부르지 않으므로 교착이 없다(세션이 다르면 독립). PD 최악 소요 ≈
  `DECISION_OPA_QUEUE_WAIT`(1 s) + `DECISION_OPA_TIMEOUT`(2 s)이고 OPA 시간 초과 시 PD가 OPA 프로세스를 종료한다.
  통제 계산의 판정 시한은 5 s(`ControlCoordinator.decision_timeout`)이며, 이보다 늦게 온 Decision은 적용하지 않고
  `DECISION_TIMEOUT`(FAILED)으로 확정한다 — 호출 자체는 끝까지 기다리므로 스레드를 버리지 않고, 늦은 결과로 Tool을
  다시 실행하는 경로가 없다(PD 세션 기록에는 그 Decision이 남는다). PD 최악 소요가 5 s 이상이 되게 설정하면 시작 시
  경고한다. Adapter 쪽: 전체 deadline 10 s, 조회 socket timeout = min(`ctrlai_arsf_timeout_seconds`, 남은 시간) — PD
  최악 소요(약 3 s)보다 커야 첫 조회가 끊기지 않는다(끊겨도 재조회는 같은 결과를 받는다).
- **임시 파일.** PD는 시작 때 결합 Policy 데이터를 시스템 임시 폴더(`TMPDIR`)에 쓴다. 이 서버는 정상 종료(Ctrl+C·
  `--print-config` 뒤)와 프로세스 종료(atexit) 때 PD의 공개 `DecisionService.close()`를 한 번 불러 그 서비스의 파일만
  지우게 한다(2026-11-01 4단계부터; 이전에는 EV가 PD 내부 경로를 읽어 직접 지웠다). PD 폴더에는 아무것도 쓰지 않는다.
- **하지 않는 것.** 결과 callback 생산, 세션 직렬화·다음 PRE, 사용자 승인, TRANSFORM 재요청, 반복 루프. 허용된 호출도
  callback 전까지 pending이므로 같은 세션의 다음 PRE는 `SESSION_BUSY`다.

### 8.9 PD→EN 통합 공급 `pd-inprocess-enforce` (전환 1~4단계, 2026-11-01, `runtime_api/pd_enforce.py`)

PD의 `DecisionService.decide_and_enforce(d1)`(PD 안에서 EN까지 실행)를 쓰는 EV 쪽 경계다.
`ARSF_DECISION_SOURCE=pd-inprocess-enforce`로 서버를 시작하면 `/control`이 이 경로를 쓴다(3단계).
4단계에서 최신 PD(1bc012c)의 반환·예외·로딩·종료 계약에 맞췄다.
2026-11-03에 PD 508bc62(main 907ac36)의 EN 공통 함수 경로에 맞췄다: PD가 네 Decision 모두 EN
`build_adapter_result`로 보내고, EV는 ALLOW/DENY ID를 PD 결과에서 보충하던 임시 처리를 없앴다.
`pd-inprocess`(8.8절: PD DecisionResult → EV가 EN 공통 함수 호출)는 별도 모드로 남아 있다.
미설정은 여전히 모든 통제 FAILED다. 새 모드가 실패해도 다른 모드나 합성 공급자로 넘어가지 않는다.

```text
/control 첫 조회 → ControlCoordinator(평가별 잠금, 한 번만) → D1
  → PDEnforcementBoundary.enforce(D1 사본) → DecisionService.decide_and_enforce(D1)   (1회)
       PD 안: decide_for_enforcement() 1회 → enforce.py → EN build_adapter_result 1회
              (EN 안에서 Decision별 builder; EN 실행이 두 번인 것이 아님)
       반환 {pd_result, en_result}  |  실패 enforce.DecisionUnavailable / EN 예외
  → EnforcedResult(en_result, pd_result, requested, provenance; 모두 깊은 복사)
  → EN 수용 검사(check_en_result) → PD–EN 대응 검사(check_pd_correspondence)
  → 통제 레코드: en(EN 결과, 통제용) / pd(PD 결과 요약, 감사용)
  → 통제 응답 1.0의 `result` (8.10절; EV는 PD를 다시 부르지 않고 EN도 부르지 않음)
```

**시작·준비·종료**

- 시작 순서: `__main__._build` → `control_from_environment()` → 설정 확인 →
  `PDInProcessDecisionSource`(DecisionService **하나**, Policy 로드·OPA 점검) → `PDEnforcementBoundary`(아래 로딩)
  → HTTP 서비스 시작.
- 적재·설정 오류는 시작 오류(exit 2)다. 그때 이미 만든 PD 소스는 닫는다(PD 데이터 파일 0개).
- PD NOT_READY이면 서버는 시작하되 모든 통제가 FAILED `EV_DECISION_SOURCE_NOT_READY`다.
- `/readyz`의 `decision_source`는 PD 준비 **그리고** 검증한 `enforce`/EN이 그대로일 때만 `READY`다.
- `--print-config`는 모드·준비 상태·PD 루트·`enforce`/EN 파일을 보여 준다(로컬 출력, HTTP에는 없음).
- 종료: `PDInProcessDecisionSource.close()`가 PD의 **공개** `DecisionService.close()`를 한 번 부른다(아래 종료).

**반환 계약(PD 1bc012c)**

| 항목 | 내용 |
| --- | --- |
| 바깥 형식 | 정확히 `{"pd_result", "en_result"}`, 둘 다 객체. 다른 키, 누락, 예전 형식(EN 결과만 반환)은 FAILED `EV_PD_ENFORCE_RETURN_INVALID` |
| `en_result` | 통제에 쓰는 EN 결과. 그대로 보관(`ControlRecord.en.result`) |
| `pd_result` | 이번 호출의 PD DecisionResult. **감사용**이다. 다시 판단하지 않고, directive를 만들지 않고, PEI·D1·`/control`·상태 조회·OpenAPI 예시·Adapter에 넣지 않는다 |
| `requested` | EV가 D1에 넣은 ID(호출 문맥). 반환값이 아니다 |
| 반환 추적 ID | EN 결과에 있는 `decision_id`·`evaluation_id`만. PD 508bc62부터 네 Decision 모두 있다. 없으면 수용 검사에서 FAILED. PD 결과의 ID(`pd_ids`)는 따로 두고 EN 값을 채우는 데 쓰지 않는다 |
| 복사 | 경계에 들어올 때와 꺼낼 때 모두 깊은 복사. 반환 뒤 PD·EN이 원본을 바꿔도 EV 기록은 바뀌지 않는다 |

**ID 대응(`check_pd_correspondence`, 불일치는 고치지 않고 FAILED `EV_PD_RESULT_MISMATCH`)**

- PD 결과의 `request_id`·`evaluation_id`·`session_id`·`call_id` = 이 평가(PRE·202·D1)의 값
- PD 결과에 `decision_id`(텍스트)가 있고 `error`가 없음, PD `decision` = EN `decision`
- EN `tool_call`의 세 ID = PRE의 값(기존 `check_en_result`, 불일치는 `EV_EN_RESULT_INVALID`)
- EN `decision_id`·`evaluation_id`(네 Decision 모두, 필수) = PD 결과의 값
- 하지 않는 것: `(session_id, call_id)`로 최근 결과 조회, 이전 ALLOW 정보 사용, `decision_id` 생성,
  `evaluation_id`를 `decision_id`로 사용, 한쪽 값으로 다른 쪽 덮어쓰기, 공백 제거 등 값 재작성
- 2026-11-03부터 ALLOW/DENY도 EN이 ID를 준다. PD 결과의 ID로 EN 결과를 채우던 처리는 없앴다.

**PD 감사 기록(`ControlRecord.pd`)**

- 기존 `PD_RECORD_KEYS` 부분집합(ID 4개, decision, decision_id, evaluation_digest, reason, reason_code,
  policy_version, matched_rule_ids, policy, decided_at, error)을 깊은 복사로 둔다.
- 크기: JSON 16 KiB(`MAX_PD_RECORD_BYTES`) 초과면 최소 키(ID, decision, decision_id, reason_code,
  policy_version, error)만 남기고 `truncated: true`. 감사 크기는 통제 결과에 영향이 없다.
- 수명: 통제 레코드와 같다(평가 저장소의 메모리, 프로세스 종료 시 사라짐). **영속 Audit 저장소가 아니다.**
- `ControlRecord`는 `__slots__`이고 외부 출력은 `view()`(통제 응답 1.0)뿐이다. `pd`·`en`을 자동 직렬화하는 경로가 없다.
- 로그에는 ID·코드만 남긴다(`pd decision_id` 포함). PD 오류 메시지·정책 내용·D1은 로그에 쓰지 않는다.
- PD 실패 결과의 `error.message`(내부 예외 문자열일 수 있음)는 이 메모리 기록에만 있다.

**실패(`EnforcementBoundaryError`, 원래 예외는 `__cause__`)**

| 원인(실제 클래스 동일성으로 판별) | 내부 코드 | `/control` failure |
| --- | --- | --- |
| `enforce.DecisionUnavailable`(PD가 Decision을 못 만듦; **PDDecisionError보다 먼저** 판별) | `EV_PD_DECISION_UNAVAILABLE` | `code` = PD 원래 코드(없으면 `EV_PD_DECISION_UNAVAILABLE`), `retryable` = PD 값이 `true`일 때만 `true`, `stage: decision` |
| EN `PDDecisionError`(그 밖) | `EV_PD_DECISION_UNAVAILABLE` | 같은 EV 코드, `false`, `decision` |
| EN `DecisionLinkError` / `UnsupportedEnforcementDecision` | `EV_EN_LINK_ERROR` / `EV_EN_UNSUPPORTED_DECISION` | EV 코드, `false`, `enforcement` |
| import 실패 / 그 밖 예외 | `EV_PD_ENFORCE_IMPORT_ERROR` / `EV_PD_ENFORCE_ERROR` | EV 코드, `false`, `enforcement` |
| 준비 안 됨 / 닫힘 / D1 변경 | `EV_DECISION_SOURCE_NOT_READY` / `EV_DECISION_SOURCE_CLOSED` / `EV_DECISION_INPUT_MUTATED` | EV 코드, `false`, `decision` |
| `enforce`·EN 바인딩 변경(호출 전후) | `EV_PD_ENFORCE_CONFLICT` | EV 코드, `false`, `enforcement` |
| 바깥 형식 오류 / EN 수용 불합격 / PD–EN 불일치 | `EV_PD_ENFORCE_RETURN_INVALID` / `EV_EN_RESULT_INVALID` / `EV_PD_RESULT_MISMATCH` | EV 코드, `false`, `enforcement` |

- 판별은 검증한 모듈의 실제 클래스(`isinstance`)로 한다. 이름이 같은 다른 모듈·다른 클래스 객체는
  PD·EN 예외로 보지 않는다(`EV_PD_ENFORCE_ERROR`).
- DecisionUnavailable에서 보존하는 값: PD `code`, `retryable`(True / False / None 구분), `request_id`·`evaluation_id`·
  `decision_id`, 내부 `pd_result`, stage, 원래 예외. 내부 기록 `en.failure` =
  `{code, origin, pd_error_code, pd_retryable, pd_ids}`, `pd` = PD 실패 결과 요약.
- **retryable 매핑.** 외부 `failure.retryable`은 boolean이어야 한다. PD가 `true`면 `true`, `false`와 **미제공(None)**은
  모두 `false`(보수적)다. `false`가 "PD가 false라고 했다"는 뜻은 아니며, 어느 쪽인지는 내부 `pd_retryable`에 남는다.
- **코드.** PD가 코드를 주지 않으면 EV 코드(`EV_PD_DECISION_UNAVAILABLE`)를 쓰고 PD 코드라고 주장하지 않는다.
  PD의 `DECISION_TIMEOUT`(OPA 시간 초과)은 EV 자체의 판정 시한 초과와 외부 코드가 같다. 구분은 내부 기록
  (`en.failure.origin`·`pd_error_code`)으로 한다.
- 외부로 내보내지 않는 것: `error.message`, traceback, 파일 경로, 정책 내용. 실패를 DENY·ALLOW로 바꾸지 않는다.
- **retryable과 확정 결과(제한).** FAILED도 그 평가의 확정 통제 결과다. 같은 평가를 다시 조회하거나 같은 바이트 PRE를
  재전송해도 PD를 다시 부르지 않고 같은 FAILED를 돌려준다. `retryable: true`는 호출자가 새 평가로 다시 시도할 수 있다는
  뜻이다. 다만 callback이 없으면 같은 세션의 다음 PRE는 `SESSION_BUSY`다(후속 단계).
- 늦은 결과(5 s 초과)는 ALLOW라도 `DECISION_TIMEOUT` FAILED. 실패 뒤 이전 결과를 재사용하지 않는다.

**로딩(`pd_inprocess.load_pd_enforce`, 4단계 갱신)**

PD 1bc012c의 `enforce.py`는 `sys.path`를 바꾸지 않는다. EN을 **자기 파일 경로**(`EN_PATH = <PD>/../enforcement/
ctrlai_enforcement.py`)로 `importlib`을 써서 직접 적재하고, 이미 다른 파일의 `ctrlai_enforcement`가 있으면
`ImportError`로 거부한다. 그래서 EV는 EN을 미리 적재하지 않고 `sys.path`를 되돌리지도 않는다(3단계까지의 처리 제거).
EV가 계속 확인하는 것은 다음과 같다.

| 확인 | 실패 시 |
| --- | --- |
| PD 루트·`enforce.py`·EN 파일 존재 | `PD_ROOT_INVALID` / `PD_ENFORCE_MISSING` / `PD_EN_MISSING` |
| EV 설정 EN(`ARSF_ENFORCEMENT_PATH`) = PD가 쓸 EN(실제 경로 비교) | `PD_EN_PATH_MISMATCH`(설정 오류) |
| `sys.modules`의 `enforce`·`ctrlai_enforcement`가 다른 파일이 아님(지우거나 바꾸지 않음) | `PD_ENFORCE_CONFLICT` / `PD_EN_CONFLICT` |
| `enforce` import: PD finder만, 바이트코드 끔, finder는 성공·실패 모두 제거 | `PD_ENFORCE_IMPORT_FAILED` |
| `enforce.EN_PATH`·`enforce._en`이 그 EN 파일·모듈 | `PD_ENFORCE_CONTRACT_UNSUPPORTED`(예전 `enforce.py` 포함) |
| EN `build_adapter_result`가 기대한 EN 파일에 정의된 호출 가능한 함수, `enforce.decide_and_enforce`가 그 이름을 호출(PD 508bc62), `enforce`에 같은 이름이 있으면 EN의 **그 객체**, `PDDecisionError`, `DecisionUnavailable`(EN PDDecisionError 하위, `enforce` 모듈 정의). 예전 `build_allow_deny_result` 별칭·`BUILDERS`는 요구하지 않는다. Decision별 builder를 직접 고르는 예전 `enforce`는 거부한다 | `PD_ENFORCE_BINDING_MISMATCH` |
| `enforce.DecisionService` = PD `service.DecisionService`, `decide_and_enforce`·`close` 존재 | `PD_ENFORCE_BINDING_MISMATCH` / `PD_ENTRY_POINT_MISSING` |

- 호출 전후에 같은 객체인지 다시 본다. 달라졌으면 `EV_PD_ENFORCE_CONFLICT`이고 결과는 버린다.
- import 중 `sys.path`가 바뀌면 진단(`sys_path_changed_by_enforce_import`)과 경고에 남긴다. 되돌리지 않는다.
- 작업 폴더를 바꾸지 않고, PD·EN 폴더에 바이트코드를 쓰지 않으며, 모듈을 강제로 지우거나 교체하지 않는다.
- 역할 구분: PD 로더는 "EN을 어느 파일에서 가져오는가"를 정한다. EV 검사는 "그 결과가 EV가 설정한 EN이고
  PD가 그 EN 객체로 연결돼 있는가"를 시작 전에 확인한다.
- `pd-inprocess` 모드의 EN 적재(`control.load_enforcement`)는 그대로다.
- 진단: `core`에서 `python -B -m runtime_api.pd_enforce`(적재만, Decision 없음, 설정 오류 exit 2).

**종료(PD 공개 `close()`)**

- EV는 PD의 `_policy_path`를 읽지 않고 PD 파일을 직접 지우지 않는다. `PDInProcessDecisionSource.close()`는 닫힘 표시 뒤
  `DecisionService.close()`를 **한 번** 부른다. 두 번째 이후 호출과 atexit 훅은 아무것도 하지 않는다.
- PD `close()`는 그 서비스가 쓴 데이터 파일만 지운다. 다른 서비스 인스턴스의 파일은 남는다.
- 정상 종료(`serve` 뒤, `--print-config` 뒤), 시작 실패(경계 생성 실패), 프로세스 종료(atexit)에서 닫는다.
- 닫힌 뒤 통제 요청은 PD를 부르지 않고 FAILED `EV_DECISION_SOURCE_CLOSED`다.
- `close()`는 진행 중인 PD 호출을 기다리거나 중단하지 않는다. OPA가 데이터 파일을 읽기 전에 지워지면 그 평가는
  PD의 `DECISION_SERVICE_UNAVAILABLE`(retryable)로 실패한다. Policy 없이 Decision이 되지는 않는다.
- PD `close()`가 예외를 내면 예외 종류만 경고로 남기고 종료를 계속한다.

**응답(2026-11-02부터 통제 응답 1.0, 8.10절)**

- READY의 `result`는 EN 결과의 사본이다. 네 Decision 모두 EN의 5필드(ESCALATE·TRANSFORM은 6필드) 그대로다
  (2026-11-03, PD 508bc62). PD 결과에서 보충하는 값은 없다.
- 3·4단계의 호환 처리(ESCALATE·TRANSFORM → BLOCK + `…_WORKFLOW_NOT_SUPPORTED_YET`)는 없앴다.
- 승인 요청이나 수정 요청을 실제로 전달하는 기능은 없다. Adapter는 정상 결과로 받아 기록하고 원본을 실행하지 않는다.
- EN 원본 결과는 통제 레코드 `en.result`에, 외부로 나간 결과는 `ControlRecord.result`에 따로 보관한다.
- **EN 수용 검사(`check_en_result`).** 결과 타입 `EnforcedResult`, Decision별 정확한 키 집합(공통 5키, ESCALATE는
  `message`, TRANSFORM은 `transform` 추가; 예전 ALLOW/DENY 3키는 거부), Decision–directive 쌍, `tool_call` 세 ID,
  `evaluation_id`(문자열, 이 평가와 같음), `decision_id`(공백만이 아닌 문자열),
  `message`·`transform` 필수 구조, JSON 직렬화 가능 + 64 KiB 이하. 어긋나면 FAILED `EV_EN_RESULT_INVALID`(보정 없음).
- **동시성.** 기존 평가별 잠금·확정 결과 재사용·threadpool 경계 그대로다. 동시·반복 조회와 같은 바이트 재전송은
  `decide_and_enforce` 1회다.
- **분리 이유.** `DecisionSource.decide()`는 PD 결과를 약속하고 호출자가 EN을 돌린다. EN 결과를 같은 메서드로 돌려주면
  EN이 두 번 실행된다. 그래서 `PDEnforcementBoundary.enforce(d1)` → `EnforcedResult` / `EnforcementBoundaryError`를
  따로 쓴다. `DecisionSource`가 아니다.
- **지원하는 시작 방식.** `core`에서 `python -m runtime_api…`(기본 형제 폴더), 또는 `PYTHONPATH=<EV>/core`와
  `ARSF_PD_ROOT`·`ARSF_ENFORCEMENT_PATH`를 지정. PD·EN을 찾기 위한 `PYTHONPATH`·cwd는 필요 없다.
- **아직 하지 않은 것(후속 단계).** Adapter의 승인·수정 워크플로, 결과 callback 생산, PRE↔POST 연결, 세션 직렬화.
  (새 `/control` 응답 계약은 2026-11-02에 8.10절로 반영했다.)

### 8.10 통제 응답 1.0 (`control_schema_version` "1.0", 전환 5단계, 2026-11-02)

`/control` 본문을 EN의 정상 결과 4종을 그대로 전달하는 형식으로 바꿨다. **이전 9키 본문과 호환되지 않는다.**
서버와 Adapter `guard_control` 파서를 함께 바꿨다. 같은 경로이고, 버전 필드로 구분한다.

```json
{"control_schema_version": "1.0", "evaluation_id": "eval-…", "control_status": "READY",
 "result": {"tool_call": {"request_id": "req-…", "session_id": "sess-…", "call_id": "call-…"},
            "decision_id": "dec-…", "evaluation_id": "eval-…", "decision": "ALLOW", "directive": "CONTINUE"},
 "failure": null}
```

| `control_status` | `result` | `failure` |
| --- | --- | --- |
| PENDING | null | null |
| READY | 정상 결과(아래) | null |
| FAILED | null | `{code, retryable(boolean), stage: evaluation\|decision\|enforcement}` |

| decision | directive | 조건부 키 | 의미 |
| --- | --- | --- | --- |
| ALLOW | CONTINUE | 없음 | 원본 실행 경로를 계속 |
| DENY | BLOCK | 없음 | 원본 실행 금지 |
| ESCALATE | REQUEST_USER_DECISION | `message` | 원본을 지금 실행하지 않음. 사용자 판단 필요(승인 워크플로는 아직 없음) |
| TRANSFORM | REQUEST_REVISION | `transform` | 원본 실행 금지. 수정된 새 호출 필요(수정 워크플로는 아직 없음) |

- **키 정책.** 바깥 5키와 `result`의 최상위 키는 정확히 정해져 있다(공통 5키 + 조건부 1키, `message`와 `transform`은
  동시에 오지 않음). `tool_call`은 3키다. `message`·`transform` 안의 추가 필드는 EN과 같이 그대로 보존한다.
- **검증(`check_control_result`, EN 원본은 `check_en_result`).**
  - Decision–directive 쌍
  - `tool_call` = 이 PRE의 세 ID
  - `evaluation_id` = 이 평가 = 바깥 `evaluation_id`
  - `decision_id`는 공백이 아닌 문자열
  - message: `title`은 비어 있지 않은 문자열, `risks`·`unchecked`는 비어 있지 않은 문자열의 배열이며 둘 다 비면 거부
  - transform: `operation`은 TARGETS_REDUCE, `target` 키는 필수이고 문자열 또는 null, `max`는 0 이상 정수(소수부 없는
    유한 실수 허용, bool 거부), `current`는 없음·null·0 이상 정수, `instruction`은 비어 있지 않은 문자열
  - NaN·Infinity·직렬화 불가 값 거부
  - 어긋나면 FAILED(`EV_EN_RESULT_INVALID`, `EV_PD_RESULT_MISMATCH`, `EV_CONTROL_RESULT_INVALID`, pd-inprocess 모드는
    `ENFORCEMENT_RESULT_INVALID`·`DECISION_CORRELATION_MISMATCH`)이고 보정하지 않는다.
- **추적 ID(2026-11-03, PD 508bc62).** EN 공통 함수가 네 Decision 모두에 `decision_id`·`evaluation_id`를 준다.
  - EV는 EN 결과의 값을 그대로 쓰고, PD 결과의 값과 같은지만 확인한다. ALLOW/DENY ID를 같은 호출의 PD 결과에서
    보충하던 임시 처리(`supplemented_from_pd_result`)는 없앴다.
  - ID가 없거나, 빈 값·잘못된 타입이거나, PD 결과·이 평가와 다르면 FAILED다. 생성·이전 결과 조회·공백 제거 같은
    재작성은 하지 않는다. EN 원본(`ControlRecord.en.result`)은 바꾸지 않는다.
- **크기.** 본문(JSON, 응답과 같은 직렬화)이 16 KiB를 넘으면 FAILED `EV_CONTROL_RESULT_TOO_LARGE`다. 잘라서 보내지 않는다.
  16 KiB는 Adapter의 응답 읽기 상한과 같다. EN 원본은 64 KiB까지 내부 기록에 남는다.
- **두 모드 공통.**
  - `pd-inprocess-enforce`(8.9절)는 PD 안에서 만든 EN 결과를 쓴다.
  - `pd-inprocess`(8.8절)는 EV가 PD 결과를 EN 공통 함수 `build_adapter_result`에 넘긴다(2026-11-03, PD
    `enforce.py`와 같은 함수). Decision별 builder는 EN이 고르고, EV는 builder를 고르지 않는다.
  - `unconfigured`는 항상 FAILED다.
- **노출하지 않는 것.** PD 감사 정보(reason, reason_code, matched_rule_ids, policy, policy_version, decided_at, detail),
  PD 오류 메시지, `pd_result` 전체. `decision_id`·`evaluation_id`는 추적 ID이며 실행 권한 증명이 아니다.
- **버전 호환.**

  | 서버 | Adapter | 결과 |
  | --- | --- | --- |
  | 새(1.0) | 새 | 정상 |
  | 새(1.0) | 이전(9키 파서) | 키 불일치 → 모든 호출 차단(`structure`). 잘못된 허가 없음 |
  | 이전(9키) | 새 | 버전 없음 → 모든 호출 차단(`unsupported_version`) |
  | 알 수 없는 버전 | 새 | 차단(`unsupported_version`) |

  - 이전 형식 fallback은 넣지 않았다. 알려진 `/control` 클라이언트가 이 저장소의 Adapter `guard_control`뿐이기 때문이다.
  - 서버와 Adapter를 **함께 배포**한다. 되돌릴 때도 둘을 함께 되돌린다.
  - 외부 계약 변경은 OpenAPI 설명·스키마의 `control_schema_version`에 밝혀 두었다.
- **하지 않는 것(후속).** 사용자 승인 API·UI, 승인 뒤 보류 원본 재개, Agent에 수정 안내 전달·새 호출 연결,
  결과 callback 생산, 세션 직렬화·pending 해소. FAILED(`retryable: true` 포함)도 그 평가의 확정 결과이며 다시
  계산하지 않는다.


---

## 9. 코드 위치와 배포 제한

폴더별 책임은 0절에 있다. 아래 표는 Runtime API 경로를 따라 주요 코드 위치만 적는다.

| 경로 | 내용 |
| --- | --- |
| [`runtime_api/__main__.py`](runtime_api/__main__.py), [`settings.py`](runtime_api/settings.py) | 시작·설정 |
| [`runtime_api/app.py`](runtime_api/app.py), [`validation.py`](runtime_api/validation.py) | 라우트, 원시 JSON 검증 |
| [`runtime_api/store.py`](runtime_api/store.py) | 메모리 평가 저장소·상태 전이 |
| [`runtime_api/catalogue_supply.py`](runtime_api/catalogue_supply.py), [`capability_supply/catalogue_v11.py`](capability_supply/catalogue_v11.py) | Catalogue 1.1 모드(기본) 조회·수용 → `SuppliedCatalogue` |
| [`runtime/supplied.py`](runtime/supplied.py) | `SuppliedCatalogue`: 운영 Core의 유일한 정적 입력(프로필 + Snapshot + 출처 추적 값) |
| [`runtime_api/supply.py`](runtime_api/supply.py), [`capability_supply/`](capability_supply/) `client/validate/catalogue` | 레거시 resolve-1.0 조회·1.0 계약 검증(명시 선택 시에만) |
| [`runtime_api/engine.py`](runtime_api/engine.py) | PRE 평가, 세션, 결과 반영 |
| [`evaluation.py`](evaluation.py) | `Evaluator`: `evaluate_call()`(PRE), `absorb_result()`(결과 반영) |
| [`runtime/state.py`](runtime/state.py), [`runtime/session.py`](runtime/session.py) | `S(t)` 보관·증거 필드 조립, `S(t+1)` 반영 |
| [`runtime_api/d1.py`](runtime_api/d1.py) | D1 v1.1 본문 조립 |
| [`runtime_api/control.py`](runtime_api/control.py) | 통제 결과: D1 → Decision 공급자 → Enforcement (8.7절) |
| [`runtime_api/pd_inprocess.py`](runtime_api/pd_inprocess.py) | 실제 PD 공급자(`pd-inprocess`)와 PD 모듈 적재 (8.8절) |
| [`runtime_api/pd_enforce.py`](runtime_api/pd_enforce.py) | PD→EN 통합 호출 경계 `decide_and_enforce`, 로컬 점검 `python -B -m runtime_api.pd_enforce` (8.9절, `pd-inprocess-enforce` 모드) |
| [`runtime/pei_d1.py`](runtime/pei_d1.py) | PEI `fields[]` → D1 `evidence_view` 변환 (`d1.py`가 사용) |
| [`runtime_api/openapi_docs.py`](runtime_api/openapi_docs.py), [`docs_views.py`](runtime_api/docs_views.py) | OpenAPI 설명, 문서 화면 |
| [`decision_submit/`](decision_submit/) | D1 → Decision HTTP 제출 검증 클라이언트 |
| [`../config/runtime_api.example.json`](../config/runtime_api.example.json) | 설정 예시 |

**배포 제한 (현재):** 이 서버는 **소스 폴더에서 `python -m`으로 실행하는 개발용**이다.

- 설치형 wheel: `pyproject.toml`의 패키지 목록에 `decision_submit`이 없고, `httpx`가 실행 의존성이
  아니다(테스트 extra에만 있음). `config/` 데이터(taxonomy·동적 규칙·schema·invariants)가 패키지에 들어가지 않는데 코드는
  소스 폴더 기준 경로로 찾으므로, wheel 설치본에서는 동적 평가 설정을 찾지 못한다(`--config`는 동작). 운영(1.1) 경로는
  `examples/`·`arsf_middle_report/`·정적 전용 규칙 파일을 더 이상 필요로 하지 않는다(격리 사본 검증으로 확인).
- AWS 등 운영 배포: 영속·공유 저장소, 운영 인증(mTLS 등)과 TLS, PRE 접수 인증, 다중 worker 지원이
  없다. Adapter의 PRE 접수 연동은 확인했지만, 최종 DE 판단·Enforcement 지시 전달·실행 결과 callback의 자동 연결은 아직 없다.
