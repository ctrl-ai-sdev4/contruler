# 합성 built-in terminal Guard HTTP 통합 변경 이력

## 1. 기준과 변경 범위

- 작업 날짜: 2026-10-21, Asia/Seoul.
- 브랜치: `test/guard-integration`.
- 기준 및 종료 확인 HEAD: `e763c438127f9fbc9358d41b7da347a655262914`.
- 시작 시 기존 변경 14개: Adapter 3개, PD 관련 4개, terminal PRE 통합 7개.
- 신규 파일: `integration_tests/test_terminal_pre_http_integration.py`, 본 문서.
- 두 경로가 작업 시작 시 존재하지 않음을 확인했다. 문서는 exclusive create로 작성했다.
- 기존 Adapter/EV/PD/EN/Guard Receiver, terminal Processor, Gmail Processor 및 기존 테스트는 수정하지 않았다.
- Commit/Push, 브랜치 변경, 패키지 설치, Hermes 설치본/Plugin/설정 변경은 하지 않았다.

기존 terminal 검증은 Processor를 직접 호출했다. 신규 검증은 실제 loopback HTTP 요청과
Receiver, Adapter Transport의 HTTP 응답 검증까지 포함한다. 실제 Hermes Hook이나
Tool Handler 실행을 추가한 것이 아니다.

## 2. 실제 재사용 경로

```text
request.build_request(data_source=SYNTHETIC, tool=built_in/terminal)
→ policy_transport.send_policy_request(timeout=30.0)
→ POST http://127.0.0.1:<테스트 임시 포트>/v1/runtime/evaluations
→ running_receiver(processor=TerminalPreProcessor(...))
→ Receiver의 요청 형식 검증
→ 기존 TerminalPreProcessor의 SYNTHETIC/Identity/Metadata Arguments 검증
→ 실제 Evaluator.begin()/evaluate_call()
→ 기존 evidence_view_of()로 실제 EV Evidence 변환
→ 기존 Processor의 built-in D1 외곽 조립
→ 실제 전체 pei-1.1.schema.json 검증
→ 실제 DecisionService.decide_for_enforcement()
→ 실제 PD engine / 설치 OPA CLI eval
→ 실제 build_allow_deny_result()
→ Receiver의 ID·Decision/directive 검증
→ 정상 HTTP 응답 또는 예외 시 연결 종료
→ 기존 Adapter Transport의 상태·본문·세 ID 검증
```

`temporary_guard_processor.load_components()`를 그대로 재사용했다.
`test_guard_processor_integration.py`의 안전 제한과 Receiver 수명 관리 방식을 참고했으며,
기존 Gmail 테스트 파일을 import하여 상속하거나 수정하지 않았다.

EV/Schema/PD/EN에는 실제 함수로 전달하는 wraps spy와 시간 측정 delegate만 사용했다.
Decision이나 응답 본문을 Mock으로 대체하지 않았다. 정상 요청 중 OPA eval 호출 수가
초기화 완료 시점보다 증가하는 것도 검사했다. 정책 준비 실패 사례에는 OPA 평가를
억지로 요구하지 않는다.

## 3. 정책별 실제 결과

기본 합성 Arguments는 `{"command":"pwd"}`다. 문자열 데이터로 전송했으며 명령은 실행하지 않았다.

| 정책/사례 | 실제 PD 결과 | Rule / reason | EN 및 HTTP/Transport |
|---|---|---|---|
| terminal_allow_policy.json | ALLOW | matched_rule_ids=[], NO_MATCHING_RULE | CONTINUE, HTTP 200, 정상 응답 |
| terminal_deny_policy.json | DENY | AUTH-HB-010 / TOOL_DENYLISTED | BLOCK, HTTP 200, 정상 응답 |
| 기존 기본 demo 정책 | ESCALATE | AUTH-HB-080 / APPROVAL_REQUIRED | UnsupportedEnforcementDecision, 연결 종료, PolicyResponseError(response_lost) |
| 존재하지 않는 정책 경로 | decision=null | DECISION_SERVICE_UNAVAILABLE | PDDecisionError, 연결 종료, PolicyResponseError(response_lost) |

ESCALATE와 정책 실패에는 정상 HTTP 응답이 없었고, 예외의 `http_status=None`,
`processing_unknown=True`를 확인했다. 가짜 DENY/BLOCK, ALLOW/CONTINUE 또는 ACK를
생성하지 않았다. 현재 EN은 ESCALATE를 정상 directive로 표현하지 않는 한계가 있다.
Transport 관점에서 response_lost만으로 ESCALATE와 PD 장애를 구분할 수는 없다.
테스트는 Processor의 내부 실제 PD 결과와 예외 유형을 함께 검사해 구분했다.

승인 요구를 비운 ALLOW 시험 정책과 `builtin/terminal` 금지를 추가한 DENY 시험 정책은
기존 Fixture 그대로다. 승인 요구 완화는 운영 승인 증거가 아니다.
`shell_server/*`가 내장 terminal을 금지한다고 해석하지 않았다.

## 4. Identity, 요청, Evidence 및 State

HTTP 정상·평가 실패 경로에서 다음을 확인했다.

- request/session/call ID를 요청, D1, 실제 PD 결과 및 정상 EN/Transport 응답과 대조.
  session/call ID의 주변 공백까지 보존.
- 요청 전체와 원본 Arguments가 HTTP 왕복 전후 동일.
- D1 Tool은 `{"origin":"built_in","tool_name":"terminal"}`, mcp_server_id 없음.
- EV Identity는 `[null,"terminal"]`, PRE_EXECUTION 단계, LOCAL 분류.
- 원본 EV Evidence의 value/state/source 및 존재하는 read/why 등 전체 shell 보존.
- execution_effect=`RUN_CODE`, reversibility=`UNKNOWN`:
  각각 state=`ASSUMED`, source=`ASSERTED` 유지.
- Reach 전체 값 보존. selection=`SELECTION_OUTSIDE_PROJECTED_SPACE` 유지.
- 실제 전체 D1 Schema validate 호출 후 PD 진입.
- subject, profile_digest, integrity를 새로 만들지 않음.
- absorb_result() 미호출, executed_tools/attempted는 빈 목록 유지,
  PRE 전후 State 동일, Pending Call 정리.

EV의 Boundary 밖 판정과 PD ALLOW는 동시에 존재했다. 현재 정책 결과를 Boundary 준수
증거로 해석하지 않았다. Profile/Boundary/Metadata는 기존 시험용 로컬 참조이며 공식
Profile Server 발행·인증 자료가 아니다. EV의 server=None 역시 내장 Tool 신뢰 증거가 아니다.

동일 Processor에 두 번째 HTTP 요청을 보내면 기존 단일 사용 제약으로 연결이 종료됐다.
추가 EV/PD/OPA/EN 호출 및 두 번째 HTTP 200은 없었다. 첫 번째 결과는 Processor의
메모리에 그대로 남지만 두 번째 요청 응답으로 재사용되지 않았다. 이 검증에서도
POST State Commit은 없다.

정상 HTTP 응답의 CONTINUE는 실행 진행 지시일 뿐 Tool 실행 완료 증거가 아니다.

## 5. 추가 부정 검증

- MCP origin의 terminal 이름과 command 누락 요청: 실제 HTTP로 전달되지만 Processor에서
  EV/PD/EN 진입 전에 거부. Transport는 response_lost, 정상 결과 없음.
- 세 ID 불일치: 실제 HTTP에서 받은 정상 응답을 다시 JSON 직렬화한 뒤 기존
  `_parse_policy_response()`에 잘못된 로컬 expected ID를 하나씩 전달.
  각 ID에서 id_mismatch/해당 field/processing_unknown=True 확인.
  HTTP 응답을 위조하거나 변경한 시험은 아니며, 잘못된 서버 응답을 전송한 E2E 시험으로
  주장하지 않는다.
- Processor가 없는 기존 receipt-only Receiver의 실제 HTTP 200 ACK:
  Transport가 response_structure로 거부. Mock ACK는 정상 Decision의 fallback이 아니다.

SYNTHETIC 요청만 전송했다. LIVE를 SYNTHETIC으로 변환하는 코드는 없다.

## 6. 실행 안전 제한

신규 테스트는 Receiver의 IPv4 127.0.0.1 임시 포트만 연결하도록 socket connect,
bind, getaddrinfo를 제한한다. connect_ex/UDP sendto와 urllib 외부 HTTP를 차단한다.
Receiver 서버 소켓의 bind/accept는 정상 동작하도록 허용했다.
프로세스는 실제 설치 OPA 실행 파일의 version/eval만 허용하고 shell 및 executable
우회도 거부한다. Hermes/Tool/외부 서비스 import와 os.system을 차단한다.

기존 Python 환경과 OPA를 사용했다. OPA가 없으면 테스트를 SKIP하도록 하되 이번에는
SKIP이 없었다. OPA의 기존 임시 정책 JSON 생성·정리를 허용했다.
-I -B로 각 테스트 묶음을 별도 프로세스로 실행해 Python cache 생성을 막았다.
이 제한은 해당 시험 경로의 방어 장치이며 임의 코드에 대한 운영 보안 격리를 증명하지 않는다.

실제 terminal Handler, Hermes Agent/LLM, Gmail/MCP 원격, OpenRouter, AWS/DB,
Profile Server 및 외부 HTTP는 실행·접속하지 않았다.

## 7. 실제 테스트 명령과 결과

저장소 루트에서 다음 순서로 실행했다. 세 명령 모두 종료 코드 0이다.

```bash
env PATH="/home/yeong/.local/opt/ctrlai/opa/v1.21.2:$PATH" /home/yeong/.venvs/ctrlai-pd-uv/bin/python -I -B -m unittest discover -s integration_tests -p test_terminal_pre_http_integration.py -v
env PATH="/home/yeong/.local/opt/ctrlai/opa/v1.21.2:$PATH" /home/yeong/.venvs/ctrlai-pd-uv/bin/python -I -B -m unittest discover -s integration_tests -p test_terminal_pre_integration.py -v
env PATH="/home/yeong/.local/opt/ctrlai/opa/v1.21.2:$PATH" /home/yeong/.venvs/ctrlai-pd-uv/bin/python -I -B -m unittest discover -s integration_tests -p test_guard_processor_integration.py -v
```

| 묶음 | PASS | FAIL | ERROR | SKIP | unittest 관찰 시간 |
|---|---:|---:|---:|---:|---:|
| 신규 terminal HTTP | 8 | 0 | 0 | 0 | 1.086s |
| 기존 terminal 직접 PRE | 10 | 0 | 0 | 0 | 1.611s |
| 기존 Gmail MCP HTTP | 4 | 0 | 0 | 0 | 1.130s |
| 합계 | 22 | 0 | 0 | 0 | 독립 프로세스 세 묶음 |

신규 8개 사례: ALLOW, DENY, demo ESCALATE, MCP Identity/필수 command 누락,
정책 누락, receipt-only ACK 거부, 세 ID의 기존 parser 검증, 두 번째 HTTP 요청 거부.
subTest 반복은 별도 PASS로 세지 않았다. 정책 누락 사례의 파일 로드 오류 로그는
의도된 실패 입력의 결과이며 unittest FAIL/ERROR가 아니다. 파일을 삭제해 만들지 않았다.

`git diff --check`도 통과했다. 이는 추적 파일 검사를 포함하며 신규 파일에 대한 별도
런타임 증거를 대신하지 않는다. 실행하지 않은 다른 Adapter/PD/EN 전체 묶음의 PASS를
추가하지 않았다.

## 8. Timeout과 시간 관찰

- 신규 HTTP 시험: timeout=30.0을 명시.
- 기존 Adapter 기본값: 2.0초 socket inactivity timeout, 변경 없음.
- 기존 Processor의 OPA timeout: 10.0초, 변경 없음.
- HTTP 전체 마감 시간이나 실제 Hermes latency 보장으로 해석하지 않음.

첫 실행의 관찰값(초, perf_counter, 단일 로컬 실행)은 다음과 같다.

| 사례 | Processor 초기화 | EV evaluate_call | PD decide_for_enforcement | EN | HTTP 왕복 |
|---|---:|---:|---:|---:|---:|
| ALLOW | 0.146814 | 0.001669 | 0.064934 | 0.000039 | 0.075458 |
| DENY | 0.063685 | 0.001177 | 0.059806 | 0.000036 | 0.067244 |
| ESCALATE | 0.066404 | 0.001163 | 0.063570 | 0.000046 | 0.070767 |
| 정책 누락 | 0.020462 | 0.001266 | 0.010323 | 0.000021 | 0.017355 |

EN 실패 사례의 EN 시간은 예외가 발생하기까지다. 초기화는 HTTP 왕복 전에 수행하며
OPA 준비 확인 등을 포함한다. PD 시간에는 실제 OPA 및 PD 내부 검증 등이 포함된다.
OPA subprocess만의 시간, schema만의 시간, import·OS cache 상태, 반복 부하,
최악 지연, 2초 기본 timeout 직접 실행, Hermes/Provider 지연은 따로 측정하지 않았다.
관찰 HTTP 왕복은 모두 2초보다 짧았지만 실제 기본값으로 검증했다는 뜻은 아니다.
모든 실제 Hermes 요청에 2초가 충분하다고 일반화하지 않는다.

## 9. 미검증 보안 조건과 후속 작업

이번 결과는 합성 terminal Guard HTTP PRE 통합 완료이며 실제 Hermes E2E가 아니다.

1. LIVE 출처 신뢰·인증과 LIVE→EV 데이터 출처 매핑을 별도 합의해야 한다.
   Receiver의 LIVE 문자열 수용은 인증이 아니다.
2. 실제 Registry의 조회 Identity를 Guard 신뢰 경계에 연결하는 계약이 필요하다.
3. Hook 이후 최종 Arguments/Handler 일치와 TOCTOU 위험은 이번에 검증하지 않았다.
4. Plugin 부재·등록 실패에서의 Hermes 전체 fail-closed 보장은 별도 과제다.
5. 기존 설치 Plugin의 배포·활성화·Policy port 설정은 수행하지 않았다.
6. 시험용 승인 완화 정책과 Boundary 밖 ALLOW를 정식 시연에 어떻게 사용할지 합의해야 한다.
7. 이번 Processor는 여전히 SYNTHETIC 단일 독립 PRE 전용이다.
   LIVE Processor, 연속·병렬 State, POST Commit, 실제 Handler 실행 확인은 후속 범위다.
8. ESCALATE·실패를 외부에 구분 전달하는 API 계약은 아직 필요하다.
9. built-in D1 외곽의 운영 공통 Serializer 정합성은 EV/PD 담당과 별도 검토한다.

## 10. 기존 작업 보호 확인

기존 14개 변경 파일 및 재사용한 Gmail Processor/테스트, Receiver, request/transport 등
총 19개 파일의 SHA-256과 기존 tracked diff를 시작 snapshot과 대조하여 일치를 확인했다.
본 작업은 위 신규 테스트와 독립 문서 두 파일만 추가한다. 기존 변경은 정리하지 않는다.
브랜치·HEAD 유지, 기존 14개 + 신규 2개를 미커밋 상태로 남긴다.
