# Hermes · Core · Capability 로컬 통합

> Runtime PostgreSQL 저장 경로를 추가했다. 현재 실행 중인 메모리 서버를 자동 전환하지 않으며, 새 schema 적용 후 DB 설정을 명시하여 재시작해야 한다. [Runtime DB 전환 안내](RUNTIME_POSTGRES_MIGRATION.md) 참고. Hermes를 저장소 안으로 옮긴 현재 소스 경로는 `C:\KISIA\CTRL+AI-Github\contruler\Hermes_0.22.2\hermes-agent`다. 아래 과거 경로를 사용하는 명령은 새 위치로 바꿔 실행한다.

기준일: 2026-11-11. 기존 Metadata/Capability 1.4를 보존하고, 별도로 받은 main의 Adapter·EV·PD·EN 코드를 현재 작업 폴더에 반영한 구성이다. Git 병합·커밋·Push 작업은 수행하지 않았다.

## 1. 폴더와 실행 흐름

- 솔루션: `C:\KISIA\CTRL+AI-Github\contruler`
- 수정된 Hermes: `C:\KISIA\CTRL+AI-Github\Hermes_0.22.2\hermes-agent`
- Metadata Module: 솔루션의 `profile-management\Metadata Module for Hermes`
- Capability Server: 기존 Docker 서버 `http://127.0.0.1:18000`
- Guard: 로컬 Core API `http://127.0.0.1:8200`

```text
Metadata 공급: Hermes → Metadata Module → Capability Server → PostgreSQL
실행 통제:    Hermes → Adapter 플러그인 → Core(EV → PD → EN) → Adapter
Profile 조회: Core → Capability Server
상태 갱신:    Hermes 실행/차단 관측 → Adapter → Core /result
```

PD·EN은 Core 프로세스 안에서 호출한다. OPA는 별도 Docker HTTP 서버를 사용하도록 연결했다. 현재 실행과 정책 로드 방법은 [OPA 연결 안내](../policy-decision/docker/opa/README.md)를 따른다. 아래 OPA 실행 파일 절차는 CLI 방식으로 실행할 때만 해당한다.

## 2. 이번에 연결한 공통 식별값

Hermes 프로필 `config.yaml`의 기존 설정을 두 경로에서 함께 사용한다.

```yaml
ctrlai:
  identity:
    company_id: company-01
    user_id: emp-001
    device_id: hermes-install-001
```

Adapter는 `ctrlai_identity.load_ctrlai_identity()`로 읽고 PRE 요청의 `context.identity`에 넣는다. Core는 이 값을 보관하고 Capability의 ACTIVE·Catalogue 조회에 세 값 모두 전달한다. D1에는 `policy_evaluation_input.identity`로 전달한다.

| 구간 | 반영 내용 |
| --- | --- |
| Adapter | 프로필 식별값 읽기, 전송·재시도할 요청에 고정 |
| Core 수신 | 식별값 검증, 직원·기기별 중복 요청 구분 |
| EV | 세션 상태·연속성·결과 갱신을 식별값+session_id로 구분 |
| Capability 조회 | 세 식별값을 쿼리에 포함, 다른 소유자 응답 거부, 캐시 분리 |
| PD | D1 식별값 검증, 세션 잠금·판단 이력·결과 캐시 분리 |
| EN·결과 회신 | 기존 평가·호출 ID로 연결. 기존 엄격한 응답 형식 유지 |

식별값 누락을 허용하는 과거 테스트 형식도 유지한다. 이 문서의 실행 스크립트는 `ARSF_REQUIRE_IDENTITY=true`를 적용하므로 실제 연결에서는 누락 요청을 거부한다. Config의 식별값 자체가 인증된 신원이라는 뜻은 아니다.

다른 모듈 담당자가 유지해야 할 계약은 다음과 같다.

- `user_id`를 공통 이름으로 사용하고 별도의 `employee_id`를 추가하지 않는다.
- 세션 상태·판단 이력·캐시는 `session_id`만으로 조회하지 않고 세 식별값을 함께 사용한다.
- PD는 전달받은 식별값을 검증된 `subject`나 권한으로 자동 변환하지 않는다.
- EN이 향후 감사 로그나 실행 이력을 저장하면 연결된 평가 레코드의 identity도 함께 기록한다. 현재 EN 응답은 평가·호출 ID로 원본 요청에 연결한다.
- `publisher_id`, `publisher_epoch`, Metadata `event_id`는 공급 경로의 값이다. 실행 세션 ID나 직원 ID 대신 사용하지 않는다.
- Metadata는 세션이 시작되기 전에도 공급되므로 임의의 `session_id`를 붙이지 않는다.

## 3. Adapter 설치와 설정

Hermes를 종료한 뒤 PowerShell에서 실행한다. 이미 설치한 플러그인이 있으면 폴더를 먼저 백업한다.

```powershell
$repo = 'C:\KISIA\CTRL+AI-Github\contruler'
$profileDirectory = "$env:LOCALAPPDATA\hermes"
$destination = Join-Path $profileDirectory 'plugins\ctrlai_adapter'
New-Item -ItemType Directory -Force $destination | Out-Null
Get-ChildItem -LiteralPath "$repo\adapter\hermes_plugin\ctrlai_adapter" -File |
    Where-Object { $_.Extension -eq '.py' -or $_.Name -eq 'plugin.yaml' } |
    Copy-Item -Destination $destination -Force
```

프로필 `config.yaml`의 기존 `plugins` 항목에 병합한다. 기존 모델·MCP·Metadata 설정을 통째로 교체하지 않는다.

```yaml
plugins:
  enabled:
    - ctrlai_adapter
  entries:
    ctrlai_adapter:
      settings:
        ctrlai_execution_mode: guard_control
        ctrlai_use_profile_identity: true
        ctrlai_arsf_url: http://127.0.0.1:8200
        ctrlai_control_token: REPLACE_WITH_LOCAL_CONTROL_TOKEN
        ctrlai_result_token: REPLACE_WITH_DIFFERENT_LOCAL_RESULT_TOKEN
        ctrlai_control_deadline_seconds: 30
```

`plugins.disabled`에 `ctrlai_adapter`가 있으면 제거한다. `enabled`에 기존 플러그인이 있으면 함께 유지한다. 두 토큰은 서로 다른 실제 임의 값으로 교체한다. Push 토큰과는 별도 값이다. 현재 Adapter는 위 토큰 설정값을 직접 읽으며 환경변수 이름을 넣는 방식이 아니다. 실제 Config는 Git에 올리지 않는다.

Metadata의 `module_dir`는 다음 위치로 유지한다.

```yaml
metadata_push:
  module_dir: C:/KISIA/CTRL+AI-Github/contruler/profile-management/Metadata Module for Hermes
```

MCP 출처 이름은 Adapter가 관측하는 Hermes MCP 설정 이름과 같아야 한다. 과거 `mcp_sources` 별칭을 사용했다면 실제 공급 출처와 비교한다.

## 4. 실행 순서

1. 기존 Capability Docker 서버를 켜고 `http://127.0.0.1:18000/readyz`가 READY인지 확인한다.
2. Core 실행용 Python 환경에 `execution-evaluation\requirements.txt`, `policy-decision\requirements.txt`의 의존성을 준비한다. Hermes의 PM 런타임은 임의로 변경하지 않는다.
3. Docker OPA에 프로젝트 규칙을 로드한다. HTTP 방식에서는 Windows OPA 실행 파일 설치가 필요 없다.
4. Guard용 PowerShell에 Adapter와 동일한 두 토큰을 설정한다. 실제 값을 채우고 아래 스크립트를 실행한다.

```powershell
$env:ARSF_CONTROL_AUTH_TOKEN = 'CONFIG에 넣은 실제 control 토큰'
$env:ARSF_RESULT_AUTH_TOKEN = 'CONFIG에 넣은 실제 result 토큰'
Set-Location -LiteralPath 'C:\KISIA\CTRL+AI-Github\contruler'
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-local-guard.ps1 `
  -PythonExe 'Core 환경의 python.exe 절대 경로' `
  -OpaUrl 'http://127.0.0.1:8181'
```

처음에는 `-CheckOnly`를 붙여 설정과 PD 준비 상태를 확인할 수 있다. OPA UNAVAILABLE이면 실제 통합 실행을 진행하지 않는다. 서버 실행 후 `/readyz`도 확인한다.

5. 다른 창에서 수정된 Hermes를 실행한다.

```powershell
Set-Location -LiteralPath 'C:\KISIA\CTRL+AI-Github\Hermes_0.22.2\hermes-agent'
powershell -NoProfile -ExecutionPolicy Bypass -File .\start-hermes-local.ps1 `
  -ProfileDirectory "$env:LOCALAPPDATA\hermes"
```

6. Metadata ACK 및 ACTIVE Catalogue를 먼저 확인한 다음, 실제 데이터를 바꾸지 않는 MCP 조회로 실행 통제와 `/result` 정산을 확인한다. 접수 성공(202)만으로 실행 통과라고 판단하지 않는다.

## 5. 아직 구분해야 할 범위

- 이 연결은 기본 `catalogue-1.1` 경로의 **MCP 실행 흐름**을 대상으로 한다. Core는 이 경로에서 `built_in`을 아직 `UNSUPPORTED_TOOL_ORIGIN`으로 처리한다.
- 해당 Adapter의 `guard_control` 경로는 검증된 ALLOW만 진행한다. ESCALATE·TRANSFORM의 대화형 처리를 전체 경로에서 완성했다는 의미는 아니다.
- Core Runtime State와 PD 이력은 여전히 단일 프로세스 메모리다. 이번 변경은 사용자 구분이며 DB 외부 저장 구현이 아니다.
- 실제 Hermes·실제 MCP·실제 OPA·RDS를 모두 연결한 최종 통합 시험은 별도 수행해야 한다. 자동 시험의 합성 Catalogue·대역 정책 결과와 구분한다.
- Admin Console 연동과 AWS·Terraform 배포는 이번 범위에 포함하지 않았다.

공통 식별값 기준: [팀 Notion 문서](https://app.notion.com/p/CTRL_AI_-_-_-_-55b28143a12682fc87d601101ac1d7a8?source=copy_link).
OPA 설치 기준: [공식 문서](https://www.openpolicyagent.org/docs).
