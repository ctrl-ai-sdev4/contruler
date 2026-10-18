# CTRL+AI Hermes Agent Adapter

CTRL+AI의 Adapter는 Agent의 Tool 실행 요청을 관측하고 향후 Guard의 평가·통제 결과를 Agent 실행 경로에 연결하는 역할을 담당합니다. 현재 구현은 Hermes Agent의 **사용자 Plugin**(원본 소스를 수정하지 않고 기능을 확장하는 모듈)이며, Tool 실행 전 호출되는 `pre_tool_call` **Hook**(특정 실행 시점에 함수를 연결하는 인터페이스)을 사용합니다.

이 문서는 현재 구현된 CTRL+AI Hermes Agent Adapter의 설치·실행·검증 방법을 안내합니다. 아래 명령은 소스 및 Hermes 동봉 문서에 근거한 사용 절차이며, 이 문서 작성 중 설치·CLI·Tool 검증을 새로 실행하지 않았습니다.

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

기본 동작은 관측 전용입니다. 별도 시험 활성화 없이는 HTTP 요청을 보내지 않으며, 다음 흐름으로 입력을 메모리에서 전달하고 관측 로그를 남깁니다.

```text
Hermes Tool 실행 전
  → pre_tool_call
  → _on_pre_tool_call(...)
  → adapter_entry(...)
  → INFO 관측 로그
```

구현된 기능은 다음과 같습니다.

- `register(ctx)`에서 `pre_tool_call` Hook 등록
- Tool 이름(`tool_name`) 및 호출 식별자(`tool_call_id`) 수신
- Tool Argument(호출 인자) 객체인 `args` 수신 및 Adapter 내부 전달
- `tool_call_id`, `task_id`, `session_id`, `turn_id`, `api_request_id` 수신 및 전달
- 입력값의 `PRESENT`, `EMPTY`, `NOT_PROVIDED`, `NULL`, `INVALID_TYPE` 상태 구분
- Argument 원문과 추가 식별자 4개(`task_id`, `session_id`, `turn_id`, `api_request_id`)의 원문을 출력하지 않는 관측 로그

기본 관측 경로의 Hook은 `None`을 반환합니다. `_on_pre_tool_call()`에서 `adapter_entry()`로 전달하는 것만으로는 외부 서버 전송이 발생하지 않습니다.

별도로 활성화한 개발용 시험에서는 현재 등록 Handler의 조회 시점 Identity를 확인한 내장 `terminal`의 정확한 `{"command":"pwd"}` 요청만 HTTP로 전송합니다. 설정은 Tool 인자가 아닌 로컬 시험 프로세스 환경에서 공급합니다.

- `CTRLAI_ADAPTER_G3_TEST_ENABLED`: 미설정 또는 `0`이면 비활성화, 정확히 `1`일 때 활성화
- `CTRLAI_ADAPTER_G3_TEST_PORT`: 활성화할 때 명시하는 시험 수신부 포트. 목적지는 `127.0.0.1`로 고정
- Plugin import·등록만으로는 전송하지 않으며, 다른 Tool은 기존 관측 경로를 유지

요청 생성·검증·직렬화와 실제 HTTP 전송을 구현했습니다. 현재 요청 본문은 `request_id`, `session_id`, `call_id`, `tool`, `arguments`, `context` 여섯 필드입니다. `request_id`는 Adapter가 독립 생성하며 Hermes의 `api_request_id`와 혼용하지 않습니다. Session/Call ID는 Hook의 `session_id`와 `tool_call_id`를 보존합니다. 일반 요청 생성기는 내장/MCP 형식을 지원하지만, 실제 Hook 전송 시험은 위 terminal/pwd 범위로 제한됩니다.

[Guard 개발용 수신부](../guard_api/receiver.py)는 `POST /v1/runtime/evaluations`에서 요청을 검증하고 `mock_received: true`와 세 ID를 반환합니다. **ACK는 요청 수신 확인이며 ALLOW/DENY 또는 평가·집행 결과가 아닙니다.** 정상 ACK이면 시험 Hook은 `None`을 반환합니다. 활성 시험의 terminal 요청에서 설정·Identity·입력·전송·ACK 검증에 실패하면 Hermes의 `block` directive를 반환합니다. 이는 제한된 시험 동작이며 운영 Enforcement 정책이나 전체 Tool 보호를 뜻하지 않습니다.

운영 Guard 주소·인증·평가/Policy/Runtime State 연결·최종 Decision 처리는 미구현입니다. 현재 요청·응답 형식과 `guard_api/` 배치는 팀 최종 합의 전 개발용 구현입니다. 전체 시스템의 목표와 모듈 책임은 [프로젝트 README](../README.md)를 참고해 주세요.

## 2. 디렉터리 구조

```text
adapter/
├── README.md
├── hermes_plugin/
│   └── ctrlai_adapter/
│       ├── __init__.py
│       ├── plugin.yaml
│       ├── request.py
│       ├── mock_transport.py
│       ├── terminal_identity.py
│       ├── hermes_registry.py
│       ├── g3_trial.py
│       └── synthetic_terminal.py
└── tests/
    ├── mock_guard_receiver.py
    ├── live_mock_receiver.py
    └── test_*.py                  # 8개 테스트 파일

guard_api/
├── receiver.py
└── test_receiver.py
```

| 파일 | 구분·역할 |
| --- | --- |
| `README.md` | 설치·사용·검증 안내 |
| `hermes_plugin/ctrlai_adapter/__init__.py` | 실행 코드: Hook 등록, 입력 관측 및 선택적 시험 분기 |
| `hermes_plugin/ctrlai_adapter/request.py` | 실행 코드: 요청 생성·검증·UTF-8 JSON 직렬화 |
| `hermes_plugin/ctrlai_adapter/mock_transport.py` | 실행 코드: loopback HTTP 전송·ACK와 세 ID 검증. 운영 Decision 파서 아님 |
| `hermes_plugin/ctrlai_adapter/terminal_identity.py` | 실행 코드: 주입된 등록 정보와 기준 Handler의 객체 동일성 관측 |
| `hermes_plugin/ctrlai_adapter/hermes_registry.py` | 실행 코드: 이미 로딩된 Hermes 내부 Registry의 현재 유효 등록 조회 |
| `hermes_plugin/ctrlai_adapter/g3_trial.py` | 실행 코드: 기본 비활성화된 terminal/pwd 시험 연결 |
| `hermes_plugin/ctrlai_adapter/synthetic_terminal.py` | 합성 입력 전용 helper. 실제 Hook에서는 사용하지 않음 |
| `hermes_plugin/ctrlai_adapter/plugin.yaml` | Plugin 식별 정보와 제공 Hook을 선언하는 manifest |
| `tests/mock_guard_receiver.py` | 시험 전용: 명시된 합성 Tool fixture만 받는 Mock |
| `tests/live_mock_receiver.py` | 시험 전용: terminal/pwd/LIVE 형식만 받는 별도 Mock. 실제 출처 인증은 하지 않음 |
| `tests/test_*.py` | 시험 전용: 요청·전송·Identity·Registry·Hook·두 Mock·합성 helper 검증 |
| `../guard_api/receiver.py` | 개발용 HTTP 진입점: 요청 검증·수신 건수·마지막 세 ID·ACK. 평가 기능 없음 |
| `../guard_api/test_receiver.py` | 시험 전용: Guard 개발용 수신부 검증 |

Python 파일은 Adapter 패키지 7개, Adapter 시험 영역 10개, Guard 개발용 영역 2개로 총 19개입니다. 실제 연결 시험은 Adapter 실행 코드 6개와 `guard_api/receiver.py`를 사용하며, 합성 helper와 Mock 수신부는 시험 전용으로 구분합니다.

`plugin.yaml`의 Plugin 이름은 `ctrlai_adapter`, 버전은 `0.1.0`이며, `provides_hooks`에 `pre_tool_call` 하나를 선언합니다. 실제 Hook 연결은 `__init__.py`의 `register(ctx)`가 수행합니다.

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

- `register(ctx)`와 `ctx.register_hook()`을 지원하는 Hermes Plugin API
- `pre_tool_call`에 Tool 이름·인자와 위 5개 실행 식별자를 전달하는 Hermes 실행 경로
- 일반 Hermes 채팅으로 Tool을 호출할 경우 AI 모델 및 해당 제공자의 인증 설정. 아래 Dispatcher 직접 시험은 외부 LLM API 없이 수행
- Terminal Tool 사용 환경과 INFO 로그 확인 환경

**Hermes `0.22.2`는 확인된 기준 환경이며 최소 지원 버전이 아닙니다.** 현재 manifest에는 `requires_hermes` 버전 제한이 없습니다. 다른 Hermes 버전·운영체제의 호환성이나 다른 PC에서의 재현성은 아직 검증하지 않았습니다.

Adapter의 요청 생성·HTTP 전송·Identity helper는 Python 표준 라이브러리를 사용합니다. 실제 Hook 시험의 Identity 조회는 같은 프로세스에 로딩된 Hermes 내부 Registry API에 의존하며, 공개 SDK의 호환성 보장을 뜻하지 않습니다. 현재 Adapter만을 위해 추가 pip 패키지나 별도 `requirements.txt`가 필요하지 않습니다. Hermes 자체 의존성은 Hermes 설치·PM 관리 범위이며, `execution-evaluation/requirements.txt`는 Adapter 설치용이 아닙니다. Gmail MCP도 필수 의존성이 아닙니다.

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

설치 후 패키지의 Python 파일 전체와 manifest가 같은 디렉터리에 있어야 합니다. `__init__.py`와 `plugin.yaml`만 복사하면 개발용 시험 모듈을 로딩할 수 없습니다. `adapter/tests/`와 `guard_api/`는 Plugin 설치 대상이 아닙니다.

```text
~/.hermes/plugins/ctrlai_adapter/
├── __init__.py
├── request.py
├── mock_transport.py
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

## 7. Plugin Doctor 검사

Plugin Doctor는 실제 Hermes Plugin 로딩 경로를 이용해 발견(discovery), manifest 해석, Python import 및 등록 성공을 검사합니다.

```bash
hermes plugins doctor ctrlai_adapter --ci
```

이 명령은 설치된 Plugin을 대상으로 합니다. 저장소 원본을 별도로 검사하려면 저장소 루트에서 다음처럼 경로를 지정할 수 있습니다.

```bash
hermes plugins doctor ./adapter/hermes_plugin/ctrlai_adapter --ci
```

현재 코드의 정상 판정에서 확인할 핵심 출력은 다음과 같습니다. 이는 판정 기준 예시이며 이번 문서 작성 중 새로 얻은 출력이 아닙니다.

```text
OK: runtime discovery, manifest parsing, import, and registration passed
registrations: 0 tool(s), 1 hook(s)
```

- `0 tool(s)`: Adapter가 자체 Tool을 추가하지 않는다는 뜻입니다.
- `1 hook(s)`: `pre_tool_call` Hook 하나를 등록한다는 뜻입니다.
- ERROR가 없으면 Doctor의 `ok` 판정은 참입니다. WARN이 있으면 별도로 내용을 확인합니다.
- `--ci`는 오류 판정 시 0이 아닌 종료 코드를 반환하도록 합니다.

Doctor는 임시 Hermes 홈에 Plugin을 복사해 실제 import·등록 코드를 실행하는 검사입니다. 단순한 정적 파일 검사나 완전한 무변경 명령이 아닙니다. 통과하더라도 활성 사용자 세션에서 실제 Tool 호출이 관측된다는 보장은 없습니다.

**기존 검증에서 Doctor 통과 이력이 있습니다. 이번 문서 작성 중 재실행하지 않았습니다.**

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

위 절차는 기본 관측 모드의 확인 방법입니다. 개발용 HTTP 시험이 활성화된 상태에서는 `printf`를 포함한 pwd 이외 terminal 명령이 차단 지시 대상이므로, 이 절차를 혼용하지 마세요.

기존 Terminal 관측에서는 이름·args·5개 실행 식별자가 모두 `PRESENT`였고 `args_count=1`이었습니다. 모델이 선택 인자를 추가하면 개수는 달라질 수 있습니다. 상태가 다르면 로그를 보존하고 환경·호출 경로를 확인하되, 현재 상태 구분을 최종 필수 필드 검증 규칙으로 해석하지 마세요.

위 `printf` 요청은 재현을 위한 새 예시이며, 과거 수행한 명령과 동일하다고 주장하지 않습니다. 기존 Terminal 실제 관측 성공 이력과 이 예시의 새 실행 결과를 구분해야 합니다.

## 9. 로그 및 관측 상태

Adapter는 Python `logging`의 INFO 수준으로 기록하며, Hermes 기본 로깅은 활성 홈의 `logs/agent.log`에 INFO 로그를 남깁니다. 로그 수준을 높여 INFO가 제외되면 Adapter 로그가 보이지 않을 수 있습니다.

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

아래 다섯 실행 식별자는 Hermes에서 받은 값을 전달하며 Adapter가 임의 생성하지 않습니다. 별도로 HTTP 요청의 `request_id`는 요청 생성기가 발급하고, 전송기는 ACK의 세 ID를 검사합니다. 이 관측 로그 자체가 요청/Call 대응 이력을 저장하는 것은 아닙니다. 아래 의미는 조사한 Hermes 소스의 사용 문맥에 따른 설명입니다.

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

아래는 기존 구현·검증 이력이며, 문서 작성 중 새로 테스트한 결과가 아닙니다.

| 항목 | 근거 및 범위 |
| --- | --- |
| Adapter 구현 | Hook 관측, 요청 생성·검증·직렬화, loopback HTTP 전송, ACK ID 검사 및 기본 비활성화 시험 분기 구현 |
| 자동 테스트 | `adapter/tests/`에 실행 가능한 테스트 8개 파일, `guard_api/test_receiver.py`에 수신부 테스트 존재. 기존 Adapter 테스트 172개 및 Guard 수신부 테스트 10개 통과 이력. 이번 문서 갱신에서는 재실행하지 않음 |
| 실제 Hermes → 개발용 Guard 연결 | 실제 Dispatcher의 terminal/pwd 호출 1회에서 임시 Plugin 로딩, 실제 Hook 호출 1회, 조회 시점 Identity 검사 통과, HTTP 수신 1건 및 송신·ACK·수신 세 ID 일치 확인. 실제 pwd 종료 코드 0과 지정 작업 디렉터리 출력, 임시 자원 정리 확인 |
| Plugin Doctor 통과 | 기존 검증 이력. 이번 작성에서는 재실행하지 않음 |
| Terminal Tool 실제 관측 | 기존 로그에 Terminal 관측 기록 존재. 최신 형식에서 이름·args·5개 ID 모두 `PRESENT` 확인 |
| Gmail MCP 실제 관측 | 기존 로그에 `list_gmail_labels` 관측 기록 존재. 최신 형식에서 이름·args·5개 ID 모두 `PRESENT` 확인 |

아직 검증하지 않았거나 확정하지 않은 사항은 다음과 같습니다.

- 실제 다중 Tool Call·다중 턴의 ID 동일·상이 관계
- 모든 Hermes Tool 실행 경로에 대한 Hook 적용 여부
- 다른 팀원 PC에서의 설치·실행 재현성
- 다른 Hermes 버전·운영체제와의 호환성
- 최종 필수 필드 범위와 실행 흐름 경계

실제 연결 시험은 임시 Hermes 홈과 저장소 Plugin 복사본, 같은 시험 프로세스의 `running_receiver()`를 사용했습니다. 외부 LLM API 없이 실제 Dispatcher를 직접 호출했으며, 기존 Hermes 원본과 설치 Plugin을 수정하지 않았습니다. 셸 초기화를 제한하기 위해 시험 프로세스 메모리에서 로그인 셸을 비활성화하고 자식 환경을 제한했습니다. 일반 사용자 채팅 환경 전체의 재현성을 검증한 것은 아닙니다.

조회 시점 Identity 일치가 실제 dispatch 시점 Handler 고정을 보장하지 않으며, Hook 관측 이후 인자가 변경될 가능성도 남습니다. 정상 경로 한 건의 성공은 통신 실패 시 실제 실행 차단이나 callback Timeout 이후 worker 종료를 검증한 결과가 아닙니다. 전송기의 소켓 Timeout은 전체 작업의 절대 제한 시간이 아닙니다.

Guard API 담당자와는 수신부 위치·소유자, 최종 요청/응답 형식, 인증·TLS·배포 주소, Session/State·Profile·Evaluation 연결, 중복 Call 및 Failure 처리를 합의해야 합니다. 현재 표준 라이브러리 수신부는 개발용이며, 향후 실제 FastAPI 수신부와의 통합은 별도 작업입니다. 합성 MCP 형식 검증이나 과거 Gmail 관측은 실제 MCP 요청의 Guard 전달 완료를 뜻하지 않습니다.

## 12. 주의사항 및 문제 해결

| 증상 | 확인할 항목 |
| --- | --- |
| Plugin이 발견되지 않음 | 활성 홈·프로필, `plugins/ctrlai_adapter/` 바로 아래 패키지의 Python 파일 전체와 manifest의 존재, `plugin.yaml`의 이름·YAML 형식, 상위 디렉터리를 잘못 복사했는지 확인 |
| 목록은 enabled인데 Doctor 실패 | 설정상 활성 여부와 import·등록 성공은 별개임. Doctor 대상 경로, 실제 설치 파일, ERROR·WARN 및 Hermes Plugin API 호환 여부 확인 |
| Doctor는 통과했는데 실제 Hook이 동작하지 않음 | Doctor가 검사한 원본·설치본과 실행 프로세스가 로드한 사본이 같은지, 같은 홈·프로필인지, 활성화·재시작했는지 확인 |
| 실제 Tool 호출 시 Adapter 로그가 없음 | 모델이 실제 Tool을 호출했는지, Tool 이름·호출 시각, 로그 경로·회전된 파일, INFO 수준, 새 세션·재시작 및 Plugin 로딩 오류 확인 |
| 저장소 수정 내용이 반영되지 않음 | 설치 사본에 패키지의 Python 파일 전체와 manifest를 다시 복사했는지, 기존 프로세스를 재시작했는지 확인 |

Hermes CLI는 단순한 읽기 전용 조회 도구로 간주할 수 없습니다. 조사한 launcher·초기화 소스에는 중단된 업데이트 복구, 업데이트 후속 작업, 조건부 설정 migration·백업·복구, 실행 환경 선택·동기화 경로가 있습니다. 일부 시작 경로에서는 bundled Skill도 동기화합니다. Plugin 업데이트도 설정에 따라 달라집니다. 명령·설치 상태별로 동작이 다르며, 모든 CLI 호출이 항상 업데이트나 의존성 설치를 수행한다는 뜻은 아닙니다. `--version`, Plugin 목록 및 Doctor 명령도 전체 초기화 과정까지 무변경이라고 보장하지 않습니다.

API Key, OAuth Credential·Token, 실제 사용자 설정 파일과 개인 데이터는 Git에 포함하지 않습니다. 인증 파일 경로·서버 설정은 각자 로컬에서 관리하고, 공유 전에는 로그와 변경 파일에 비밀정보가 없는지 확인합니다. 프로젝트의 공통 규칙은 [CONTRIBUTING.md](../CONTRIBUTING.md)를 참고해 주세요.
