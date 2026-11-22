> **로컬 DB·Metadata 통합판 안내 (2026-11-12):** 이 작업 폴더에는 Hermes Metadata 수정과 사용자 식별값·DB 연속성 처리가 추가되어 있습니다. 아래의 순정 Hermes 파일 교체 절차를 그대로 적용하지 마세요. 내장 Tool 활성화·서버 영수증에는 별도 Core 반영이 필요합니다. [이번 통합 범위와 적용 방법](../docs/HERMES_ADAPTER_MAIN_SYNC.md)을 먼저 확인하세요.

### ESCALATE 사용자 응답과 Runtime 기록

Classic CLI의 지원 도구(`terminal`, `read_file`)에서 Adapter가 받은 이번 호출 승인은 `/result.user_decision = "ALLOW"`, 명시적 거부는 `"DENY"`로 보낸다. 타임아웃·취소·미지원 MCP·이전 기록에서는 필드를 생략한다. 중단 시에도 deny를 돌려주던 이전 Hermes에서는 거부 응답의 출처를 구분할 수 없어 이 값을 보내지 않는다. 승인 뒤 인자나 실행 조건이 바뀌면 ALLOW 응답과 NOT_EXECUTED가 함께 기록될 수 있다.

Runtime은 응답을 ACK의 `result_summary.user_decision`에 저장한다. 이 값은 사용자의 선택에 대한 감사 정보다. 정책 판정과 실제 실행 여부는 각각 별도로 기록한다. Console은 회사·평가 ID로 대응하는 Runtime 기록에서 사용자 응답을 읽는다. 최종 PD 판정 없이 끝난 호출은 Runtime 화면에서 확인한다.

배포 순서: 기존 Console DB에 `python -m console.db_tools migrate`로 migration 002를 적용하고 새 Runtime과 Console·projection worker를 올린 뒤, 호환 Hermes CLI와 Adapter를 반영한다. 구형 Runtime은 추가 콜백 필드를 거부한다.

# CONTRULER Hermes Agent Adapter

> **팀원 설치는 [docs/TEAM_INSTALL.md](docs/TEAM_INSTALL.md)부터 보세요** (2026-11-12 공식 진입점: 서버 운영자 준비, Hermes 확인·패치, 설치·설정, 설치 점검 `tools/ctrlai_install_check.py`, 영수증 `tools/ctrlai_receipt.py`). 일반 CLI 인수 시험은 [docs/TEAM_ACCEPTANCE_TEST.md](docs/TEAM_ACCEPTANCE_TEST.md)입니다. 아래 본문은 개발자용 상세 설명입니다.

CONTRULER의 Adapter는 Agent의 Tool Call(도구 실행 요청)과 실행 결과를 관측하고, Guard의 정책 평가·통제 결과를 기존 실행 경로에 적용합니다. 현재 구현은 Hermes Agent의 **사용자 Plugin**(원본 소스를 수정하지 않고 기능을 확장하는 모듈)이며, 실행 전 `pre_tool_call`과 결과 관측용 `post_tool_call` **Hook**(특정 실행 시점에 함수를 연결하는 인터페이스)을 등록합니다. `policy`는 개발용 HTTP 200 응답으로 실행 계속·차단, 제한된 사용자 승인·재개와 수정 안내를 처리합니다. `guard_control`은 native MCP의 PRE 접수 뒤 최종 `/control` 결과를 조회합니다. 두 모드의 승인·수정 절차 연결과 실행 결과 보고를 포함한 전체 연계는 아직 완료되지 않았습니다.

이 문서는 현재 구현된 CONTRULER Hermes Agent Adapter의 설치·실행·검증 방법을 안내합니다. 아래 명령은 소스 및 Hermes 동봉 문서에 근거한 사용 절차입니다. 이번 문서 갱신은 소스 정적 검토이며 설치·실제 CLI·Tool·테스트를 새로 실행하지 않았습니다.

내장(built-in) Tool은 Hermes 자체 도구이며, native MCP Tool은 MCP(Model Context Protocol, 외부 도구 연결 규약)를 통해 Hermes에 등록된 도구입니다. Guard 내부의 EV(Execution Evaluation)는 실행 요청 평가, PD(Policy Decision)는 정책 판단, EN(Enforcement)은 통제 지시 생성을 담당합니다. Decision은 Guard의 통제 판단으로, `ALLOW`는 계속, `DENY`는 차단, `ESCALATE`는 사용자 확인 요구, `TRANSFORM`은 수정된 새 요청 요구를 뜻합니다. Agent 실행을 관리하는 Hermes를 Host라고 부릅니다.

**현행화 기준(2026-11-04):** 팀 main `1bcf2e8`과 feature `ad2a99a`의 병합 중 Working Tree(현재 작업 파일)를 기준으로 외부 응답 계약 전환을 포함한 설명·파일 목록을 확인했습니다. 2절의 시험 수는 정적 정의 수이며, 11절의 Commit별 독립 시험·계약 전환 전 전체 회귀·전환 후 분리된 회귀 시험 기록을 구분합니다. 계약 전환 이후 분리된 회귀 시험을 실행했으며, 누적 621개 실행 사례는 577 PASS / 기존 4 FAIL / 0 ERROR / 18 SKIP / 22 BLOCKED입니다. 여러 차례 실행의 누적 집계이며 단일 전체 회귀 통과나 전체 시스템 E2E 검증 완료를 의미하지 않습니다. 2026-11-03의 ESCALATE 입력 PoC(개념 검증용 구현) 시험 기록은 당시 범위로 보존합니다.

**기존 현행화 기준(2026-10-29 이력):** `integration/adapter-handoff`의 `357d0e071fa413e23166934ca8cd7c365202ed48`. 이전 기준 `7bdb6b77c57c81917b6e2e90e00c27c73128deff`의 CTRLAI-51/52/56·Hermes 시험 소스 경로 설명을 보존하고, 당시 최신 main 병합 `b34c4af4f19f64d63040af76ed3b1c65496d83cd`의 pre_intake와 추가 공존 테스트를 반영한 기록입니다. 당시 문서 갱신에서는 파일·소스의 정적 검토만 수행했으며 테스트·서버를 실행하지 않았습니다. 아래 과거 통과 수치는 제공된 실행 기록입니다.

## 목차

1. [현재 구현 범위](#1-현재-구현-범위)
2. [디렉터리 구조](#2-디렉터리-구조)
3. [실행 환경 및 의존성](#3-실행-환경-및-의존성)
4. [Hermes 설치 및 사전 준비](#4-hermes-설치-및-사전-준비)
5. [Adapter Plugin 설치](#5-adapter-plugin-설치)
6. [Plugin 활성화 및 재시작](#6-plugin-활성화-및-재시작)
7. [Plugin Doctor 검사](#7-plugin-doctor-검사)
8. [Terminal Tool을 이용한 최소 검증](#8-terminal-tool을-이용한-최소-검증)
9. [로그 및 관측 상태](#9-로그-및-관측-상태)
10. [선택 사항: Gmail MCP 검증](#10-선택-사항-gmail-mcp-검증)
11. [검증 현황 및 제한 사항](#11-검증-현황-및-제한-사항)
12. [주의사항 및 문제 해결](#12-주의사항-및-문제-해결)

## 1. 현재 구현 범위

기본 설정은 `legacy` 관측 경로입니다. legacy에서 G3 시험이 비활성화됐다면 HTTP 요청을 보내지 않습니다. PRE는 관측 로그를 남기고, POST는 수신 필드를 내부 메모리에 보관합니다.

```text
Hermes Tool 실행 전
  → pre_tool_call
  → _on_pre_tool_call(...)
  → adapter_entry(...)
  → INFO 관측 로그

Hermes POST 이벤트 (실행 결과 또는 차단 결과 등)
  → post_tool_call
  → _on_post_tool_call(...)
  → PostToolObservation FIFO(먼저 들어온 순서로 꺼내는 큐)에 관측 결과 보관 (POST callback 동작 종료)

별도 로컬 호출: take_post_tool_observation() 호출 시 FIFO에서 하나씩 소비 가능
  ※ 자동 호출되지 않음. 자동 소비 및 Guard 결과 전송은 미구현
```

구현된 기능은 다음과 같습니다.

- `register(ctx)`에서 PRE 경로 하나와 별도 `post_tool_call` 관측 Hook 등록
- Tool 이름(`tool_name`) 및 호출 식별자(`tool_call_id`) 수신
- Tool Argument(호출 인자) 객체인 `args` 수신 및 Adapter 내부 전달
- `tool_call_id`, `task_id`, `session_id`, `turn_id`, `api_request_id` 수신 및 전달
- 입력값의 `PRESENT`, `EMPTY`, `NOT_PROVIDED`, `NULL`, `INVALID_TYPE` 상태 구분
- Argument 원문과 추가 식별자 4개(`task_id`, `session_id`, `turn_id`, `api_request_id`)의 원문을 출력하지 않는 관측 로그
- POST 필드 snapshot(수신값과 분리한 사본)·취득/캡처 상태·보호 한도·FIFO 소비·진단 카운터 구현
- Plugin unload 시 `ctx.on_unload()`로 보관 큐를 닫고 비움. 이후 늦게 도달한 POST는 저장하지 않음

정상 등록 시 PRE Hook 1개·POST Hook 1개·unload callback 1개가 등록됩니다. POST 등록은 PRE 모드 선택과 독립적이며 pre_intake·guard_control 및 설정 거부 경로에서도 유지됩니다. 유효한 policy 설정에서는 ESCALATE 재개를 위한 `tool_execution` middleware(실행 전후를 감싸는 처리)도 등록을 시도합니다. 이 등록 사실만으로 실제 Hermes 실행 중 callback 호출을 확인한 것은 아닙니다. 위 흐름도의 PRE callback은 기본 legacy 경로이며, 다른 모드에서는 아래 callback이 선택됩니다.

기본 관측 경로의 Hook은 `None`을 반환합니다. `_on_pre_tool_call()`에서 `adapter_entry()`로 전달하는 것만으로는 외부 서버 전송이 발생하지 않습니다.

### PRE 실행 모드와 개발용 시험

`policy`는 개발용 수신부에서 즉시 받은 결과를 적용하고, `guard_control`은 접수된 평가의 최종 결과를 따로 조회합니다. 한 모드를 선택하면 그 모드의 PRE 경로가 사용되며, 두 모드가 하나의 승인·수정 절차로 연결된 것은 아닙니다. 아래에서 Registry는 Host의 도구 등록부, Handler는 실제 도구 처리를 수행하는 함수, Identity는 등록 정보와 기준 Handler의 일치 여부를 뜻합니다.

모드 선택은 `__init__.py::register()`가 담당하며 policy에는 `_make_policy_router()`, pre_intake에는 `pre_intake.py::make_intake_router()`, guard_control에는 `guard_control.py::make_control_router()`를 사용합니다. `ctx.get_config()`로 읽는 Plugin 설정 키는 `ctrlai_execution_mode`, `ctrlai_guard_port`, `ctrlai_arsf_url`, `ctrlai_arsf_timeout_seconds`, `ctrlai_control_token`, `ctrlai_control_deadline_seconds`, `ctrlai_control_poll_seconds`입니다. 실제 사용자 설정을 넣는 위치는 사용할 Hermes 버전·홈·프로필에서 확인해야 하며, 테스트의 메모리 설정 대역과 구분합니다.

| 경로 | 활성화 조건 | Tool 범위·응답 및 오류 처리 |
| --- | --- | --- |
| legacy 기본 관측 | `ctrlai_execution_mode` 생략 또는 정확히 `legacy`, G3 비활성화 | 모든 전달 호출 관측 후 `None`. Guard Decision을 요구하지 않음 |
| legacy의 G3 시험 분기 | legacy에서 `CTRLAI_ADAPTER_G3_TEST_ENABLED=1` | Identity가 일치하는 정확한 `terminal/pwd`만 전송. 일치하는 Mock ACK 뒤 `None`; 대상 terminal의 설정·Identity·인자·전송·ACK 실패는 block. 다른 Tool은 기본 관측 유지 |
| policy 개발 경로 | 정확히 `policy`, `ctrlai_guard_port`가 bool이 아닌 정수 1..65535, G3 비활성화 | terminal/read_file 및 Identity가 확인된 native MCP. ALLOW는 계속, DENY·실패는 차단. ESCALATE의 사용자 승인·재개는 terminal/read_file의 지원 classic CLI 경로에 한정하며 native MCP 재개는 미지원. TRANSFORM은 원본을 차단하고 검증된 instruction을 Hook 차단 메시지로 전달 |
| pre_intake 개발 경로 | 정확히 `pre_intake`, 유효한 ARSF URL·Timeout, G3 비활성화 | native MCP의 PRE 접수 요청·202 검증·접수 기록. 성공·실패 모두 block이며 내장 Tool은 전송하지 않음 |
| guard_control 경로 (2026-10-30, 응답 1.0은 2026-11-02) | 정확히 `guard_control`, 유효한 ARSF URL·`ctrlai_control_token`·(선택) Timeout·deadline·poll, G3 비활성화 | pre_intake와 같은 PRE 접수 뒤 `GET …/{evaluation_id}/control`을 deadline(대기 시간 예산)을 사용해 조회. ARSF 통제 응답 `control_schema_version` "1.0"만 수용(이전 9키 응답·다른 버전은 block). READY + 유효한 ALLOW/CONTINUE + `tool_call`·`evaluation_id` 일치일 때만 `None`. DENY는 정책 차단. ESCALATE는 지원 classic CLI·검증된 실행 frame에서 1회 승인 후 원본 실행, 그 외 차단. TRANSFORM은 원본을 차단하고 검증된 instruction을 Agent의 Tool 결과로 전달. 새 호출은 별도 PRE·허가 필요. 그 외 전부 block. 설정·규칙은 [CHANGELOG](CHANGELOG.md) 2026-10-30·2026-11-02 항목 |
| 잘못된 모드·설정 | 미지원 모드, NULL·잘못된 타입·포트, 설정 조회 예외 등 | `_on_router_block()` 등록. 관측을 시도하고 정적 block 반환 |

모드·policy 포트는 등록 시 snapshot입니다. policy는 호출 시에도 G3 충돌과 Hook payload 또는 `args` 안의 `port` 주입을 거부합니다. Hermes `get_config()`가 설정 파일 읽기 오류를 키 누락으로 처리할 가능성까지 Adapter가 구별하지는 못합니다.

등록되는 PRE callback은 legacy/G3의 `_on_pre_tool_call`, policy의 `policy_router`, pre_intake의 `intake_router`, guard_control의 `control_router`, 설정 거부 시 `_on_router_block` 중 하나입니다. pre_intake의 URL·Timeout도 등록 시 확정하며 G3 비활성 조건은 호출 시에도 검사합니다.

G3는 독립 모드 문자열이 아니라 legacy의 선택적 개발 시험입니다. 현재 등록 Handler의 조회 시점 Identity를 확인한 내장 `terminal`의 정확한 `{"command":"pwd"}` 요청만 HTTP로 전송합니다. 설정은 Tool 인자가 아닌 로컬 시험 프로세스 환경에서 공급합니다.

- `CTRLAI_ADAPTER_G3_TEST_ENABLED`: 미설정 또는 `0`이면 비활성화, 정확히 `1`일 때 활성화
- `CTRLAI_ADAPTER_G3_TEST_PORT`: 활성화할 때 명시하는 시험 수신부 포트. 목적지는 `127.0.0.1`로 고정
- Plugin import·등록만으로는 전송하지 않으며, 다른 Tool은 기존 관측 경로를 유지

G3 활성화 값이 미설정·`0`·`1` 이외이거나 포트가 부적절하면 해당 terminal 시험을 차단합니다. policy와 동시에 활성화할 수 없습니다. policy는 `terminal`의 JSON 객체 인자와 `read_file`을 지원하며, 다른 내장 Tool은 전송 대상이 아닙니다. 명령이 `pwd`라는 이유로 허용하는 자체 정책은 없고, 지원 Tool도 Guard 결과와 실행 경로 검증에 따라 계속하거나 차단합니다.

요청 생성·검증·직렬화와 실제 HTTP 전송을 구현했습니다. 현재 개발용 요청 본문은 `request_id`, `session_id`, `call_id`, `tool`, `arguments`, `context` 여섯 필드입니다. `request_id`는 Adapter가 독립 생성하며 Hermes의 `api_request_id`와 혼용하지 않습니다. Session/Call ID는 Hook의 `session_id`와 `tool_call_id`를 보존합니다. `request.py::build_request()`는 인자의 분리된 JSON snapshot을 만들며 내장/MCP 형식을 지원합니다. G3는 terminal/pwd만, policy는 terminal/read_file 및 native MCP 식별 경로를 사용합니다. context는 현재 `data_source`만 전달하며, 관측한 다른 실행 식별자를 모두 Guard context로 보내는 것은 아닙니다.

MCP는 `hermes_registry.py::observe_registered_mcp_identity()`가 이미 로딩된 Registry·서버 매핑·Handler closure를 조회합니다. Hook의 등록 이름을 조회 키로 유지하고, 요청에는 원래 Tool 이름과 서버명을 전달합니다. 임의 이름 역파싱만으로 식별하지 않으며, 이 매핑은 개발용 계약 후보입니다. Utility Handler나 확인할 수 없는 내부 구조는 거부합니다. Identity 일치는 조회 시점 사실이며 최종 Handler·인자 고정을 보장하지 않습니다.

[Guard 개발용 수신부](../guard_api/receiver.py)는 `POST /v1/runtime/evaluations`에서 요청을 검증합니다. processor가 없으면 HTTP 200의 `mock_received: true`와 세 ID를 반환합니다. **이 ACK는 요청 수신 확인이며 ALLOW/DENY 또는 평가·집행 결과가 아닙니다.** G3는 일치하는 ACK 뒤 `None`을 반환합니다. 명시적으로 주입한 시험 processor가 있으면 제한된 EN 정상 결과를 HTTP 200으로 반환할 수 있고, processor 오류는 정상 결과 없이 연결을 닫습니다. Receiver 자체에 실제 EV/PD 평가·Tool 실행·Runtime State 갱신은 없습니다.

### policy 통제 응답과 Hook 차단

`policy_transport.py::send_policy_request()`는 `127.0.0.1`의 명시된 포트로 한 번 전송합니다. HTTP 200·JSON 형식·응답 크기·세 ID 일치를 검사하며, 다음 조합만 수용합니다.

| 응답 | policy Hook 동작 |
| --- | --- |
| `tool_call`의 `request_id/session_id/call_id` 일치 + `ALLOW/CONTINUE` | `allow_hook.py`가 다시 검사한 뒤 `None` 반환, Hermes 후속 경로 계속 |
| 같은 ID의 `DENY/BLOCK` | 정적 `{"action":"block", ...}` 반환 |
| 같은 ID의 정상 `ESCALATE/REQUEST_USER_DECISION` | terminal/read_file은 지원되는 classic CLI(기존 터미널 대화 화면)에서 승인·거부를 요청. `once`라도 현재 Call에 대응하는 실행 문맥(Call frame)과 Registry 검증 함수(wrapper)를 확인해야 재개. 거부·미지원 경로는 차단하며 native MCP는 승인 입력 없이 차단 |
| 같은 ID의 정상 `TRANSFORM/REQUEST_REVISION` | 원본 Tool Call을 PRE에서 차단하고 `transform.instruction`을 그대로 Hook 차단 메시지로 반환. 새 요청의 생성 여부는 Agent 동작에 따름 |
| HTTP 202 ACK, HTTP 200 Mock ACK, 미지원 Decision, 잘못된 JSON·구조·ID | 정상 통제 결과로 수용하지 않고 block |
| 연결 거부·Timeout·응답 유실·기타 처리 오류 | 정상 Decision을 만들지 않고 block |

**외부 통제 응답 계약:** 정상 결과의 공통 최상위 필드는 정확히 `tool_call`, `decision_id`, `evaluation_id`, `decision`, `directive`의 5개입니다. `tool_call`에는 정확히 `request_id`, `session_id`, `call_id` 세 필드가 들어갑니다. `decision_id`와 `evaluation_id`는 판단·평가를 추적하기 위한 식별자입니다.

| Decision | directive | 정확한 최상위 필드 집합 |
| --- | --- | --- |
| `ALLOW` | `CONTINUE` | 공통 5필드 |
| `DENY` | `BLOCK` | 공통 5필드 |
| `ESCALATE` | `REQUEST_USER_DECISION` | 공통 5필드 + `message` (6필드) |
| `TRANSFORM` | `REQUEST_REVISION` | 공통 5필드 + `transform` (6필드) |

Receiver와 policy Transport는 Decision별 필드 집합과 조합을 검사합니다. 3필드 ALLOW/DENY, 추적 ID가 일부만 있는 4필드, 필수 필드 누락·추가 필드·혼합 payload는 거부합니다. 추적 ID는 정확한 문자열 타입이고 비공백이며 UTF-8로 인코딩할 수 있어야 합니다. 세 Call ID는 현재 요청과 정확히 일치해야 하며, ID를 생성·보정하거나 공백을 제거하지 않고 원문을 보존합니다. Hook도 실행 계속을 반환하기 전에 정확한 5필드·`ALLOW/CONTINUE`·세 Call ID·추적 ID 형식을 재검증합니다. sender를 시험 대역으로 바꿔도 잘못된 결과를 실행 허가로 취급하지 않습니다.

개발용 policy 직접 호출 경로에는 `evaluation_id`의 독립적인 기대값이 없습니다. Receiver·Transport·Hook의 존재·형식 검사는 실제 평가에 대한 귀속까지 검증한 것이 아닙니다. 반면 guard_control은 PRE 접수 기록의 `evaluation_id`와 최종 응답을 대조합니다. 공통 필드 모양이 같아도 실행 경로와 검증 근거는 다릅니다.

EN의 내부 중간 결과용 `build_allow_deny_result()`는 3필드를 사용할 수 있지만 외부 Adapter 응답이 아닙니다. 외부 결과용 공통 `build_adapter_result()`는 위 5필드 또는 6필드를 생성합니다. policy와 개발 Receiver는 외부 3필드 ALLOW/DENY를 병행 수용하거나 5필드 오류를 3필드로 낮추는 fallback을 제공하지 않습니다.

**ESCALATE 개발용 계약:** 최상위 키는 정확히 다음 6개이며, Decision/Directive 조합은 `ESCALATE/REQUEST_USER_DECISION`만 수용합니다. 누락·추가 최상위 필드와 다른 Decision의 혼합 payload는 거부합니다.

| 필드 | `policy_transport.py`의 검증 조건 |
| --- | --- |
| `tool_call` | 정확히 `request_id`, `session_id`, `call_id` 세 키. 각 값은 비공백·UTF-8 인코딩 가능한 문자열이며 전송한 요청의 세 ID와 정확히 일치 |
| `decision_id` | 정확한 문자열 타입, 빈 문자열·공백만 있는 값 거부, UTF-8 인코딩 가능 |
| `evaluation_id` | `decision_id`와 같은 문자열 검증. 요청에 독립적인 평가 ID가 없으므로 원본 평가와의 동일성 검증은 아님 |
| `decision` | 정확히 `ESCALATE` |
| `directive` | 정확히 `REQUEST_USER_DECISION` |
| `message` | 객체이며 아래 `title`, `risks`, `unchecked` 조건 충족 |

`message.title`은 길이 1 이상의 문자열입니다. `risks`와 `unchecked`는 각각 길이 1 이상 문자열들의 배열이며, 한쪽 빈 배열은 허용하지만 둘 다 비어 있으면 거부합니다. message 문자열의 공백만 있는 값은 길이 0과 다르게 취급합니다. message 내부 추가 필드·중첩 값과 배열 순서·중복·공백·Unicode는 보존하며 PD 문구를 재작성하거나 요약하지 않습니다. 전체 JSON의 중복 키·비표준 숫자·비유한 숫자와 message의 잘못된 UTF-8 문자열·키를 거부합니다. ID를 trim·normalize·생성·대체하지 않습니다.

**TRANSFORM 개발용 계약:** 최상위 키는 정확히 `tool_call`, `decision_id`, `evaluation_id`, `decision`, `directive`, `transform`의 6개입니다. 조합은 `TRANSFORM/REQUEST_REVISION`이며, 세 Call ID 일치와 trace ID(판단·평가 추적 식별자)의 문자열 검증은 ESCALATE와 같습니다. `message`를 함께 담거나 추가 최상위 필드를 보내면 거부합니다.

| transform 필드 | 검증·보존 조건 |
| --- | --- |
| `operation` | 정확히 `TARGETS_REDUCE` |
| `target` | 키는 필수, 문자열 또는 null |
| `max` | 0 이상 정수. `1.0`처럼 소수부 없는 JSON 수도 허용하며 bool·분수는 거부 |
| `current` | 생략·null 또는 `max`와 같은 0 이상 정수 조건 |
| `instruction` | 길이 1 이상 문자열. 공백·Unicode를 바꾸지 않고 전달 |

transform 내부 추가 필드도 보존하며 잘못된 JSON·비유한 수·UTF-8·중복 키는 거부합니다. 이 검사는 수정 지시의 구조를 확인하는 것으로, Adapter가 대상 목록을 줄이거나 정책을 다시 판단한다는 뜻이 아닙니다.

HTTP 200만으로 허용하지 않으며, EV의 202 접수 응답도 실행 허가가 아닙니다. Content-Type과 UTF-8 JSON을 검증합니다. Transport 기본 2초는 소켓 비활동 Timeout이고 전체 deadline이 아닙니다. 응답 상한은 전체 전송 본문 기준 16 KiB이며 재시도·redirect·proxy·G3 fallback은 없습니다. loopback 주소·Timeout·전송 한도는 개발용 전송 규칙이며, 정규 API의 인증·배포·전체 연계는 별도 범위입니다. PRE Hook은 Hermes에 계속/차단을 반환합니다. ESCALATE 재개 시에는 Host의 기존 Registry 경로에 설치한 wrapper가 검증 후 원래 Handler에 위임하며, 별도로 Tool을 실행·재생하거나 MCP Proxy로 동작하지 않습니다. 해당 callback에서의 실패 차단이 Hermes 기반시설 전체 또는 모든 Tool 경로의 보호를 보장하는 것은 아닙니다.

#### ESCALATE: 사용자 확인과 제한적 원본 재개

`ESCALATE/REQUEST_USER_DECISION`은 실행 전에 사용자 확인이 필요하다는 뜻입니다. policy의 terminal/read_file에서는 응답의 6필드와 원본 세 Call ID를 재검증한 뒤 현재 classic CLI callback을 확인합니다. 승인 판단 전에는 원본 Handler로 진행하지 않습니다. native MCP는 이 승인 입력 경로를 사용하지 않고 차단합니다.

승인 대상은 Tool 이름·Guard에 보낸 Arguments의 분리된 JSON snapshot(원본과 분리 보관한 값)·현재 실행의 다섯 ID(`task_id`, `session_id`, `tool_call_id`, `turn_id`, `api_request_id`)에 대응시킵니다. `terminal_resume.py::TerminalResume`은 실행 중인 한 Call의 수명을 나타내는 **Call frame**을 유지하고, Registry의 원래 Handler 앞에 검증 함수를 두는 **Registry wrapper**를 임시 등록합니다. 기존 `allow_tool_override` 권한과 동기 Handler·현재 스레드·등록 정보가 맞아야 하며 Adapter가 이 권한이나 설정을 자동 변경하지 않습니다.

CLI 확인에는 Hermes v0.22.2의 이미 로딩된 내부 callback·소유 객체·실행 중인 UI와 event loop·대화형 환경 검사가 필요합니다. 기존 `plugins.hook_callback_timeout`의 유효값은 숫자 `0`이어야 합니다. 이는 입력 대기 시간이 0초라는 뜻이 아니라 별도 PRE worker timeout 경로를 비활성화한다는 뜻입니다. 다른 Hermes 버전의 호환성을 보장하지 않습니다.

callback의 command에는 `CONTRULER: Allow once may run this Tool after validation.`을 넣고, description에는 대상 Tool·Arguments와 원본 message 전체를 JSON으로 전달합니다. `allow_session=False`, `allow_permanent=False`로 `once/deny`를 요청하며 `action="approve"`, `request_tool_approval()`·기본 승인 캐시·별도 stdin fallback을 사용하지 않습니다. 입력 구간은 Host의 `human_wait_window()`로 집계하며 Host approval session key·중복 대기·상한 규칙을 따릅니다.

`once`는 현재 frame과 임시 wrapper가 유효할 때만 재개로 이어집니다. wrapper는 현재 Call·실행 ID·Arguments·기준 Handler·중단 상태를 다시 확인하고 승인 권한을 한 번만 소비합니다. 원래 Handler에는 확인된 Arguments의 새 snapshot을 넘깁니다. 승인 후 Guard/PD에 다시 평가를 요청하거나 새 Tool Call을 발행하는 방식은 아닙니다. 거부·취소·지원하지 않는 선택·오류 또는 검증 실패는 차단하며 다른 Call이 승인을 재사용하지 못합니다. 지원 frame이 없는 직접 dispatch 등에서는 승인 입력이 있어도 재개할 수 없습니다. frame 종료 시 승인을 취소하고 등록 해제와 실행 문맥 정리를 수행합니다.

구현·검증 범위는 **terminal/read_file의 단일 순차 classic CLI·Registry 경로**에 한정됩니다. 사용자 제공 실제 CLI 기록과 합성 Host(실제 Tool 대신 시험용 처리 함수를 연결한 실행 환경) 시험은 11절에서 구분합니다. 모든 built-in 재개, native MCP 승인·재개, 나중 Registry 재등록·직접 Handler 호출·비동기/병렬 경로 및 취소 경쟁의 보호는 미지원 또는 추가 검증 대상입니다. 특히 다른 PRE Hook이 Handler를 나중에 재등록해 wrapper를 우회하는 사례는 과거 합성 시험에서 재현된 미해결 경계이며, 단순 미검증 항목과 구분합니다. 전체 Hermes 실행 경로 보호와 정규 EV→PD→EN 종단 간 검증을 입증하지 않습니다. message 전체를 callback에 전달해도 패널 높이에 따른 생략이나 사용자의 전체 열람까지 확인된 것은 아닙니다.

**과거 입력 PoC 기록:** 승인 재개 추가 전에는 `once`, `deny`, timeout·취소 등 모든 결과를 차단했습니다. 당시 Deny·Allow once 화면과 같은 Call ID의 terminal/pwd 차단 결과를 확인한 기록은 보존하되, 현재 지원 경로의 동작으로 일반화하지 않습니다. 이 기록은 실제 Handler 미진입의 독립 관측도 아닙니다.

개발용 [dev_escalate_guard.py](tests/dev_escalate_guard.py)는 기존 EN builder와 개발 Receiver로 terminal/pwd, 고정 printf 명령, 제공된 read_file fixture(시험용 고정 입력 자료)에 합성 ESCALATE를 반환합니다. 실제 EV/PD 평가가 아니며 다른 요청은 정상 ALLOW/DENY로 바꾸지 않고 거부합니다.

#### TRANSFORM: 원본 차단과 새 요청 안내

`TRANSFORM/REQUEST_REVISION`은 원본을 실행하지 않고 수정된 새 요청을 요구한다는 뜻입니다. policy는 ID·응답 계약을 검증한 `transform.instruction`을 `{"action":"block","message": instruction}`으로 반환합니다. Host가 이 메시지를 Tool Result(도구 호출 결과) 경로로 Agent에 전달합니다. Adapter는 원본 Arguments를 직접 수정하거나 별도로 Tool을 실행하지 않습니다.

Agent가 새 Call을 생성하면 그 Call은 기존 PRE 경로에서 별도 Guard 평가를 받습니다. Adapter는 새 PRE마다 request ID를 생성하고 Host의 Call ID를 보존하지만, 모델의 수정 요청 생성이나 다른 Call ID 발급을 보장하지 않습니다. 범용 원본–수정 Call 연결 저장소·반복 수정 제어도 구현하지 않았습니다.

사용자 제공 실제 CLI 기록에서는 read_file에 대한 합성 TRANSFORM 뒤 모델이 수정된 Arguments와 다른 Call ID·request ID의 새 Call을 만들었고, 새 PRE가 개발 Guard에 도달해 합성 DENY를 받았습니다. 실제 CLI의 원본 Handler 진입 0회를 독립 계측한 결과는 아닙니다. [dev_transform_guard.py](tests/dev_transform_guard.py)는 한 원본/수정 요청 쌍만 허용하는 fixture이며, `offset=1` 추가는 JSON 인자 차이를 만들지만 실제 TARGETS_REDUCE 대상 목록 축소를 증명하지 않습니다. 현재 fixture는 최초 TRANSFORM을 6필드, 후속 DENY를 후속 요청의 세 Call ID에 대응하는 5필드로 생성합니다. 두 결과의 추적 ID는 명시적인 합성 PD 입력에서 제공하며 실제 정책 재평가나 평가 귀속의 증거가 아닙니다. 이 계약 전환 후 실제 CLI 시험은 새로 수행하지 않았습니다.

native MCP도 원본 차단·instruction 반환 코드는 있지만 실제 모델의 수정 재요청은 미검증입니다. Hermes가 MCP Tool Result를 신뢰하지 않는 외부 데이터(untrusted data)로 감쌀 수 있어 안내문 보존이 모델의 지시 이행을 보장하지 않습니다. 실제 대상 목록 축소·실제 PD의 새 정책 평가·모든 Tool에서 같은 Agent 행동 및 정규 종단 간 연결은 검증되지 않았습니다.

### pre_intake PRE 접수와 차단

[pre_intake.py](hermes_plugin/ctrlai_adapter/pre_intake.py)는 명시적 설정으로 선택하는 개발 단계의 PRE 접수 경로입니다. 최신 main에서 추가된 구현과 조건은 [CHANGELOG](CHANGELOG.md)에 기록돼 있습니다. 기존 Registry Identity helper로 native MCP를 식별하고, 원래 Tool 이름·서버명과 Session/Call ID를 보존한 요청을 생성해 설정된 ARSF 기본 주소의 `POST /v1/runtime/evaluations`로 전송합니다. built-in Tool과 Tool Search 브리지는 이 시험 경로의 전송 대상이 아닙니다.

| Plugin 설정 | 기본값·허용 조건 |
| --- | --- |
| `ctrlai_execution_mode` | 정확히 `pre_intake`를 명시. 생략하면 legacy이며 새 경로가 활성화되지 않음 |
| `ctrlai_arsf_url` | 기본값 없음. ASCII 기본 주소를 명시하며 길이 512자 이하·앞뒤 공백 없음. `http` 또는 `https`, host 필수, userinfo·query·fragment·세미콜론 금지. path는 없거나 `/`만 허용 |
| URL의 port | 생략 시 HTTP 80·HTTPS 443. 명시 시 1..65535 |
| `ctrlai_arsf_timeout_seconds` | 생략 시 5초. bool을 제외한 유한한 int/float, 0.1..60초. 소켓 Timeout이며 전체 평가 완료 대기 시간이 아님 |
| G3 조건 | `CTRLAI_ADAPTER_G3_TEST_ENABLED`가 미설정 또는 정확히 `0`. 등록·호출 시 충돌을 거부 |

CHANGELOG가 안내하는 설정 위치는 `plugins.entries.ctrlai_adapter.settings`입니다. 실제 설정 파일·홈·프로필은 사용할 Hermes에서 확인하며, URL을 Tool 인자에서 받지 않습니다. 잘못된 URL·Timeout·G3 충돌은 허용으로 우회하지 않고 차단 경로를 유지합니다.

평문 HTTP는 `localhost` 또는 loopback IP에만 허용합니다. HTTPS는 원격 host도 허용하며 시스템 CA 저장소·호스트명·인증서 검증을 사용하고 검증 비활성화 옵션은 제공하지 않습니다. **PRE 접수의 요청 주체 인증 토큰·mTLS는 미구현**입니다. guard_control의 `/control` 조회용 Bearer 토큰과는 범위가 다릅니다. HTTPS 지원은 실행 허가나 운영 업무 통제 완료를 뜻하지 않습니다.

`send_pre_request()`는 JSON 접수 응답의 HTTP 202와 `request_id`, `session_id`, `call_id`, `evaluation_id`, `status`, `status_url`의 정확한 필드 집합을 검사합니다. 세 요청 ID는 전송한 기록과 일치해야 하며 evaluation ID 형식·상태·URL 필드 타입도 검사합니다. 반복 접수의 evaluation ID도 기존 값과 같아야 합니다. HTTP 200을 포함한 비202 응답은 접수 성공으로 수용하지 않고, 잘못된 형식·ID·통신 오류도 실패로 처리합니다. `status="FAILED"`는 평가 실패로 구분하지만 다른 접수 상태나 `PEI_READY`도 실행 허가가 아닙니다. 구현된 성공·실패 반환 경로 모두 `action: block`을 반환하고, 이를 정책 DENY Decision으로 표현하지 않습니다. 실제 차단 집행은 Hermes 경로에 의존합니다.

`IntakeStore`는 router별 프로세스 메모리 저장소입니다. 같은 Session/Call과 같은 입력의 반복 호출에는 최초 요청 바이트·request ID를 재사용하고, 입력이 달라지면 전송하지 않습니다. 기본 한도는 256건·직렬화 요청 바이트 합 8 MiB, 단일 요청 256 KiB이며 응답 상한은 16 KiB입니다. 반복 사용 기록을 뒤로 이동하고 한도 초과 시 오래된 기록부터 제거합니다. 전체 프로세스 메모리 보장이 아니며, 기록 제거·재시작 후 같은 호출은 새 request ID로 전송돼 ARSF에서 409로 거부될 수 있습니다. 이때의 멱등성(반복 요청을 같은 논리 호출로 취급하는 성질) 범위는 후속 검토가 필요합니다.

`fetch_evaluation_status()`는 별도 호출 시 설정된 주소의 `GET /v1/runtime/evaluations/{evaluation_id}`를 사용해 ID를 검사하고 기록의 상태·실패 사유를 갱신합니다. 접수 응답의 `status_url`은 따라가지 않습니다. pre_intake Hook의 자동 polling(주기적 상태 조회), 최종 Decision 대기·연결, 실행 결과 보고는 구현하지 않았습니다. 실제 ARSF·Static Profile Server와 Catalogue 준비 조건은 CHANGELOG를 참고하며, 아래 Mock 시험으로 실제 환경 연결을 검증했다고 해석하지 않습니다.

### guard_control: 접수 후 최종 통제 결과 조회

**policy는 HTTP 202를 최종 통제 결과로 거부하고, pre_intake는 HTTP 202를 접수증으로 검증한 뒤에도 차단합니다.** **guard_control**([guard_control.py](hermes_plugin/ctrlai_adapter/guard_control.py))은 같은 PRE 접수 뒤 ARSF의 최종 통제 결과(schema 1.0)를 검증합니다. ALLOW/CONTINUE는 기존 실행 게이트를 통과해야 실행됩니다. ESCALATE/REQUEST_USER_DECISION은 지원 classic CLI·현재 실행 frame의 검증된 1회 승인에 한해 원본 호출을 계속합니다.

TRANSFORM/REQUEST_REVISION은 원본을 차단하고 검증된 `transform.instruction`을 policy와 공통인 `{"action":"block","message": instruction}`으로 반환합니다. Hermes의 `agent/tool_executor.py`는 이를 `{"error": instruction}` Tool 결과로 대화에 추가하며, 턴 루프는 다음 모델 호출로 이어집니다. Adapter가 인자를 수정하거나 원본을 재실행하지 않습니다. 모델이 새 Tool Call을 만들면 같은 session ID와 새로운 call/request/evaluation ID로 기존 PRE를 다시 통과합니다. 새 결과가 DENY 또는 TRANSFORM이면 실행하지 않으며, 이전 허가·Permit을 승계하지 않습니다. instruction은 Hermes의 기존 `untrusted_tool_result` 보호 포장을 유지한 Tool 결과로 전달됩니다. 실제 LLM의 지시 준수는 별도 검증 대상입니다.

전체 후속 평가 흐름에는 `ctrlai_result_token`으로 켠 guard loop가 필요합니다. 원본은 `NOT_EXECUTED`, Hermes POST `blocked`, `/result` ACK로 정산하고, 다음 PRE는 이 정산 뒤에 진행됩니다. ACK 실패는 세션을 차단합니다. loop 없이도 수정 지시는 전달하지만 원본 결과가 정산되지 않아 실제 ARSF에서 다음 호출이 `SESSION_BUSY`가 될 수 있습니다. 응답 버전 불일치·ID 불일치·변조·예외에는 기존 fail-closed를 유지합니다.

guard_control은 기본으로 native MCP만 대상으로 하며 built-in Tool은 전송 없이 차단합니다. `ctrlai_builtin_agent_id`(guard loop 필요)를 설정하면 Hermes 내장 Tool도 같은 loop로 통제합니다(아래 표와 [docs/BUILTIN_TOOL_CONTROL.md](docs/BUILTIN_TOOL_CONTROL.md)). `ctrlai_execution_mode: guard_control`과 기존 ARSF URL·socket timeout을 사용하고 다음 설정을 추가로 읽습니다.

| Plugin 설정 | 조건 |
| --- | --- |
| `ctrlai_control_token` | 필수. ARSF의 통제 조회 토큰과 일치해야 하며 공백 없는 인쇄 가능 ASCII, 512자 이하. PEI 읽기·결과 보고 토큰과 구분 |
| `ctrlai_control_deadline_seconds` | 기본 10초, 유한한 수 0.5..60. PRE 전송 전부터 계산하는 조회 시간 예산 |
| `ctrlai_control_poll_seconds` | 기본 0.25초, 유한한 수 0.05..5이며 deadline보다 작아야 함 |
| `ctrlai_builtin_agent_id` | 선택(2026-11-12). SPS `HERMES_BUILTIN` 출처 agent id = Contruler 서버 `ARSF_BUILTIN_AGENT_ID`. 값은 Contruler 운영자에게 받음. 설정하면 Registry로 실행되는 Hermes 내장 Tool을 PRE `{origin: built_in, tool_name, agent_id}`로 보내고 ALLOW/CONTINUE일 때만 1회 실행·정산. `ctrlai_result_token` 필요 |
| `ctrlai_builtin_tools` | 선택. 통제할 내장 Tool 이름 목록(단계적 적용). 없으면 식별 가능한 모든 내장 Tool. agent id 없이 쓰면 설정 거부(모든 Tool 차단) |
| `ctrlai_receipt_dir` | 선택(2026-11-12). 절대 경로. guard loop가 정산한 호출마다 `<세션>.jsonl`에 영수증 한 줄(세션·호출·평가 ID, 출처, 결정, Handler 진입, 실행·미실행, ACK; 인자·결과·토큰 없음). loop 필요, 잘못된 경로면 설정 거부. 읽기: `tools/ctrlai_receipt.py` |

`/control` 본문은 정확히 `control_schema_version`, `evaluation_id`, `control_status`, `result`, `failure`를 가집니다. 버전은 문자열 `"1.0"`만 받습니다. `PENDING`은 result/failure가 null이며 간격을 두고 조회하고, `FAILED`는 정상 결과 없이 failure의 `code`, boolean `retryable`, `stage`(evaluation/decision/enforcement)를 검증합니다. `READY`는 failure 없이 정상 result를 가져야 합니다. result의 공통 5필드(`tool_call`, `decision_id`, `evaluation_id`, `decision`, `directive`)에 ESCALATE는 message, TRANSFORM은 transform이 추가됩니다. 세 Call ID와 envelope·result의 evaluation ID를 접수 기록과 대조하고 payload 구조를 검사합니다. 정상 결과와 실패는 `IntakeRecord.control_view()`로 복사해 조회할 수 있습니다.

`deny`, `failed`, `timeout`, `structure`, `unsupported_version`, `transport_failed`, 접수 실패 등은 서로 다른 진단이며 모두 같은 정책 DENY로 바꾸지 않습니다. ARSF에 Decision 공급자가 없으면 기본 허용 없이 FAILED가 됩니다. 현재 schema 1.0은 WARN 결과를 정의하지 않으며 기존처럼 구조 오류로 차단합니다. 승인 환경 미지원은 `user_decision_unsupported`, 검증된 TRANSFORM 안내 반환은 `revision_requested`로 기록합니다. 이 값은 로컬 진단이며 서버의 decision/directive는 그대로 보존합니다. loop가 켜지면 기존 LinkTable·POST·`/result` 경로로 정산합니다. 시간 예산과 Host Hook timeout의 관계 및 지연 응답 경계는 실제 설치 환경에서 별도 검증해야 합니다.

### POST 관측과 실행 근거

`_on_post_tool_call()`은 `PostToolObservation`에 다음 필드를 보관하며 반환값은 `None`입니다. 결과 파싱·PRE 매칭·Guard 보고는 하지 않습니다.

- `tool_name`, `args`, `result`(문자열 또는 dict)
- `task_id`, `session_id`, `tool_call_id`, `turn_id`, `api_request_id`
- `duration_ms`, `status`, `error_type`, `error_message`, `middleware_trace`, `telemetry_schema_version`

| 구분 | 내용 |
| --- | --- |
| `field_states` | 알려진 모든 필드의 `NOT_PROVIDED / NULL / INVALID_TYPE / EMPTY / PRESENT`. 취득 상태이지 실행 판정이 아님 |
| `capture_states` | 별도의 `NOT_PROVIDED / CAPTURED / CAPTURE_FAILED` |
| `capture_errors` | `BYTE_LIMIT / NODE_LIMIT / DEPTH_LIMIT / UNSUPPORTED_TYPE / COPY_ERROR` 등 고정 사유. 실패한 값은 `fields`에 보관하지 않음 |

알려진 필드만 capture하며 추가 Hook 키는 무시합니다. native 컨테이너를 분리 복사하고, 한 필드의 실패 때문에 다른 필드의 취득 사실을 없애지 않습니다. 원문 결과·인자는 내부 메모리에 남을 수 있으므로 소비자는 레코드를 로그로 출력하지 않아야 합니다. `repr`은 원문을 생략합니다.

`_PostObservationBuffer`는 Lock으로 capture·입장을 직렬화합니다. `take_post_tool_observation()`은 FIFO에서 하나를 제거해 반환하며, 비었으면 `None`입니다. 순서는 요청 순서가 아닌 enqueue 순서입니다. 원래 Session/Call ID를 보존하지만 보정·중복 제거·PRE 연결을 하지 않습니다. 큐가 비었거나 POST가 없다는 사실은 미실행 증거가 아닙니다.

| 기본 보호 항목 | 현재 값 |
| --- | ---: |
| 보관 레코드 | 64건 |
| 결과 필드 | 1 MiB |
| 레코드 전체 | 2 MiB |
| 큐 전체 | 16 MiB |
| 필드 복사 깊이 | 64 |
| 필드 복사 노드 | 10,000 |

초과 시 필드 capture 실패 또는 신규 레코드 거부로 기록하며 기존 큐를 밀어내지 않습니다. 바이트는 Python 객체 크기 기반 계산이며 wire 크기·프로세스 RSS 보장이 아닙니다. 운영 적정성은 미검증입니다. `read_post_tool_observation_diagnostics()`는 고정 사유·카운터를 읽을 뿐 소비 성공이나 ACK를 확인하지 않습니다. unload에서는 대기 원문을 비우고 늦은 capture를 거부합니다.

`assess_post_tool_execution()`은 `handler_entry`, `external_request`, `external_effect`를 나누되 현재 입력만으로는 모두 `EXECUTION_UNKNOWN`을 유지합니다. `evidence_scope`는 `POST_OBSERVATION_ONLY`입니다. `ok`, 결과 존재, `blocked/plugin_block`도 외부 실행·효과나 정책 DENY 원인을 독립 증명하지 못합니다. `evidence`와 `unknown_reasons`로 관측과 한계를 남깁니다. POST는 Hermes 경계의 결과이며 순차 변환·MCP 렌더링·합성 오류가 개입할 수 있어 원래 MCP wire 응답과 같다고 가정하지 않습니다.

pre_intake에서도 같은 POST callback과 FIFO를 등록하지만 PRE 접수 저장소와 자동 연결하지 않습니다. POST callback은 Hermes가 전달한 이벤트만 관측하며 `evaluation_id`를 이용한 자동 POST 보고는 없습니다. POST FIFO는 모듈 단위이고 unload 시 close·비우기를 수행하지만, router별 PRE `IntakeStore`에는 명시적인 unload close/clear 경로가 없습니다. PRE 상태 수명은 추가 결정 사항이며, 이 차이만으로 메모리 누수나 보안 취약점이 확정된 것은 아닙니다.

**POST Guard 보고 생산자·전송과 결과 보고 ACK(보고 접수 확인)·Runtime State(호출 이력과 실행 상태) 반영 완료 확인은 미구현입니다.** 로컬 capture·FIFO 소비·평가는 이 기능들의 완료가 아닙니다. guard_control의 최종 통제 조회 코드는 구현됐지만, 운영 주소·인증·평가/Policy/Runtime State 전체 연계와 공통 API 계약 정합성은 미완료입니다. 외부 통제 결과의 5필드/6필드 계약 적용과 운영 API 전체의 정합성은 구분하며, 개발용 `guard_api/`의 배치·소유권과 전체 연결은 추가 협의 대상입니다. 전체 시스템의 목표와 모듈 책임은 [프로젝트 README](../README.md)를 참고해 주세요.

## 2. 디렉터리 구조

```text
adapter/
├── README.md
├── CHANGELOG.md
├── HANDOFF.md
├── docs/
│   ├── ARSF_PRE_INTAKE.md
│   ├── BUILTIN_TOOL_CONTROL.md
│   ├── HERMES_MCP_COMPATIBILITY.md
│   ├── TEAM_INSTALL.md            # 팀원 설치 공식 진입점
│   └── TEAM_ACCEPTANCE_TEST.md    # 일반 CLI 인수 시험
├── tools/
│   ├── ctrlai_install_check.py    # 설치 점검(읽기 전용)
│   └── ctrlai_receipt.py          # 세션 영수증 보기
├── hermes_plugin/
│   └── ctrlai_adapter/
│       ├── __init__.py
│       ├── plugin.yaml
│       ├── request.py
│       ├── mock_transport.py
│       ├── policy_transport.py
│       ├── pre_intake.py
│       ├── guard_control.py
│       ├── guard_loop.py
│       ├── receipts.py
│       ├── allow_hook.py
│       ├── terminal_resume.py
│       ├── terminal_identity.py
│       ├── hermes_registry.py
│       ├── g3_trial.py
│       └── synthetic_terminal.py
└── tests/
    ├── mock_guard_receiver.py
    ├── live_mock_receiver.py
    ├── dev_escalate_guard.py      # 합성 ESCALATE 개발 수신부
    ├── dev_transform_guard.py     # 합성 TRANSFORM → DENY 개발 수신부
    ├── fixtures/
    │   └── ctrlai48_read_file.txt # 내용이 고정된 비민감 시험 자료
    └── test_*.py                  # 23개 테스트 파일, 아래 목록 참조

guard_api/
├── receiver.py
└── test_receiver.py
```

| 파일 | 구분·역할 |
| --- | --- |
| `README.md` | 설치·사용·검증 안내 |
| `CHANGELOG.md` | pre_intake·guard_control의 제품 변경·설정·제한과 시험 하네스·검증 이력 |
| `HANDOFF.md` | 통합 이력·제공된 회귀 기록·미완료 및 인수인계 사항 |
| `hermes_plugin/ctrlai_adapter/__init__.py` | 실행 코드: PRE Router·POST 관측/보관/평가·unload 정리 |
| `hermes_plugin/ctrlai_adapter/request.py` | 실행 코드: 요청 생성·검증·UTF-8 JSON 직렬화 |
| `hermes_plugin/ctrlai_adapter/mock_transport.py` | 실행 코드: loopback HTTP 전송·ACK와 세 ID 검증. 운영 Decision 파서 아님 |
| `hermes_plugin/ctrlai_adapter/policy_transport.py` | 실행 코드: policy의 HTTP 200 응답·세 Call ID·추적 ID 형식과 ALLOW/DENY 5필드·ESCALATE/TRANSFORM 6필드 검증 |
| `hermes_plugin/ctrlai_adapter/pre_intake.py` | 실행 코드: native MCP PRE 접수·202 검증·router별 기록·명시적 상태 조회. 항상 차단 지시 반환 |
| `hermes_plugin/ctrlai_adapter/guard_control.py` | 실행 코드: guard_control 모드의 native MCP PRE 접수 후 `/control` 조회·응답 1.0 검증·정상 결과 보관. 검증된 ALLOW/CONTINUE만 계속하고 DENY·실패는 차단. ESCALATE·TRANSFORM도 원본을 차단하며 승인·재개 및 revision workflow는 미연결 |
| `hermes_plugin/ctrlai_adapter/allow_hook.py` | 실행 코드: policy 모드의 terminal/read_file·Identity가 확인된 native MCP에 5필드 ALLOW 최종 재검증 후 계속·DENY/오류 차단 적용. ESCALATE classic CLI 승인·재개는 지원 조건을 충족한 terminal/read_file의 단일 순차 실행 frame·Registry wrapper 경로에 한정(native MCP 재개 미지원). TRANSFORM은 원본 Tool Call을 차단하고 검증된 instruction을 Hook 차단 메시지로 전달 |
| `hermes_plugin/ctrlai_adapter/terminal_resume.py` | 실행 코드: terminal/read_file의 Call별 승인 frame·Registry wrapper·승인 1회 소비·종료 시 정리. policy의 제한적 ESCALATE 재개에 사용 |
| `hermes_plugin/ctrlai_adapter/terminal_identity.py` | 실행 코드: 주입된 등록 정보와 기준 Handler의 객체 동일성 관측 |
| `hermes_plugin/ctrlai_adapter/hermes_registry.py` | 실행 코드: 이미 로딩된 Hermes 내부 Registry의 terminal/read_file·native MCP Identity 조회 |
| `hermes_plugin/ctrlai_adapter/g3_trial.py` | 실행 코드: 기본 비활성화된 terminal/pwd 시험 연결 |
| `hermes_plugin/ctrlai_adapter/synthetic_terminal.py` | 합성 입력 전용 helper. 실제 Hook에서는 사용하지 않음 |
| `hermes_plugin/ctrlai_adapter/plugin.yaml` | Plugin 식별 정보와 제공 Hook을 선언하는 manifest |
| `tests/mock_guard_receiver.py` | 시험 전용: 명시된 합성 Tool fixture만 받는 Mock |
| `tests/live_mock_receiver.py` | 시험 전용: terminal/pwd/LIVE 형식만 받는 별도 Mock. 실제 출처 인증은 하지 않음 |
| `tests/dev_escalate_guard.py` | 시험 전용: 한정된 terminal/read_file 입력에 합성 ESCALATE를 반환. 실제 정책 판단 없음 |
| `tests/dev_transform_guard.py` | 시험 전용: 고정 read_file 원본에는 합성 TRANSFORM, 다른 ID·수정 인자의 후속 요청에는 합성 DENY. 실제 대상 목록 축소 없음 |
| `tests/fixtures/ctrlai48_read_file.txt` | 시험 전용: 개발 수신부·read_file 확인용 비민감 고정 자료 |
| `docs/ARSF_PRE_INTAKE.md` | PRE 접수·설정·과거 연결 기록 및 Tool Search 제한 설명 |
| `docs/BUILTIN_TOOL_CONTROL.md` | Hermes 내장 Tool 통제(guard_control): 설정·`agent_id` 출처·식별 규칙·호출 경로·M3 시험 전용 동작과의 구분·시험 |
| `docs/HERMES_MCP_COMPATIBILITY.md` | MCP Identity의 Hermes 버전 의존·소스 시험·과거 결과와 한계 설명 |
| `tests/test_*.py` | 시험 전용: 아래 표의 요청·전송·Identity·Router·Dispatch·POST 검증 |
| `../guard_api/receiver.py` | 개발용 HTTP 진입점: 요청 검증·수신 건수·마지막 세 ID·ACK 또는 주입한 시험 processor의 EN 정상 결과. 정상 결과는 정확한 5필드/6필드와 Call ID·추적 ID 형식을 검증하며 자체 평가 기능 없음 |
| `../guard_api/test_receiver.py` | 시험 전용: Guard 개발용 수신부 검증 |

정적 파일 목록 기준 Python 파일은 Plugin 패키지 12개(합성 helper 포함), Adapter 시험 영역 27개(테스트 23개·Mock Receiver 2개·개발 Guard 2개), Guard 개발용 영역 2개로 총 41개입니다. `synthetic_terminal.py`, Mock Receiver 및 개발 Guard·fixture는 시험용이며 제품 Hook과 구분합니다. 개발 Guard·fixture·`guard_api/`는 Plugin 설치 대상이 아닙니다.

현재 테스트 파일과 `def test_*` 메서드 **정의 수**는 다음과 같습니다. 정적 소스 집계이며 실제 실행·통과 건수가 아닙니다. subTest 반복, 상속에 의한 중복 수집, Skip은 정의 수와 별개입니다.

| 테스트 파일 | 메서드 정의 | 대상 |
| --- | ---: | --- |
| [test_request.py](tests/test_request.py) | 25 | 요청 생성·검증·직렬화 |
| [test_mock_transport.py](tests/test_mock_transport.py) | 25 | Mock ACK 전송 |
| [test_mock_guard_receiver.py](tests/test_mock_guard_receiver.py) | 21 | 합성 Mock Receiver |
| [test_live_mock_receiver.py](tests/test_live_mock_receiver.py) | 27 | terminal/pwd/LIVE Mock Receiver |
| [test_terminal_identity.py](tests/test_terminal_identity.py) | 18 | 주입된 terminal Identity |
| [test_hermes_registry.py](tests/test_hermes_registry.py) | 21 | 로딩된 terminal/read_file Registry |
| [test_synthetic_terminal.py](tests/test_synthetic_terminal.py) | 12 | 합성 terminal 변환 |
| [test_g3_trial.py](tests/test_g3_trial.py) | 25 | G3 시험 분기 |
| [test_policy_transport.py](tests/test_policy_transport.py) | 68 | ALLOW/DENY 5필드·ESCALATE/TRANSFORM 6필드 검증·loopback HTTP·대역 PD 계약 |
| [test_allow_hook.py](tests/test_allow_hook.py) | 55 | terminal/read_file·MCP 통제, ALLOW 5필드 재검증·ESCALATE 입력·TRANSFORM instruction·오류 차단 |
| [test_allow_receiver_integration.py](tests/test_allow_receiver_integration.py) | 5 | 개발 Receiver·EN·ALLOW/DENY 5필드 연결 |
| [test_mcp_identity.py](tests/test_mcp_identity.py) | 21 | native MCP Identity |
| [test_mcp_allow_hook.py](tests/test_mcp_allow_hook.py) | 16 | MCP ALLOW/DENY 5필드·오류 차단·ESCALATE 재개 미지원 |
| [test_policy_router.py](tests/test_policy_router.py) | 19 | 모드·설정·port 주입·G3 충돌 |
| [test_allow_hermes_dispatch.py](tests/test_allow_hermes_dispatch.py) | 55 | Allow 클래스 14·HTTP 고유 4·Wrapped 클래스 37 정의. 합성 Handler로 5필드 계약·승인 frame·재개·TRANSFORM·POST 경계 확인 |
| [test_post_observation.py](tests/test_post_observation.py) | 39 | POST snapshot·한도·소비·불확실성 평가 |
| [test_pre_intake_handoff.py](tests/test_pre_intake_handoff.py) | 4 | Mock 202·PRE 차단·수동 POST 전달·설정 거부·POST unload 공존 |
| [test_guard_control.py](tests/test_guard_control.py) | 24 | guard_control(응답 1.0): 설정 거부, ALLOW 계속, PENDING 대기, 동일 바이트 재전송, DENY 차단, ESCALATE·TRANSFORM 정상 수용·보관·미실행, 경계값 수용, FAILED·deadline·늦은 ALLOW·ID 불일치·모순 쌍·상태/결과 불일치·message·transform 오류·버전 불일치(이전 9키 포함)·형식 오류·크기 초과·비200·토큰·접수 실패 차단 (Fake ARSF) |
| [test_guard_control_hermes_dispatch.py](tests/test_guard_control_hermes_dispatch.py) | 11 | Hermes 소스 dispatch 경계(응답 1.0): ALLOW면 합성 Handler 1회, DENY·ESCALATE·TRANSFORM·FAILED·timeout·ID 변조·모순 쌍·PENDING+ALLOW·다른 버전은 0회, TRANSFORM 인자 불변; `CTRLAI_GUARD_CONTROL_URL`·토큰 파일 지정 시 실제 ARSF에 대해 5건 |
| [test_builtin_control_units.py](tests/test_builtin_control_units.py) | 27 | 내장 Tool 통제(2026-11-12): 요청 형태·설정·router 분기·일반 식별(모듈 위치·globals·Registry·Handler 고정)·agent-runtime 제외·전체 감싸기·연결 거부 차단 |
| [test_builtin_control_hermes_dispatch.py](tests/test_builtin_control_hermes_dispatch.py) | 20 | Hermes 소스 dispatch 경계에서 내장 Tool ALLOW 1회·DENY·ESCALATE·프로필 없음·응답 없음 0회, 정산 상태·중복 POST·ACK 유실, 내장↔MCP 순서와 `state_epoch`, 출처 위조·Plugin·바뀐 Handler 거부 (단독 실행) |
| [test_receipts.py](tests/test_receipts.py) | 8 | 로컬 영수증(2026-11-12): 경로 검증, 실행·차단·미전송 호출 한 줄씩, ACK, 중복 POST, 인자·결과·토큰 미포함, 파일 권한, 기록 실패가 호출을 실패시키지 않음 |
| [test_receipt_tool.py](tests/test_receipt_tool.py) | 5 | `tools/ctrlai_receipt.py`: 로컬+서버 영수증 결합, 다음 평가로 전달된 행(반환 민감도·미실행 이력), 토큰 미출력, Hermes 설정 읽기 |
| [test_install_check.py](tests/test_install_check.py) | 5 | `tools/ctrlai_install_check.py`: 설정·플러그인·MCP 이름·주소·토큰 점검, 프로필 경고, 패치 상태(원본·섞임) |
| [test_pre_intake.py](tests/test_pre_intake.py) | 16 | Fake ARSF의 PRE 202·재전송·입력 충돌·실패·저장 한도 |
| [test_hermes_source_mcp_identity.py](tests/test_hermes_source_mcp_identity.py) | 15 | 실제 Hermes 등록·factory 코드 기반 MCP Identity. MCP 서버·Tool 실행 없음 |
| [test_dev_escalate_guard.py](tests/test_dev_escalate_guard.py) | 15 | 한정된 합성 ESCALATE processor·Receiver·Transport 계약 |
| [test_dev_transform_guard.py](tests/test_dev_transform_guard.py) | 18 | 합성 TRANSFORM 6필드→DENY 5필드 요청 쌍·ID·응답 계약 |
| **Adapter 합계** | **555** | **23개 파일** |
| [../guard_api/test_receiver.py](../guard_api/test_receiver.py) | 48 | 별도 개발 Receiver의 ACK·ALLOW/DENY 5필드·ESCALATE/TRANSFORM 6필드 검증 |
| **Adapter + Guard Receiver 합계** | **603** | **24개 테스트 파일** |

정의 수는 Python 소스를 AST(문법 구조)로 읽어 `test_`로 시작하는 함수·메서드를 센 값입니다. 코드를 import하거나 시험을 실행한 결과가 아닙니다. Dispatch HTTP 클래스는 비HTTP 메서드를 상속하지만 상속 ALLOW는 명시적으로 비활성화하고 나머지 상속 비HTTP 시험은 Skip하도록 설계돼 있습니다. guard_control의 실제 ARSF 클래스는 5개 시험을 상속하며, 새 메서드 정의가 5개 추가된 것은 아닙니다. 실행 수·PASS·SKIP·상속 수집·subTest 반복을 위 정적 합계에 더하지 않습니다. 경로 선택·오류 처리 8 PASS는 저장소 파일을 추가한 결과가 아닌 과거 별도 검사 기록입니다.

`guard_api/receiver.py`는 `test_allow_receiver_integration.py`, `test_policy_transport.py`, Dispatch HTTP 클래스가 파일 경로로 로딩합니다. `guard_api/test_receiver.py`도 `import receiver`를 사용합니다. **현재 의존 테스트가 있으므로 대체·전환 전 삭제하면 안 됩니다.**

`plugin.yaml`의 Plugin 이름은 `ctrlai_adapter`, 버전은 `0.1.0`이며, `provides_hooks`에 `pre_tool_call`과 `post_tool_call`을 선언합니다. 실제 두 Hook 연결과 unload 정리는 `__init__.py::register(ctx)`가 수행합니다.

## 3. 실행 환경 및 의존성

Hermes Agent는 이 저장소와 별도로 설치해야 합니다. 기존 검증 환경에서 확인한 정보는 다음과 같습니다.

| 항목 | 확인된 조건 |
| --- | --- |
| Hermes 표시 버전 | `0.22.2` (`install-stamp.json` 기준) |
| Hermes 설치 Commit | `d923a5eb487a17c0a68801bba9ef0f56c81040a8` |
| 설치 형태 | Git 소스 기반 bootstrap 및 Hermes PM 관리 환경 |
| Python | launcher가 지정한 `3.14.7`; 실행 프로세스의 버전을 직접 조회한 결과는 아님 |
| 운영체제·Terminal | Windows 11 + WSL2 Ubuntu, `local` Terminal backend |

PM은 Hermes의 의존성·실행 환경 관리자입니다. 조사한 설치에는 저장소 내부 `.venv`가 없었으며, 사용자별 PM 환경 경로를 다른 PC에 복사할 필요는 없습니다.

Hermes 소스의 `requires-python`은 `>=3.11,<3.15`지만, 같은 파일은 현재 지원 런타임을 3.14로 설명하고 하위 버전 허용을 기존 설치의 업데이트 호환 목적으로 명시합니다. 이를 Adapter가 Python 3.11부터 검증됐다는 의미로 해석하지 마세요.

팀원 환경에는 다음 조건이 필요합니다.

- `register(ctx)`, `ctx.register_hook()`, `ctx.on_unload()`를 지원하는 Hermes Plugin API
- `pre_tool_call`에 Tool 이름·인자와 위 5개 실행 식별자를 전달하는 Hermes 실행 경로
- `post_tool_call`의 결과·상태·식별자 payload와 unload 시 정리 callback을 지원하는 경로
- 일반 Hermes 채팅으로 Tool을 호출할 경우 AI 모델 및 해당 제공자의 인증 설정. 아래 Dispatcher 직접 시험은 외부 LLM API 없이 수행
- Terminal Tool 사용 환경과 INFO 로그 확인 환경
- policy ESCALATE 재개에는 `ctx.register_middleware("tool_execution", ...)`, `ctx.register_tool(..., override=True)` 지원과 기존 Tool override 권한·classic CLI 조건이 추가로 필요

**Hermes `0.22.2`는 확인된 기준 환경이며 최소 지원 버전이 아닙니다.** 현재 manifest에는 `requires_hermes` 버전 제한이 없습니다. 다른 Hermes 버전·운영체제의 호환성이나 다른 PC에서의 재현성은 아직 검증하지 않았습니다.

Adapter의 요청 생성·HTTP 전송·Identity helper는 Python 표준 라이브러리를 사용합니다. 실제 Hook 시험의 Identity 조회는 같은 프로세스에 로딩된 Hermes 내부 Registry API에 의존하며, 공개 SDK의 호환성 보장을 뜻하지 않습니다. 현재 Adapter만을 위해 추가 pip 패키지나 별도 `requirements.txt`가 필요하지 않습니다. Hermes 자체 의존성은 Hermes 설치·PM 관리 범위이며, `execution-evaluation/requirements.txt`는 Adapter 설치용이 아닙니다. Gmail MCP도 필수 의존성이 아닙니다.

pre_intake·guard_control을 실제 ARSF에 연결하려면 ARSF(실행 평가 Runtime API)·Static Profile Server와 Tool에 대응하는 Catalogue(도구 정의·능력 정보 목록)를 별도로 준비해야 합니다. guard_control에는 통제 조회 토큰과 Decision 공급자도 필요합니다. 로컬 Mock 공존 시험에는 이 서비스나 실제 MCP·Gmail·LLM이 필요하지 않습니다. 조건은 [CHANGELOG](CHANGELOG.md)를 참고하며, 11절의 합성 시험·사용자 제공 실제 CLI 기록·전체 종단 간 연결(E2E: 평가부터 실행·결과 보고까지의 전체 경로)은 서로 구분합니다.

## 4. Hermes 설치 및 사전 준비

아래 절차를 진행하면 설치·인증·설정 및 사용자 상태가 변경될 수 있습니다. CLI 실행 자체의 부수 효과는 [주의사항](#12-주의사항-및-문제-해결)을 먼저 확인해 주세요.

### Hermes 설치와 버전 확인

조사한 Hermes 동봉 문서(`website/docs/getting-started/installation.md`)는 Linux/macOS/WSL2의 CLI 설치 경로로 다음 명령을 안내합니다.

```bash
curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash
```

설치 후에는 터미널을 다시 열어 설정을 반영합니다. Bash에서는 다음 명령으로 설정을 다시 불러올 수도 있습니다.

```bash
source ~/.bashrc
```

이 명령의 현재 배포 결과나 모든 환경에서의 성공 여부는 검증하지 않았습니다. 위 기준 버전·Commit으로 고정 설치하는 명령도 아닙니다. 다른 설치 형태와 운영체제는 [Hermes 공식 저장소](https://github.com/NousResearch/hermes-agent)의 설치 안내를 확인해 주세요.

설치된 Hermes의 버전 확인 명령은 다음과 같습니다.

```bash
hermes --version
```

이 명령은 조사한 CLI 소스에 존재하지만 문서 작성 중 실행하지 않았습니다. 소스상 업데이트 확인 경로가 있으므로 순수한 로컬 파일 조회라고 가정하지 마세요. 소스 설치의 정확한 Commit을 별도로 기록하려면 실제 Hermes 설치 디렉터리의 Git HEAD와 `install-stamp.json`을 확인합니다. stamp 유무·경로는 설치 형태에 따라 달라질 수 있습니다.

### 모델과 Terminal 준비

Hermes 동봉 문서에서 안내하는 설정 명령입니다. 이미 준비된 환경에서는 기존 설정을 확인하고 필요한 경우에만 변경합니다.

```bash
hermes model
hermes tools
```

`hermes model`에서 사용 가능한 AI 모델 제공자·모델과 인증을 준비하고, `hermes tools`에서 Terminal Tool을 사용할 수 있도록 설정합니다. Terminal **backend**는 명령이 실행되는 환경입니다. 기존 검증은 `local` backend를 사용했으며, 다른 backend에서는 해당 환경의 별도 준비가 필요할 수 있습니다.

## 5. Adapter Plugin 설치

아래는 팀 저장소를 내려받은 뒤 **저장소 루트**에서 실행하는 POSIX 셸 예시입니다. 기본 Hermes 홈을 사용하며, `HERMES_HOME`이 별도로 설정되지 않은 경우를 대상으로 합니다.

```bash
mkdir -p "$HOME/.hermes/plugins/ctrlai_adapter"
cp adapter/hermes_plugin/ctrlai_adapter/*.py \
   adapter/hermes_plugin/ctrlai_adapter/plugin.yaml \
   "$HOME/.hermes/plugins/ctrlai_adapter/"
```

설치 후 패키지의 Python 파일 전체와 manifest가 같은 디렉터리에 있어야 합니다. `__init__.py`와 `plugin.yaml`만 복사하면 모드별 필수 모듈을 로딩할 수 없습니다. `guard_control.py`와 `terminal_resume.py`도 Python 파일 전체 복사에 포함됩니다. `adapter/tests/`와 `guard_api/`는 Plugin 설치 대상이 아닙니다.

```text
~/.hermes/plugins/ctrlai_adapter/
├── __init__.py
├── request.py
├── mock_transport.py
├── policy_transport.py
├── pre_intake.py
├── guard_control.py
├── guard_loop.py
├── receipts.py
├── allow_hook.py
├── terminal_resume.py
├── terminal_identity.py
├── hermes_registry.py
├── g3_trial.py
├── synthetic_terminal.py
└── plugin.yaml
```

위 명령은 Hermes가 지원하는 사용자 Plugin 수동 배치 구조에 맞춘 복사 예시입니다. 문서 작성 중 실행하지 않았으며, 같은 이름의 설치 파일이 있으면 덮어씁니다. 저장소 전체나 상위 `hermes_plugin/` 디렉터리를 Plugin 하나로 배치하지 마세요.

`HERMES_HOME`을 지정했거나 별도 프로필을 사용한다면, **실제로 실행할 프로필의 Hermes 홈 아래 `plugins/ctrlai_adapter/`**를 대상으로 패키지의 Python 파일 전체와 manifest를 배치합니다. 위 기본 경로를 그대로 사용하면 다른 홈에 설치될 수 있습니다. 활성화·Doctor·실행·로그 확인도 모두 같은 홈·프로필을 대상으로 해야 합니다.

## 6. Plugin 활성화 및 재시작

기본 프로필 기준 명령은 다음과 같습니다.

```bash
hermes plugins enable ctrlai_adapter
hermes plugins list
```

`enable`은 설정의 `plugins.enabled` 허용 목록에 Plugin을 추가합니다. `plugins.disabled`의 명시적 비활성화가 우선하며, enable 명령은 해당 Plugin의 반대 목록 항목도 정리합니다. 목록에서 `ctrlai_adapter`의 상태가 `enabled`인지 확인합니다.

**설정상 활성 상태와 실제 Hook 등록 성공은 다릅니다.** 이어서 Doctor 검사와 실제 호출 로그를 확인해야 합니다.

설치 또는 활성화 후에는 해당 Plugin을 사용하는 Hermes 프로세스를 종료·재시작하고 새 세션에서 검증합니다. 저장소 코드를 수정한 경우에는 설치 단계의 패키지 전체 복사를 다시 수행한 뒤 같은 절차를 따릅니다. 저장소 파일 수정만으로 설치 사본이 바뀌거나, 실행 중인 프로세스가 변경 파일을 자동으로 다시 로드한다고 가정하지 마세요.

pre_intake·guard_control·policy를 선택할 때도 개별 모듈만 복사하지 않고 수정된 `__init__.py`를 포함한 패키지 전체·manifest가 필요합니다. 실제 설정은 CHANGELOG의 `plugins.entries.ctrlai_adapter.settings`와 1절의 모드별 조건을 기준으로 확인합니다. 이 문서 갱신에서는 설치본·설정을 변경하지 않았습니다.

## 7. Plugin Doctor 검사

Plugin Doctor는 실제 Hermes Plugin 로딩 경로를 이용해 발견(discovery), manifest 해석, Python import 및 등록 성공을 검사합니다.

```bash
hermes plugins doctor ctrlai_adapter --ci
```

이 명령은 설치된 Plugin을 대상으로 합니다. 저장소 원본을 별도로 검사하려면 저장소 루트에서 다음처럼 경로를 지정할 수 있습니다.

```bash
hermes plugins doctor ./adapter/hermes_plugin/ctrlai_adapter --ci
```

기본 legacy 설정에서는 자체 Tool 0개·Hook 2개를 등록하므로 Doctor의 등록 수 예시는 다음과 같습니다. policy는 설정 조건에 따라 실행 middleware 등록도 시도하며, 실행 중 ESCALATE wrapper 등록과 이 초기 등록 예시는 구분합니다. **현재 코드의 Doctor를 새로 실행해 얻은 결과가 아닌 소스 기준 예시**입니다.

```text
OK: runtime discovery, manifest parsing, import, and registration passed
registrations: 0 tool(s), 2 hook(s)
```

- `0 tool(s)`: Adapter가 자체 Tool을 추가하지 않는다는 뜻입니다.
- `2 hook(s)`: PRE와 POST를 등록한다는 뜻입니다. 이전 PRE 전용 사본은 `1 hook(s)`였으며 현재 코드의 기대값과 다릅니다.
- ERROR가 없으면 Doctor의 `ok` 판정은 참입니다. WARN이 있으면 별도로 내용을 확인합니다.
- `--ci`는 오류 판정 시 0이 아닌 종료 코드를 반환하도록 합니다.

Doctor는 임시 Hermes 홈에 Plugin을 복사해 실제 import·등록 코드를 실행하는 검사입니다. 단순한 정적 파일 검사나 완전한 무변경 명령이 아닙니다. 통과하더라도 활성 사용자 세션에서 실제 Tool 호출이 관측된다는 보장은 없습니다.

**기존 PRE 전용 구현에서 Doctor 통과 이력이 있습니다. POST·unload 추가 후 현재 사본의 Doctor 통과를 이 과거 기록으로 대신하지 않으며, 이번 문서 작성 중 재실행하지 않았습니다.**

## 8. Terminal Tool을 이용한 최소 검증

Gmail이나 다른 업무 서비스의 MCP 서버 없이 검증할 수 있습니다. 다만 일반 Hermes 채팅 실행에는 앞서 준비한 AI 모델·인증 환경이 필요합니다.

1. 설치·활성화·Doctor 확인 후 Hermes를 새로 실행합니다.

   ```bash
   hermes
   ```

2. 새 세션에서 아래처럼 Terminal Tool 실행을 요청합니다.

   ```text
   Terminal Tool로 다음 명령을 한 번 실행하고 실제 실행 결과를 알려 주세요: printf 'CTRL-AI-ADAPTER-CHECK\n'
   ```

3. 실제 Terminal Tool이 호출됐으며 결과에 `CTRL-AI-ADAPTER-CHECK`가 출력됐는지 확인합니다. 모델의 설명만으로 Tool 실행 성공을 판단하지 않습니다.
4. 별도 셸에서 기본 Hermes 홈의 Adapter 로그를 확인합니다.

   ```bash
   grep -F 'CTRL+AI Adapter entry:' "$HOME/.hermes/logs/agent.log"
   ```

   `grep`을 사용할 수 없는 환경에서는 로그 파일을 편집기로 열어 같은 문자열을 검색할 수 있습니다. 별도 홈·프로필을 사용했다면 해당 홈의 `logs/agent.log`를 확인합니다.

5. 이전 로그와 혼동하지 않도록 호출 시각을 대조하고 `tool_name='terminal'`, `args_type=dict`, 인자가 있는 경우 `args_count`가 양수인지 확인합니다. Tool 이름·args 및 5개 실행 식별자의 `observation_states`도 확인합니다.

위 절차는 legacy·G3 비활성 상태의 기본 관측 확인 방법입니다. legacy 기본은 관측 후 계속합니다. G3는 terminal/pwd 시험을 수행하고 다른 terminal 명령을 차단하지만, terminal 이외 Tool은 기존 관측 경로를 유지합니다. policy에서는 `printf`를 포함한 terminal 요청과 read_file이 Guard 평가 대상이며 허용·거부·승인/수정 지시에 따라 결과가 달라집니다. 따라서 기본 관측 절차와 모드별 통제 시험을 혼용하지 마세요. 이 PRE 로그 확인만으로 POST 소비나 Guard 보고를 검증한 것은 아닙니다.

pre_intake·guard_control에서는 내장 terminal을 전송하지 않고 차단하므로 기존 terminal/pwd ALLOW 시험도 동일하게 적용되지 않습니다. native MCP는 pre_intake에서 접수 성공 후에도 차단하지만, guard_control에서는 접수 뒤 최종 결과를 조회해 유효한 ALLOW/CONTINUE일 때만 계속합니다. HTTP 202 접수 성공 자체는 어느 모드에서도 실행 허가가 아닙니다. 두 모드의 시험은 11절을 참고하며 기본 관측 확인과 구분하세요.

기존 Terminal 관측에서는 이름·args·5개 실행 식별자가 모두 `PRESENT`였고 `args_count=1`이었습니다. 모델이 선택 인자를 추가하면 개수는 달라질 수 있습니다. 상태가 다르면 로그를 보존하고 환경·호출 경로를 확인하되, 현재 상태 구분을 최종 필수 필드 검증 규칙으로 해석하지 마세요.

위 `printf` 요청은 재현을 위한 새 예시이며, 과거 수행한 명령과 동일하다고 주장하지 않습니다. 기존 Terminal 실제 관측 성공 이력과 이 예시의 새 실행 결과를 구분해야 합니다.

## 9. 로그 및 관측 상태

Adapter는 Python `logging`의 INFO 수준으로 기록하며, Hermes 기본 로깅은 활성 홈의 `logs/agent.log`에 INFO 로그를 남깁니다. 로그 수준을 높여 INFO가 제외되면 Adapter 로그가 보이지 않을 수 있습니다.

이 절의 상태·로그 설명은 PRE의 `adapter_entry()` 기준입니다. POST의 `field_states`·`capture_states` 및 내부 보관은 1절을 참고하세요. POST 원문을 추가 로그로 남기는 기능은 없습니다.

pre_intake는 별도로 접수 outcome(처리 결과 분류)·evaluation ID·평가 상태 등의 진단을 기록하고, guard_control은 통제 outcome·Decision·directive 등의 진단도 기록합니다. 이 진단은 최종 Decision·Tool 실행 증거가 아니며 POST FIFO 원문이나 자동 보고도 아닙니다. 공유 시에는 접수 식별자와 주변 로그도 확인합니다.

다음은 기존 관측 형식에 맞춘 예시이며 `tool_call_id`는 공유용으로 대체했습니다. 실제 메시지는 한 줄로 기록됩니다.

```text
CTRL+AI Adapter entry: tool_name='terminal' tool_call_id='<공유용 대체값>' args_type=dict args_count=1 observation_states={'tool_name': 'PRESENT', 'tool_call_id': 'PRESENT', 'task_id': 'PRESENT', 'session_id': 'PRESENT', 'turn_id': 'PRESENT', 'api_request_id': 'PRESENT', 'args': 'PRESENT'}
```

| 로그 필드 | 의미 |
| --- | --- |
| `tool_name` | 문자열로 받은 Tool 이름. 문자열이 아니면 로그 값은 `None` |
| `tool_call_id` | 문자열로 받은 Tool 호출 ID 원문. 문자열이 아니면 로그 값은 `None` |
| `args_type` | 받은 args의 Python 타입 이름. 입력 생략 시 `NOT_PROVIDED` |
| `args_count` | args가 dict일 때 최상위 항목 수. 그 외에는 `0` |
| `observation_states` | Tool 이름·5개 실행 식별자·args 각각의 입력 상태 |

아래 다섯 실행 식별자는 Hermes에서 받은 값을 전달하며 Adapter가 임의 생성하지 않습니다. 별도로 HTTP 요청의 `request_id`는 요청 생성기가 발급하고, Mock 전송기는 ACK의 세 ID를, policy 전송기는 통제 결과의 세 ID를 검사합니다. 이 관측 로그 자체가 요청/Call 대응 이력을 저장하는 것은 아닙니다. 아래 의미는 조사한 Hermes 소스의 사용 문맥에 따른 설명입니다.

| 식별자 | 의미 |
| --- | --- |
| `tool_call_id` | 개별 Tool 호출의 식별자 |
| `task_id` | 현재 실행에 사용되는 task 식별자(`effective_task_id`) |
| `session_id` | Agent 세션 식별자 |
| `turn_id` | 현재 처리 턴의 식별자 |
| `api_request_id` | 해당 턴에서 현재 모델 API 요청에 부여한 식별자 |

이 표는 다중 호출·다중 턴에서 각 값이 언제 유지되거나 바뀌는지를 실측한 계약이 아닙니다.

상태 판정은 이름·ID에 대해 `str`, args에 대해 `dict`를 기대 타입으로 사용합니다.

| 상태 | 판정 조건 |
| --- | --- |
| `NOT_PROVIDED` | Adapter 함수 호출에서 입력 자체가 생략됨 |
| `NULL` | 명시적으로 `None`을 받음 |
| `INVALID_TYPE` | 기대 타입과 다름 |
| `EMPTY` | 기대 타입이지만 빈 dict이거나, 비어 있거나 공백뿐인 문자열 |
| `PRESENT` | 기대 타입이며 위의 빈 값 조건에 해당하지 않음 |

관측의 한계와 공유 시 주의사항은 다음과 같습니다.

- Adapter가 받기 전에 Hermes가 값을 정규화했다면 원래 상태를 복원할 수 없습니다. 조사한 경로는 누락·`None` ID를 `""`로, dict가 아닌 args를 `{}`로 바꿀 수 있습니다.
- `args_count=0`만으로 빈 dict·입력 생략·타입 오류를 구분할 수 없으므로 `args_type`과 상태를 함께 확인합니다.
- **실제 로그에는 기존 `tool_call_id` 원문이 포함됩니다.** 공유 전 호출 식별자와 주변 Hermes 로그의 민감정보를 확인하고 필요한 값을 가립니다.
- 추가 네 ID의 원문과 Argument 값은 현재 Adapter 로그에 기록하지 않습니다. Hermes나 다른 Plugin의 로그까지 같은 방식으로 제한된다는 뜻은 아닙니다.
- ID가 `PRESENT`라는 것은 값이 있다는 뜻이며, 호출 간 ID의 동일·상이 관계까지 검증됐다는 뜻은 아닙니다. 현재 로그만으로 Argument 내용 전체가 동일하게 전달됐는지도 비교할 수 없습니다.

## 10. 선택 사항: Gmail MCP 검증

MCP(Model Context Protocol)는 Agent가 외부 서버의 Tool을 사용하는 연결 규약입니다. Gmail MCP는 Adapter의 필수 의존성이 아닌 선택적 검증 환경입니다.

기존 환경은 Hermes가 `uvx`로 `workspace-mcp`를 실행하고 Gmail Tool을 선택하는 구성이었습니다. 로컬 캐시에 `workspace-mcp 2.1.0` 메타데이터가 있었지만, 그것만으로 과거 호출 시 실제 서버 버전을 확정할 수는 없습니다.

Gmail 검증에는 별도 MCP 서버 실행 환경, Hermes MCP 연결 설정, Google Cloud 프로젝트와 Gmail API, OAuth(사용자 동의에 기반한 권한 부여) 클라이언트 및 인증 설정이 필요합니다. 기존 설정은 `GOOGLE_CLIENT_SECRET_PATH`로 인증 파일 위치를 전달했습니다. 실제 경로·파일 내용·Token·사용자 메일 데이터는 이 문서에 포함하지 않습니다.

읽기 전용 `list_gmail_labels` 호출을 실제 관측한 이력이 있으며, 최신 형식의 기존 로그에서 Tool 이름·args·5개 실행 식별자가 모두 `PRESENT`로 나타났습니다. 이번 문서 작성 중 인증 유효성이나 Gmail 호출 결과를 새로 검사하지 않았습니다.

서버 버전·실행 옵션·OAuth 클라이언트 유형·scope·callback 등 팀 공통 설정은 추가 확인이 필요합니다. 확정되지 않은 설치·OAuth 명령을 이 문서의 필수 절차로 제공하지 않습니다.

## 11. 검증 현황 및 제한 사항

### 테스트 실행 방법

다음은 저장소 루트에서 사용하는 명령입니다. **현재 병합 결과에 대해서는 이번 문서 수정 중 테스트를 실행하지 않았습니다.** 설치·개인 설정과 분리한 소스 사본에서 실행하는 것을 권장합니다. `AllowHermesDispatchTests`와 `HttpDenyHermesDispatchTests`는 매번 별도의 격리된 표준 라이브러리 Python 프로세스에서 실행해야 합니다. `-I -S -B`를 유지하며 다른 suite에 import해 함께 실행하지 마세요. 두 클래스의 audit hook(프로세스 동작 감시)은 제거할 수 없습니다. `WrappedHermesDispatchTests`는 실행 middleware를 메모리 대역으로 연결하는 별도 합성 시험입니다.

```bash
# 비HTTP: ALLOW/DENY·Failure·ESCALATE 입력 경계(기존 기대값 실패 포함)
python3 -I -S -B adapter/tests/test_allow_hermes_dispatch.py AllowHermesDispatchTests -v

# HTTP: terminal/MCP DENY, HTTP 202 ACK, PD Decision 미생성
python3 -I -S -B adapter/tests/test_allow_hermes_dispatch.py HttpDenyHermesDispatchTests -v

# POST 관측·보호 한도·실행 불확실성
python3 -I -S -B adapter/tests/test_post_observation.py -v
```

비HTTP Dispatch는 설치 Hermes의 `model_tools`, PluginManager·Hook 집계, Registry dispatch 소스를 로딩하지만 Handler는 메모리 합성 대역입니다. 사용자 설정·Plugin discovery·외부 LLM·Gmail·외부 MCP 서버를 사용하지 않으며 I/O·프로세스 실행을 제한합니다. POST callback은 실제 Adapter 함수를 등록하고 차단 사례의 Mock도 실제 callback에 위임합니다. 성공 status 분류는 fixture에서 `ok`를 공급하며, 이를 실제 실행 증거로 승격하지 않습니다.

HTTP 클래스는 기존 개발 Receiver와 실제 EN·Transport를 사용한 loopback(같은 컴퓨터 내부 주소) 시험입니다. PD는 합성 응답이며 정규 Guard 서비스 연결 시험이 아닙니다. 상속 ALLOW는 비활성화하고 다른 상속 비HTTP 시험은 Skip하며 HTTP 고유 4개를 실행합니다. 일반 unittest discovery에서는 두 legacy Dispatch 클래스가 Skip되므로 discovery 결과만으로 검증을 완료했다고 판단하지 마세요. HTTP 클래스는 이름을 명시해 별도 프로세스로 실행해야 합니다. Wrapped 클래스는 일반 수집에서도 실행될 수 있으므로 서로 다른 실행 결과를 중복 합산하지 않습니다.

Codex 등 제한 환경에서 loopback 소켓 생성이 `PermissionError`로 실패하면 환경 제한으로 기록하고 자동으로 sudo·권한 확대·설정 변경을 시도하지 않습니다. loopback이 허용된 일반 WSL 터미널에서 위 HTTP 명령을 실행합니다. 과거 인수인계 당시 Codex 실행은 `setUpClass` 오류로 개별 HTTP 테스트 0건이었으며, 아래 WSL 통과 기록 및 별도 임시 실행기로 확보한 2026-11-04 독립 시험과 구분합니다.

승인 frame·terminal/read_file 재개·TRANSFORM을 합성 Host에서 확인하는 클래스와 응답·fixture 시험은 다음처럼 별도 프로세스로 실행합니다. `WrappedHermesDispatchTests`는 unittest 클래스이며 아래 직접 선택 방식도 지원합니다. 기존 4 FAIL과 신규 실패를 구분해야 하며 기대값을 임의로 바꾸지 않습니다.

```bash
python3 -I -S -B adapter/tests/test_allow_hermes_dispatch.py WrappedHermesDispatchTests -v
python3 -I -S -B -m unittest discover -s adapter/tests -p 'test_allow_hook.py' -v
python3 -I -S -B -m unittest discover -s adapter/tests -p 'test_policy_transport.py' -v
python3 -I -S -B -m unittest discover -s adapter/tests -p 'test_dev_escalate_guard.py' -v
python3 -I -S -B -m unittest discover -s adapter/tests -p 'test_dev_transform_guard.py' -v
python3 -I -S -B -m unittest discover -s guard_api -p 'test_receiver.py' -v
```

pre_intake 접수와 MCP 소스 Identity도 별도로 확인할 수 있습니다. `CTRLAI_HERMES_SOURCE`는 Identity 시험용 환경변수이며 Dispatch용 `CTRLAI_HERMES_SOURCE_ROOT`와 이름이 다릅니다. 실제 Hermes 등록·factory 코드를 사용하지만 나머지 의존성은 대역이며 MCP 서버·Tool을 실행하지 않습니다.

```bash
python3 -I -S -B -m unittest discover -s adapter/tests -p 'test_pre_intake.py' -v
CTRLAI_HERMES_SOURCE="/absolute/path/to/hermes-agent" \
python3 -I -S -B adapter/tests/test_hermes_source_mcp_identity.py -v
```

pre_intake와 기존 POST의 최소 공존 시험은 다음 명령으로 실행합니다. 사용자 Hermes 소스·설정·Plugin 사본을 사용하지 않는 별도 Mock 시험입니다.

```bash
python3 -I -S -B adapter/tests/test_pre_intake_handoff.py -v
```

guard_control 시험(응답 1.0)은 다음으로 실행합니다. 첫 명령은 Fake ARSF만 쓰고, 둘째는 Hermes 시험 소스가 필요하며(아래 "Hermes 시험 소스 경로"), `CTRLAI_GUARD_CONTROL_URL`·`CTRLAI_GUARD_CONTROL_TOKEN_FILE`을 지정하면 실제 ARSF에 대한 상속 시험 5건이 추가로 실행됩니다. 이 변형도 합성 Decision 공급자와 합성 MCP Handler를 전제로 하며 실제 PD/OPA·MCP 업무 실행 시험으로 해석하지 않습니다. 설정이 없으면 5건은 Skip입니다.

```bash
python3 -I -S -B -m unittest discover -s adapter/tests -p "test_guard_control.py" -v
python3 -I -S -B adapter/tests/test_guard_control_hermes_dispatch.py -v
```

내장 Tool 통제 시험(2026-11-12)도 같은 Hermes 시험 소스로 실행합니다. 첫 줄은 pytest로도 실행됩니다.

```bash
python3 -I -S -B -m unittest discover -s adapter/tests -p "test_builtin_control_units.py" -v
python3 -I -S -B adapter/tests/test_builtin_control_hermes_dispatch.py -v
```

`test_pre_intake_handoff.py`의 4개 테스트는 실제 router·요청 생성·접수 검증·POST callback·FIFO·UNKNOWN 평가 코드를 사용하되 MCP Identity와 HTTP 202 전송 응답은 대역입니다. 합성 blocked/plugin_block POST를 직접 전달하며 실제 Hermes의 자동 POST 발생을 증명하지 않습니다. 설정/G3 거부 시 등록 유지와 POST unload·늦은 POST 거부도 확인하지만 PRE IntakeStore 정리 보장은 시험하지 않습니다. 실제 HTTP framing·TLS·ARSF 종단 간 연결은 이 시험 범위가 아닙니다.

### TRANSFORM Agent 통합 시험 (2026-11-22)

이 시험은 현재 **12개**입니다. 기존 8개에 call ID 직접 중복 시험과 instruction의 빈 문자열·UTF-8 오류·정상 유니코드 시험을 보강했습니다.

일반 import/discovery에서는 모듈 하나가 `SKIP`으로 보고됩니다. 이 파일은 직접 실행 시 Hermes import 전에 임시 HOME를 만들고 프로세스 환경을 비우며, 제거할 수 없는 audit hook과 실제 Hermes 런타임 모듈을 로드하므로 다른 단위시험과 같은 프로세스에서 수집하지 않습니다. `AIAgent`와 `openai` 등 Hermes 의존성이 있는 Python이 필요하며, `-S`를 붙이면 설치 의존성을 읽지 못합니다.

TRANSFORM 변경을 공유할 때 다음 두 단계를 각각 실행하고 기록합니다. 저장소 루트에서 실행합니다.

```bash
# 일반 control 검증: stdlib 환경으로 실행
python3 -I -S -B -m unittest discover -s adapter/tests -p 'test_guard_control.py' -v

# 필수 별도 Agent 시험: Hermes 의존성이 설치된 Python의 절대 경로를 지정
HERMES_PYTHON='/absolute/path/to/hermes-runtime/bin/python'
"$HERMES_PYTHON" -I -B adapter/tests/test_guard_transform_agent.py -v
```

두 번째 단계에서 `Ran 12 tests`와 `OK`를 확인해야 합니다. discovery의 모듈 `SKIP`은 Agent 시험 통과를 대신하지 않습니다. Hermes 환경이 없는 개발자는 단위시험을 계속 실행하고 별도 Agent 시험은 `미실행: Hermes 의존성 없음`으로 보고합니다. 이 경우 전체 Agent 검증 PASS로 보고하지 않습니다.

현재 저장소의 실행 스크립트와 포함된 Hermes workflow에는 Adapter 시험을 자동 실행하는 단계가 없습니다. 새 CI나 실행기를 추가하지 않았습니다. 향후 기존 검증 작업에 포함할 때는 Hermes 의존성이 준비된 작업에서 위 별도 프로세스 명령을 추가하고 종료 코드를 검사하면 됩니다. stdlib 전용 작업에 의존성 설치나 실패를 강제하지 않습니다.

`AIAgent.run_conversation()`·실제 PRE/Tool 결과·Registry 게이트·POST를 사용합니다. 모델 응답, ARSF 정책/ACK, 메모리 MCP Handler는 합성 대역이며 임시 HOME와 선택적 Relay의 `NoopRelayRuntime`을 사용합니다. 외부 네트워크·Tool 실행은 시험의 audit fence가 차단합니다.

- TC-023: 원본 150개 대상 미실행 → instruction이 다음 모델 요청의 Tool 결과에 포함 → 합성 모델이 50개 대상의 새 호출 반환 → 별도 PRE → ALLOW만 1회 실행·ACK.
- TC-024: 수정 호출에 독립 DENY → 실행 0회·NOT_EXECUTED 정산.
- TC-025: 모델 중단·동일 인자 반복 외에 두 시험을 분리합니다. Hermes가 `original`을 `original_d2`로 정규화해 Adapter에 전달하고 독립 PRE를 수행하는 경우, 그리고 Adapter에 `original`을 직접 전달하면 `loop_duplicate_call`로 거부하고 PRE·Permit·Handler 실행이 추가되지 않는 경우를 각각 검증합니다.
- 빈 instruction·UTF-8 인코딩 불가능한 instruction은 `structure`로 차단하고 Agent에 전달하지 않습니다. 정상 한글·영문·이모지·특수문자는 원문 그대로 전달합니다. guard_control은 policy의 기존 TRANSFORM 검증 함수를 재사용하며 policy 동작은 변경하지 않습니다.
- 변조 TRANSFORM, 결과 ACK 실패, TRANSFORM 뒤 PRE를 건너뛴 dispatch의 실행 거부도 확인.

사용자 제공 TS-008·TC-023~025·UC-004 요약을 기준으로 한 코드 통합 검증입니다. 실제 LLM의 자율 수정·재요청, 실제 EV/PD/EN 정책 재평가, AWS, 별도 관리 중인 검증서 원문의 세부 대조는 미검증이며 전체 E2E PASS를 뜻하지 않습니다.

### 병합 전 독립 시험 기록 (2026-11-04)

다음은 변경 전 비교 기준(Baseline)을 확보하기 위해 두 Commit을 `git archive`로 별도 임시 디렉터리에 추출하고, 각각 독립 프로세스로 시험한 결과입니다. Python 3.14.4와 Hermes `d923a5eb` 소스 사본을 사용했습니다. 바이트코드·pytest cache를 원본 저장소에 만들지 않았으며 실제 사용자 Hermes CLI·Plugin 설치·설정·Guard 서비스·MCP 서버는 실행하거나 변경하지 않았습니다. 일부 시험의 PD/EN 코드 사용은 대역 또는 합성 입력 범위이며 정규 EV→PD→EN E2E 실증이 아닙니다.

| 기준 Commit | PASS | FAIL | ERROR | SKIP |
| --- | ---: | ---: | ---: | ---: |
| main `1bcf2e8` | 412 | 0 | 0 | 10 |
| feature `ad2a99a` | 518 | 4 | 0 | 14 |

두 행은 다른 Commit의 독립 결과이며 합산하지 않습니다. 초기 sandbox의 소켓 생성 제한은 환경 오류로 구분했고, 허용된 loopback 재실행에는 외부 연결·자식 프로세스·임시 영역 밖 쓰기를 차단하는 임시 실행기를 사용했습니다. 초기 오류와 재실행을 중복 집계하지 않았습니다. main의 SKIP은 실제 ARSF 조건 없는 5건과 HTTP 클래스의 상속 비HTTP 5건이며, feature의 SKIP은 HTTP 클래스의 상속 비HTTP 14건입니다. 이 Skip 수는 각 부모 Commit의 클래스 구성에 따른 값입니다.

feature의 기존 4 FAIL은 다음과 같습니다. 코드를 수정하거나 기대값을 바꾸지 않고 재현했습니다.

- `test_escalate_acquires_current_thread_classic_callback_and_still_blocks`: 예전 `NOT run` 안내문 기대값
- `test_escalate_real_host_wait_uses_approval_key_and_closes_after_once`: 추가 keyword를 받지 못하는 구형 callback 대역
- `test_escalate_synthetic_once_blocks_before_tool_execution`: 같은 구형 대역 시그니처 문제
- `test_mcp_helper_import_and_observation_failures_block`: `CONTRULER`와 `CTRL+AI` 차단 메시지 기대값 불일치

**외부 응답 계약 전환 전 병합본의 전체 회귀 기록:** 583 PASS / 5 FAIL / 0 ERROR / 18 SKIP입니다. 위 기존 4 FAIL 외 1건은 EN의 ALLOW/DENY 5필드 응답과 당시 Receiver의 3필드 검증 사이의 불일치였습니다. 이는 전환 이전의 비교 기준이며 최신 통합 결과가 아닙니다.

**5필드 계약 전환 이후의 검증 범위:** Receiver·Transport·Hook·개발용 TRANSFORM Guard 및 연결·Dispatch 시험을 대상으로 제한된 시험을 각각 수행한 기록이 있습니다. 소켓을 사용하지 않는 보조 계약 검증과 실제 loopback HTTP 시험은 구분하며, 소켓 생성 권한 때문에 실행하지 못한 시험은 BLOCKED(환경 제한으로 실행 불가)로 기록했습니다. BLOCKED를 PASS·FAIL·SKIP으로 바꾸어 집계하지 않습니다. 단계별 실행에는 동일 시험의 재실행·상속 중복이 포함될 수 있으므로 결과를 합산해 전체 고유 통과 수로 표현하지 않습니다.

**계약 전환 이후 분리된 회귀 시험의 누적 기록:** 누적 621개 실행 사례는 577 PASS / 기존 4 FAIL / 0 ERROR / 18 SKIP / 22 BLOCKED입니다. 여러 차례 실행의 누적 집계이며 단일 전체 회귀 통과나 전체 시스템 E2E 검증 완료를 의미하지 않습니다. 기존 ESCALATE Dispatch 3 FAIL과 MCP 메시지 1 FAIL은 당시 미해결이었습니다(2026-11-06에 해결: 차단 문구 통일과 시험 대역 갱신, [CHANGELOG](CHANGELOG.md) 참조). 22 BLOCKED는 Mock Transport의 Audit Guard(실행 중 접근을 검사하는 안전 가드) 충돌로 미검증 상태이며, 신규 FAIL/ERROR는 확인되지 않았습니다. 실서비스 연결 시험 완료를 뜻하지 않습니다. Commit별 과거 결과·전환 전 전체 회귀·전환 후 분리된 회귀 시험·2절의 정적 정의 수는 서로 다른 근거입니다. 이번 문서 수정 중에는 테스트를 실행하지 않았습니다.

### 실제 CLI에서 확인한 범위와 한계

아래는 사용자가 제공한 기존 관찰 기록입니다. 이번 문서 수정에서는 CLI나 원본 로그를 재실행·독립 계측하지 않았습니다.

| 기능 | 제공된 관찰 범위 | 입증하지 않는 범위 |
| --- | --- | --- |
| policy ESCALATE | terminal의 pwd·printf와 read_file 각각 Allow once/Deny, 총 6건의 단일 순차 classic CLI·Registry 경로 관찰 기록 | 실제 Handler 진입·POST 횟수의 독립 계측, native MCP 재개, 모든 built-in·직접 Handler·재등록·병렬 경로 보호, 정규 E2E |
| policy TRANSFORM | read_file의 합성 TRANSFORM 뒤 모델이 다른 Call ID·request ID와 수정 인자로 새 Call 생성, 새 Guard PRE 진입 후 합성 DENY | 실제 TARGETS_REDUCE 목록 축소, 실제 PD 재평가, native MCP 모델 수정 재요청, 모든 Tool의 같은 행동, 원본 Handler 0회 독립 계측 |

과거 합성 Host 시험에는 ESCALATE 승인 시 원본 Handler 1회·거부 시 0회 및 각 POST 1회, TRANSFORM 시 terminal/read_file·native MCP Handler와 Registry dispatch 0회·instruction 보존을 확인한 기록이 있습니다. 현재 테스트 코드에도 해당 검사와 나중 Handler 재등록에 의한 wrapper 우회 사례가 남아 있습니다. 이 근거를 실제 CLI의 내부 호출 횟수 계측으로 확대하지 않으며, 현재 병합 코드에서 재실행한 결과도 아닙니다.

guard_control의 소스·시험·과거 loopback 기록은 [CHANGELOG](CHANGELOG.md)에 별도로 보존돼 있습니다. 합성 Handler·Fake ARSF 시험, 합성 Decision 공급자를 사용하는 실제 ARSF 시험, 문서가 보고한 별도 실제 PD/OPA/EN 시험은 서로 다른 범위입니다. 실제 설치본·Plugin 배포·MCP 업무 실행·POST 보고까지 확인한 결과로 합치지 않습니다.

### CTRLAI-47 설명·명칭 정리 재검증 (2026-11-03)

아래는 **2026-11-03 당시 소스**에서 설명·명칭 정리 후 재실행했다고 기록된 결과입니다. 현재 병합 결과의 실행 기록이 아닙니다. 과거 반복 결과와 합산하지 않습니다. HTTP는 당시 테스트 내부의 일시적인 `127.0.0.1` 수신부만 사용했으며, 별도 개발용 응답 서버·실제 Hermes CLI·모델 API·Tool·MCP는 실행하지 않았습니다.

| 명령 | 최종 결과 |
| --- | --- |
| `python3 -B adapter/tests/test_allow_hook.py -v` | 40 PASS |
| `python3 -I -S -B adapter/tests/test_allow_hermes_dispatch.py AllowHermesDispatchTests -v` | 14 PASS |
| `python3 -B adapter/tests/test_policy_transport.py -v` | 46 PASS |

세 명령의 최종 결과는 FAIL·ERROR·SKIP 모두 0입니다. 이는 설명·명칭 정리의 회귀 검증이며, 새 명칭으로 실제 CLI 화면을 재검증한 결과는 아닙니다.

### Hermes 시험 소스 경로

`test_allow_hermes_dispatch.py::_hermes_source_root()`는 다음 규칙을 사용합니다.

- 환경변수 미설정: `Path.home() / ".hermes" / "hermes-agent"`
- `CTRLAI_HERMES_SOURCE_ROOT` 설정: 명시한 절대 소스 경로 사용. `~`는 확장하며 경로의 공백은 보존
- 빈 문자열·공백뿐인 값·상대 경로: `ValueError`. 잘못된 설정을 기본값이나 Skip으로 바꾸지 않음
- 없는 소스·파일을 디렉터리로 지정: 실제 source loader의 `FileNotFoundError`·`NotADirectoryError` 등 유지

다른 위치의 Hermes는 다음처럼 **해당 테스트 프로세스에만** 경로를 지정합니다. `/absolute/path/to/hermes-agent`를 실제 소스 루트로 바꿉니다. 같은 방식으로 비HTTP 클래스도 실행할 수 있습니다.

```bash
CTRLAI_HERMES_SOURCE_ROOT="/absolute/path/to/hermes-agent" \
python3 -I -S -B adapter/tests/test_allow_hermes_dispatch.py HttpDenyHermesDispatchTests -v
```

소스 루트에는 `HERMES_MODULES`에 열거된 `model_tools.py`, `tools/registry.py`, `hermes_cli/plugins*.py` 등 필요한 `.py` 파일이 있어야 합니다. 선택 경로는 `prepare_sources()`의 프로세스 환경 초기화 전에 capture됩니다. **이 변수는 시험 소스 선택용이며 Plugin 설치 위치나 `HERMES_HOME`을 바꾸지 않습니다.** 홈 경로 선택이 이식 가능해졌다는 사실만으로 다른 PC·Hermes 버전의 실행 호환성을 보장하지 않습니다.

Router만 확인하는 추가 회귀 명령은 다음과 같습니다. 전체 Adapter 회귀를 대신하지 않으며 이번 문서 갱신에서는 실행하지 않았습니다.

```bash
python3 -B -m unittest discover -s adapter/tests -p 'test_policy_router.py' -v
```

### 인수인계 당시 제공된 검증 기록

아래는 인수인계 과정에서 확보·제공된 실행 기록입니다. **이번 문서 수정 중 새로 수행한 테스트가 아닙니다.** 경로 변경 전후, 기본값/명시 경로로 반복한 같은 테스트는 별개의 고유 사례로 합산하지 않습니다.

| 구간 | 결과 | 기록의 범위 |
| --- | --- | --- |
| CTRLAI-51/52 POST 관측 | 39 PASS | 합성 POST·snapshot·보호 한도·소비·UNKNOWN 평가 |
| CTRLAI-51/52/56 통합 비HTTP Dispatch | 6 PASS | 정상 ALLOW/DENY 및 비HTTP Failure 3종, 실제 POST 관측 연결 |
| 통합 HTTP Dispatch | 4 PASS, 의도된 6 SKIP | 사용자 일반 WSL 실행. terminal/MCP DENY·202 ACK·PD Decision 미생성 |
| 경로 수정 후 기본 경로 비HTTP | 6 PASS | 현재 사용자 홈 기본 경로 |
| 경로 수정 후 환경변수 지정 비HTTP | 6 PASS | 명시 경로와 기존 fixture 초기화 |
| 경로 수정 후 기본 경로 HTTP | 4 PASS, 6 SKIP | 사용자 제공 WSL 기록 |
| 경로 수정 후 환경변수 지정 HTTP | 4 PASS, 6 SKIP | 사용자 제공 WSL 기록 |
| 경로 선택·오류 처리 | 8 PASS | 파일을 생성하지 않은 별도 검사. 기본값·절대 경로·공백·`~`·잘못된 경로·환경 초기화 후 선택값 보존 |

현재 파일 수·메서드 정의 수는 2절의 정적 집계입니다. 위 개별·반복 실행 기록만을 합산해 전체 회귀 수로 계산하지 않으며 다른 PC의 E2E 검증 결과도 아닙니다.

당시 최신 main 병합 후에는 사용자가 일반 WSL에서 아래 두 구간을 각각 실행했다고 제공했습니다. **실행 기준은 `b34c4af4f19f64d63040af76ed3b1c65496d83cd`이며, 신규 테스트 파일 Commit 전의 실행입니다. 당시 기준 HEAD `357d0e071fa413e23166934ca8cd7c365202ed48`에서는 재실행하지 않았습니다.** 당시 문서 작업에서도 테스트를 실행하거나 로그를 새로 수집하지 않았습니다.

| 병합 후 구간 | PASS | 의도된 SKIP | FAIL | ERROR |
| --- | ---: | ---: | ---: | ---: |
| 기존 회귀 — HANDOFF 4.2절의 A1/A2/B/C/D/E | 342 | 6 | 0 | 0 |
| 신규 Mock 기반 pre_intake·POST 공존 | 4 | 0 | 0 | 0 |
| **합계** | **346** | **6** | **0** | **0** |

전체 재현 명령과 세부 범위는 [HANDOFF 4절](HANDOFF.md#4-전체-회귀-결과와-재현-명령)을 참고하세요. 이 합계는 같은 테스트의 과거 반복 실행을 더한 값이 아닙니다. 실제 Hermes의 PRE 차단 후 자동 POST, 실제 ARSF API 종단 간 연결, 실제 MCP·Gmail·LLM 호출, 다른 Hermes 버전 호환성을 검증 완료로 해석하지 않습니다.

### 과거 실제 검증 기록

아래 기존 기록은 보존하되 현재 테스트 총수·현재 설치 Plugin의 상태로 해석하지 않습니다.

| 항목 | 근거 및 범위 |
| --- | --- |
| 당시 Adapter 구현 | PRE 관측, 요청 생성·검증·직렬화, loopback HTTP 전송, ACK ID 검사 및 기본 비활성화 시험 분기 |
| 당시 자동 테스트 | Adapter 172개 및 Guard 수신부 10개 통과 이력. 당시 기록이며, 이전 현행화의 Adapter 16개 파일·325개 정의, 당시 후속 집계인 17개 파일·329개 정의 및 Guard 수신부 17개 정의와 구분. 현재 정적 집계는 2절 참조. 이번 갱신에서 재실행하지 않음 |
| 실제 Hermes → 개발용 Guard 연결 | 실제 Dispatcher의 terminal/pwd 호출 1회에서 임시 Plugin 로딩, 실제 Hook 호출 1회, 조회 시점 Identity 검사 통과, HTTP 수신 1건 및 송신·ACK·수신 세 ID 일치 확인. 실제 pwd 종료 코드 0과 지정 작업 디렉터리 출력, 임시 자원 정리 확인 |
| Plugin Doctor 통과 | PRE 전용 구현의 기존 검증 이력. 현재 PRE/POST 사본은 새로 검사하지 않음 |
| Terminal Tool 실제 관측 | 기존 로그에 Terminal 관측 기록 존재. 최신 형식에서 이름·args·5개 ID 모두 `PRESENT` 확인 |
| Gmail MCP 실제 관측 | 기존 로그에 `list_gmail_labels` 관측 기록 존재. 최신 형식에서 이름·args·5개 ID 모두 `PRESENT` 확인 |

### 미완료 기능과 인수인계 범위

| 항목 | 현재 상태·추가 연결 또는 검증 범위 |
| --- | --- |
| policy ESCALATE | terminal/read_file의 지원 frame·classic CLI·Registry wrapper에서 Call 대응·승인 1회 소비·제한적 재개·거부·정리 구현. 모든 Tool 보호는 아님 |
| native MCP ESCALATE | 승인·재개 미지원/미검증. 응답 검증 후 원본 차단 |
| policy TRANSFORM | 검증된 instruction 전달·원본 차단 구현. 새 Call이 오면 PRE 재평가. 실제 목록 축소·실제 PD 재평가·native MCP 모델 수정 재요청 미검증 |
| POST 관측·평가 | 최소 범위의 관측·보관·보호·로컬 UNKNOWN 평가 구현. Adapter 전체 완료를 뜻하지 않음 |
| Guard Failure | 실패 차단·실제 POST 관측 시험을 보존. 정상 Decision과 실패를 구분 |
| pre_intake | PRE 접수·202 검증·접수 기록·명시적 상태 조회 구현. Mock 공존 4 PASS 이력은 실제 서비스·Hermes 자동 POST 검증이 아님 |
| guard_control | native MCP의 PRE 202 뒤 schema 1.0 최종 조회·검증 구현. ALLOW만 계속. ESCALATE·TRANSFORM은 보관 후 미지원 절차로 차단하며 policy 승인·수정 안내와 미연결 |
| POST Guard 보고 | **미구현:** `/result` 생산자·전송 경로. 현재 로컬 FIFO를 Guard로 보내는 자동 소비자 없음 |
| 결과 보고 ACK·Runtime State Commit | **Adapter 확인 경로 미구현:** 보고 ACK 수신·검증과 상태 반영 완료 확인. EV 수신 측 코드 존재와 전체 연결 완료는 별개 |
| 공통 통제 계약 | Receiver·policy Transport·Hook 및 관련 시험의 외부 ALLOW/DENY 5필드·ESCALATE/TRANSFORM 6필드 전환 반영. policy의 evaluation ID 독립 대조는 없음. EV `pd-inprocess-enforce` 로더의 최신 PD 공통 builder 전환 미대응은 별도 미해결 사항이며 전체 연결·회귀 검증 필요 |
| `guard_api/` | 의존 테스트가 존재하는 개발용 구성요소. 대체 코드·시험 전환 확인 후 정리 |
| 실행 증거 | POST 자체는 외부 요청·효과를 확정하지 못함. 세 실행 범위와 evidence의 계약 확인 필요 |
| PRE 접수와 POST 연결 | 저장소 자동 연결·evaluation_id 기반 보고 미구현. PRE 상태의 unload 수명·제거/재시작 후 멱등성·차단 요청 해소·세션 직렬화는 추가 결정 필요. 미해결 호출은 SESSION_BUSY 가능 |
| 원격 보호 | pre_intake·guard_control의 HTTPS 인증서 검증, guard_control의 통제 조회 Bearer 토큰은 구현. PRE 요청 주체 인증·mTLS 및 최종 운영 보호 계약은 미구현·미확정 |
| 설치·호환성 | 실제 사용자 Plugin 사본은 저장소와 다를 수 있음. 전체 사본·등록·활성 상태 및 다른 PC·Hermes 버전 검증 필요 |

아직 검증하지 않았거나 확정하지 않은 사항은 다음과 같습니다.

- 실제 다중 Tool Call·다중 턴의 ID 동일·상이 관계
- 모든 Hermes Tool 실행 경로에 대한 Hook 적용 여부와 정규 EV→PD→EN E2E
- Registry 재등록·직접 Handler 호출·비동기/병렬 경계 및 native MCP instruction의 모델 수용 여부
- 다른 팀원 PC에서의 설치·실행 재현성
- 다른 Hermes 버전·운영체제와의 호환성
- 최종 필수 필드 범위와 실행 흐름 경계

과거 terminal/pwd 실제 연결 시험은 임시 Hermes 홈과 저장소 Plugin 복사본, 같은 시험 프로세스의 `running_receiver()`를 사용했습니다. 외부 LLM API 없이 실제 Dispatcher를 직접 호출했으며, 기존 Hermes 원본과 설치 Plugin을 수정하지 않았습니다. 셸 초기화를 제한하기 위해 시험 프로세스 메모리에서 로그인 셸을 비활성화하고 자식 환경을 제한했습니다. 일반 사용자 채팅 환경 전체의 재현성을 검증한 것은 아닙니다. 최근 메모리 합성 Handler 기반 Dispatch 시험과도 구분합니다.

조회 시점 Identity 일치가 일반 ALLOW·MCP 경로의 실제 dispatch 시점 Handler 고정을 보장하지 않으며, Hook 관측 이후 인자가 변경될 가능성도 남습니다. 지원 ESCALATE wrapper는 승인 인자·Handler를 재검증하지만 나중 등록 교체·직접 Handler 호출·동시성까지 보호하지는 않습니다. 정상 경로 한 건의 성공은 통신 실패 시 실제 실행 차단이나 callback Timeout 이후 worker 종료를 검증한 결과가 아닙니다. 전송기의 소켓 Timeout은 전체 작업의 절대 제한 시간이 아닙니다.

Host PRE 기반시설의 실패도 별도 경계입니다. 확인된 Hermes 소스의 PluginManager는 PRE callback 예외·timeout을 차단 지시로 바꾸지만, 바깥 dispatch 함수에는 예외 후 차단 없음으로 진행할 수 있는 경로가 있습니다. 일반 Guard 통신 실패를 Adapter가 차단하는 것만으로 이 경계의 전체 보호를 보장하지 않습니다. 실제 우회 재현·worker 종료·전체 Host 보호는 추가 검증이 필요합니다.

Guard API·EV 담당자와는 외부 통제 결과의 5필드/6필드 계약 외에도 수신부 위치·소유자, 요청·통합 API의 세부 형식, 인증·TLS·배포 주소, Session/State·Profile·Evaluation 연결, 중복 Call·Failure·POST 결과 보고·ACK 처리를 합의해야 합니다. 현재 표준 라이브러리 수신부는 개발용이며, 정규 API 수신부와의 통합은 별도 작업입니다. 합성 MCP 형식 검증이나 과거 Gmail 관측은 실제 MCP 요청의 평가·실행·보고 전체 완료를 뜻하지 않습니다. guard_control의 최종 조회 구현과 전체 연계의 미완료 범위도 구분해야 합니다.

## 12. 주의사항 및 문제 해결

| 증상 | 확인할 항목 |
| --- | --- |
| Plugin이 발견되지 않음 | 활성 홈·프로필, `plugins/ctrlai_adapter/` 바로 아래 패키지의 Python 파일 전체와 manifest의 존재, `plugin.yaml`의 이름·YAML 형식, 상위 디렉터리를 잘못 복사했는지 확인 |
| 목록은 enabled인데 Doctor 실패 | 설정상 활성 여부와 import·등록 성공은 별개임. Doctor 대상 경로, 실제 설치 파일, ERROR·WARN 및 Hermes Plugin API 호환 여부 확인 |
| Doctor는 통과했는데 실제 Hook이 동작하지 않음 | Doctor가 검사한 원본·설치본과 실행 프로세스가 로드한 사본이 같은지, 같은 홈·프로필인지, 활성화·재시작했는지 확인 |
| 실제 Tool 호출 시 Adapter 로그가 없음 | 모델이 실제 Tool을 호출했는지, Tool 이름·호출 시각, 로그 경로·회전된 파일, INFO 수준, 새 세션·재시작 및 Plugin 로딩 오류 확인 |
| 저장소 수정 내용이 반영되지 않음 | 설치 사본에 패키지의 Python 파일 전체와 manifest를 다시 복사했는지, 기존 프로세스를 재시작했는지 확인 |
| Dispatch 시험의 소스 파일이 없음 | 기본 소스 루트 또는 `CTRLAI_HERMES_SOURCE_ROOT`와 `HERMES_MODULES`의 필수 파일 확인. `HERMES_HOME`·Plugin 설치 경로와 구분 |
| policy에서 예상하지 못한 block | 모드·정수 포트·G3 충돌·인자의 port 키 거부·terminal/read_file 지원·MCP Identity·HTTP 200의 ALLOW/DENY 5필드 또는 ESCALATE/TRANSFORM 6필드·세 Call ID·추적 ID 형식 확인. 외부 3필드/4필드 결과·202·Mock ACK는 수용하지 않음 |
| ESCALATE의 once 후에도 재개되지 않음 | 현재 classic CLI·기존 timeout=0·실행 frame·Tool override 권한·Registry wrapper·ID·Arguments·Handler·중단 상태 확인. 지원 경로 밖은 차단하며 native MCP 재개 미지원 |
| TRANSFORM 뒤 새 Call이 없음 | 원본 차단과 instruction 전달만 Adapter 역할. Agent가 안내를 따르는지, MCP 결과의 untrusted wrapping, 새 Call·PRE 재진입 여부를 별도로 확인 |
| guard_control에서 차단 | native MCP Identity·PRE 접수·통제 토큰·schema 1.0·Call/evaluation ID·PENDING/FAILED·최종 결과 확인. ESCALATE의 user_decision_unsupported는 승인 환경 미지원을 뜻함. TRANSFORM의 revision_requested는 instruction 반환이며 원본 실행 허가가 아님 |
| 같은 세션의 다음 요청이 SESSION_BUSY | `/result` 보고 생산자가 없어 이전 평가가 pending일 수 있음. session ID를 임의로 바꾸어 우회하지 않고 보고·세션 해소 계약 확인 |
| guard_control(loop)에서 `loop_session_unresolved` / `RECEIPT_UNRESOLVED` | 앞 호출의 PRE 접수 응답이 유실돼 EV가 평가를 들고 있을 수 있는 상태(2026-11-06). Adapter는 같은 Hook 안(최대 3회)과 같은 세션의 다음 PRE Hook(Hook당 3회, 호출당 전체 12회)에서만 **원본 바이트를 그대로** 재전송해 같은 평가를 회수하고 NOT_EXECUTED로 정산한 뒤 다음 PRE를 보냅니다. 백그라운드 복구는 없으며, 명시 거부·ID 불일치·continuity 거부·상한 초과는 세션 차단입니다. [CHANGELOG](CHANGELOG.md) 2026-11-06 항목 참조 |
| guard_control(loop)에서 `loop_session_order_timeout` / callback `RETRYABLE` | 앞 호출의 `/result` callback이 일시 장애(연결 거부·timeout·408/429/500/502/504·PEI_NOT_READY)로 아직 ACK되지 않은 상태(2026-11-06). 같은 바이트를 backoff(0.2초→최대 10초)에 따라 POST Hook(5초 예산)과 같은 세션의 다음 PRE Hook(남은 deadline)에서만 다시 보내며, 호출당 최대 48회·600초 수명 안에서 ACK되면 다음 PRE가 진행됩니다. 401/403·400·404·409 충돌·503(결과 endpoint 미설정)·잘못된 ACK는 즉시 영구 실패(세션 차단). 백그라운드 재전송·영속 저장은 없습니다. [CHANGELOG](CHANGELOG.md) 2026-11-06 항목 참조 |
| guard_control(loop)에서 Tool 결과가 `ExecutionNotPermitted` 오류, 또는 `loop_execution_permit_refused` | 실행 게이트(2026-11-07): loop 모드에서는 native MCP Handler가 이 Adapter의 PRE Hook이 검증된 ALLOW/CONTINUE로 발급한 일회성 허가(같은 session_id·call_id·Tool entry·평가된 인자·state_epoch)가 있을 때만 1회 실행됩니다. Hook이 건너뛰어졌거나 Hermes dispatcher 오류로 차단이 무시된 dispatch, 이미 실행·정산된 호출의 재dispatch, 다른 Plugin이 바꾼 인자, Hook deadline·POST 뒤 늦은 ALLOW는 실행되지 않고 그 세션은 차단됩니다(새 세션으로 진행). 지원: Hermes d923a5eb(v0.22.2), guard_control + `ctrlai_result_token`. `ctrlai_builtin_agent_id`가 없을 때의 built-in Tool과 Adapter가 마지막으로 실행된 뒤 등록된 MCP Tool은 Hermes dispatcher 실패 시 보호되지 않습니다. 내장 통제를 켜면 통제 대상 내장 Tool도 같은 게이트를 지나며, 다른 Plugin이 Hook 없이 직접 dispatch한 내장 Tool은 실행되지 않습니다([docs/BUILTIN_TOOL_CONTROL.md](docs/BUILTIN_TOOL_CONTROL.md)). [CHANGELOG](CHANGELOG.md) 2026-11-07 항목 참조 |
| pre_intake가 접수 후에도 block | 설계된 동작. 202는 실행 허가가 아님. 거부·미전송 시 URL·Timeout·G3·native MCP Identity·접수 ID를 확인하고 policy 시험과 구분 |
| POST 큐가 비었거나 capture 실패 | POST 미발생·다른 소비자·unload·보호 한도·진단 카운터 확인. 비어 있다는 이유로 미실행을 단정하지 않음 |

Hermes CLI는 단순한 읽기 전용 조회 도구로 간주할 수 없습니다. 조사한 launcher·초기화 소스에는 중단된 업데이트 복구, 업데이트 후속 작업, 조건부 설정 migration·백업·복구, 실행 환경 선택·동기화 경로가 있습니다. 일부 시작 경로에서는 bundled Skill도 동기화합니다. Plugin 업데이트도 설정에 따라 달라집니다. 명령·설치 상태별로 동작이 다르며, 모든 CLI 호출이 항상 업데이트나 의존성 설치를 수행한다는 뜻은 아닙니다. `--version`, Plugin 목록 및 Doctor 명령도 전체 초기화 과정까지 무변경이라고 보장하지 않습니다.

API Key, OAuth Credential·Token, 실제 사용자 설정 파일과 개인 데이터는 Git에 포함하지 않습니다. 인증 파일 경로·서버 설정은 각자 로컬에서 관리하고, 공유 전에는 로그와 변경 파일에 비밀정보가 없는지 확인합니다. 프로젝트의 공통 규칙은 [CONTRIBUTING.md](../CONTRIBUTING.md)를 참고해 주세요.

## 로컬 통합 안내 (2026-11-11)

수정된 Hermes와 main의 Adapter·Core를 함께 실행하는 설정 및 지원 범위는 [로컬 통합 안내](../docs/LOCAL_INTEGRATION.md)를 참고합니다.
