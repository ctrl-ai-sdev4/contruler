# 두 내장 Tool 연속 Guard PRE Bridge 구현 기록

## 기준과 변경 범위

- 작업일: 2026-10-21 (Asia/Seoul).
- 브랜치: `test/guard-integration`.
- HEAD: `e763c438127f9fbc9358d41b7da347a655262914`.
- 시작 시 기존 변경 23개 경로를 보존했다. Adapter/PD의 tracked diff와 기존 파일의 SHA-256을 작업 전후 비교했다.
- 신규 파일만 추가했다. 기존 단일 terminal Processor, Bridge, 테스트, Metadata Fixture를 수정하지 않았다.
- Adapter, Hermes 원본/설치 Plugin, Receiver, EV, PD, EN, Profile Server, Policy/Rule/Schema를 수정하지 않았다.
- 실제 Hermes Agent/LLM/Tool Handler, 대상 파일 내용 조회, 외부 API/DB, POST State Commit은 실행하지 않았다.

| 신규 파일 | 역할 |
|---|---|
| `two_tool_metadata.py` | 실제 설치 소스의 두 Tool Schema를 AST 데이터로 추출·변환하고 Metadata를 검증 |
| `hermes_two_tool_bridge.py` | 동일 Policy/DecisionService/Receiver에서 요청별 독립 PRE 평가 및 안전한 JSON 콘솔 이벤트 |
| `test_hermes_two_tool_bridge.py` | Metadata 3개, 실제 EV/PD/OPA/EN 및 HTTP 9개, 총 12개 |
| `TWO_TOOL_BRIDGE_CHANGELOG.md` | 본 기록 |

## 실제 연결 및 재사용

```text
기존 Adapter build_request()/serialize_request()
→ 기존 send_policy_request() (테스트 한정 timeout=30)
→ 기존 DevelopmentReceiver / running_receiver(processor=bridge)
→ TwoToolPreBridge: JSON snapshot, source/identity/Arguments Schema 검증
→ 실제 Evaluator.begin()/evaluate_call()
→ 실제 evidence_view_of() + built-in D1 외곽 구성
→ 전체 기존 pei-1.1.schema.json 검증
→ 같은 DecisionService.decide_for_enforcement()
→ 실제 OPA version/eval 및 기존 PD Rule/Resolver
→ 기존 build_allow_deny_result()
→ 실제 HTTP 200
→ 기존 Transport의 응답 형식 및 세 ID 검증
```

`temporary_guard_processor.load_components()`와 `terminal_metadata.extract_terminal_metadata()`를 재사용했다.
테스트에서는 기존 terminal HTTP 테스트의 exact-loopback/OPA-only 안전장치와 Receiver/Transport 관찰 helper를 재사용했다.
실제 계산 함수에 wraps spy를 사용했지만 Decision을 Mock으로 교체하지 않았다.
`absorb_result()`는 호출되면 테스트가 실패하도록 차단했다.

## Metadata와 신뢰 범위

실제 설치 소스:
- `/home/yeong/.hermes/hermes-agent/tools/terminal_tool.py`: `TERMINAL_SCHEMA`.
- 같은 tools 디렉터리의 `file_tools.py`: `READ_FILE_SCHEMA`.
- `file_operations_common.py`: `DEFAULT_READ_LIMIT=2000`.

name/description은 원본을 보존하고 parameters를 inputSchema로 매핑했다.
지원하는 AST 상수 표현만 읽으며 Hermes를 import하거나 eval/exec하지 않는다.
terminal 소스의 전경 timeout 상한 기본값 600과 설명문의 기본 timeout 180은 런타임 사용자 설정을 조회한 결과가 아니다.
read_file의 limit 기본값은 2000이며 path 필수, offset/limit 선택이다.
동적 OCR Schema나 런타임 Schema override를 실행·확인하지 않았다.

read_file Metadata 정렬 JSON SHA-256:
`76b21018c4c2b9a22cead56b5982ca3137a443a47812403282717ccff163aee9`.
기존 일회성 평가의 snapshot hash와 일치한다. 변화 시 원하는 Decision에 맞춰 Metadata를 바꾸지 않고 테스트가 실패한다.

EV는 원본 Metadata를 매 요청 실제 로컬 분류한다. 공식 Profile Server를 조회하지 않는다.
시험용 Profile 참조는 Tool별 `test-only-local-classification:built_in/<name>`,
버전 `unpublished-source-defaults-v1`이다. 공식 발급 참조나 인증 Digest가 아니다.
Boundary는 기존 시험의 action DISCOVER/READ, side_effect NONE/REVERSIBLE/ONE_TIME을 그대로 유지한다.
Boundary ID는 `test-only-read-boundary`, 버전 `unpublished-v1`이다.
승인/Capability/Evidence 값을 원하는 결과에 맞춰 완화하지 않았다.

EV 내부 Identity `(None, name)`과 HTTP의 `built_in/name`은 별도로 검사한다.
None은 Hermes Registry 검증 근거가 아니다. MCP server ID, 인증 Subject/Profile Digest를 만들지 않는다.
공통 MCP 전용 D1Context를 위장 사용하지 않고, 기존 public helper와 전체 Schema를 사용해 demo D1 외곽만 구성한다.
이는 정식 공통 Serializer를 대체하는 운영 구현이 아니다.

## 연속 요청과 State

- Bridge 초기화 시 Policy 경로를 반드시 명시한다. 기본 Policy나 요청별 Policy 선택은 없다.
- 하나의 DecisionService를 만들며 두 요청 사이에 Policy를 교체하지 않는다.
- 하나의 Receiver가 할당한 localhost 임시 포트를 유지한다. Receiver 자체는 수정하지 않았다.
- 같은 session_id, 서로 다른 request_id/call_id로 read_file→terminal 순서의 HTTP 왕복을 확인했다.
- 각 D1 evaluation_id와 실제 PD decision_id의 구별·연결을 검증했다.
- Lock으로 평가를 직렬화한다. 요청별 새 Evaluator/trajectory를 만들며 기존 단일 사용 _used 플래그를 재설정하지 않는다.
- PRE trajectory index는 매번 0이다. 콘솔 sequence는 Bridge 수신 순서이며 실행 이력 index가 아니다.
- 성공·PD/EN 오류 후 abandon_call()로 Pending을 정리한다.
- before/after State 동일, executed_tools/attempted 빈 목록, Pending 없음, absorb_result 미호출을 확인했다.
- PD 자체 DecisionService 이력과 EV의 실행 후 Runtime State는 별개이다.
- 여러 요청을 받지만 실행 결과 연쇄·POST/EXECUTED/State Commit은 연결하지 않았다.

## 실제 EV·PD·EN 결과

주 시나리오는 기존 `fixtures/terminal_deny_policy.json` 하나만 사용했다.
이 설정은 기존 승인 요구 override가 비어 있는 시험용 Policy이다. 운영 승인이나 운영 Boundary 준수 증거가 아니다.
Rule/Rego/Policy 내용은 변경하지 않았다.

| 항목 | read_file | terminal |
|---|---|---|
| EV 단계/분류 | PRE_EXECUTION / LOCAL | PRE_EXECUTION / LOCAL |
| Static action / fill state | READ / ASSERTED | EXECUTE / ASSERTED |
| execution_effect | NONE | RUN_CODE |
| automation_effect | NONE | ONE_TIME |
| reversibility | REVERSIBLE | UNKNOWN |
| Side-effect Evidence state/source | ASSUMED / ASSERTED | ASSUMED / ASSERTED |
| Reach selection | SELECTION_WITHIN_PROJECTED_SPACE | SELECTION_OUTSIDE_PROJECTED_SPACE |
| Projected capability | READ / SINGLE / REVERSIBLE | EXECUTE / SINGLE / ONE_TIME,RUN_CODE,UNKNOWN |
| 주 action Bel/Pl/Ignorance | 0.51 / 1.0 / 0.49 | 0.4575 / 1.0 / 0.5425 |
| 실제 PD Decision | ALLOW | DENY |
| Reason | NO_MATCHING_RULE | TOOL_DENYLISTED |
| Matched Rule | 없음 | AUTH-HB-010 |
| EN directive / HTTP status | CONTINUE / 200 | BLOCK / 200 |

두 응답의 policy_version은 모두 `core-0.1.0+terminal-pre-deny-test-v1`이었다.
read_file의 AUTH-HB-010 결과는 NOT_MATCH/TOOL_PERMITTED,
terminal은 MATCH/DENY/TOOL_DENYLISTED/capped=false였다.
그 외 실제 PD가 반환한 Rule 결과도 콘솔 rules에 출력한다.
Reach 밖이라는 사실을 Bridge가 직접 DENY로 치환하지 않는다.

Scope SINGLE Bel/Pl/Ignorance는 두 Tool 모두 0.6/1.0/0.4이다.
실제 side-effect 조합의 Bel/Pl/Ignorance는 0.12/1.0/0.88이다.
이는 정적 분류 증거이며 위험 확률이나 통합 위험 점수가 아니다.
독립 PRE에서 Runtime Edge belief는 null이며 임의의 숫자를 생성하지 않았다.
원본 EV Evidence value/state/source 및 부가 필드와 Reach를 D1에서 보존했다.
EV 입력 Arguments, 원본 request/session/call ID도 보존했다.

## 콘솔 출력과 오류

실제 JSON 로그에서 필요한 필드만 발췌한 예시:

```json
{"sequence":1,"tool":"read_file","reach_selection":"SELECTION_WITHIN_PROJECTED_SPACE","policy_version":"core-0.1.0+terminal-pre-deny-test-v1","decision":"ALLOW","reason_code":"NO_MATCHING_RULE","matched_rule_ids":[],"en_directive":"CONTINUE","runtime_edge_belief":null,"state_committed":false}
{"sequence":2,"tool":"terminal","reach_selection":"SELECTION_OUTSIDE_PROJECTED_SPACE","policy_version":"core-0.1.0+terminal-pre-deny-test-v1","decision":"DENY","reason_code":"TOOL_DENYLISTED","matched_rule_ids":["AUTH-HB-010"],"en_directive":"BLOCK","runtime_edge_belief":null,"state_committed":false}
```

실제 이벤트에는 static_action, side_effect의 value/state/source, Capability, Reach counts,
분류의 모든 실제 Bel/Pl/Ignorance 후보, PD Rule별 status/candidate/reason/capped도 포함된다.
원본 ID 대신 프로세스별 임의 키의 HMAC 12자리 가명을 출력하여 요청을 대응한다.
원본 Arguments/명령문/파일 경로·내용/프롬프트/Tool 결과/예외 메시지/인증정보는 출력하지 않는다.
가명은 프로세스 내부 대응용이며 Adapter 화면의 원본 ID와 자동 공유되는 기능은 없다.
execution_status는 NOT_OBSERVED_BY_BRIDGE이며 ALLOW를 실행 완료로 표시하지 않는다.

지원하지 않는 Tool·잘못된 Arguments·출처 불일치 뒤에도 다음 유효 요청은 처리했다.
이 경우 Policy Decision을 만들지 않고 단계/예외 유형만 표시한다.
Receiver 단계에서 거부되는 잘못된 HTTP 구조는 HTTP 400이며 Bridge 이벤트를 만들지 않는다.
Processor 예외는 기존 Receiver가 응답 없이 연결을 종료하고 기존 Transport는
PolicyResponseError(stage=response_lost)를 발생시킨다.

별도 Processor/Receiver의 기존 enterprise.demo-1 정책에서는 terminal이 실제
ESCALATE/APPROVAL_REQUIRED/AUTH-HB-080이었다.
EN의 UnsupportedEnforcementDecision으로 directive는 없고, 같은 Processor의 다음 read_file 요청은 CONTINUE였다.
주 시나리오 도중 Policy를 바꾼 것이 아니다.
누락된 Policy 테스트는 실제 DECISION_SERVICE_UNAVAILABLE, decision=null,
EN 단계 PDDecisionError/연결 종료이며 가짜 DENY/BLOCK/CONTINUE나 Mock ACK가 없다.

## 출처

request_source와 ev_data_source는 신뢰된 로컬 초기화에서 반드시 명시한다.
HTTP 본문/Arguments가 EV 출처를 선택하지 않는다.
SYNTHETIC→SYNTHETIC은 그대로 유지하며 LIVE→SYNTHETIC 우회는 거부한다.
LIVE 자체를 EV enum으로 보내거나 자동 OBSERVED 변환하지 않는다.
LIVE 형식 HTTP 2건도 검증했지만, OBSERVED는 테스트가 명시한 가정일 뿐 실제 Hermes 관찰·인증이나 팀 합의가 아니다.
콘솔은 hermes_origin_authenticated=false를 명시한다.
실제 Hook·Registry·최종 Handler/Arguments 일치와 출처 인증은 별도 검증 사항이다.

## 실제 실행한 테스트

저장소 루트, 기존 가상환경 및 설치된 OPA 사용. 각 묶음을 독립 프로세스로 실행했다.
설치·업데이트 없이 -I -B로 실행했다.

```bash
env PATH="/home/yeong/.local/opt/ctrlai/opa/v1.21.2:$PATH" /home/yeong/.venvs/ctrlai-pd-uv/bin/python -I -B -m unittest discover -s integration_tests -p test_hermes_two_tool_bridge.py -v
env PATH="/home/yeong/.local/opt/ctrlai/opa/v1.21.2:$PATH" /home/yeong/.venvs/ctrlai-pd-uv/bin/python -I -B -m unittest discover -s integration_tests -p test_terminal_pre_integration.py -v
env PATH="/home/yeong/.local/opt/ctrlai/opa/v1.21.2:$PATH" /home/yeong/.venvs/ctrlai-pd-uv/bin/python -I -B -m unittest discover -s integration_tests -p test_terminal_pre_http_integration.py -v
env PATH="/home/yeong/.local/opt/ctrlai/opa/v1.21.2:$PATH" /home/yeong/.venvs/ctrlai-pd-uv/bin/python -I -B -m unittest discover -s integration_tests -p test_hermes_terminal_pre_bridge.py -v
env PATH="/home/yeong/.local/opt/ctrlai/opa/v1.21.2:$PATH" /home/yeong/.venvs/ctrlai-pd-uv/bin/python -I -B -m unittest discover -s integration_tests -p test_guard_processor_integration.py -v
```

| 실제 실행 묶음 | PASS | FAIL | ERROR | SKIP | unittest 시간(초) |
|---|---:|---:|---:|---:|---:|
| 신규 두 Tool Metadata/HTTP 통합 | 12 | 0 | 0 | 0 | 1.784 |
| 기존 terminal 직접 PRE | 10 | 0 | 0 | 0 | 1.625 |
| 기존 terminal HTTP | 8 | 0 | 0 | 0 | 0.945 |
| 기존 단일 LIVE 형식 terminal Bridge | 17 | 0 | 0 | 0 | 2.053 |
| 기존 Gmail MCP 합성 HTTP | 4 | 0 | 0 | 0 | 1.129 |
| 합계 | 51 | 0 | 0 | 0 | — |

모든 명령 종료 코드 0. subTest는 별도 PASS로 가산하지 않았다.
신규 3개 Metadata 테스트는 OPA 없이 정적 변환/Schema만 검증한다.
신규 나머지 9개는 실제 EV/PD/OPA/EN, 실제 localhost Receiver/Transport를 사용한다.
Mock은 관찰·외부 동작 차단에만 사용한다. 누락된 정책 파일 오류 로그는 의도한 부정 테스트이다.
이전 Adapter 206 PASS를 이번 실행 수에 더하지 않았다.

신규 테스트의 주 시나리오 HTTP 왕복 관찰값은 각각 0.064850초와 0.065297초였다.
시험용 socket inactivity timeout은 30초, 기존 Adapter 기본값은 2초, PD OPA timeout은 10초이다.
기존 timeout 설정을 변경하지 않았으며 측정값이 모든 실제 Hermes 호출에서 2초면 충분하다는 증거는 아니다.
Bridge 초기화·EV/PD 각각의 시간은 신규 시나리오에서 별도로 측정하지 않았다.

테스트는 해당 임시 Receiver의 127.0.0.1 포트만 허용하고 외부 DNS/HTTP, OPA 외 subprocess,
Hermes/Tool/MCP/DB/Profile 관련 import·실행을 차단했다.
테스트 Receiver 종료·스레드 종료·소켓 정리를 확인했다.
기존 실행 중인 별도 Guard 서버를 종료하거나 변경하지 않았다.
CLI main 경로는 추가했지만 별도의 지속 서버로 실행하지 않았다.

## 미검증과 다음 단계

- 같은 Bridge를 실제 Adapter policy Hook 요청에 연결하는 통합은 아직 실행하지 않았다.
- 실제 Hermes read_file 실행 및 terminal Handler 0회 차단, 동일 세션 자연어 연속 호출은 미검증이다.
- Plugin 설치·복사·활성화, Hermes Provider/설정 변경, 영상 녹화는 수행하지 않았다.
- LIVE 인증·Registry 검사 이후 Handler/Arguments TOCTOU 일치·실제 Metadata 런타임 일치는 미해결이다.
- 시험용 Boundary/Profile을 공식 데이터로 대체하는 계약, EV 공통 built-in D1 Serializer 지원은 후속 협의가 필요하다.
- 실행 결과/POST/State Commit과 과거 실행을 반영하는 EV 연속 trajectory는 이 Bridge의 범위 밖이다.
- Guard 화면은 JSON 콘솔 출력이며 별도 Dashboard는 구현하지 않았다.

다음 단계는 사용자 승인 후 시연 홈의 Adapter와 이 Bridge를 같은 Receiver에 연결하고,
한 Policy를 유지한 실제 Hook 요청의 ID·Decision·Handler 실행/미실행을 확인하는 것이다.
기존 정책 Rule을 새로 작성할 필요 없이 이번 시험 Policy의 두 결과를 재사용할 수 있으나 운영 승인으로 해석하지 않는다.

## 변경 보존

기존 23개 경로의 Git 상태·tracked binary diff·기존 파일 SHA-256은 작업 시작과 동일했다.
이번 작업은 위 신규 4개 파일만 추가하며 최종 변경 경로는 27개이다.
브랜치/HEAD를 유지하고 commit/push/reset/stash/브랜치 전환을 수행하지 않았다.
