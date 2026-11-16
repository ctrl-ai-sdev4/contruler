# 5-C-2 — Guard Control의 로컬 Tool Search 통합

기준 HEAD: `55dcc38c0c5a543c53450a679959fd2534d190b5`, 브랜치
`feat/mcp-escalate-approval`. 구현·검증 중 설치본, 기존 독립 시험 환경,
운영 프로필, AWS, 운영 Guard는 수정하지 않았다. Commit/Push/Merge/Rebase,
패키지 설치, 실제 사용자 승인 입력은 수행하지 않았다.

## 변경 범위와 허용 조건

- `tools/local_tool_discovery.py`(신규): Guard 등록을 Registry 프로필에 귀속한다.
  Agent의 조회 frame은 현재 스레드, 다섯 실행 ID, Tool 이름, 세션의
  enabled/disabled toolsets를 보유한다. PRE가 확인한 인자와 dispatch 인자를
  비교하고 frame은 한 번만 사용한다. 모델 인자는 이 frame을 만들 수 없다.
- `agent/tool_executor.py`: 실제 request/execution middleware와 PRE를 감싸는
  조회 frame을 만든다. Guard 적용 시 `tool_call` scope 검사도 읽기 전용
  카탈로그를 사용한다. 관리형 Relay가 활성화됐거나 상태 확인에 실패하면
  검색어가 interceptor로 전달되기 전에 조회를 거부한다.
- `model_tools.py`: Guard 적용 검색·설명을 카탈로그 재생성보다 먼저 판정한다.
  직접 호출은 Agent/PRE frame이 없으면 차단한다. PRE 후 프로필 변경이나
  unload가 발생해도 기존 frame이 끝날 때까지 일반 Hosted bridge로 전환하지 않는다.
- `tools/tool_search.py`: 내부 `local_only` keyword에서 Hosted 검색·설명,
  전체 Registry의 hidden-source 조회, 조회 통계를 호출하지 않는다.
  설정은 읽기 전용 로더를 사용하며 결과에 Hosted 미지원 범위를 표시한다.
- Adapter `__init__.py`, `guard_control.py`: `guard_control`에만 조회 Guard를
  등록·해제한다. 잘못된 Guard 설정에서도 직접 검색의 외부 fallback을 막는다.
  유효한 현재 frame을 PRE에서 확인한 검색·설명만 통과시킨다.

공통 Hook signature, Guard 요청/응답 계약, 승인 입력 검사, 실행 Permit,
HandlerProbe, POST/ACK 정산 코드는 변경하지 않았다. 특정 MCP 이름은
제품 코드에 추가하지 않았다. Guard 미등록 프로필의 기존 Hermes 검색 동작은
유지한다.

## 외부 통신 경계

조회는 현재 세션의 toolset 선택과 현재 프로필 Registry에 이미 있는 스키마만
읽는다. `get_tool_definitions()` 재호출, `metadata_push.start()`, availability
probe, dynamic schema callback은 수행하지 않는다. check_fn이 있는 Tool은
기존 positive availability cache가 유효할 때만 포함한다. 캐시가 없거나
만료됐거나 동적 스키마가 필요한 항목은 제외한다. 조회가 외부 갱신을
대신 수행하지 않는다.

세션 밖 Tool은 검색 결과와 source 요약에서 제외하며 설명·실행은 거부한다.
로컬/Hosted 이름이 섞인 describe는 전체 거부한다. 검색은 로컬 카탈로그만
대상으로 하므로 연결된 Hosted 계정이나 검색어 종류가 외부 검색을 활성화하지
못한다. `local_only`는 모델 args가 아니라 내부 호출 keyword다.

이 경계는 로컬 조회로 추가 발생하는 카탈로그/connector I/O를 대상으로 한다.
기존 세션 시작 시의 메타데이터 게시나 설치된 다른 Plugin의 임의 I/O 전체를
차단하는 네트워크 sandbox는 아니다. 이 단계에서는 관리형 Relay 조회를 지원하지
않고 fail-closed 처리한다.

## 실제 MCP 실행과 POST

Agent의 기존 `tool_call` unwrap, 세션 범위·스키마 검사를 유지한다.
원본 이름·서버 식별과 원본 인자로 기존 Guard PRE를 수행하고, ALLOW 또는
기존 ESCALATE의 유효한 Allow once 경로가 발급한 실행 Permit을 HandlerProbe가
소비한 뒤에만 원본 Handler에 진입한다. 조회 허용이 이 실행 Permit을 만들지 않는다.

조회는 Hermes의 POST 관측만 남긴다. Guard evaluation, LinkTable 실행 record,
result callback, ACK를 만들지 않는다. 실제 MCP 요청의 POST는 기존 실행 record에
연결되고 /result ACK로 정산된다.

## 테스트와 검증 범위

`adapter/tests/test_local_tool_search_agent.py`는 실제 Hermes 모듈 전체를 import해
Agent parser, sequential dispatch closure, middleware/PRE pipeline, POST 발행을
실행한다. UI 시작·heartbeat만 시험 대역이며 Router, Guard loop, Registry,
HandlerProbe는 제품 코드다. MCP Handler는 메모리 합성 함수이고 Guard는
loopback의 scripted ARSF다. LLM, 외부 MCP, AWS, 운영 Guard는 호출하지 않는다.
실제 사용자 승인 입력을 생성하지 않는다.

제품 수정 전에 검색·설명의 `intake_not_sent`, 직접 검색의 PRE 이전 로더 진입,
선택 후 실행 체인 단절을 실패로 확인했다. 프로필 변경 fallback과 Relay interceptor
진입도 별도 실패를 재현한 뒤 수정했다.

최종 검증 집합(반복 실행은 중복 합산하지 않음):

| 시험 | 결과 |
| --- | ---: |
| 신규 실제 Agent 로컬 검색 통합 | 19 PASS |
| 기존 Guard ESCALATE dispatch | 41 PASS |
| 기존 built-in control dispatch | 20 PASS |
| 기존 scripted Guard control dispatch | 11 PASS |
| 기존 built-in control units | 27 PASS |
| 기존 Guard control/receipt recovery | 34 PASS |
| Hermes tool_search / multiquery / model_tools | 45 / 27 / 23 PASS |
| 합계 | 247 PASS |

신규 시험은 ON assembly·검색·설명, 세션 밖 검색/설명/실행, 연결된 Hosted
계정·혼합 describe, metadata/probe/schema callback 미호출, positive/unknown/expired
cache, scope/ID/스레드/인자/프로필 불일치, scope 복구와 재사용 거부, 직접 호출,
잘못된 설정, Relay 차단, OFF native 실행, 원본 식별자·인자의 PRE, Permit 소비,
Handler 진입, Deny와 무입력 ESCALATE, POST/ACK, PRE 이후 인자 변조 거부를 확인한다.
Guard가 없는 일반 Hermes의 Hosted branch 유지도 합성 호출로 확인한다.

신규 시험은 임시 Home만 사용하며 PRE caller-thread 조건인
`plugins.hook_callback_timeout: 0`을 그 임시 설정에 지정한다. 다른 스레드에서
PRE를 수행하면 조회도 차단한다. 오프라인 audit fence는 합성 Guard의 정확한
loopback port 외 네트워크와 subprocess를 거부하며, 조회 시험은 경계 진입 시도도
검사한다.

표준 라이브러리 회귀는 저장소 루트에서 기존 방법으로 실행한다.

```sh
CTRLAI_HERMES_SOURCE_ROOT="$PWD/Hermes_0.22.2/hermes-agent" \
  python3 -I -S -B adapter/tests/test_guard_escalate_hermes_dispatch.py -v
CTRLAI_HERMES_SOURCE_ROOT="$PWD/Hermes_0.22.2/hermes-agent" \
  python3 -I -S -B adapter/tests/test_builtin_control_hermes_dispatch.py -v
CTRLAI_HERMES_SOURCE_ROOT="$PWD/Hermes_0.22.2/hermes-agent" \
  python3 -I -S -B adapter/tests/test_guard_control_hermes_dispatch.py ScriptedArsfGuardControlDispatchTests -v
python3 -I -S -B -m unittest discover -s adapter/tests -p test_builtin_control_units.py -v
python3 -I -S -B -m unittest discover -s adapter/tests -p test_guard_control.py -v
```

신규 시험은 기존 Hermes 의존성이 있는 Python으로 별도 프로세스에서 실행한다.

```sh
"$HERMES_PYTHON" -I -B adapter/tests/test_local_tool_search_agent.py -v
```

Hermes 기존 세 파일은 `scripts/run_tests.sh`로 실행했다. 이미 설치된 runtime
의존성과 pytest를 임시 wrapper로 연결했고 임시 HOME을 사용했다. 패키지
설치·환경 sync는 하지 않았다. wrapper는 compileall 최적화를 건너뛰고
외부 소켓을 거부한다. 테스트 자체와 파일별 subprocess 격리는 정식 runner다.

## 미지원과 후속 실제 E2E

Hosted 조회, 동적 스키마 실행, availability 외부 갱신, 관리형 Relay 조회,
조회용 실행 문맥이 없는 직접 dispatch, 직접 MCP ESCALATE 확장은 미지원이다.
캐시 만료 때문에 가려진 Tool은 일반 Hermes가 별도로 가용성을 갱신해 유효한
positive cache를 확보하기 전까지 로컬 검색·선택에서 제외된다.

이번 자동화는 실제 CLI/LLM/외부 MCP E2E가 아니다. 후속 격리 환경에서 이번
Hermes 소스 파일들과 Adapter를 함께 사용하여 Search ON 검색→설명→선택 후
실제 사용자 Allow once / Deny / Ctrl+C와 MCP wire·POST/ACK를 확인해야 한다.
기존 사용자 제공 실제 E2E PASS는 보존하되 이번 Search ON 구현의 실제 E2E
완료로 확대하지 않는다. 기존 설치본이나 `hermes_ChangeDoc/changed` 배포 묶음은
이번에 갱신하지 않았다.
