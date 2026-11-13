> 2026-11-12: Metadata 수집 코드를 유지하면서 main의 사전 검사 디스패처 예외 차단 패치 3개를 반영했습니다. [통합 기록](../../docs/HERMES_ADAPTER_MAIN_SYNC.md)을 참고하세요.

> **Metadata 1.4 안내** — Metadata 1.4: 기업·직원·설치 ID를 읽고 Delivery 1.1로 공급합니다. 실행 중 소유 변경과 기존 Outbox의 임의 소유 전환은 거부합니다. [설정·전환 안내](../../docs/Metadata_직원별_분리_v1.4.md)

> 2026-11-06: 아래는 과거 검증·적용 기록입니다. 현재 자동 공급 설정은 ../../docs/README.md를 참고하세요.

# Hermes 0.22.2 Metadata Push 수정 내역

작성일: 2026-10-31 (Asia/Seoul)

## 목적과 범위

확정된 1안인 **Hermes → 연동 Module → Capability Server**의 수집 연결을 구현했다. Hermes는 원본 수집·완전성·계기를 책임지고 Module은 정규화·영속 접수·전송·재시도를 맡는다. 이번 기본 실행 대상은 실제 서버/DB가 아닌 JSON reference receiver다. 도구 실행, CONTRULER 경유, 분류/Profile 생성은 추가하지 않았다.

근거:
- [수집 연결 제안](https://app.notion.com/p/9aa28143a12682d993948144b1cebbfd): 문서의 미확정 표기와 달리 사용자가 1안 확정을 명시했다.
- [1안 구성 및 구현 가이드](https://app.notion.com/p/c1028143a12682909ea20125f57162e1): 완전한 원본 목록, Source 분리, 멱등·순서·연결 상태, Outbox의 기준.

작업한 실제 폴더:

```text
C:\Users\ehguq\OneDrive\바탕 화면\KISIA\Hermes_0.22.2\hermes-agent
C:\Users\ehguq\OneDrive\바탕 화면\KISIA\Metadata Module for Hermes
```

기존 Module이 KISIA 아래로 이동한 것을 확인해 이 경로에 연결했다. 원본 JSON 두 개, 기존 Static Capability Server, 사용자 실사용 config.yaml/.env는 수정하지 않았다. 연동은 기본 OFF이며 실사용 Agent나 MCP 서버를 실행하지 않았다.

## 변경 파일

| Hermes 파일 | 변경 내용 |
|---|---|
| `tools/metadata_push.py` (신규) | profile별 Module 로드·수명 관리, 초기 활성화, 원본 전달, 상태 조회, Worker, 종료 처리 |
| `tools/mcp_tool_metadata.py` (신규) | 기존 pagination을 재사용하면서 반복 cursor·잘못된 cursor·한도 초과·중복 이름을 거부 |
| `tools/registry.py` | 잠금 안에서 기본 내장 등록만 깊은 복사하는 `export_builtin_metadata()` 추가 |
| `model_tools.py` | 내장 discovery 직후 기본 목록 캡처, 도구 정의 초기화 시 `metadata_push.start()` 호출 |
| `tools/mcp_tool.py` | 연결/변경 중 수집 결과 무효화용 revision 필드 추가 |
| `tools/mcp_tool_transport.py` | 초기 연결·재연결의 전체 목록 확보 후, 모델용 변환/등록 전에 원본 전달 |
| `tools/mcp_tool_health.py` | list_changed revision 갱신·cache 무효화·갱신 목록 전달·수집 실패 상태 전달 |
| `tools/mcp_tool_server_run.py` | transport 종료·예외·취소 시 재연결 backoff 전에 DISCONNECTED 전달 |
| `tests/tools/test_metadata_push.py` (신규) | 실 config·Module·JSON 저장을 사용하는 연동 테스트 |
| `metadata_push.example.yaml` (신규) | OFF 상태의 설정 예시 |
| `.gitignore` | `work/metadata-*` 검증 전용 환경·임시 데이터 제외 |

| Module 파일 | 변경 내용 |
|---|---|
| `metadata_bridge/bridge.py` | HTTP 대기 중 enqueue 잠금 해제, 결과 저장 시 새 접수 내역 보존, 기존 publisher/epoch 불일치 거부 |
| `metadata_bridge/owner.py` (신규) | Windows/POSIX OS 파일 잠금으로 동일 profile 저장소의 중복 owner 거부 |
| `scripts/hermes_push_smoke.py` (신규) | 원본 fixture 206개 → 실제 Hermes adapter → JSON 수신기 시연 |
| `README.md` | 연동 및 시연 실행 설명 추가 |
| `tests/test_bridge.py` | 재시작 시 publisher/epoch 변경 거부 검증 추가 |

## 실제 호출 흐름

```text
model_tools import
  → 내장 도구 discovery
  → export_builtin_metadata: 성공적으로 등록된 기본 항목 캡처
  → 플러그인 discovery (기존 흐름)

get_tool_definitions / MCP 수집 완료
  → 현재 profile config의 metadata_push.enabled 확인
  → Module 로드 / profile별 owner 잠금 / 기존 JSON Outbox 복구
  → 내장 목록 enqueue (해당 runtime에서 한 번)
  → MCP 원본 목록 또는 상태 enqueue
  → 별도 Worker가 Module.deliver_once() 호출
  → mode=json: JSON 수신기 / mode=http: 제안 Push API
```

모듈을 import하는 것만으로 Worker나 네트워크를 시작하지 않는다. 실제 start는 도구 정의 초기화 또는 MCP 수집/상태 계기에서 일어난다. 즉 프로세스 실행 직후가 아니라 도구 시스템이 준비되는 시점이다. MCP가 없어도 도구 정의 초기화를 통해 내장 목록을 전달한다.

Hermes 재시작 시 기존 event ID·본문·순번을 복구하고 새 내장/MCP 목록을 추가 접수한다. 동일 내용은 수신기가 NO_CHANGE로 처리한다. epoch를 재시작마다 새로 만들지 않는다.

실행 중 enabled를 켠 경우 다음 도구 정의 초기화/수집 계기에 시작한다. 현재 프로세스에서 검증 완료된 MCP 원본을 메모리에 보관하므로 이미 연결된 서버도 전달할 수 있다. list_changed를 받으면 이전 cache를 즉시 무효화하며 새 목록 확보 전에는 재사용하지 않는다. 사용자가 YAML을 편집한 직후 이벤트가 전혀 없어도 즉시 켜지는 파일 감시 기능은 없다.

## 입력의 원본과 완전성

- MCP는 SDK 객체의 `model_dump(mode="json", by_alias=True, exclude_unset=True)`를 사용한다. 원래 도구 이름, Schema, annotations, SDK가 보존하는 `_meta`를 모델용 변환 전에 복사한다.
- **SDK가 JSON decode 시 이미 버린 알 수 없는 최상위 필드는 이 지점에서 복원할 수 없다.** 사용 중인 MCP 2.0 SDK의 Tool은 임의 최상위 extra를 보존하지 않는다. 완전한 wire JSON 보관이 필수라면 후속으로 SDK transport decode 이전 수집이 필요하다. 로컬 JSON fixture를 dict로 전달하는 경우에는 전체 필드가 유지된다.
- 내장 목록은 성공적으로 import된 모듈의 기본 Registry 항목이다. MCP와 profile plugin overlay는 포함하지 않으며 동적 schema override·실행 가능성 결과를 합성하지 않는다. 환경에 따라 import 실패/등록 도구 수가 달라질 수 있고 fixture의 83개가 항상 실행 가능하다는 뜻도 아니다.
- 완전한 빈 목록은 정상 Snapshot이다. 페이지 실패·cursor 반복·한도 초과를 빈 목록이나 부분 Snapshot으로 보내지 않는다.
- 수집 중 list_changed 또는 연결 교체가 생기면 이전 결과를 폐기한다. 원격 서버가 페이지 전체에 대한 원자적 Snapshot을 보장한다는 뜻은 아니다.
- 엄격한 pagination 검증은 MCP 초기/변경 수집에 적용되므로 Push가 OFF여도 불완전 목록 등록을 차단한다. 공용 `_paginate_full_list()`의 다른 소비자 동작은 바꾸지 않았다.

## 설정 및 실행

`metadata_push.example.yaml`의 section을 **사용할 profile의 config.yaml**에 병합한다. 자동으로 사용자 설정을 바꾸지 않았다.

```yaml
metadata_push:
  enabled: true
  module_dir: 'C:/Users/ehguq/OneDrive/바탕 화면/KISIA/Metadata Module for Hermes'
  mode: json
  publisher_id: hermes-local-test
  publisher_epoch: local-test-epoch-1
  agent_id: hermes-local-agent
  agent_version: '0.22.2'
  mcp_sources:
    google_workspace: google_workspace
```

`mcp_sources`의 왼쪽은 Hermes `mcp_servers`의 정확한 이름, 오른쪽은 사전 합의한 안정적인 Source ID다. 허용 목록에 없는 서버는 전송하지 않는다. 다중 설치/profile이 같은 실서버 Source ID를 공유하면 충돌할 수 있으므로 각각 등록 범위를 합의해야 한다. `module_dir`는 신뢰하는 로컬 Python 코드를 실행하는 명시적 경로다. 설치된 `metadata_bridge` 패키지를 쓴다면 생략할 수 있다.

저장 위치는 `get_hermes_home()/metadata_push/`다. profile별 runtime을 구분하며 배경 Worker는 시작 profile의 context를 유지한다. 중복 프로세스의 owner 잠금 실패는 오류로 기록하고 공유 JSON에 쓰지 않는다. enabled 변경은 다음 초기화/계기에 반영하고 나머지 설정 변경은 재시작해서 적용한다.

```text
metadata_push/
  owner.lock
  module/outbox.json
  server/receiver.json     # mode=json
```

로컬 enqueue 성공은 JSON 저장 성공이며 서버 등록 완료가 아니다. enqueue 실패는 로그와 아래 조회에서 확인할 수 있다. 오류가 발생해도 기존 Hermes 도구 등록/실행 경로를 중단하지 않는 **테스트용 fail-open 연동**이다. 실제 ARSF 준비 상태/fail-closed 정책은 별도 연결해야 한다.

```python
from tools import metadata_push
metadata_push.status()  # 현재 profile의 running, last_error, outbox
```

Worker는 Source별 앞선 요청부터 처리한다. HTTP 대기 중 새 enqueue를 막지 않는다. 종료는 atexit에서 Worker 중지·제한 시간 대기 후 owner 잠금을 해제한다. 강제 종료 시 미확인 요청은 Outbox에서 복구한다. 정상 종료에서도 마지막 DISCONNECTED가 반드시 서버까지 도착한다고 보장하지는 않는다.

HTTP는 `mode: http`, `base_url`, `token_secret`가 추가로 필요하다. 토큰은 Hermes secret scope에서 읽고 JSON에 저장하지 않는다. HTTPS 검증·redirect 금지·429/5xx 재시도·202 미완료·응답 event/source/sequence 확인은 Module의 전송기를 이용한다. 실제 Capability Server에는 제안 API를 구현해야 한다.

## 검증 방법과 결과

프로젝트가 지정한 `scripts/run_tests.sh` 실행을 시도했으나 현재 Windows 도구 sandbox에서 Git Bash가 `NtCreateDirectoryObject ... 0xC0000022`로 시작하지 못했다. 대신 같은 스크립트가 호출하는 **파일별 격리 Python runner `scripts/run_tests_parallel.py`**를 사용했다. bare pytest는 사용하지 않았다. temp/profile은 저장소 `work/metadata-*` 아래로 분리했고 테스트 fixture가 credential 환경을 격리한다.

격리 테스트 환경은 Hermes PM으로 생성했다. 기존 Hermes 설치 환경과 dependency pin은 바꾸지 않았다.

```powershell
$env:TEMP = Join-Path (Get-Location) 'work/metadata-temp'
$env:TMP = $env:TEMP
$env:HERMES_HOME = Join-Path (Get-Location) 'work/metadata-test-home'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:TZ = 'UTC'
$env:LANG = 'C.UTF-8'
$env:PYTHONHASHSEED = '0'
& './work/metadata-test-env/Scripts/python.exe' -B scripts/run_tests_parallel.py tests/tools/test_metadata_push.py tests/tools/test_mcp_list_pagination.py tests/tools/test_registry.py -q
& './work/metadata-test-env/Scripts/python.exe' -B scripts/run_tests_parallel.py tests/tools/test_mcp_tool.py -k 'TestMCPServerTask or TestReconnection or TestShutdown' -q
```

검증 범위는 무효 설정의 무저장, MCP 없는 내장 전달, 재시작, 실행 중 최초 활성화, 2페이지 수집, 원본 이름/SDK Metadata 보존, 불완전 목록 거부, 수집 중 변경, 연결 해제, profile 분리, 중복 owner 거부, 전송 대기 중 접수, 저장 실패 표시, 기존 Registry/MCP 회귀다. 최종 실측 결과는 아래에 기록한다.

원본 fixture 시연은 Module 폴더에서 실행한다.

```powershell
& '../Hermes_0.22.2/hermes-agent/work/metadata-test-env/Scripts/python.exe' -B scripts/hermes_push_smoke.py --hermes-root '../Hermes_0.22.2/hermes-agent'
```

결과는 Module의 `work/hermes-smoke-profile/summary.json`이다. 내장 83개 + MCP 123개가 실제 adapter를 거쳐 JSON 수신기에서 ACKNOWLEDGED된 것을 확인했다. 이는 수집 완료 입력을 fixture로 대체한 검사이며 실제 Agent 전체 실행이나 실 MCP 접속 증빙은 아니다.

## 남아 있는 범위

- 실제 Hermes CLI/Gateway 전체 실행과 실제 MCP 서버 연결 시연
- 실제 Capability Server Push API·인증·DB·분류·P8/P9·ARSF 통합
- Hermes 주도 주기적 재수집 scheduler (Worker의 1초 주기는 전송 재시도이며 Metadata 최신성 확인이 아님)
- SDK decode 이전 wire 원본 보존 및 공용 normalizer/Golden Fixture 계약 확정
- 자동 Outbox archive·HELD 운영 UI·명시적 publisher epoch 이관

이번 코드의 시작/변경/상태 전달은 Module 연결을 시험하기 위한 기반이며 위 항목까지 운영 통합을 완료했다고 주장하지 않는다.

## 최종 실측 결과

- Hermes 신규 연동 테스트: **15 passed**
- 기존 MCP pagination 회귀: **5 passed**
- 기존 Registry 회귀: **39 passed**
- 기존 MCP 시작·재연결·종료 관련 선택 테스트: **10 passed**
- Module 단위 테스트: **13 passed**
- 합계: 관련 테스트 **82 passed**, 전체 Hermes suite를 실행했다는 뜻은 아니다.
- 실제 adapter + 원본 fixture: **83 builtin + 123 MCP**, 모두 ACKNOWLEDGED.
- `python scripts/check --base HEAD`: **12 checks, ok**. 마지막 paginator 호환성 보완 후 ruff/health와 연동·pagination 20개도 다시 통과했다.
- `git diff --check`: 통과.

현재 실사용 설정은 OFF다. 사용자 profile의 enabled 설정을 명시적으로 켠 뒤 시작해야 실제 연동한다.
