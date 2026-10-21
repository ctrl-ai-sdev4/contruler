# 단일 built-in terminal PRE 통합 구현 메모

## 기준과 범위

- 날짜: 2026-10-21, Asia/Seoul.
- 브랜치: `test/guard-integration`.
- HEAD: `e763c438127f9fbc9358d41b7da347a655262914`.
- 시작 상태: 기존 승인된 Adapter 3개 + PD 4개, 총 7개 미커밋 변경.
- 이번 작업은 `integration_tests/` 안의 신규 파일만 작성했다.
- 대상은 합성 요청→실제 EV→전체 D1 Schema→실제 PD/OPA→실제 EN이다.
- 실제 Hermes 자연어·Registry 관찰·Handler 실행·POST Commit 검증이 아니다.

앞선 terminal 사전 평가는 EV side-effect의 ASSUMED state가 일반 D1 Schema에서
거부되어 중단됐다. 현재 로컬 PD Schema의 ASSUMED 수용 변경을 확인했으며,
이번 실제 EV 원본 Evidence를 변경하지 않고 전체 Schema를 통과시켰다.
원격 파일을 기준으로 완료를 판단하지 않았다.

## 신규 파일

| 파일 | 역할 |
|---|---|
| `integration_tests/terminal_metadata.py` | Hermes 소스를 AST 데이터로 읽어 Metadata 추출. Hermes import/실행 없음. |
| `integration_tests/fixtures/terminal_metadata.json` | 설치 소스의 설명·Schema를 보존한 로컬 source-default snapshot. |
| `integration_tests/terminal_pre_processor.py` | 단일 SYNTHETIC built-in terminal PRE Processor 및 JSON 요약 CLI. |
| `integration_tests/fixtures/terminal_allow_policy.json` | 승인 요구를 명시적으로 비운 로컬 ALLOW 시험 정책. |
| `integration_tests/fixtures/terminal_deny_policy.json` | 위 시험 정책에 `builtin/terminal` 금지를 추가한 로컬 DENY 정책. |
| `integration_tests/test_terminal_pre_integration.py` | 실제 EV/PD/OPA/EN, 원본 보존, 잘못된 입력·실패·State 미반영 검증. |
| `integration_tests/TERMINAL_PRE_INTEGRATION_CHANGELOG.md` | 본 구현 메모. |

기존 Gmail MCP Processor·테스트, Adapter·PD의 기존 미커밋 변경과 팀원 소스는 수정하지 않았다.

## 재사용한 실제 경로

```text
Adapter request.build_request()/serialize_request() 형식
→ TerminalPreProcessor: SYNTHETIC + built_in/terminal + Metadata Schema 검증
→ 기존 Evaluator.begin(SYNTHETIC), evaluate_call(terminal, 원본 Arguments snapshot)
→ 기존 evidence_view_of(실제 EV fields)
→ 데모 연결 계층에서 built-in D1 외곽 구조 구성
→ jsonschema.Draft202012Validator로 실제 전체 PD D1 Schema 검증
→ 기존 DecisionService.decide_for_enforcement()
→ 기존 PD engine/OPA client와 실제 로컬 OPA
→ 기존 build_allow_deny_result()
→ 원본 request/session/call ID가 포함된 통제 결과
```

기존 `temporary_guard_processor.load_components()`의 import 충돌 검사·컴포넌트 로딩을
재사용했다. PD 결과를 EV에 넘기거나 가짜 Decision을 만들지 않았다.
정상 ALLOW/DENY가 아닌 결과는 기존 EN 예외를 유지한다.

## Metadata, Profile, Identity, 출처

- 원본: `/home/yeong/.hermes/hermes-agent/tools/terminal_tool.py`.
- 확인된 Hermes HEAD: `d923a5eb487a17c0a68801bba9ef0f56c81040a8`.
- 원본 파일 SHA-256: `a09910c7c61a93d89e8b9e83efd3abcb5eff4b58a3cb53e3bd0162d2ee59e909`.
- `TERMINAL_SCHEMA.name/description`을 보존하고 `parameters`를 `inputSchema`로 정확히 매핑했다.
- AST 허용 표현만 읽으며 Call을 실행하거나 eval/exec하지 않는다. 지원하지 않는 표현은 거부한다.
- 설명문의 timeout 기본값 180초와 소스의 전경 상한 기본값 600초를 구분한다.
  600은 실행 timeout 기본값으로 새로 지정한 값이 아니다.
  runtime 환경변수·사용자 설정은 조회하지 않았다. 실제 활성 Schema/런타임 timeout을
  인증한 snapshot이라고 주장하지 않는다.
- `classified=None`으로 기존 EV 로컬 분류를 실제 실행한다. 공식 Profile Server는 호출하지 않는다.
- Profile 참조는 `test-only-local-classification:built_in/terminal`,
  버전은 `unpublished-source-defaults-v1`이다. 공식 발행·등록·검증 참조가 아니다.
  소스 파일 hash는 Metadata 출처 확인용이며 Profile/Evaluation Digest가 아니다.

EV는 origin을 직접 표현하지 않고 서버 없는 단일 카탈로그에서 `(None, "terminal")`을
조회한다. 이 None은 내장 Tool 신뢰 증거가 아니다. Processor는 명시적인 합성
`{"origin":"built_in","tool_name":"terminal"}` 요청만 받아, 별도의 단일 로컬 카탈로그와
결합하고 EV 반환 Identity가 맞는지 검사한다. 임의 MCP server ID를 만들지 않는다.
MCP terminal·다른 built-in Tool은 거부한다. 실제 Hermes Registry Identity 검증은 하지 않았다.

입력·EV trajectory 모두 SYNTHETIC이다. LIVE 표기를 실제 관찰이나 인증으로 승격하지 않는다.
현재 Processor는 LIVE 요청을 거부한다. LIVE→EV OBSERVED 의미는 후속 결정 사항이다.

## D1과 Boundary

기존 `D1Context`는 비어 있지 않은 MCP server ID를 요구하므로 built-in D1 외곽은
연결 계층에서 직접 구성한다. 공통 Serializer를 대체하는 운영 구현이 아니다.
Evidence 변환은 기존 public `evidence_view_of()`를 사용하며 value/state/source/read/why를
보존한다. ID·JSON 검증은 기존 Adapter helper, D1 검증은 전체 공통 Schema를 재사용한다.

- D1 Tool은 원본 built_in/terminal이며 mcp_server_id를 넣지 않는다.
- PD 내부에서만 기존 정규화 규칙에 따라 builtin/terminal이 된다.
- request/session/call ID는 원문 유지. evaluation_id만 데모 연결 계층이 새로 생성한다.
- subject, profile_digest, evaluation_digest를 만들지 않는다.
- Reach는 실제 EV 값을 그대로 복사한다.
- Boundary는 기존 MCP 통합 Fixture와 같은 action DISCOVER/READ,
  side_effect NONE/REVERSIBLE/ONE_TIME의 시험용 제한이다.
- Boundary 참조는 `test-only-terminal-read-boundary`, `unpublished-v1`이며 인증된 릴리스가 아니다.

## 실제 EV 결과와 State

첫 입력은 합성 `terminal({"command":"pwd"})`다. pwd는 CLI 기본 시험 입력일 뿐
명령 허용 목록이 아니다. ls와 선택 인자도 실제 EV 평가로 전달하는 테스트가 통과했다.
어떤 명령도 실제 Handler나 셸로 실행하지 않았다.

| 항목 | 실제 결과 |
|---|---|
| 단계·분류 출처 | PRE_EXECUTION / LOCAL |
| Static action | EXECUTE, fill state ASSERTED |
| scope | SINGLE |
| execution_effect | RUN_CODE, state ASSUMED, source ASSERTED |
| reversibility | UNKNOWN, state ASSUMED, source ASSERTED |
| automation_effect | ONE_TIME |
| Reach selection | SELECTION_OUTSIDE_PROJECTED_SPACE |
| c_projected / would_add | action EXECUTE, scope SINGLE, side_effect ONE_TIME/RUN_CODE/UNKNOWN |

원본 Arguments snapshot과 EV fields·Reach의 보존을 확인했다. ASSUMED를 다른 state로
바꾸지 않았다. Read Boundary 밖이라는 EV 평가도 그대로 남았다.
현재 PD는 이 Reach selection 자체를 ALLOW/DENY와 동일시하지 않는다.
따라서 아래 시험 정책의 ALLOW를 Boundary 안이라는 증거로 해석하면 안 된다.

Processor는 요청 하나만 처리하고 정상·오류 경로 모두 `abandon_call()`로 pending PRE를
정리한다. `absorb_result()`나 Tool 결과 전달은 없다. ALLOW 뒤에도 state_index,
executed_tools, attempted가 평가 전과 같으며 EXECUTED 상태를 생성하지 않는다.
두 번째 요청은 재사용을 거부한다.

## 실제 Policy·Decision·EN 결과

| 정책 | 실제 Decision·reason | matched rule | EN 결과 | JSON CLI 종료 코드 |
|---|---|---|---|---:|
| 기존 enterprise.demo-1 | ESCALATE / APPROVAL_REQUIRED | AUTH-HB-080 | UnsupportedEnforcementDecision, directive 없음 | 2 |
| terminal_allow_policy | ALLOW / NO_MATCHING_RULE | 없음 | CONTINUE | 0 |
| terminal_deny_policy | DENY / TOOL_DENYLISTED | AUTH-HB-010 | BLOCK | 0 |

ALLOW 정책은 기존 demo 복사본에 `approval_requirements.value=[]`를 명시적으로 추가했다.
해당 Core 설정은 floor=false여서 기존 병합 규칙으로 Enterprise override가 적용된다.
승인 기록·Subject를 위조하지 않았다. 이 정책은 단일 합성 PRE 경로의 통제 분기를
검증하기 위한 완화된 시험 설정이며 운영 정책이 아니다.

DENY 정책은 같은 승인 요구 override를 유지하고 tool_policy.deny에 builtin/terminal을
추가한다. 두 정책 모두 기존 shell_server/* 패턴을 유지한다. shell_server/*가 built-in에
적용됐다고 주장하지 않는다. Enterprise version은 각각 terminal-pre-allow-test-v1,
terminal-pre-deny-test-v1이고 실제 policy_version은 core-0.1.0과 결합된 값이었다.

기존 demo의 ESCALATE를 ALLOW/DENY로 바꾸지 않았다. PD 설정 누락도 실제
DECISION_SERVICE_UNAVAILABLE와 decision=null로 남았고, EN PDDecisionError를 확인했다.
잘못된 D1은 전체 Schema에서 PD 호출 전에 거부되며 CONTINUE를 만들지 않는다.

## 테스트 명령·실제 결과

저장소 루트에서 기존 가상환경과 OPA 1.21.2를 사용했다. 설치·업데이트·설정 파일
변경은 없었다. -I -B로 실행해 별도 프로세스와 Python cache 미생성을 유지했다.

```bash
env PATH="/home/yeong/.local/opt/ctrlai/opa/v1.21.2:$PATH" /home/yeong/.venvs/ctrlai-pd-uv/bin/python -I -B -m unittest discover -s integration_tests -p test_terminal_pre_integration.py -v
env PATH="/home/yeong/.local/opt/ctrlai/opa/v1.21.2:$PATH" /home/yeong/.venvs/ctrlai-pd-uv/bin/python -I -B -m unittest discover -s integration_tests -p test_guard_processor_integration.py -v
```

| 묶음 | PASS | FAIL | ERROR | SKIP |
|---|---:|---:|---:|---:|
| 신규 terminal Metadata·PRE 통합 | 10 | 0 | 0 | 0 |
| 기존 Gmail MCP HTTP 통합 | 4 | 0 | 0 | 0 |
| 합계 | 14 | 0 | 0 | 0 |

subTest 반복을 별도 PASS로 더하지 않았다. 두 명령 모두 종료 코드 0이다.
PD 정책 누락 테스트의 파일 로드 오류 로그는 의도된 실패 입력이다. 파일을 삭제하지 않았다.

신규 테스트는 실제 EV·PD·EN 함수를 wraps spy로 관찰하고 실제 OPA subprocess 호출을
확인한다. Decision이나 Handler를 Mock으로 대체하지 않는다. 모든 소켓, 외부 서비스
import, HTTP, OPA 외 프로세스와 실제 Tool 경로는 차단한다. Metadata 누락·MCP 혼동·
LIVE·잘못된 Arguments/ID·잘못된 D1·PD 준비 실패·재사용 거부·출력 비노출을 검증했다.
기존 Gmail 회귀는 기존 제한된 localhost Receiver와 OPA 임시 파일만 사용했다.

추가로 Guard JSON 요약의 세 정책을 다음 명령으로 실제 확인했다. 이 3개 스모크 사례는
위 14개 단위/통합 테스트 수에 더하지 않았다. wrapper 프로세스의 종료 코드는 0이며,
내부 demo CLI의 종료 코드 2는 ESCALATE 미집행을 나타내는 기대 결과다.

```bash
env PATH="/home/yeong/.local/opt/ctrlai/opa/v1.21.2:$PATH" /home/yeong/.venvs/ctrlai-pd-uv/bin/python -I -B - <<'SMOKE'
import io,json,sys
from contextlib import redirect_stdout
sys.path.insert(0,'integration_tests')
from terminal_pre_processor import main
for policy in ('allow-test','deny-test','demo'):
    output=io.StringIO()
    with redirect_stdout(output):
        status=main(['--policy',policy])
    summary=json.loads(output.getvalue())
    print(json.dumps({'policy':policy,'cli_exit':status,**{key:summary[key] for key in ('source','ev_identity','stage','static_action','side_effect','reach','policy_version','matched_rule_ids','decision','reason_code','directive','failure_type','state_committed')}},ensure_ascii=False))
    assert status == (2 if policy=='demo' else 0)
    assert summary['decision'] == {'allow-test':'ALLOW','deny-test':'DENY','demo':'ESCALATE'}[policy]
SMOKE
```

이번에 실패하거나 건너뛴 테스트는 없다. 과거의 전체 41/47/82 PASS 묶음을 재실행했다고
주장하지 않는다. 이번 EN 호출은 실제 호출이지만 Hermes·OpenRouter·Gmail/MCP 원격 Tool·
외부 HTTP·Profile Server·AWS/DB·실제 terminal 명령은 실행하지 않았다.

## Guard 화면과 후속 작업

`terminal_pre_processor.py`는 JSON summary에 Tool/origin, EV Identity, 주요 정적 Evidence,
Reach, ID 연결, Rule/Decision/policy_version, EN directive를 출력한다.
Arguments·원문 prompt·Tool result·자격증명·예외 본문은 출력하지 않는다.
이 화면은 직접 합성 PRE용이며 LIVE Hermes Gateway나 HTTP 서비스가 아니다.

팀 공통 정식 연동에서는 EV D1Context/to_d1의 origin 지원을 검토하는 것이 적절하다.
이번에는 public helper와 전체 Schema로 올바르게 조립할 수 있어 팀원 소스 수정이
필요하지 않았다. 다만 D1 외곽 조립을 여러 구현에서 중복 유지하는 운영 설계는 아니다.

실제 Hermes 자연어 시연까지 다음 작업이 남아 있다.

1. EV/PD 담당과 built-in D1 공통 Serializer·Identity·발행 Profile/Boundary 계약 합의.
2. 실제 Hook의 Registry Identity와 LIVE→EV OBSERVED 출처 정의. 인증과 단순 표기 구분.
3. 합의한 LIVE PRE Processor를 Guard HTTP Receiver에 연결. 현재 Processor는 SYNTHETIC 전용.
4. 별도 승인 후 같은 Hermes 프로필의 Plugin·port·Provider·Tool Calling 설정 준비.
5. 최종 실행 Arguments 일치, Handler 실행/차단 관찰, terminal 차단 표시 검증.
6. 실제 Hermes/LLM 호출 별도 검증. POST State Commit·연속/병렬 상태 관리는 추가 범위.

## 기존 상태 보호

기존 변경 7개와 Gmail Processor·테스트 2개의 SHA-256 일치를 확인했다.
Adapter, PD, EV, EN, Profile Server, Guard Receiver, Hermes 설치 소스/Plugin/설정을
이번에 변경하지 않았다. 브랜치·HEAD를 유지하고 이번 신규 파일 7개를 미커밋으로 남긴다.
Commit/Push나 main 반영은 하지 않았다.
