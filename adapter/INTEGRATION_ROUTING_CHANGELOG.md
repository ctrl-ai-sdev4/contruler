# Adapter Integration Routing 변경 이력

## 2026-10-21 — 개발용 Policy 모드 terminal 명령 제한 제거

- 기준 시간대: Asia/Seoul.
- 대상 브랜치: `test/guard-integration`.
- 작업 시작 HEAD: `e763c438127f9fbc9358d41b7da347a655262914`.
- 작업 시작 상태: staged/unstaged/untracked 변경이 없는 Clean 상태.
- 범위: Adapter 개발본의 terminal 전달 제한 제거, Mock 단위 테스트, 본 문서.
- Commit/Push, 브랜치 전환·생성, fetch/pull/merge, PR 생성은 하지 않았다.

### 기존 동작과 변경 목적

기존 `run_terminal_allow()`는 `_is_pwd()`로 Arguments가 정확히
`{"command":"pwd"}`인지 확인했다. 따라서 `ls`나 `pwd`에 `workdir`, `timeout`
등 선택 인자가 붙은 요청도 실제 EV·PD 평가 전에 Adapter에서 차단되었다.

이번 변경은 terminal 명령의 업무상 허용 판단을 Adapter의 하드코딩에서 분리한다.
유효한 JSON object Arguments를 독립 snapshot으로 만들어 신뢰 가능한 terminal
Registry Identity 확인 후 Guard에 전달한다. 실제 Guard의 유효한
`ALLOW/CONTINUE` 응답이 검증될 때만 Hook은 `None`을 반환한다.
`None`은 Hermes 기존 경로의 continuation이며 실제 Tool 실행·성공 증거는 아니다.

### 실제 변경 파일·함수

| 파일 | 실제 변경 |
|---|---|
| `adapter/hermes_plugin/ctrlai_adapter/allow_hook.py` | `_is_pwd()` 삭제. `run_terminal_allow()`의 요청 snapshot 생성 시점을 Identity 조회 전으로 이동하고 조회 직후 Arguments 변경 검사 추가. 모듈 설명 수정. |
| `adapter/tests/test_allow_hook.py` | pwd 전용 거부 테스트를 새 요구사항에 맞게 대체. 명령·선택 인자 전달, JSON 검증, 독립 snapshot, 변조 거부, Mock HTTP 202 거부 테스트 추가·보완. |
| `adapter/INTEGRATION_ROUTING_CHANGELOG.md` | 이번 변경·검증·잔여 범위 기록. |

추가 Adapter 테스트 파일은 수정하지 않았다. `run_mcp_allow()` 구현,
`__init__.py`의 Policy Router, G3 구현 및 HTTP transport 구현도 수정하지 않았다.

### 수정 전후 동작

아래 결과는 Identity와 ID·port 등 다른 조건이 정상일 때의 Policy terminal 경로다.

| 입력·상황 | 수정 전 | 수정 후 |
|---|---|---|
| `{"command":"pwd"}` | Guard 전달 | Guard 전달 |
| `{"command":"ls"}` | Adapter에서 전달 전 차단 | 원본 값으로 Guard 전달 |
| `{"command":"pwd","workdir":"/synthetic"}` | Adapter에서 전달 전 차단 | 원본 값으로 Guard 전달 |
| 유효한 선택 인자·유니코드 문자열·중첩 배열 | pwd 전용 형태가 아니면 전달 전 차단 | JSON 검증 후 독립 snapshot 전달 |
| 정상 `ALLOW/CONTINUE` + 정확한 ID 일치 | continuation | continuation |
| 정상 `DENY/BLOCK` | 차단 | 차단 |
| 잘못된 Identity·JSON·ID | 차단 | 차단 |
| Identity 조회 중 Arguments 변경 | pwd 범위 검사로 일부 변경 감지 | snapshot과 현재 입력의 검증된 JSON 표현 비교로 감지 |

Adapter는 JSON object 형식을 검증한다. 이 변경이 terminal의 전체 인자 Schema나
명령 실행 가능성·안전성을 검증하는 기능을 추가한 것은 아니다. Policy Router의
신뢰 설정 충돌 검사(예: Tool Arguments의 `port` 키 거부)는 그대로 유지된다.

### 유지·보완된 검증

1. Tool 이름이 정확히 `terminal`이고, 기존 현재 Registry 기반 Identity 관찰 결과가
   정확한 관찰 타입 및 `matches_at_lookup is True`여야 한다. 이름만으로 신뢰하지 않는다.
2. 기존 `build_request()`·`serialize_request()`를 재사용한다. JSON object, 문자열 키,
   유한 숫자, UTF-8, 허용 JSON 타입을 검사하고 순환 참조 등을 거부한다.
3. 원본 session/call ID를 보존하고 요청별 UUID request ID를 생성한다.
4. JSON 왕복으로 원본과 분리된 Arguments snapshot을 만든다.
5. Identity 조회 전에 요청을 만들고 직렬화한 뒤, 조회 직후 현재 Arguments를 넣은
   요청의 검증된 직렬화 바이트와 비교한다. 명령·선택 인자·중첩 배열 변경뿐 아니라
   Python 동등 비교에서 같게 취급되는 `1`→`True`, `1`→`1.0`도 거부한다.
6. 전송 전 원본 세 ID를 고정하고 Guard 응답의 정확한 키·타입·ID 및
   `ALLOW/CONTINUE` 조합만 continuation으로 처리한다.
7. Mock ACK, HTTP 202, 잘못된 응답, DENY, 통신 실패는 실행 진행으로 바꾸지 않는다.
   재시도·Mock fallback·직접 Handler 호출을 추가하지 않았다.
8. native MCP는 기존 Registry·Handler Identity 검증과 원래 server/tool 이름 전달을
   유지한다. Gmail 전용 하드코딩은 추가하지 않았다.
9. G3 Mock 경로와 Policy 경로의 분리 및 Router의 G3 충돌 차단을 유지한다.
   legacy G3 시험의 pwd 전용 제한은 이번 변경 대상이 아니다.

직렬화 비교는 보수적이다. Identity 조회 중 object key의 순서만 바뀐 경우에도
바이트가 달라지면 차단될 수 있다. 또한 비교는 해당 조회 경계에서만 수행한다.
동시 변경이 일어났다가 복구되는 모든 경우를 감지하거나, 그 이후 다른 Plugin·Hermes의
Arguments 변경 및 Handler 교체를 고정한다고 주장하지 않는다.

### 실제 실행한 테스트와 결과

기존 가상환경 `/home/yeong/.venvs/ctrlai-pd-uv`를 사용했다. 패키지 설치나 환경 설정
파일 변경은 하지 않았다. `-I -B`로 실행했고 다음 파일의 단위 테스트만 선택했다.
각 명령은 저장소 루트에서 실행했다.

```bash
/home/yeong/.venvs/ctrlai-pd-uv/bin/python -I -B -m unittest discover -s adapter/tests -p test_allow_hook.py -v
/home/yeong/.venvs/ctrlai-pd-uv/bin/python -I -B -m unittest discover -s adapter/tests -p test_mcp_allow_hook.py -v
/home/yeong/.venvs/ctrlai-pd-uv/bin/python -I -B -m unittest discover -s adapter/tests -p test_policy_router.py -v
/home/yeong/.venvs/ctrlai-pd-uv/bin/python -I -B -m unittest discover -s adapter/tests -p test_g3_trial.py -v
```

| 구분 | PASS | FAIL | ERROR | SKIP |
|---|---:|---:|---:|---:|
| 변경 전 `test_allow_hook.py` 기준 확인 | 20 | 0 | 0 | 0 |
| 변경 후 `test_allow_hook.py` | 25 | 0 | 0 | 0 |
| 변경 후 `test_mcp_allow_hook.py` | 14 | 0 | 0 | 0 |
| 변경 후 `test_policy_router.py` | 18 | 0 | 0 | 0 |
| 변경 후 `test_g3_trial.py` | 25 | 0 | 0 | 0 |
| **변경 후 합계** | **82** | **0** | **0** | **0** |

기준 확인과 변경 후 합계를 더해 서로 다른 검증 사례 102개라고 주장하지 않는다.
subTest 내부 반복 횟수도 별도 PASS 수로 더하지 않았다. 모든 명령의 종료 코드는 0이다.
`git --no-optional-locks diff --check`도 오류 없이 통과했다.

`test_args_changed_during_lookup_cannot_expand_scope`는 유지하고 통과했다.
추가 테스트는 조회 중 선택 인자 추가·삭제, 중첩 배열 변경, JSON 타입 변경 및
유효하지 않은 값으로의 변경이 Guard 전송 전에 차단되는지 확인한다.

테스트의 Identity·Guard 응답은 합성/Mock이다. 응답 parser를 실제로 사용하는
단위 사례는 있지만, HTTP 202 사례의 `HTTPConnection`도 Mock이다.
실제 HTTP 연결, 서버, Hermes, terminal Handler, MCP 원격 Tool, OpenRouter,
EV/PD/OPA/EN 통합 실행은 하지 않았다. 명령 문자열 `ls`, `pwd`, `printf`는
검증용 데이터이며 셸에서 실행하지 않았다.

### 미구현·미검증 및 후속 작업

- 이번 수정만으로 실제 Hermes E2E가 완성된 것은 아니다.
- Hermes 설치 Plugin·설정은 변경하지 않았다. 개발본 반영·실제 활성화는 미검증이다.
- terminal 이외 내장 Tool 범용 지원은 별도 확인이 필요하다. 현재 Router는 정확한
  terminal 외 이름을 native MCP 후보 조회로 넘기며, 해당 Identity 확인이 실패하면
  차단한다. 다른 내장 Tool을 이름만 믿고 `built_in`으로 보내지는 않는다.
- 추가 내장 Tool 지원에는 Tool별 신뢰 가능한 현재 Registry/Handler 식별과
  origin에 따른 명시적 routing, 회귀 테스트가 필요하다.
- Guard EV→D1→PD 내장 Tool 계약은 아직 별도 검토·합의·구현이 필요하다.
  terminal Metadata/로컬 Profile, EV 평가 Identity와 D1 built-in 표현 연결,
  LIVE 출처 처리, Boundary 설정 및 실제 PD→EN 연계를 포함한다.
- 기존 `TemporaryGuardProcessor`는 SYNTHETIC google_workspace MCP 단일 요청용이다.
  이번에 LIVE terminal용으로 확장하지 않았다.
- 실제 Guard Policy ALLOW/DENY, 실제 Tool 실행/차단, 최종 실행 Arguments 일치,
  timeout 조합, CLI 차단 표시 문제는 이번 Mock 테스트로 검증하지 않았다.
- 실행 후 EV State Commit과 연속·병렬 호출 상태 관리는 이번 범위 밖이다.
- Adapter의 정적 차단 메시지만으로 Guard Policy DENY와 입력·통신 실패를
  구분할 수 없다는 기존 한계도 유지된다.

이전에 작성한 **「CTRL+AI — 내장 Tool EV→D1→PD 인터페이스 정합성 검토」 Codex 프롬프트는 입력하거나 실행하지 않았다.**
다만 별도로 전달된 읽기 전용 조사 보고서는 존재하며, 해당 조사 결과와 이번 Adapter 코드 수정 작업은 구분한다.

후속 단일 PRE 통합은 내장 Tool 계약·Identity·출처 의미를 먼저 합의하고,
실제 EV 결과를 기존 PD Service→EN에 전달하는 별도 로컬 연결 계층으로 검증해야 한다.
정상 Decision 생성 실패를 ALLOW 또는 DENY로 만들어서는 안 된다.

### 협업 범위와 Git 상태

`execution-evaluation/`, `policy-decision/`, `profile-management/`, `enforcement/`의
다른 팀원 코드는 수정하지 않았다. 기존 다른 문서, Hermes 설치본, 인증·설정도
수정하지 않았다. 소스·테스트 두 파일과 본 신규 문서만 작업 범위에 포함된다.

대상 브랜치와 기준 HEAD는 유지하며, 작업 결과는 미커밋 변경으로 남긴다.


## 2026-10-21 — Policy 모드 Registry 기반 read_file 지원

### 변경 배경과 범위

- 브랜치: `test/guard-integration`.
- 기준 HEAD: `e763c438127f9fbc9358d41b7da347a655262914`.
- 기존 미커밋 변경을 유지한 채 Adapter 소스·테스트와 본 문서만 변경했다.
- 기존 Policy Hook은 terminal만 내장 경로로 보내고 read_file은 MCP 검증으로
  전달했다. read_file은 Hermes의 file Toolset 내장 Tool이므로 해당 경로로 처리할 수 없었다.
- 앞선 미적용 변경안의 Legacy/G3 치환 오류를 수정했다. 실제 적용은 Policy 함수에
  한정했으며 `_on_pre_tool_call()` 원문과 terminal 전용 G3 조건은 보존했다.
- 문서는 본 `INTEGRATION_ROUTING_CHANGELOG.md`에만 추가했다.
  잘못 지정됐던 `INTEGRATION_CHANGELOG.md`는 생성하지 않았다.

### 실제 변경 파일·함수

| 파일 | 변경 |
|---|---|
| `hermes_plugin/ctrlai_adapter/__init__.py` | Policy의 `_on_allow_pre_tool_call()`이 terminal/read_file 후보를 `run_builtin_allow()`로 전달. Legacy/G3와 나머지 Router 로직은 유지. |
| `hermes_plugin/ctrlai_adapter/hermes_registry.py` | 두 Tool의 제한된 명세 표와 `observe_loaded_builtin_identity()` 추가. Registry 읽기 경로를 공유하며 terminal의 기존 순수 Validator·관찰 반환 타입은 호환 wrapper로 유지. |
| `hermes_plugin/ctrlai_adapter/builtin_identity.py` 신규 | 불변 조회 시점 관찰 결과. 실제 실행 Identity 보장을 뜻하지 않음. |
| `hermes_plugin/ctrlai_adapter/allow_hook.py` | 공통 `_run_builtin_allow()`와 후보 진입점 추가. terminal 전용 public helper를 유지하고 snapshot/응답 검증을 재사용. `run_mcp_allow()` 본문은 변경하지 않음. |
| `tests/test_builtin_support.py` 신규 | 가짜 Registry·등록 callback·Mock Guard를 이용한 두 내장 Tool 지원 및 Legacy/G3 범위 검증. |
| `tests/test_mcp_allow_hook.py` | read_file 거부 시험을 새 내장 Identity 경로에 맞춤. 불일치 시 차단·Guard 미전송·MCP 조회 미호출을 검사. 기존 MCP 정상/오류 검증은 유지. |
| `INTEGRATION_ROUTING_CHANGELOG.md` | 본 항목 추가. 기존 기록 삭제·재작성 없음. |

### 변경 전후 경로와 현재 지원 범위

- 이전 Policy: terminal → terminal 경로, 나머지 → native MCP 검증.
- 현재 Policy: 지원 표의 terminal/read_file → 내장 Identity 검증 → 공통 Guard 요청;
  나머지 → 기존 native MCP Identity 검증.
- 표의 이름 일치는 후보 선택일 뿐 신뢰 판정이 아니다.
  현재 Scope의 실제 Registry Entry 및 Toolset, 로딩된 모듈에서 독립적으로 얻은
  Handler 참조를 확인해야 전송한다.
- terminal: Toolset terminal, tools.terminal_tool._handle_terminal.
- read_file: Toolset file, tools.file_tools._handle_read_file.
- 모듈의 globals/Registry alias와 Entry 타입을 검사한다. read_file은 동기 Handler
  등록 여부도 검사한다. 누락·불일치·초기화 중 모듈은 차단한다.
- 다른 내장 Tool을 built_in으로 자동 지원하지 않는다. 기존 MCP 경로는 실제 native
  MCP mapping/Toolset/Factory Handler 조건을 만족해야 하므로 미지원 내장 Tool의
  이름만으로 통과하지 않는다.
- Native MCP의 원래 서버/Tool 이름 전달 및 기존 검증은 유지했다.
  Gmail 전용 하드코딩이나 원격 실행 기능은 추가하지 않았다.
- Legacy/G3는 terminal 전용이다. read_file 지원은 policy 모드에만 적용된다.

### Guard 요청 및 안전성

검증된 read_file은 origin=built_in, tool_name=read_file, context.data_source=LIVE로
전달한다. LIVE는 실제 Hook 출처 인증이 아니다. Arguments의 의미·값을 바꾸지 않고
JSON snapshot을 만든다. session/call ID를 유지하고 요청마다 request ID를 생성한다.

- Identity 조회 전 snapshot과 조회 후 Arguments를 비교한다.
- 정상 구조 및 세 ID가 정확히 일치하는 ALLOW/CONTINUE에서만 Hook은 None을 반환한다.
- DENY/BLOCK, ESCALATE, Mock ACK, 잘못된 구조·ID, 통신/예외는 메시지를 포함한 차단이다.
- 추가 재시도, G3 Mock fallback, 직접 Handler 실행은 없다.
- Adapter는 JSON 형식을 검사한다. 전체 read_file Arguments Schema, 실제 파일 접근 권한,
  업무상 허용 여부를 자체 판단하는 기능을 추가하지 않았다.
- None/CONTINUE는 실행 성공 증거가 아니다. Registry 조회 뒤 재등록·Scope 변경이나
  Hook 이후 인자 변경까지 고정하지 않으며 기존 TOCTOU 한계가 남는다.

### 실행한 테스트와 실제 결과

기존 가상환경을 사용하고 패키지 설치·업데이트는 하지 않았다.

```bash
env PYTHONDONTWRITEBYTECODE=1 /home/yeong/.venvs/ctrlai-pd-uv/bin/python -I -B -m unittest discover -s adapter/tests -p test_builtin_support.py -v
```

회귀는 아래 선택 모듈을 한 독립 프로세스에서 실행했다.

```bash
env PYTHONDONTWRITEBYTECODE=1 /home/yeong/.venvs/ctrlai-pd-uv/bin/python -I -B - <<'PY'
from pathlib import Path
import sys
import unittest
sys.path.insert(0, str(Path('adapter/tests').resolve()))
names = ['test_allow_hook', 'test_hermes_registry', 'test_terminal_identity', 'test_mcp_allow_hook', 'test_mcp_identity', 'test_policy_router', 'test_g3_trial', 'test_request', 'test_policy_transport']
suite = unittest.defaultTestLoader.loadTestsFromNames(names)
result = unittest.TextTestRunner(verbosity=2).run(suite)
sys.exit(0 if result.wasSuccessful() else 1)
PY
```

| 묶음 | PASS | FAIL | ERROR | SKIP |
|---|---:|---:|---:|---:|
| 신규 builtin 지원 | 15 | 0 | 0 | 0 |
| 기존 terminal allow Hook | 25 | 0 | 0 | 0 |
| Hermes Registry / terminal Identity | 37 | 0 | 0 | 0 |
| MCP allow Hook / MCP Identity | 35 | 0 | 0 | 0 |
| Policy Router | 18 | 0 | 0 | 0 |
| G3 | 25 | 0 | 0 | 0 |
| Request builder | 25 | 0 | 0 | 0 |
| Policy Transport | 26 | 0 | 0 | 0 |
| 합계 | 206 | 0 | 0 | 0 |

두 실행 모두 종료 코드 0이다. subTest를 추가 PASS로 세지 않았다.
git diff 공백 검사도 통과했다.

신규 시험은 가짜 로딩 모듈/Registry와 Mock Guard Decision을 사용한다. 실제 callback
등록/호출, 내장 Identity 검증, snapshot, ID 연결, ALLOW/DENY/오류 처리를 검사했다.
Registry Handler 자체는 실행하지 않았다. Mock Guard의 ALLOW/DENY는 실제 PD 결과가 아니다.

기존 Transport 회귀에는 테스트가 만든 ephemeral localhost Receiver와 실제 EN을
사용하는 HTTP 사례가 포함된다. PD 입력은 시험 데이터이며 실제 EV/PD/OPA 판단이 아니다.
해당 Receiver의 연결·서버 스레드 종료도 기존 시험에서 확인했다.
실행 중인 별도 Guard나 외부 API에 접속하지 않았다.

실제 Hermes Agent/Plugin 로딩, 실제 Tool Handler, MCP 원격, Provider/LLM 및
실제 read_file Guard 평가 연결은 이번에 실행하지 않았다. 별도의 opt-in
Hermes source dispatch 시험과 전체 다른 팀 테스트도 실행하지 않았다.

### Guard 측 제약과 후속 작업 — 미완료

- 현재 Guard Bridge는 terminal 단일 PRE 전용이다. 이번 Adapter 변경만으로
  read_file Guard 통합이 완료되지 않는다. 그 Bridge에 보내면 정상 승인 경로가 없다.
- read_file Metadata/Profile·Boundary 및 두 Tool 카탈로그를 지원하는 Guard Bridge가 필요하다.
- 동일 Receiver·Policy·프로세스의 연속 PRE 처리는 후속 작업이다.
- Guard 화면의 실제 EV/PD Rule/Reason/Version/EN 출력은 후속 작업이다.
- 실제 Hermes 자연어 read_file 실행과 terminal 차단, 최종 실행 Arguments/Handler
  일치 확인은 별도 검증해야 한다.
- 기존 합성 EV/PD/OPA 평가 결과와 이번 Mock Adapter 시험을 실제 Hermes E2E로
  합쳐서 완료 처리하지 않는다. POST State Commit도 이번 범위 밖이다.
- EV·PD·EN·Policy·Guard Bridge/Receiver 및 Hermes 원본·설치 Plugin·설정은 변경하지 않았다.
  기존 terminal/MCP/G3 관련 미커밋 작업은 보존하며 Commit/Push는 하지 않았다.
