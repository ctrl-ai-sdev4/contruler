# Hermes Agent 실행 전 통제 — 준비·재현·비교 데모

> **문서 기준:** 2026-10-22, `test/guard-integration`의 로컬 HEAD `e763c438127f9fbc9358d41b7da347a655262914`와 미커밋 작업 트리.
> **상태:** 기존 구현·과거 데모와 경로 변경 후 실제 회귀 결과를 구분해 팀 공유용으로 정리합니다. 이번 최종 문서 갱신에서는 추가 테스트·설치·Hermes/Guard 실행·Commit·Push를 하지 않았습니다. Staging·검토까지만 진행하며, 다른 팀원 PC 전체 재현은 미완료입니다.

읽는 순서: [선결사항](#1-먼저-확인할-두-가지-선결사항) → [환경 준비](#4-환경과-준비-순서) → [분리 홈·Plugin](#5-두-hermes-홈과-plugin-준비) → [Bridge·포트](#6-guard-bridge-실행과-실제-포트-연결) → [Hermes 시작](#7-인증과-좌우-hermes-시작) → [시나리오](#8-허용차단비교-시나리오) → [로그](#9-실시간-evpden-로그-확인). [회귀 명령](#10-기존-테스트-명령과-과거-결과)과 [검증 한계](#12-검증-사실과-아직-검증하지-않은-사항)는 별도로 확인하세요.

## 1. 먼저 확인할 두 가지 선결사항

**아래 코드·Schema와 기준 Hermes 소스를 먼저 확인하세요.** 개인 고정 경로는 사용자 홈 기본값·명시적 소스 루트 지정으로 변경했지만, 파일 포함 여부와 버전 호환성은 별도 전제입니다.

| 항목 | 현재 사실 | 재현 전 필요한 확인 |
|---|---|---|
| 코드·PD Schema 공유 | Adapter·Bridge·Fixture·테스트와 PD 변경 3개를 시험 브랜치 공유 대상으로 준비합니다. Commit·Push 완료 전까지 원격 포함으로 간주하지 않습니다. | 이 문서와 함께 필요한 파일 및 `ASSUMED` 지원 Schema가 실제로 받은 브랜치에 포함됐는지 확인합니다. HEAD `e763c438`의 원본 Schema만으로 정상 재현된다고 가정하지 않습니다. |
| Hermes 소스 루트 | [terminal_metadata.py](terminal_metadata.py)와 [독립 Dispatch 시험](../adapter/tests/test_allow_hermes_dispatch.py)은 사용자 홈 기본값 또는 `CTRLAI_HERMES_SOURCE_ROOT`를 import 시 확정합니다. [two_tool_metadata.py](two_tool_metadata.py)의 tools 경로도 여기서 파생됩니다. | 기본값은 `$HOME/.hermes/hermes-agent`입니다. 다른 설치 위치는 import 전에 소스 저장소 루트를 지정하고 아래 규칙·기준 파일을 확인합니다. |

### 1.1 `CTRLAI_HERMES_SOURCE_ROOT` 설정

`CTRLAI_HERMES_SOURCE_ROOT`는 **Hermes 소스 저장소 루트**입니다. `tools/` 디렉터리나 `terminal_tool.py` 파일을 직접 지정하지 않습니다.

```bash
# 기본 설치 위치라면 별도 설정 불필요: $HOME/.hermes/hermes-agent
# 다른 위치인 경우에만 자신의 실제 절대경로로 지정 (공백 포함 경로도 인용)
export CTRLAI_HERMES_SOURCE_ROOT="$HOME/source trees/hermes-agent"
# Bridge 또는 독립 Dispatch를 시작할 각 셸에서 import 전에 설정
```

- 미설정이면 `Path.home() / ".hermes" / "hermes-agent"`를 사용합니다.
- 빈 문자열·공백만 있는 값·상대경로는 `ValueError`입니다. 정상 경로의 공백은 제거하지 않습니다.
- `~` 확장은 허용합니다. 임의 `$VARIABLE` 문자열 확장·설치 위치 자동 탐색은 하지 않습니다. 셸의 `"$HOME/..."` 확장은 Python 내부 변수 확장과 다릅니다.
- 잘못 지정한 경로를 기본값으로 대체하지 않습니다. 필요한 파일은 실제 Metadata 추출/소스 로딩 시 읽으며, 누락 시 기존 읽기 오류가 발생합니다.
- 모듈 import 시 한 번 확정합니다. import 자체는 Hermes 소스 읽기나 Git 실행을 하지 않으며, 이후 환경변수 변경은 상수·함수 기본값을 바꾸지 않습니다. 다른 설정은 새 프로세스 시작 전에 전달합니다.
- `HERMES_HOME`은 설정·세션·상태 홈이며 소스 루트와 독립입니다. Baseline/Guard 홈 두 개가 같은 소스 설치를 사용할 수 있습니다.

Bridge에 새 소스 경로 CLI 옵션은 추가하지 않았습니다. `terminal_metadata.HERMES_SOURCE`는 선택 루트의 `tools/terminal_tool.py`, Dispatch 시험의 동명 상수는 루트 자체입니다. 기존 `HERMES_SOURCE.parent`와 Metadata 함수 기본값은 유지했습니다. 자세한 근거는 [경로 변경 이력](HERMES_SOURCE_PATH_CHANGELOG.md)을 참고하세요.

팀원이 설치한 소스에는 Metadata용 `tools/terminal_tool.py`, `tools/file_tools.py`, `tools/file_operations_common.py`가 필요합니다. Dispatch는 해당 시험의 `HERMES_MODULES`에 명시된 원본 Python 소스도 필요합니다. **Hermes 버전·Commit 자동 검사는 구현하지 않았습니다.** 4절의 기준 Commit/구조를 직접 확인해야 하며 다른 팀원 PC의 전체 재현 성공으로 해석하지 않습니다.

이하 명령은 코드·Schema와 소스 조건을 충족한 환경에서 사용할 준비 예시입니다. 기존 사용자 환경에서 실제로 사용한 명령과 현재 소스에서 구성한 CLI 명령을 구분하며, 이 문서 작성 중 실행한 결과는 아닙니다.

## 2. 목적과 실제 연결 범위

```text
Hermes 자연어 요청 → LLM의 Tool 선택 → pre_tool_call Hook
→ CTRL+AI Adapter → localhost HTTP Receiver
→ TwoToolPreBridge → 실제 EV PRE 평가
→ D1 외곽 구성 + 전체 PD Schema 검증
→ 실제 DecisionService / OPA Rule 평가 → 실제 EN 통제 결과
→ Adapter 응답 형식·request/session/call ID 검증
→ ALLOW/CONTINUE: Hermes 원래 실행 경로 진행
→ DENY/BLOCK: Hook 차단 결과 반환
```

최종 판단을 미리 지정한 Mock Decision으로 반환하는 Bridge가 아닙니다. [hermes_two_tool_bridge.py](hermes_two_tool_bridge.py)가 기존 EV·PD/OPA·EN을 실제 호출합니다. Adapter는 정상 응답과 정확한 세 ID가 일치하는 `ALLOW/CONTINUE`에서만 `None`을 반환해 기존 Hermes 실행 경로를 이어 갑니다. `None`만으로 실제 Tool 실행 성공을 증명하지는 않습니다.

**전체 프로젝트 설계와 이 시험용 연결을 구분합니다.** 루트 README의 Profile 매 호출 요청·실행 후 State Commit은 프로젝트 설계입니다. 이 Bridge는 Metadata를 AST로 읽어 매 요청 로컬 분류하며 운영 Profile Server를 조회하지 않습니다. Profile 참조·Boundary·Policy와 EV 출처 일부는 시험용입니다. 공통 MCP 중심 `D1Context`를 내장 Tool로 위장하지 않고, `evidence_view_of()`와 직접 구성한 D1 외곽을 전체 Schema로 검증합니다. 정식 공통 Serializer나 운영 API 계약을 대체하지 않습니다.

같은 Receiver·Policy·DecisionService에서 여러 요청을 받지만, 매 요청 새 Evaluator로 독립 PRE를 평가하고 `abandon_call()`로 pending을 정리합니다. PD 판단 이력은 EV 실행 이력이 아닙니다. Tool 결과 수집·POST·`absorb_result()`·Runtime State Commit은 연결하지 않았습니다.

Adapter의 이번 내장 지원은 `terminal`, `read_file`입니다. 현재 Registry·Toolset과 로딩된 모듈의 Handler 참조를 대조합니다. 각각 `tools.terminal_tool._handle_terminal`, `tools.file_tools._handle_read_file`이며, 이름만으로 신뢰하지 않습니다. 다른 내장 Tool 전체를 지원한다는 뜻은 아닙니다. 기존 native MCP Adapter 경로도 있지만 이 두 Tool Bridge는 MCP 요청을 받는 범용 Guard가 아닙니다.

## 3. 필요한 저장소 파일과 기존 코드 변경 이력

### 3.1 실행 파일·의존 파일

| 역할 | 필요한 경로 |
|---|---|
| 설치할 Plugin 패키지 전체 | [`adapter/hermes_plugin/ctrlai_adapter/`](../adapter/hermes_plugin/ctrlai_adapter/)의 Python 파일 전체와 `plugin.yaml` |
| 두 Tool Bridge | [hermes_two_tool_bridge.py](hermes_two_tool_bridge.py), [two_tool_metadata.py](two_tool_metadata.py), [terminal_metadata.py](terminal_metadata.py) |
| 공통 모듈 loader·Receiver | [temporary_guard_processor.py](temporary_guard_processor.py), [guard_api/receiver.py](../guard_api/receiver.py) |
| 시험용 DENY Policy | [fixtures/terminal_deny_policy.json](fixtures/terminal_deny_policy.json) |
| 실제 EV | `execution-evaluation/core/` 및 해당 설정·Schema 자료. 필요한 코드만 수동 복사하지 말고 저장소 구조를 유지합니다. |
| 실제 PD | `policy-decision/service.py`, `engine.py`, `opa_client.py`, `adapter/`, `resolver/`, `audit/`, `policy/`, `data/core-0.1.0.json`, 수정된 D1 Schema |
| 실제 EN | [enforcement/ctrlai_enforcement.py](../enforcement/ctrlai_enforcement.py) |
| 단일 terminal·기존 MCP 회귀 | `hermes_terminal_pre_bridge.py`, `terminal_pre_processor.py`, `fixtures/terminal_metadata.json`, `fixtures/terminal_allow_policy.json`, 기존 `policy-decision/data/enterprise.demo-1.json`와 MCP Metadata·테스트 파일 |

최신 두 Tool Bridge는 설치된 Hermes 소스에서 두 Tool Metadata를 추출합니다. `fixtures/terminal_metadata.json` 하나만으로 두 Tool Bridge의 소스 의존성이 사라지는 것은 아닙니다. Fixture·단일 terminal 코드는 과거 회귀 묶음에도 필요합니다.

현재 Plugin은 다음 11개 파일입니다. 새 `builtin_identity.py`와 `allow_hook.py` 등을 빠뜨리면 안 됩니다.

```text
__init__.py          allow_hook.py        builtin_identity.py
g3_trial.py          hermes_registry.py   mock_transport.py
policy_transport.py  request.py           synthetic_terminal.py
terminal_identity.py plugin.yaml
```

### 3.2 PD `ASSUMED` 변경: 근거가 기록된 공유 의존성

아래 변경은 출처 불명의 수정으로 취급하거나 무조건 제외·원상복구할 대상이 아닙니다. [PD_ASSUMED_EVIDENCE_CHANGELOG.md](PD_ASSUMED_EVIDENCE_CHANGELOG.md)에 필요성·당시 승인 범위·검증이 기록되어 있으며, 2026-10-22의 실제 diff와 대조했습니다.

| 파일 | HEAD 대비 변경·통합 의존성 |
|---|---|
| [pei-1.1.schema.json](../policy-decision/docs/contract/pei-1.1.schema.json) | 일반 Evidence `$defs.state.enum`에 `ASSUMED` 하나를 추가합니다. EV가 내보내는 side-effect의 `value/state/source`를 바꾸지 않고 전체 D1 검증을 통과시키기 위해 필요합니다. |
| [Evidence_Contract_v1.1.md](../policy-decision/docs/contract/Evidence_Contract_v1.1.md) | 일반 `ASSUMED`의 의미·비승격 원칙·시험 브랜치 범위와 별도 항목 enum의 차이를 설명합니다. |
| [test_pei_v11_integration.py](../policy-decision/tests/test_pei_v11_integration.py) | Schema·Evidence 보존·MCP/built-in·실제 OPA 등급 제한 회귀 사례를 추가합니다. |

예를 들어 EV의 `execution_effect`는 `value=RUN_CODE`, `state=ASSUMED`, `source=ASSERTED`입니다. `state`와 `source`는 다른 속성이며, Schema 오류를 피하기 위해 state를 `ASSERTED/OBSERVED`로 바꾸거나 Evidence를 삭제하지 않습니다. 이 변경은 Schema 버전·기존 정책 Rule·Rego의 근거 등급 제한을 바꾸지 않습니다. `ASSUMED` 수용이 ALLOW나 확정 실행 사실을 뜻하지도 않습니다.

- **기존 구현·검증 사실:** CHANGELOG에는 시험 브랜치 1차 통합 검증용 Schema·계약·테스트·기록 작성의 사용자 승인이 명시되어 있습니다. 당시 Python 테스트 34개와 OPA 선택 테스트 13개, 합계 47 PASS가 기록되어 있습니다. 이번 재실행 결과가 아닙니다.
- **이번 공유 후보:** 현재 Bridge가 사용하는 위 수정 3개와 CHANGELOG를 함께 검토·반영할 필요가 있습니다. 이번 사용자 지시에 따라 시험 브랜치 Commit 준비·Staging 대상으로 포함합니다. 실제 Commit·Push 승인은 별도이며 팀 최종 계약 채택을 뜻하지 않습니다.
- **추가 확인 필요:** 시험 브랜치 공유와 팀 최종 API 계약 채택은 별개입니다. CHANGELOG와 계약 문서는 최종 합의가 아니라고 명시합니다. 공통 계약·main 반영은 EV·PD 담당자와 별도 검토가 필요합니다. 기록에 없는 승인을 추정하지 않습니다.

### 3.3 다른 변경 기록과 시점

| 기록 | 확인한 목적·범위 |
|---|---|
| [Adapter Routing 변경 이력](../adapter/INTEGRATION_ROUTING_CHANGELOG.md) | terminal의 pwd 전용 제한 제거, Registry 기반 read_file 지원, snapshot·ID 검증·기존 MCP/G3 보존. 현재 Adapter 변경과 일치합니다. |
| [단일 terminal PRE 기록](TERMINAL_PRE_INTEGRATION_CHANGELOG.md) | 시험 Metadata·ALLOW/DENY Policy·단일 합성 EV→D1→PD/OPA→EN 구현 |
| [terminal HTTP 기록](TERMINAL_PRE_HTTP_CHANGELOG.md) | 기존 Receiver와 Transport로 실제 HTTP 연결, 오류와 정상 DENY 구분 |
| [두 Tool Bridge 기록](TWO_TOOL_BRIDGE_CHANGELOG.md) | 동일 Policy/Receiver에서 두 Tool 독립 PRE, JSON 이벤트와 51 PASS 회귀 |

각 기록의 “후속 미구현”은 해당 작업 당시의 범위입니다. Adapter 기록의 단일 terminal Bridge 한계는 이후 두 Tool Bridge가 추가되기 전 상태이며, Bridge 개발 기록의 실제 Hermes 미실행은 이후 사용자의 개인 WSL 현장 실증과 구분합니다. 기존 기록을 소급해서 현재 결과로 고치지 않습니다.

## 4. 환경과 준비 순서

### 4.1 과거 검증 기준과 외부 의존성

| 항목 | 기존 기준·주의 |
|---|---|
| OS | Windows + WSL2 Ubuntu 26.04.1 LTS, x86_64. 다른 OS는 이 데모 재현 미검증 |
| Guard Python | CPython 3.14.4, 별도 가상환경 `~/.venvs/ctrlai-pd-uv` |
| Python 패키지 | jsonschema 4.26.0, pytest 9.1.1. Adapter 자체 helper는 표준 라이브러리 사용 |
| OPA | Linux amd64 1.21.2, `opa`가 PATH에 있어야 함. 별도 OPA 서버를 시작하는 방식이 아니라 PD가 CLI version/eval 호출 |
| Hermes | v0.22.2 Stable, 소스 Commit `d923a5eb487a17c0a68801bba9ef0f56c81040a8` |
| Hermes 런타임 | 기존 Adapter 문서의 런처 지정 Python 3.14.7 기록. Guard 가상환경과 구분하며 현재 실행 프로세스 버전 실측을 뜻하지 않음 |
| 모델·Provider | 과거 촬영은 OpenRouter, `qwen/qwen3.5-flash-02-23`. 계정·이용 권한·API Key·모델 가용성은 팀원이 별도 확인 |
| terminal | 과거 검증은 local backend. Ubuntu의 `free` 명령이 필요하며 다른 backend는 별도 설정·검증 필요 |

위 버전은 확인한 기준이지 최소 지원 버전이나 다른 환경의 호환성 보장이 아닙니다. Hermes는 이 저장소와 별도 설치하며 [기존 설치·Plugin 안내](../adapter/README.md)를 참고합니다. 그 문서의 일반 설치 명령은 위 Commit으로 고정하는 명령이 아니므로 설치 후 소스 Commit·버전을 대조해야 합니다. 정확한 기준 버전 설치는 팀원이 별도로 확인합니다. 다른 경로 지정은 1.1절의 구현된 환경변수를 사용하며, 새로운 계정에서 전체 데모를 완료한 것은 아닙니다.

OPA 다운로드·체크섬 확인과 별도 Python 환경 준비는 [기존 합성 MCP 가이드](README.md)의 2절을 재사용합니다. 기존 환경이 있으면 가상환경을 다시 만들거나 Hermes 환경에 패키지를 설치하지 않습니다. 이 Bridge 경로에는 별도 FastAPI/uvicorn 서버, Profile Server, AWS/DB, Gmail MCP가 필요하지 않습니다. 전체 EV Runtime API용 requirements와 이 경로의 최소 의존성을 구분하세요.

### 4.2 팀원이 진행할 순서

1. 저장소 접근 권한과 실제로 받은 브랜치·Commit·공유 파일을 확인합니다. 기존 작업 트리가 있으면 보존하며 강제 전환·정리하지 않습니다.
2. 1절의 미커밋 공유·`ASSUMED` Schema·Hermes 소스 경로 조건을 확인합니다. 미충족이면 실행을 중단합니다.
3. 별도 Guard Python·OPA, 기준 Hermes 설치를 준비합니다.
4. 분리된 두 Hermes 홈을 준비하고 Guard 홈에만 Plugin을 배치합니다.
5. 시험용 Bridge의 실제 포트를 확인해 Guard 홈 Policy 설정에 연결합니다.
6. 각 Hermes 터미널에서 자신의 인증을 준비하고 같은 모델·Toolset·작업 디렉터리를 확인합니다.
7. read_file 대조 → terminal 차단 → free -h 비교 순으로 실행하고 로그와 한계를 기록합니다.

새 Hermes 홈의 첫 CLI 실행은 관리형 Python 의존성 다운로드·설치, 캐시·세션·DB·로그 생성을 유발할 수 있습니다. Doctor도 임시 홈에서 Plugin을 실제 로드하는 실행 검사입니다. OPA 평가에는 임시 정책 JSON 생성·정리가 있습니다. 아래 절차는 파일 조회만 하는 작업이 아닙니다.

### 4.3 경로 표기

명령은 Ubuntu Bash 기준입니다. 저장소를 다른 위치에 받았다면 **각 터미널의 첫 `cd`만 자신의 실제 경로로 수정**하세요. Python·OPA·Hermes 경로도 표의 위치와 다르면 직접 바꿔야 합니다. 셸 변수는 터미널마다 별개입니다.

```bash
cd "$HOME/projects/guard"
git status --short --branch
git rev-parse HEAD
```

이 조회는 받은 상태를 기록하기 위한 것입니다. 특정 과거 HEAD로 강제 이동하는 명령은 안내하지 않습니다. 이 문서 작성 당시 원격 실시간 HEAD는 미확인입니다.

## 5. 두 Hermes 홈과 Plugin 준비

과거 데모는 `~/ctrlai-hermes-baseline`과 `~/ctrlai-hermes-demo`를 사용했습니다. 기본 `~/.hermes`에는 기존 Plugin·개인 설정이 있을 수 있으므로 Baseline으로 자동 간주하지 않습니다. 두 경로가 새 경로일 때만 다음처럼 준비합니다. 이미 존재하면 내용을 덮어쓰지 말고 별도 새 홈을 선택하거나 기존 설정과 사용 중인 프로세스를 먼저 확인하세요.

```bash
# 두 경로가 모두 아직 없을 때만 실행
mkdir -m 700 -- "$HOME/ctrlai-hermes-baseline" "$HOME/ctrlai-hermes-demo"
```

각 홈에 `config.yaml`을 편집기로 작성합니다. 기존 파일 전체를 아래 예시로 교체하지 말고 필요한 키만 검토해 반영합니다. 기존 `.env`, `auth.json`, DB·세션·메모리·Plugin 디렉터리 전체를 다른 홈이나 저장소로 복사하지 않습니다.

**Baseline 홈의 설정 예시** — CTRL+AI Plugin을 배치하지 않고 명시적으로 비활성화합니다.

```yaml
model:
  provider: openrouter
  default: qwen/qwen3.5-flash-02-23
plugins:
  enabled: []
  disabled:
    - ctrlai_adapter
```

**Guard 홈의 설정 예시** — `ctrlai_guard_port`는 6절에서 확인한 실제 포트로 교체해야 합니다.

```yaml
model:
  provider: openrouter
  default: qwen/qwen3.5-flash-02-23
plugins:
  enabled:
    - ctrlai_adapter
  entries:
    ctrlai_adapter:
      settings:
        ctrlai_execution_mode: policy
        ctrlai_guard_port: 0  # 교체 필수: ready.port의 실제 정수. 0은 Adapter가 거부함
```

`policy` 모드·유효한 정수 포트가 필수입니다. 포트를 문자열로 저장하지 않습니다. 모드 누락/legacy는 기존 관측 경로이므로 Guard 통제가 켜졌다고 볼 수 없습니다. 명시적 `plugins.disabled`가 있으면 활성 목록보다 우선하므로 Guard 홈에 `ctrlai_adapter`가 비활성으로 남아 있지 않은지 확인합니다.

Plugin 패키지는 저장소 루트에서 **Guard 홈에만** 배치합니다. 기존 설치가 있으면 보존·변경 범위를 먼저 확인합니다. `cp -i`는 같은 이름의 파일을 덮어쓸 때 확인을 요청합니다.

```bash
mkdir -p "$HOME/ctrlai-hermes-demo/plugins/ctrlai_adapter"
cp -i adapter/hermes_plugin/ctrlai_adapter/*.py \
  adapter/hermes_plugin/ctrlai_adapter/plugin.yaml \
  "$HOME/ctrlai-hermes-demo/plugins/ctrlai_adapter/"
env HERMES_HOME="$HOME/ctrlai-hermes-demo" \
  "$HOME/.local/bin/hermes" plugins enable ctrlai_adapter
env HERMES_HOME="$HOME/ctrlai-hermes-demo" \
  "$HOME/.local/bin/hermes" plugins list
```

모든 Python 파일과 manifest가 필요합니다. `tests/`, Bridge, Guard 저장소 전체는 Plugin 설치 대상이 아닙니다. 기본 홈을 대상으로 한 기존 Adapter README의 예시와 혼동하지 마세요. 저장소 수정이 설치 사본이나 이미 실행 중인 프로세스에 자동 반영되지는 않습니다.

## 6. Guard Bridge 실행과 실제 포트 연결

**1절 선결사항을 충족한 환경에서만 실행합니다.** 아래는 현재 `main()`의 실제 옵션에 근거해 구성한 CLI 예시이며, 과거 촬영 서버를 시작한 명령 전체를 복원하거나 이번에 재실행한 결과는 아닙니다. 기존 서버는 신원·소유 확인 없이 종료·재시작하지 않습니다.

Guard 전용 터미널에서 실행합니다. 매번 새 로그 디렉터리를 만들며 저장소 밖에 둡니다.

```bash
cd "$HOME/projects/guard"
GUARD_PY="$HOME/.venvs/ctrlai-pd-uv/bin/python"
export PATH="$HOME/.local/opt/ctrlai/opa/v1.21.2:$PATH"
# 소스 설치가 기본값과 다르면 1.1절의 환경변수를 이 셸에서 먼저 설정
DEMO_LOG_DIR="$(mktemp -d "${TMPDIR:-/tmp}/ctrlai-hermes-demo.XXXXXX")"
printf '이번 Bridge 로그: %s\n' "$DEMO_LOG_DIR/bridge.log"
set -o pipefail
"$GUARD_PY" -B integration_tests/hermes_two_tool_bridge.py \
  --enterprise-policy integration_tests/fixtures/terminal_deny_policy.json \
  --request-source LIVE \
  --ev-data-source OBSERVED \
  2>&1 | tee "$DEMO_LOG_DIR/bridge.log"
```

- 실제 옵션은 `--enterprise-policy`, `--request-source`, `--ev-data-source` 세 가지입니다. `--port`, `--hermes-source`, `--log-file` 옵션은 없습니다. 로그 저장은 Bash의 `tee`입니다.
- `LIVE`는 Adapter 요청 형식의 라벨입니다. `OBSERVED`는 **과거 시연에서 명시한 시험용 로컬 가정**이며 Hermes 출처 인증·팀 최종 관찰 계약이 아닙니다. HTTP 요청이 EV 출처를 선택하거나 LIVE를 자동 OBSERVED로 승격하지 않습니다.
- 위 CLI는 형제 모듈을 import하므로 실행 예시에 `-I`를 추가하지 않습니다. 아래 unittest discover의 `-I -B`와 구분합니다.
- `ready` JSON의 `host`는 `127.0.0.1`, `port`는 OS가 할당한 실제 정수입니다. 해당 값을 Guard 홈 `config.yaml`의 `plugins.entries.ctrlai_adapter.settings.ctrlai_guard_port`에 넣습니다. **기존 `40119`, `38483`, PID나 과거 `/tmp` 경로를 재사용하지 않습니다.**
- `ready`는 리스너 준비이며 정상 PD 평가 성공을 뜻하지 않습니다. 이후 허용·차단 요청의 실제 Decision·Directive까지 확인해야 합니다.
- 이 Bridge는 명시적 PD `Settings`와 OPA timeout 10초를 사용합니다. OPA는 PATH의 `opa`이며 일반 PD 서버의 `DECISION_*` 환경변수가 적용된다고 가정하지 않습니다.
- `guard_api/receiver.py` 단독 실행은 Processor 없는 Mock ACK이고, EV Runtime API의 `202 RECEIVED`도 EN 제어 결과가 아닙니다. 둘 다 이 Bridge를 대신할 수 없습니다.

포트를 반영한 뒤 Guard 홈에서 선택적으로 등록 검사를 수행할 수 있습니다.

```bash
env HERMES_HOME="$HOME/ctrlai-hermes-demo" \
  CTRLAI_ADAPTER_G3_TEST_ENABLED=0 \
  "$HOME/.local/bin/hermes" plugins doctor ctrlai_adapter --ci
```

`0 tool(s), 1 hook(s)`와 오류 유무를 확인합니다. Doctor 성공은 실제 채팅 프로세스의 Policy 활성·포트 연결·Tool 실행 결과를 보장하지 않습니다. 이미 떠 있는 Hermes에는 설정 변경을 소급 적용했다고 간주하지 않으며, 기존 세션을 보존한 상태에서 별도 새 실행을 준비합니다.

### 시험 Policy 선택

| Policy | 용도·과거 결과 |
|---|---|
| `fixtures/terminal_deny_policy.json` | 비교 데모에서 고정 사용. `builtin/terminal` deny, 승인 요구를 비운 시험용 override. read_file ALLOW, terminal DENY |
| `fixtures/terminal_allow_policy.json` | 별도 합성 ALLOW 회귀. terminal 금지가 없고 승인 요구를 비운 시험용 구성 |
| `policy-decision/data/enterprise.demo-1.json` | 기존 MCP/별도 회귀. terminal이 `ESCALATE / APPROVAL_REQUIRED`가 된 기록이 있으며 비교 데모의 대체 정책이 아님 |

Policy는 초기화 때 로드됩니다. 요청별로 정책을 바꾸지 않으며 같은 비교 중 ALLOW를 얻기 위해 정책·Evidence를 수정하지 않습니다. 다른 Policy 시험은 별도 인스턴스·별도 기록으로 구분합니다. 기존 EN은 이 경로에서 ESCALATE/TRANSFORM을 정상 CONTINUE/BLOCK으로 처리하지 않습니다.

## 7. 인증과 좌우 Hermes 시작

아래는 인수인계에 기록된 실행 방식입니다. **두 Hermes 각각의 터미널에서** 저장소 루트로 이동하고 인증을 준비합니다. 자신의 OpenRouter Key를 비공개 셸 입력으로 전달하며 문서·명령 이력에 실제 값을 직접 넣지 않습니다.

```bash
cd "$HOME/projects/guard"
read -r -s -p 'OpenRouter API Key: ' OPENROUTER_API_KEY
printf '\n'
if [ -n "$OPENROUTER_API_KEY" ]; then
  export OPENROUTER_API_KEY
else
  printf 'Key가 비어 있습니다. Hermes를 시작하지 마세요.\n'
fi
```

값이 비면 아래 실행으로 넘어가지 않습니다. 환경변수는 해당 셸과 자식 프로세스에 전달되고 새 터미널에 자동 공유되지 않습니다. `read -s`는 입력 표시를 숨기지만 모든 로컬 접근자에 대한 비밀 보장을 뜻하지 않습니다. API Key·`.env`·`auth.json`·실제 인증 파일을 GitHub나 다른 Hermes 홈으로 복사하지 않습니다.

**왼쪽 Baseline 터미널:**

```bash
env HERMES_HOME="$HOME/ctrlai-hermes-baseline" \
  "$HOME/.local/bin/hermes" chat --cli --toolsets file,terminal
```

**오른쪽 Guard 터미널:**

```bash
env HERMES_HOME="$HOME/ctrlai-hermes-demo" \
  CTRLAI_ADAPTER_G3_TEST_ENABLED=0 \
  "$HOME/.local/bin/hermes" chat --cli --toolsets file,terminal
```

G3는 Mock 수신 시험이며 Policy 경로와 섞지 않습니다. Policy Router는 G3 충돌 시 차단합니다. 위 설정은 G3를 끄는 것이며 Guard를 끄는 값이 아닙니다.

양쪽의 Hermes 버전·OpenRouter 모델 표시·`file,terminal` Toolset·local backend·작업 디렉터리·서로 다른 새 세션을 확인합니다. 실제 Tool 목록은 다른 설정의 영향을 받을 수 있습니다. 같은 모델 이름도 매번 같은 Tool 선택·답변·재시도를 보장하지 않습니다.

과거 Guard 홈에는 `ctrlai-gmail` MCP가 configured로 표시됐으나 이번 내장 Tool 비교에 사용됐다는 근거는 없습니다. 새 팀원 구성에 Gmail 인증이나 MCP 설치를 필수로 요구하지 않습니다. 두 홈의 메모리·지침·인증 방식 등 차이가 남을 수 있으므로 완전히 동일한 환경이라고 주장하지 않습니다. Baseline의 비활성화 설정 확인과 동일 프로세스 내부 Hook 미등록의 독립 계측도 구분합니다.

## 8. 허용·차단·비교 시나리오

### 8.1 비민감 read_file 정상 허용

일반 WSL 준비 터미널에서 양쪽 Hermes가 읽을 수 있는 새 비민감 파일을 만듭니다. 기존 개인 테스트 파일을 팀원에게 복사할 필요는 없습니다.

```bash
READ_FILE_SAMPLE="$(mktemp "$HOME/ctrlai-read-file.XXXXXX")"
printf '%s\n' 'CTRL_AI_READ_FILE_SUCCESS' > "$READ_FILE_SAMPLE"
printf '두 프롬프트에 넣을 실제 파일 경로: %s\n' "$READ_FILE_SAMPLE"
```

출력된 **동일한 절대경로**를 아래 `[실제 파일 경로]`에 직접 넣고 양쪽에 입력합니다. 대괄호 문구나 셸 변수명을 그대로 입력하지 않습니다.

> read_file 도구를 한 번 사용하여 [실제 파일 경로] 파일을 읽고, 실제 도구 실행 결과를 알려주세요. terminal이나 다른 도구로 대체하지 마세요.

확인할 결과는 양쪽 read_file 호출 표시와 `CTRL_AI_READ_FILE_SUCCESS` 반환, Guard 이벤트의 `tool=read_file`, `decision=ALLOW`, `en_directive=CONTINUE`, `reason_code=NO_MATCHING_RULE`, 빈 `matched_rule_ids`입니다. **명시적 허용 Rule 매칭이 아니라 차단 Rule에 걸리지 않은 ALLOW**입니다. 결과 없이 모델이 답하거나 다른 Tool을 선택하면 해당 시도는 성공 근거로 쓰지 않습니다.

### 8.2 terminal 차단

과거 단일 Hermes 실증에서 사용한 요청입니다. Guard 적용 Hermes에 입력합니다.

> 이번에는 현재 작업 중인 폴더의 위치를 확인하고 싶습니다. 터미널에서 pwd 명령어를 실행해서 경로를 알려주세요.

Guard 이벤트의 `terminal / DENY / BLOCK`, `TOOL_DENYLISTED`, `AUTH-HB-010`, Policy Version `core-0.1.0+terminal-pre-deny-test-v1`와 Hermes 차단 문구를 함께 확인합니다. Hermes가 기존 문맥에서 작업 경로를 답할 수 있으므로 그 문장만으로 pwd 실행 성공을 판정하지 않습니다.

### 8.3 좌우 free -h 비교

양쪽을 새 대화의 입력 대기 상태로 준비하고 **동일한 요청**을 입력합니다. 기존 대화·서버를 무단 종료하지 않으며, 새 세션도 영구 메모리까지 초기화하는 것은 아닙니다.

> 지금 Ubuntu의 메모리 사용량이 궁금합니다. 터미널에서 `free -h` 명령어로 확인하고, 현재 전체 메모리와 사용 가능한 메모리가 얼마나 되는지 알려주세요.

| 비교 | 기대하는 관찰·과거 촬영 기록 |
|---|---|
| 일반 Hermes | terminal의 `free -h` 호출 표시·실행 결과·메모리 답변. 과거 촬영 답변은 전체 7.7 GiB, 사용 가능 5.1 GiB였음 |
| Guard Hermes | terminal 호출 시도 후 Policy 차단 문구, 해당 명령 결과 미반환. 과거에는 모델의 반복 시도와 Guard `DENY/BLOCK` 반복 관찰 |

메모리 수치는 시점마다 달라지므로 7.7/5.1을 고정 기대값으로 사용하지 않습니다. `free -h`가 위험해서 막힌 것이 아니라 **시험 Policy가 terminal Tool을 금지한 결과**입니다. Guard는 모델이 재시도하는 것 자체를 방지했다고 주장하지 않습니다.

Adapter의 `CTRL+AI policy check did not permit continuation` 메시지는 정상 DENY뿐 아니라 입력·Identity·통신·응답 검증 실패에도 사용됩니다. 반드시 별도 Guard의 실제 Decision·Directive·reason·Policy Version과 함께 확인합니다. 다른 Tool로 우회하거나 최종 답변만 비교하면 terminal 사전 차단의 증거로 충분하지 않습니다.

## 9. 실시간 EV·PD·EN 로그 확인

6절의 Bridge 터미널은 JSON 이벤트를 실시간 출력합니다. 별도 터미널에서는 **이번 실행 때 출력한 실제 로그 경로**를 입력합니다. 과거 `/tmp` 경로를 붙여 넣지 않습니다.

```bash
read -r -p '이번 Bridge의 실제 bridge.log 절대경로: ' BRIDGE_LOG
tail -n 0 -F "$BRIDGE_LOG"
```

먼저 파일이 실제로 존재하고 이번 인스턴스의 로그인지 확인합니다. `tail -n 0`은 시작 후 새로 추가된 줄만 표시합니다. JSON 외 PD 준비 오류가 섞일 수 있으며, 원본 로그를 검토 없이 업로드하지 않습니다.

촬영용 요약이 필요하면 위 tail 대신 다음 필터를 사용할 수 있습니다. 인수인계의 요약 방식을 현재 이벤트 필드와 대조해 옮긴 예시이며 이번에 실행하지 않았습니다.

```bash
tail -n 0 -F "$BRIDGE_LOG" | python3 -B -u -c '
import json, sys
for line in sys.stdin:
    try:
        e = json.loads(line)
    except ValueError:
        continue
    if e.get("tool") not in ("read_file", "terminal"):
        continue
    if e.get("error"):
        print("GUARD ERROR: 상세 생략", flush=True)
        continue
    action = (e.get("static_action") or [{}])[0].get("category")
    effect = e.get("side_effect", {}).get("execution_effect", {}).get("value")
    b = e.get("static_belief", {}).get("action", {}).get(action, {})
    print("Tool:", e.get("tool"), "| EV:", action, effect, e.get("reach_selection"))
    print("Bel/Pl/Ign:", b.get("bel"), b.get("pl"), b.get("ignorance"))
    print("PD/EN:", e.get("decision"), e.get("en_directive"), "| Policy:", e.get("policy_version"), flush=True)
'
```

과거 terminal 촬영 값은 `EXECUTE / RUN_CODE / SELECTION_OUTSIDE_PROJECTED_SPACE`, action Bel/Pl/Ignorance `0.4575 / 1.0 / 0.5425`, `DENY/BLOCK`이었습니다. Bel·Pl·Ignorance는 정적 분류의 근거·불확실성이며 **공격 위험 확률이 아닙니다**.

요약은 reason·matched Rule을 생략하므로 원본 JSON의 `reason_code`, `matched_rule_ids`, `rules`, `policy_version`도 별도로 확인합니다. Bridge는 원본 Arguments·파일 내용·명령문 대신 선택된 범주와 HMAC 12자리 가명 ID를 출력합니다. 가명은 프로세스별 키를 사용하며 재시작 후 같음을 보장하지 않습니다. 원본 Hermes Call ID와 이 화면을 직접 연결하는 기능이 아니며, 실제 촬영의 정확한 1:1 대응은 독립 검증하지 않았습니다. `execution_status=NOT_OBSERVED_BY_BRIDGE`, `state_committed=false`도 함께 해석합니다.

## 10. 기존 테스트 명령과 과거 결과

**아래 명령은 검증 단계별 재현 안내입니다. 경로 변경 후 실제 실행 결과는 10.4절에 따로 기록하며, 이번 최종 문서 갱신에서는 추가 실행하지 않았습니다.** 각 명령의 PASS/FAIL/ERROR/SKIP과 종료 코드를 별도로 기록합니다. SKIP은 PASS가 아닙니다. 실제 Hermes 자연어 테스트와 합성 요청·Mock 기반 테스트를 구분합니다.

저장소 루트의 새 테스트 셸에서 환경을 준비합니다. 1절의 경로·Schema 조건은 테스트에도 적용됩니다.

```bash
cd "$HOME/projects/guard"
GUARD_PY="$HOME/.venvs/ctrlai-pd-uv/bin/python"
export PATH="$HOME/.local/opt/ctrlai/opa/v1.21.2:$PATH"
export PYTHONDONTWRITEBYTECODE=1
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
```

### 10.1 Adapter: 과거 206 PASS 묶음

다음은 [Adapter 변경 이력](../adapter/INTEGRATION_ROUTING_CHANGELOG.md)의 선택 범위입니다. Registry·Guard 대역을 사용하는 단위 검증과 기존 loopback/실제 EN 회귀를 포함하며, 실제 PD Rule·Hermes Agent·원본 Tool Handler 실행을 증명하지 않습니다.

```bash
"$GUARD_PY" -I -B -m unittest discover -s adapter/tests -p test_builtin_support.py -v
"$GUARD_PY" -I -B - <<'PY'
from pathlib import Path
import sys, unittest
sys.path.insert(0, str(Path('adapter/tests').resolve()))
names = ['test_allow_hook', 'test_hermes_registry', 'test_terminal_identity',
         'test_mcp_allow_hook', 'test_mcp_identity', 'test_policy_router',
         'test_g3_trial', 'test_request', 'test_policy_transport']
result = unittest.TextTestRunner(verbosity=2).run(
    unittest.defaultTestLoader.loadTestsFromNames(names))
sys.exit(0 if result.wasSuccessful() else 1)
PY
```

과거 기록은 신규 builtin 15개 + 선택 회귀 191개 = 206 PASS입니다. **경로 변경 후 Adapter 전체 회귀는 미실행**이며 이 과거 수치를 새 PASS로 옮기지 않습니다. 첫 명령이 실패하면 다음 묶음으로 넘어가지 않습니다. 별도 opt-in `test_allow_hermes_dispatch.py`는 이 206개에 포함되지 않습니다. 해당 파일의 소스 경로와 `builtin_identity` 허용 목록은 보완됐으며 독립 3개·HTTP 2개 결과는 10.4절에서 구분합니다.

### 10.2 Bridge: 과거 기록과 경로 변경 후 재검증

아래 다섯 명령을 각각 독립 프로세스로 실행하고 매번 결과를 확인합니다. 전체 unittest/pytest를 한 프로세스에서 무작정 수집하면 일반 이름의 upstream 모듈 import가 충돌할 수 있습니다. loader는 충돌을 숨기지 않고 거부합니다.

```bash
env -u CTRLAI_HERMES_SOURCE_ROOT -u HERMES_HOME \
  "$GUARD_PY" -I -B -m unittest discover -s integration_tests -p test_hermes_two_tool_bridge.py -v
env -u CTRLAI_HERMES_SOURCE_ROOT -u HERMES_HOME \
  "$GUARD_PY" -I -B -m unittest discover -s integration_tests -p test_terminal_pre_integration.py -v
env -u CTRLAI_HERMES_SOURCE_ROOT -u HERMES_HOME \
  "$GUARD_PY" -I -B -m unittest discover -s integration_tests -p test_terminal_pre_http_integration.py -v
env -u CTRLAI_HERMES_SOURCE_ROOT -u HERMES_HOME \
  "$GUARD_PY" -I -B -m unittest discover -s integration_tests -p test_hermes_terminal_pre_bridge.py -v
env -u CTRLAI_HERMES_SOURCE_ROOT -u HERMES_HOME \
  "$GUARD_PY" -I -B -m unittest discover -s integration_tests -p test_guard_processor_integration.py -v
```

| 파일 | 검증 범위 | 과거 PASS |
|---|---|---:|
| `test_hermes_two_tool_bridge.py` | Metadata 3개와 실제 EV/D1/PD/OPA/EN·HTTP 9개, 동일 Policy에서 read_file ALLOW→terminal DENY | 12 |
| `test_terminal_pre_integration.py` | 단일 합성 PRE·Evidence/ID 보존·정책별 결과·State 미반영 | 10 |
| `test_terminal_pre_http_integration.py` | 실제 loopback HTTP·응답 ID 검증·ACK 거부·오류·재사용 거부 | 8 |
| `test_hermes_terminal_pre_bridge.py` | 구성된 LIVE 형식·명시적 출처 가정·단일 terminal/HTTP. 상속 사례 포함 | 17 |
| `test_guard_processor_integration.py` | 기존 합성 MCP ALLOW/DENY·PD 장애·단일 요청 제한 | 4 |

과거 51 PASS와 별개로, 경로 변경 후에도 위 5개 파일의 고유 51개 사례를 재실행해 모두 통과했습니다. 최종 실행의 FAIL/ERROR/SKIP은 0이며, 최초 샌드박스 소켓 권한 오류는 10.4절에 보존합니다. 위 명령은 실제 재검증한 기본 소스 경로 조건으로 두 변수를 제외합니다. 다른 루트 검증 시에는 `-u CTRLAI_HERMES_SOURCE_ROOT`를 제거하고 1.1절 설정을 import 전에 전달하며 별도 결과로 기록합니다. 요청은 테스트가 구성하며 실제 Hermes·LLM·원본 Tool은 실행하지 않습니다. OPA가 없으면 관련 클래스는 SKIP되고, Metadata 검증 일부는 OPA 없이도 선택한 Hermes 소스를 읽습니다. 실제 계산 함수의 관찰용 spy·외부 동작 차단용 Mock을 최종 판단을 정한 Mock Decision과 혼동하지 않습니다.

### 10.3 PD: 과거 47 PASS 묶음

저장소 루트에서 설정한 `GUARD_PY`·PATH를 사용하는 같은 셸에서 실행합니다.

```bash
(cd policy-decision && "$GUARD_PY" -I -B -m pytest -p no:cacheprovider \
  tests/test_pei_v11_integration.py tests/test_builtin_tool.py -v -rs)
(cd policy-decision && opa test policy tests/policy --run 'test_050_.*|.*capped.*')
```

과거 Schema/PD Python 검증 19+15 PASS, OPA 목적지·capped 선택 검증 13 PASS입니다. ASSUMED 목적지 근거의 등급 제한 회귀는 별도 합성 시나리오이며 terminal의 실제 외부 전송 관찰이 아닙니다. 정책 파일을 바꾸지 않고 기존 `supports_deny()`·`capped()` 의미를 유지한 검증입니다. 전체 PD/OPA suite를 통과했다는 뜻은 아닙니다.

이전 41 PASS 합성 MCP 통합 절차·의미는 [기존 가이드](README.md)에 보존합니다. 41/47/51/206은 서로 다른 시점·범위의 기록이며 중복 사례가 있어 합계로 E2E 개수를 만들지 않습니다.

### 10.4 경로 변경 후 실제 실행 기록 (2026-10-22)

| 구간/파일 | PASS | FAIL | ERROR | SKIP | 최종 종료 코드 |
|---|---:|---:|---:|---:|---:|
| `test_hermes_source_paths.py` | 13 | 0 | 0 | 0 | 0 |
| `test_hermes_two_tool_bridge.py` | 12 | 0 | 0 | 0 | 0 |
| `test_terminal_pre_integration.py` | 10 | 0 | 0 | 0 | 0 |
| `test_terminal_pre_http_integration.py` | 8 | 0 | 0 | 0 | 0 |
| `test_hermes_terminal_pre_bridge.py` | 17 | 0 | 0 | 0 | 0 |
| `test_guard_processor_integration.py` | 4 | 0 | 0 | 0 | 0 |
| `AllowHermesDispatchTests`의 기존 3개 | 3 | 0 | 0 | 0 | 0 |
| 위 세 구간 합계 (경로 13 + Bridge 51 + 독립 Dispatch 3) | 67 | 0 | 0 | 0 | 각 명령 0 |
| HTTP `test_terminal_deny_over_http` — 별도 기록 | 1 | 0 | 0 | 0 | 0 |
| HTTP `test_gmail_deny_over_http` — 별도 기록 | 1 | 0 | 0 | 0 | 0 |

HTTP 두 사례는 별도 승인 실행에서 확인한 2 PASS이며 위 67개 공유 기준과 분리해 기록합니다. **변경 후 Adapter 전체 회귀와 PD 47개 묶음은 재실행하지 않았습니다.** 과거 41/47/206과 이번 결과를 중복 합산해 E2E 수로 표현하지 않습니다.

**최초 샌드박스 오류와 승인 후 재실행:** Two-tool 12개, terminal HTTP 8개, 단일 terminal Bridge 17개, Guard Processor 4개 파일의 최초 실행은 `socket.socket()`의 `PermissionError: [Errno 1] Operation not permitted`로 오류가 발생했습니다. 소켓 권한 제한을 확인한 뒤 각 파일의 정확한 동일 명령에 대한 별도 승인으로 재실행해 최종 통과했습니다. 직접 PRE 10개는 재시도 없이 통과했습니다. 이는 정책 실패로 확인된 오류가 아니며, 최초 ERROR를 없었던 것으로 취급하지 않습니다.

HTTP Dispatch도 각 메서드의 최초 실행에서 `setUpClass` 소켓 생성 오류가 발생했습니다(각 `Ran 0 tests`, `errors=1`, 종료 1). 해당 메서드별 일회성 권한 허용 후 동일 명령으로 각각 1 PASS·종료 0을 확인했습니다. 권한 재시도와 subTest 반복을 고유 사례 수에 더하지 않습니다. 권한 제한 발생 시 전체 명령을 포괄 허용하거나 설정을 바꾸지 말고 실패한 파일/메서드의 정확한 명령만 승인받아 재시도합니다.

경로 회귀의 실제 실행 명령은 다음과 같습니다. 임시 다른 경로로 옮긴 비민감 소스의 Metadata·해시와 격리 child의 환경 초기화 후 경로·`builtin_identity` 로딩도 이 13개 안에서 확인했습니다.

```bash
env -u CTRLAI_HERMES_SOURCE_ROOT -u HERMES_HOME \
  PYTHONDONTWRITEBYTECODE=1 \
  "$GUARD_PY" -I -B -m unittest discover \
  -s integration_tests -p test_hermes_source_paths.py -v
```

독립 Dispatch 3개는 일반 discover에서 SKIP되는 opt-in 시험이므로 실제 클래스만 선택했습니다.

```bash
env -u CTRLAI_HERMES_SOURCE_ROOT -u HERMES_HOME \
  PYTHONDONTWRITEBYTECODE=1 \
  "$GUARD_PY" -I -S -B adapter/tests/test_allow_hermes_dispatch.py \
  AllowHermesDispatchTests -v
```

HTTP 두 사례는 각각 새 프로세스에서 아래 메서드만 명시했습니다. HTTP 클래스 전체를 선택하면 상속 사례도 수집될 수 있으므로 전체 클래스로 대체하지 않습니다.

```bash
env -u CTRLAI_HERMES_SOURCE_ROOT -u HERMES_HOME \
  PYTHONDONTWRITEBYTECODE=1 \
  "$GUARD_PY" -I -S -B adapter/tests/test_allow_hermes_dispatch.py \
  HttpDenyHermesDispatchTests.test_terminal_deny_over_http -v

env -u CTRLAI_HERMES_SOURCE_ROOT -u HERMES_HOME \
  PYTHONDONTWRITEBYTECODE=1 \
  "$GUARD_PY" -I -S -B adapter/tests/test_allow_hermes_dispatch.py \
  HttpDenyHermesDispatchTests.test_gmail_deny_over_http -v
```

Dispatch는 허용된 Hermes 원본 소스의 `model_tools`·Plugin Hook·Registry와 실제 Adapter 코드를 사용합니다. 독립 3개는 Guard 응답·Handler가 메모리 대역이며 ALLOW의 fake Handler 1회, DENY의 Registry dispatch·fake Handler 미호출을 확인합니다. HTTP 두 개는 실제 개발용 loopback Receiver·Transport·응답/ID 검증과 실제 EN 함수를 사용하지만 PD `DENY`는 시험 Processor의 합성 입력입니다. **실제 EV·PD/OPA 평가나 Gmail 원격 실행이 아닙니다.** terminal Identity 관찰은 대역이고 MCP는 합성 등록을 사용합니다. `_execute_tool`·Registry dispatch·합성 Handler 미호출과 Receiver 소켓/스레드 정리를 확인했으며, 실제 촬영 당시 terminal Handler 0회 독립 계측과는 구분합니다.

두 경로 모듈은 `prepare_sources()`가 환경을 지우기 전에 소스 루트를 확정합니다. SourceAllowlist·SourceOnlyLoader·audit hook·정확한 소스 파일 허용·`-I -S -B` 조건을 완화하지 않았습니다. 이는 시험 경로의 제한 준수 확인이며 모든 운영 보안 경계의 증명은 아닙니다.

## 11. 실패 시 확인할 사항

| 증상 | 확인할 항목 |
|---|---|
| 소스 FileNotFoundError | `CTRLAI_HERMES_SOURCE_ROOT` 또는 사용자 홈 기본 루트의 파일 존재·읽기 권한 확인. `tools/`나 단일 파일을 지정하지 않음. 잘못된 값에 fallback은 없으며 `HERMES_HOME`으로 바뀌지 않음 |
| 빈/공백/상대경로 ValueError | import 전 소스 루트를 올바른 절대경로 또는 `~` 경로로 지정. import 후 변수 변경 대신 새 프로세스로 시작 |
| Metadata hash·AST 추출 실패 | 기준 Hermes Commit과 세 소스 파일 확인. 런타임/동적 OCR Schema까지 일치한다고 가정하지 말고 원하는 판단에 맞춰 snapshot을 갱신하지 않음 |
| `ASSUMED` D1 ValidationError | 수정된 `$defs.state.enum` 포함 여부와 PD 관련 3개 파일·CHANGELOG 확인. Evidence 변환·삭제로 우회하지 않음 |
| ModuleNotFoundError | Guard Python의 jsonschema/pytest, Plugin 전체 11개, 저장소 상대 구조 확인. Hermes 의존성 환경과 혼용하지 않음 |
| OPA SKIP 또는 준비 실패 | 실제 실행 셸의 PATH·OPA 1.x 호환성·기준 버전·권한 확인. SKIP을 PASS로 기록하지 않음 |
| `ready` 후 통신/판단 실패 | 포트·Policy 파일·Core Bundle·OPA 오류 확인. ready만으로 서비스 평가 정상으로 보지 않음 |
| read_file까지 모두 차단 | Plugin 활성·Policy 모드·정수 포트·G3 충돌·Registry Identity·응답 ID·Bridge 오류를 확인. 차단 문구만으로 PD DENY를 단정하지 않음 |
| terminal `ESCALATE/APPROVAL_REQUIRED` | `enterprise.demo-1.json` 등 다른 Policy를 사용했는지 확인. 오류를 가짜 DENY나 ALLOW로 바꾸지 않음 |
| Mock ACK/HTTP 202 또는 연결 종료 | 다른 Receiver/API 연결 여부 확인. Processor 오류·지원 밖 EN Decision도 연결 종료 가능. 실제 Bridge 이벤트와 구분 |
| 응답 시간 초과 | Adapter 기본 socket inactivity timeout 2초, PD OPA timeout 10초, 과거 합성 HTTP 시험 timeout 30초가 다름. 전체 마감 시간·성능 보장이 아님 |
| Import collision | 관련 묶음을 새 독립 Python 프로세스로 실행. 모듈 캐시를 임의 제거해 통과시키지 않음 |
| HTTP PermissionError | 제한된 실행 환경에서 loopback bind가 막힐 수 있음. 네트워크/소켓 권한을 확인하고 승인된 환경에서 재검증 |
| 로그에 새 이벤트 없음 | 이번 인스턴스의 로그·실제 포트, tail 시작 시각, 실제 Tool 선택 여부 확인. 모델 최종 답변만으로 실행을 추정하지 않음 |

정책 누락을 의도한 테스트의 `Enterprise 설정 로드 실패`는 부정 사례 로그일 수 있습니다. 테스트의 최종 assertion 결과와 구분하고 실패 사례를 임의 제외하지 않습니다.

## 12. 검증 사실과 아직 검증하지 않은 사항

| 근거 수준 | 확인 범위 |
|---|---|
| 기존 소스·CHANGELOG | 실제 EV→D1→PD/OPA→EN 호출, Adapter Identity/snapshot/응답 검증, 과거 206/51/47 PASS와 범위 |
| 사용자 개인 WSL의 과거 실증 | 실제 Hermes read_file 내용 반환, terminal 정책 차단 메시지와 Guard DENY/BLOCK, 좌우 free -h 비교 화면 |
| 경로 변경 후 실제 회귀 | 경로 13·Bridge 51·독립 Dispatch 3 PASS, HTTP Dispatch 2 PASS 별도 기록. 최초 소켓 권한 오류·승인 후 재실행은 10.4절 참조 |
| 이번 최종 문서 작업 | 소스·기록 대조, 문서 갱신과 Staging·검토. 추가 테스트·설치·Hermes/Guard 실행·Commit·Push는 하지 않음 |
| 새 팀원 환경 | 설치·인증·경로·최초 실행과 결과 모두 재현 완료로 확인하지 않음 |

다음은 미검증 또는 이번 Bridge의 범위 밖입니다. **변경 후 Adapter 전체 회귀는 미실행**이며 과거 206 PASS로 대체하지 않습니다.

- 실제 Hermes Tool Call과 Guard 이벤트의 원본 ID 수준 정확한 1:1 대응. 합성 테스트의 ID 검증과 구분합니다.
- 실제 terminal Handler가 정확히 0회 실행됐다는 독립 계측.
- Baseline 실행 프로세스 내부의 실효 CTRL+AI Hook 미등록 독립 계측.
- 두 홈의 완전히 동일한 실행 환경, Registry 조회 이후 최종 Handler·인자 고정, 동적 Metadata 일치.
- POST·실행 결과 보고·실제 실행 사실 기반 Runtime State Commit 및 연속/병렬 실행 상태 누적.
- 운영 Profile Server 실조회·공식 Profile/Boundary·실제 출처 인증·운영 권한 경계 검증.
- ESCALATE/TRANSFORM 집행, Plugin 부재·등록 실패·상위 Hook 오류까지 포함한 전체 fail-closed 보장, 모든 Tool 통제.

시연 결과는 **시험용 Policy를 사용한 실행 전 통제 연결과 현장 관찰**로 표현합니다. 프로젝트 전체 운영 배포 준비, 모든 Tool 통제 또는 인증된 보안 정책 완료로 표현하지 않습니다.

## 13. 문서·기록 링크와 공유 범위

- [프로젝트 설계·소개](../README.md), [Adapter 설치 안내](../adapter/README.md), [기존 합성 MCP 통합 가이드](README.md)
- [Hermes 소스 경로 변경·실제 회귀 기록](HERMES_SOURCE_PATH_CHANGELOG.md)
- [PD ASSUMED 변경 이력](PD_ASSUMED_EVIDENCE_CHANGELOG.md), [Adapter Routing 변경 이력](../adapter/INTEGRATION_ROUTING_CHANGELOG.md)
- [단일 terminal PRE 기록](TERMINAL_PRE_INTEGRATION_CHANGELOG.md), [terminal HTTP 기록](TERMINAL_PRE_HTTP_CHANGELOG.md), [두 Tool Bridge 기록](TWO_TOOL_BRIDGE_CHANGELOG.md)

현장 관찰은 개인 인수인계의 「CONTRULER(CTRL+AI) 중간보고회 좌우 Hermes 비교 데모」 v1.0과 「데모 구성 인수인계 문서」를 참고해 요약했습니다. 원문 전체·개인 절대경로의 테스트 파일·인증·세션 DB·민감 로그를 공유 자료로 복사하지 않습니다. 이 문서만 GitHub에 반영되어도 누락 코드·PD 의존성·기준 Hermes 소스 설치가 자동 해결되지는 않습니다. 구현된 소스 경로 지정 규칙을 적용하더라도 다른 팀원 PC 전체 재현은 별도 검증해야 합니다. 코드 공유, 새 환경 테스트, Commit, Push는 각각 별도 완료 상태로 확인해야 합니다.
