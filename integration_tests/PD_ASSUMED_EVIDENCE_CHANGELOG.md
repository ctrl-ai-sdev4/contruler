# PD ASSUMED Evidence 계약 정합성 변경 이력

## 기본 정보

- 작업 날짜: 2026-10-21 (Asia/Seoul).
- 브랜치: `test/guard-integration`.
- 기준 HEAD: `e763c438127f9fbc9358d41b7da347a655262914`.
- 목적: EV 원본 Evidence를 바꾸지 않고 일반 필드의 `state="ASSUMED"`를 PD D1 Schema에서 수용한다.
- 사용자 승인 범위: test 브랜치의 1차 통합 검증용 Schema·계약·테스트 수정 및 본 문서.
- main에는 반영하지 않았다. Commit/Push·브랜치 전환·Merge·PR 생성도 하지 않았다.
- 팀 공통 최종 계약으로 확정한 것이 아니며 Evidence Contract의 PROPOSED 상태를 유지한다.

## 수정 전 문제와 근거

앞선 별도 사전 조사에서는 설치된 Hermes terminal 소스를 실행/import하지 않고
Metadata를 추출해 실제 EV 로컬 분류와 합성 `terminal({"command":"pwd"})` PRE
평가를 수행했다. Static action은 EXECUTE/ASSERTED였고, side-effect의 fill state는
ASSUMED였다. EV `side_effect_namespace()`는 그 fill state를 필드에 보존했다.

관찰된 예에는 다음이 포함된다.

| Evidence | value | state | source |
|---|---|---|---|
| `side_effect.execution_effect` | `RUN_CODE` | `ASSUMED` | `ASSERTED` |
| `side_effect.reversibility` | `UNKNOWN` | `ASSUMED` | `ASSERTED` |
| `side_effect.execution_effect_candidates` | `["RUN_CODE"]` | `ASSUMED` | `ASSERTED` |
| `side_effect.reversibility_candidates` | `["UNKNOWN"]` | `ASSUMED` | `ASSERTED` |

여기서 `source="ASSERTED"`와 필드의 `state="ASSUMED"`는 서로 다른 속성이다.
source를 이유로 state를 ASSERTED로 승격하지 않는다.

기존 PD `$defs.state` enum에는 ASSUMED가 없어서 원본 D1의 side-effect 필드가
전체 Schema 검증에서 거부됐다. 다른 state로 변환하거나 Evidence를 삭제하면
원본 근거의 의미와 누락 여부가 바뀌므로 그런 방법은 사용하지 않았다.

이번 작업에서는 위 사전 조사 결과의 구조를 옮긴 회귀 Fixture를 사용했다.
terminal Metadata/Profile을 새로 준비하거나 실제 EV 평가 전체를 재실행하지 않았다.

## 실제 변경 파일과 이유

| 파일·위치 | 변경 전후 및 이유 |
|---|---|
| `policy-decision/docs/contract/pei-1.1.schema.json`, `$defs.state.enum` | 기존 6개 상태를 보존하고 ASSUMED 하나 추가. 일반 Evidence 필드 껍데기가 EV의 상태를 표현할 수 있도록 한다. |
| `policy-decision/docs/contract/Evidence_Contract_v1.1.md`, 갱신 이력·2.2절·4.4절 관련 문장 | 일반 상태 목록과 ASSUMED 의미를 보완. test 전용 승인, 비승격 원칙, 별도 항목 enum과의 차이, main 반영 전 협의 필요성을 기록한다. 기존의 “항목 내부에서만 사용” 문장을 현재 변경과 모순되지 않게 수정한다. |
| `policy-decision/tests/test_pei_v11_integration.py` | 기존 테스트를 유지하고 전체 Schema 검증·Evidence 보존·MCP/built-in·실제 OPA 등급 제한 회귀 사례 17개를 추가한다. |
| `integration_tests/PD_ASSUMED_EVIDENCE_CHANGELOG.md` | 변경 목적·정책 의미·실제 검증 범위·잔여 작업을 별도 기록한다. 신규 문서다. |

Schema의 의미상 변경이 `$defs.state.enum`에 ASSUMED 하나를 추가한 것뿐인지
HEAD 버전과 JSON 구조를 비교해 확인했다. Schema 버전·필수 필드·Tool Identity
규칙·다른 enum은 바꾸지 않았다.

`$defs.state`의 직접 참조는 `$defs.field.properties.state`다. 따라서 이를 사용하는
일반 Evidence 필드와 후보 필드에 수용 범위가 확장된다. 별도 enum을 가진
`subject.state`나 `returned_sensitivity[]` 내부 state는 이 참조를 사용하지 않으며
변경하지 않았다. 후자의 OBSERVED/ASSUMED/NO_EVIDENCE 수용 및 ASSERTED 거부는
전체 D1 검증 테스트에서도 확인했다.

## 유지된 정책 판단 의미

- ASSUMED는 추정·가정 기반 Evidence이며 확정된 실행 사실이 아니다.
- OBSERVED·ASSERTED·VERIFIED·CONFIGURED·INFERRED로 변환하지 않았다.
- Schema 수용은 ALLOW/DENY 또는 Tool 실행 성공을 보장하지 않는다.
- `policy-decision/policy/lib/evidence.rego`를 포함한 모든 정책 파일은 수정하지 않았다.
- 기존 `supports_deny()`·`capped()` 근거 등급 제한을 유지한다.
- 최종 Decision은 해당 요청의 다른 Evidence·Rule에도 달려 있다.
  “ASSUMED는 항상 ESCALATE”, “ASSUMED가 있으면 DENY는 불가능”이라고 일반화하지 않는다.

별도 합성 목적지 정책 회귀 사례는 기존 실제 `engine.decide()`와 로컬 OPA를 사용한다.
테스트용 목적지 deny 설정은 메모리 안에만 구성하며 저장소 정책 파일은 수정하지 않는다.

| 실제 확인한 사례 | AUTH-HB-050 결과 | 최종 Decision |
|---|---|---|
| 금지 목적지 Evidence가 ASSUMED | 원래 후보 DENY, `capped=true`, 후보 ESCALATE | ESCALATE |
| 비교용 별도 입력의 목적지 Evidence가 OBSERVED | 후보 DENY, cap 없음 | DENY |

이는 입력 등급을 각각 지정한 두 독립 합성 Fixture의 비교다. 실제 EV 결과를
OBSERVED로 바꾸거나, terminal에서 외부 전송이 관찰됐다고 주장하는 테스트가 아니다.
각 테스트는 Schema와 PD parser를 거쳐도 원래 Evidence 및 입력 본문이 바뀌지 않는지 확인한다.

## 실제 테스트 명령과 결과

기존 Python 가상환경(3.14.4, pytest 9.1.1, jsonschema 4.26.0)과 설치된 OPA 1.21.2를
사용했다. 패키지 설치·업데이트·환경 설정 파일 변경은 하지 않았다.
다음 명령의 작업 디렉터리는 `/home/yeong/projects/guard/policy-decision`이다.

```bash
env PATH="/home/yeong/.local/opt/ctrlai/opa/v1.21.2:$PATH" PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 /home/yeong/.venvs/ctrlai-pd-uv/bin/python -I -B -m pytest -p no:cacheprovider tests/test_pei_v11_integration.py tests/test_builtin_tool.py -v -rs
/home/yeong/.local/opt/ctrlai/opa/v1.21.2/opa test policy tests/policy --run 'test_050_.*|.*capped.*'
```

| 묶음 | PASS | FAIL | ERROR | SKIP |
|---|---:|---:|---:|---:|
| `test_pei_v11_integration.py` (기존 2 + 신규 17) | 19 | 0 | 0 | 0 |
| 기존 `test_builtin_tool.py` | 15 | 0 | 0 | 0 |
| 기존 OPA 목적지·capped 선택 테스트 | 13 | 0 | 0 | 0 |
| **합계** | **47** | **0** | **0** | **0** |

두 명령 모두 종료 코드 0이었다. 합계는 서로 다른 검증 묶음의 통과 수이며 E2E 수가 아니다.
`git --no-optional-locks diff --check`도 오류 없이 통과했다.

확인 범위:

- 기존 6개 일반 상태와 ASSUMED가 전체 D1 Schema를 통과한다.
- 미정의 state, 소문자 assumed, 빈 문자열, null은 Schema에서 거부된다.
- 관찰 구조를 옮긴 side-effect Fixture의 value/state/source/read가
  실제 EV public helper `evidence_view_of()`와 PD parser를 거치며 유지된다.
- 기존 MCP의 `to_d1()` 출력도 전체 Schema와 parser를 통과한다.
- built-in Fixture는 임의 MCP 서버 ID 없이 표현되고 PD 내부에서만 builtin으로 정규화된다.
- 별도 returned_sensitivity 항목 enum과 기존 built-in 정책 테스트가 유지된다.
- 기존 OPA 근거 등급 제한 회귀와 신규 ASSUMED 목적지 사례가 통과한다.

기존 저장된 Gmail EV JSON은 기존 테스트가 사용한다. 신규 terminal 형태 데이터는
실제 EV 출력에서 관찰한 일부 구조의 회귀 Fixture이며 전체 EV 재실행 결과가 아니다.
목적지 정책 사례도 합성 입력이다. 실제 OPA 계산은 수행했지만 Hermes·실제 Tool·
Profile Server·AWS·DB·외부 HTTP·OpenRouter 호출은 하지 않았다.
PD OPA client가 만드는 임시 정책 JSON의 생성·정리만 테스트 실행 범위에 포함됐다.

미실행: 전체 PD pytest/전체 Rego suite, Guard HTTP 통합, EV 전체 재평가,
EN 통합, 실제 Hermes 자연어 E2E, 실행 후 Runtime State Commit.

## 미해결 통합 사항

1. EV D1 serializer의 built-in 표현: D1Context는 여전히 MCP server ID를 요구한다.
2. EV `(None, "terminal")` Identity: 서버 미지정 카탈로그와 내장 Tool 정체성의 연결 의미를 합의해야 한다.
3. Adapter LIVE와 EV OBSERVED: enum과 관찰 의미가 다르며 자동 인증·자동 승격할 수 없다.
4. terminal Metadata/Profile·Boundary: 실제 설치 소스에 맞는 로컬 Fixture와 참조·출처를 정해야 한다.
5. 실제 terminal EV→PD/OPA→EN 단일 PRE 연결: 이번 작업에서 구현·재검증하지 않았다.
6. 실제 Hermes E2E 및 Handler 실행/차단: 미검증이다.
7. 실행 후 EV State Commit 및 연속·병렬 호출 상태 관리: 미구현이며 이번 범위 밖이다.

## 정식 연동 시 검토 사항

- EV·PD 담당자가 ASSUMED를 공통 계약에 정식 반영할지 별도 확인한다.
- main 반영 전 다른 Tool의 실제 EV 출력에서도 같은 불일치가 있는지 조사한다.
- Schema 전체 검증과 Runtime parser의 느슨한 구조·state 검증 범위를 구분한다.
- 현재 OPA에서 ASSUMED의 Rule별 의미와 독립 근거에 의한 Decision을 재검증한다.
- Evidence Contract의 PROPOSED 항목과 built-in 표현의 합의 상태를 별도로 검토한다.

## 기존 작업 보존과 최종 상태

기존 Adapter 파일 3개 및 `policy-decision/policy/lib/evidence.rego`는 작업 전후
SHA-256 일치를 확인했다. Adapter 소스·테스트·기존 변경 이력은 수정하지 않았다.
EV·EN·Profile Server·Guard Receiver·Hermes 설치본 및 설정도 변경하지 않았다.

브랜치와 HEAD를 유지하고 이번 PD 수정 3개 및 본 신규 문서를 미커밋 상태로 남긴다.
기존 승인된 Adapter 미커밋 변경도 그대로 남긴다.
