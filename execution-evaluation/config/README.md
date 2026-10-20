# config

코드가 "어떻게 동작할지" 결정하기 위해 **읽는** 것 전부. Python 안에
하드코딩된 동작은 없다 — 여기에 선언될 수 있는 것은 여기에 선언한다.

| | |
| --- | --- |
| `taxonomy/` | 어휘. 8개 Capability 축이 무엇을 뜻하는지, 어떤 값을 가지는지, 임계값, 채널별 신뢰도, 각 runtime slot의 용도. |
| `rules/` | 어떤 관측이 어떤 label을 어느 가중치로 지지하는지. Classifier는 자기 규칙을 하나도 들고 있지 않다. |
| `schema/` | Classifier 출력과 Runtime Event의 JSON Schema. |
| `policy/invariants.json` | Security Invariant **선언**. 이것은 정책 규칙이 아니라 평가 입력이다. `core/invariant/evaluator.py`가 이 경로로 읽는다. |
| `ordering.json` | 어떤 relation feature class가 어떤 것보다 상위여야 하는지. **feature class 단위로만** 선언하며 tool 이름으로는 선언하지 않는다 — 벤더의 tool 이름을 적어서 검증을 통과시킬 수 없도록. |
| `runtime_api.example.json` | Runtime API **시작 설정** 예시(host, port, Swagger 표시, Static Profile Server 주소·시간 초과). `runtime_api.local.json`으로 복사해 수정하며, 그 파일은 `.gitignore`로 제외된다. 토큰은 넣지 않는다 — 평가 동작과 무관한 서버 실행 설정이다. |

## 여기 없는 것

**`policy/policies.json`** 과 **`policy/_meta.json`** 은 이 저장소에 없다.
전자는 결정 규칙 집합이고 후자는 그 결정 계층의 어휘(ALLOW / HOLD / ASK /
BLOCK의 정의, BLOCK·ASK 게이트, 임계값)다. 둘 다 Policy 계층의 것이고,
이 저장소는 그 앞에서 멈춘다.

`core/` 안의 몇몇 docstring이 `policy/_meta.json`을 인용한다. 그 중 이
저장소의 평가 계층이 실제로 의존하는 계약은 세 가지이고, 내용은 다음과
같다.

- **absence_is_not_evidence** — "UNKNOWN, DEFERRED, NO_EVIDENCE, null은
  안전하다고도 위험하다고도 읽지 않는다. 시스템이 보지 못했다는 뜻이다."
- **reach_is_not_verdict** — "호출되지 않은 후보는 인자가 없으므로, 그
  평가는 상태에 대한 서술이며 어떤 판정도 담지 않는다."
- **data_source_marking** — 모든 기록은 데이터 출처를 밝힌다:
  `OBSERVED / SYNTHETIC / ASSERTED / INFERRED / DEFAULT`. SYNTHETIC
  데이터로부터는 어떤 정확도·탐지 주장도 하지 않는다.

`schema/capability_artifact.v2_1.schema.json`도 없다. 서명된 Capability
Artifact를 배포하는 Capability Service용이며, 평가 경로는 그것을 읽지
않는다.
