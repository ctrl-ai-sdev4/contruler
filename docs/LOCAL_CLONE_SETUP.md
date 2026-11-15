# 로컬 통합 테스트 설정·실행

**Hermes·Adapter·Metadata Module·Core·Capability Server는 로컬 Python 코드, OPA만 Docker 이미지로 실행한다. DB는 기존 연결을 유지한다.** 새 DB 생성·초기화·Migration과 Admin Console 실행은 이 안내에 포함하지 않는다.

Windows PowerShell 기준이다. 아래는 사용자가 실행할 명령이며, 문서 작성 중 실제 설정·DB·서비스는 변경하지 않았다.

## 1. 저장소와 서버 Python 준비

통합 변경이 main에 반영된 버전을 기준으로 한다. 이미 해당 코드가 있다면 클론은 생략하고 저장소 루트로 이동한다.

```powershell
git clone --branch main --single-branch https://github.com/ctrl-ai-sdev4/contruler.git contruler
Set-Location -LiteralPath .\contruler
$projectRoot = (Get-Location).Path
py -3.13 -m venv .venv
$serverPython = Join-Path $projectRoot '.venv\Scripts\python.exe'
& $serverPython -m pip install -r (Join-Path $projectRoot 'execution-evaluation\requirements.txt')
& $serverPython -m pip install -r (Join-Path $projectRoot 'policy-decision\requirements.txt')
& $serverPython -m pip install -r (Join-Path $projectRoot 'profile-management\Static Capability Server\requirements.txt')
& $serverPython -m pip install 'PyYAML>=6,<7'
```

이 가상환경은 서버와 설정 생성용이다. Hermes PM 환경에 위 pip 명령을 적용하지 않는다. Metadata Module은 Hermes 내부에서 로드하므로 따로 켜지 않는다.

## 2. Hermes 환경과 테스트 Profile

기존 설정과 분리한 Profile을 사용한다. 이 준비 창은 마지막 Hermes 실행까지 유지한다.

```powershell
$hermesRoot = Join-Path $projectRoot 'Hermes_0.22.2\hermes-agent'
$profileDir = Join-Path $env:LOCALAPPDATA 'hermes-ctrlai-local'
$env:HERMES_HOME = $profileDir
Set-Location -LiteralPath $hermesRoot
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
. .\activate.ps1
$hermesPython = $env:PYTHON
if (-not $hermesPython) { $hermesPython = (Get-Command python).Source }
& $hermesPython -B -X utf8 -m hermes_cli.main setup
```

처음에는 PM 다운로드가 필요하다. setup에서 본인의 모델과 MCP를 연결한다. **모델 Key·MCP 인증은 서비스에서 실제로 발급·로그인해야 하며 임의 문자열로 생성할 수 없다.** 이 문서는 중첩 Git 구조의 명령 경계 문제를 피하도록 전역 `hermes` 대신 PM Python을 직접 사용한다.

## 3. 기존 DB 정보를 .env에 입력

```powershell
$capDir = Join-Path $projectRoot 'profile-management\Static Capability Server'
$dbEnv = Join-Path $capDir '.env'
if (-not (Test-Path -LiteralPath $dbEnv)) {
    Copy-Item -LiteralPath (Join-Path $capDir '.env.example') -Destination $dbEnv
}
notepad $dbEnv
```

다음 6개에 **기존 DB의 실제 값**을 넣는다. 기존 비밀번호 대신 새 비밀번호를 생성해서 넣으면 접속되지 않는다.

```ini
CAPABILITY_DB_HOST=실제_DB_주소
CAPABILITY_DB_PORT=5432
CAPABILITY_DB_NAME=실제_DB_이름
CAPABILITY_DB_USER=실제_DB_계정
CAPABILITY_DB_PASSWORD=실제_DB_비밀번호
CAPABILITY_DB_SSLMODE=verify-full
```

포트는 기존 DB의 실제 포트로 입력한다. 이 안내는 **별도로 전달받은 `global-bundle.pem`을 사용해 `verify-full`로 연결**한다. 인증서는 아래 공통 위치에 복사한다.

```text
%LOCALAPPDATA%\contruler\certs\global-bundle.pem
```

전달받은 파일을 다운로드 폴더 등 원하는 위치에 저장한 뒤 아래 명령을 실행한다. 입력창에는 **전달받은 파일의 현재 경로**를 넣는다. 명령이 공통 위치로 복사하고 `.env`에 필요한 경로를 기록한다. 인증서를 새로 발급하거나 만드는 과정은 아니다.

```powershell
$certDir = Join-Path $env:LOCALAPPDATA 'contruler\certs'
New-Item -ItemType Directory -Force -Path $certDir | Out-Null
$receivedCa = (Resolve-Path -LiteralPath (Read-Host '전달받은 global-bundle.pem 파일 경로')).Path
$caPath = Join-Path $certDir 'global-bundle.pem'
if ($receivedCa -ne $caPath) {
    Copy-Item -LiteralPath $receivedCa -Destination $caPath -Force
}
& $serverPython -c "from dotenv import set_key; import sys; set_key(sys.argv[1],'CAPABILITY_DB_SSLMODE','verify-full'); set_key(sys.argv[1],'PGSSLROOTCERT',sys.argv[2]); set_key(sys.argv[1],'ARSF_DB_SSLROOTCERT',sys.argv[2])" $dbEnv $caPath
```

로컬에서 Python 코드를 실행해도 기존 DB에 연결할 때 이 인증서 설정을 사용한다. 다른 사람 PC의 절대 경로를 입력하지 않는다.

Push·Control·Result 토큰은 다음 단계에서 자동 생성한다. 실제 `.env`는 Git에 올리지 않는다.

## 4. 토큰·ID·Config·발행자 파일 자동 생성

Hermes가 실행 중이면 종료한다. 아래 명령은 기존 모델·MCP 설정을 유지하면서 CTRL+AI 설정을 병합한다. **토큰·기기 ID·발행자 정보는 최초 생성 후 재사용한다.** 기업 ID는 모두 `company-01`을 사용하고, 직원 ID는 아래 배정대로 입력한다. 도협은 현재 예시 ID `emp-001`을 사용 중이다.

| 사용자 | 기업 ID | 직원 ID |
|---|---|---|
| 도협 | company-01 | emp-001 |
| 은영 | company-01 | emp-002 |
| 범규 | company-01 | emp-003 |
| 소요 | company-01 | emp-004 |

기기 ID·발행자 ID는 생성 명령이 설치별로 자동 생성하므로 직원 ID처럼 수동 배정하지 않는다.

```powershell
$companyId = 'company-01'
$userId = Read-Host '직원 ID 입력 (은영: emp-002 / 범규: emp-003 / 소요: emp-004 / 도협: emp-001)'
@'
from pathlib import Path
from datetime import datetime
import json, secrets, shutil, sys, uuid
import yaml
from dotenv import dotenv_values, set_key
root, profile, envfile = map(Path, sys.argv[1:4])
company, user = sys.argv[4:6]
if not company.strip() or not user.strip():
    raise SystemExit('기업 ID와 직원 ID를 입력하세요.')
values = dict(dotenv_values(envfile, interpolate=False))
for key in ('CAPABILITY_DB_HOST','CAPABILITY_DB_PORT','CAPABILITY_DB_NAME','CAPABILITY_DB_USER','CAPABILITY_DB_PASSWORD','CAPABILITY_DB_SSLMODE'):
    if not values.get(key) or values[key].startswith('REPLACE_'):
        raise SystemExit('먼저 DB 설정을 입력하세요: '+key)
keys = ('CAPABILITY_PUSH_TOKEN','ARSF_CONTROL_AUTH_TOKEN','ARSF_RESULT_AUTH_TOKEN')
for key in keys:
    if not values.get(key) or values[key].startswith('REPLACE_'):
        values[key] = secrets.token_urlsafe(32)
        set_key(str(envfile),key,values[key])
if len({values[k] for k in keys}) != 3 or len(values[keys[0]]) < 24:
    raise SystemExit('토큰은 서로 달라야 하며 Push 토큰은 24자 이상이어야 합니다.')
profile.mkdir(parents=True,exist_ok=True)
path = profile/'config.yaml'
config = (yaml.safe_load(path.read_text(encoding='utf-8')) if path.exists() else {}) or {}
identity = config.setdefault('ctrlai',{}).setdefault('identity',{})
if identity and (identity.get('company_id') != company or identity.get('user_id') != user):
    raise SystemExit('기존 소유자와 다릅니다. 같은 ID 또는 새 Profile을 사용하세요.')
if path.exists():
    shutil.copy2(path,profile/('config.before-ctrlai-'+datetime.now().strftime('%Y%m%d_%H%M%S')+'.yaml'))
identity.update(company_id=company,user_id=user)
identity.setdefault('device_id','device-'+uuid.uuid4().hex)
meta = config.setdefault('metadata_push',{})
meta.update(enabled=True,module_dir=str(root/'profile-management'/'Metadata Module for Hermes'),mode='http',base_url='http://127.0.0.1:18000',token_secret='CAPABILITY_PUSH_TOKEN',agent_id='hermes-local-agent',agent_version='0.22.2')
meta.setdefault('publisher_id','publisher-'+uuid.uuid4().hex)
meta.setdefault('publisher_epoch','generation-'+uuid.uuid4().hex)
plugins = config.setdefault('plugins',{})
if 'ctrlai_adapter' not in plugins.setdefault('enabled',[]): plugins['enabled'].append('ctrlai_adapter')
plugins['disabled'] = [n for n in plugins.get('disabled',[]) if n != 'ctrlai_adapter']
settings = plugins.setdefault('entries',{}).setdefault('ctrlai_adapter',{}).setdefault('settings',{})
settings.update(ctrlai_execution_mode='guard_control',ctrlai_arsf_url='http://127.0.0.1:8200',ctrlai_use_profile_identity=True,ctrlai_control_token=values['ARSF_CONTROL_AUTH_TOKEN'],ctrlai_result_token=values['ARSF_RESULT_AUTH_TOKEN'],ctrlai_builtin_agent_id='hermes-local-agent',ctrlai_receipt_dir=str(profile/'ctrlai-local'/'receipts'))
path.write_text(yaml.safe_dump(config,allow_unicode=True,sort_keys=False),encoding='utf-8')
set_key(str(profile/'.env'),'CAPABILITY_PUSH_TOKEN',values['CAPABILITY_PUSH_TOKEN'])
local = profile/'ctrlai-local'
local.mkdir(exist_ok=True)
(local/'publishers.json').write_text(json.dumps({'mode':'auto','publishers':{meta['publisher_id']:{'publisher_epoch':meta['publisher_epoch']}}},indent=2),encoding='utf-8')
print('설정 생성 완료:',path)
print('기기 ID:',identity['device_id'])
print('토큰은 파일에만 저장했으며 화면에 출력하지 않았습니다.')
'@ | & $serverPython -B -X utf8 - $projectRoot $profileDir $dbEnv $companyId $userId
```

| 자동 설정 값 | 저장·사용 위치 |
|---|---|
| Push 토큰 | 서버 `.env` + Profile `.env` |
| Control / Result 토큰 | 서버 `.env` + Profile Adapter 설정 |
| 기업·직원·기기 ID | Profile `config.yaml`의 `ctrlai.identity` |
| 발행자 ID·epoch | Metadata 설정 + Profile `ctrlai-local/publishers.json` |
| Metadata Module 경로 | 클론 위치에서 계산해 Config에 입력 |
| 로컬 영수증 폴더 | Profile의 `ctrlai-local/receipts` |

Metadata의 `token_secret`은 Secret 이름이고 Adapter의 토큰 두 개는 실제 값이다. 생성 명령이 이 차이를 처리한다. 같은 Profile에서는 기업·직원 ID를 유지한다. 연결한 MCP는 자동 공급되므로 `mcp_sources`를 필수 목록으로 적지 않아도 된다.

## 5. Adapter 설치

같은 준비 창에서 실행한다. 설치 사본이 있으면 백업한다.

```powershell
$sourceDir = Join-Path $projectRoot 'adapter\hermes_plugin\ctrlai_adapter'
$pluginDir = Join-Path $profileDir 'plugins\ctrlai_adapter'
$backupDir = Join-Path $profileDir ('plugins_backup\ctrlai_adapter_' + (Get-Date -Format 'yyyyMMdd_HHmmss'))
if (Test-Path -LiteralPath $pluginDir) {
    New-Item -ItemType Directory -Force -Path (Split-Path $backupDir) | Out-Null
    Copy-Item -LiteralPath $pluginDir -Destination $backupDir -Recurse
}
New-Item -ItemType Directory -Force -Path $pluginDir | Out-Null
Get-ChildItem -LiteralPath $sourceDir -File |
    Where-Object { $_.Extension -in '.py', '.yaml' } |
    Copy-Item -Destination $pluginDir -Force
Set-Location -LiteralPath $hermesRoot
& $hermesPython -B -X utf8 -m hermes_cli.main plugins enable ctrlai_adapter
& $hermesPython -B -X utf8 -m hermes_cli.main plugins list
& $hermesPython -B -X utf8 -m hermes_cli.main plugins doctor ctrlai_adapter --ci
```

Hermes 본체 수정도 저장소에 있으므로 순정 Hermes용 패치를 다시 덮어쓰지 않는다.

## 6. OPA 이미지 다운로드·규칙 연결

**`docker pull`이 이미지 다운로드 명령이다.** Docker Desktop이 실행 중이고 Linux 컨테이너를 사용할 수 있어야 한다. 검증한 OPA 1.22.3 이미지를 고정해서 사용한다.

```powershell
$env:OPA_IMAGE = 'openpolicyagent/opa@sha256:c1632ced2b6726a257a075523ce4d86258b721b5512e05ee3344ae26148e9031'
$opaCompose = Join-Path $projectRoot 'policy-decision\docker\opa\compose.yaml'
docker pull $env:OPA_IMAGE
docker compose -f $opaCompose up -d
Invoke-WebRequest 'http://127.0.0.1:8181/health' -UseBasicParsing
& $serverPython -B -X utf8 (Join-Path $projectRoot 'policy-decision\tools\load_opa_http.py') --url 'http://127.0.0.1:8181'
```

Compose가 저장소 Rego를 연결해 시작 시 로드한다. 마지막 명령은 로드된 규칙과 저장소가 같은지 검증한다. 기존에 다른 규칙이 있으면 임의 덮어쓰기하지 않는다.

직접 만든 `ctrlai-opa`가 이름을 차지한다면 **그 컨테이너를 이 구성으로 교체할 때만** 다음 명령 후 Compose를 실행한다.

```powershell
docker stop ctrlai-opa
docker rm ctrlai-opa
docker compose -f $opaCompose up -d
```

**Rego를 수정해도 컴퓨터를 재부팅할 필요는 없다.** OPA 컨테이너 재시작 → 규칙 검증 → Core 프로세스 재시작 순서로 반영한다. Core를 실행한 창에서 `Ctrl+C`로 종료한 뒤 7절의 Core 실행 명령을 다시 실행하고, Hermes는 새 세션으로 시험한다.

```powershell
docker compose -f $opaCompose restart opa
& $serverPython -B -X utf8 (Join-Path $projectRoot 'policy-decision\tools\load_opa_http.py') --url 'http://127.0.0.1:8181'
```

기업 정책은 DB에서 선택되어 평가 요청에 전달된다. 기업 정책 JSON 전체를 OPA 전역 데이터에 PUT하지 않는다.

## 7. 서버 창 공통 설정

새 PowerShell 창 A·B를 연다. **각 창에서 저장소 루트로 이동한 뒤** 실행한다.

```powershell
$projectRoot = (Get-Location).Path
$serverPython = Join-Path $projectRoot '.venv\Scripts\python.exe'
$profileDir = Join-Path $env:LOCALAPPDATA 'hermes-ctrlai-local'
$capDir = Join-Path $projectRoot 'profile-management\Static Capability Server'
$dbEnv = Join-Path $capDir '.env'
$publisherFile = Join-Path $profileDir 'ctrlai-local\publishers.json'
$env:PYTHONUTF8 = '1'
$localSettings = (& $serverPython -c "from dotenv import dotenv_values; import json,sys; v=dotenv_values(sys.argv[1],interpolate=False); print(json.dumps({k:x for k,x in v.items() if k.startswith('CAPABILITY_DB_') or k in ('CAPABILITY_PUSH_TOKEN','ARSF_CONTROL_AUTH_TOKEN','ARSF_RESULT_AUTH_TOKEN','PGSSLROOTCERT','ARSF_DB_SSLROOTCERT')}))" $dbEnv) | ConvertFrom-Json
foreach ($entry in $localSettings.PSObject.Properties) {
    [Environment]::SetEnvironmentVariable($entry.Name,[string]$entry.Value,'Process')
}
```

이전 테스트의 `ARSF_DATABASE_URL`·`ARSF_DB_*`가 설정된 창 대신 새 창을 사용한다. 기존 프로세스 환경변수가 파일보다 우선할 수 있다. 위 명령은 Secret을 변수로 읽으며 화면에 출력하지 않는다.

### 창 A — Capability Server

```powershell
Set-Location -LiteralPath $capDir
& $serverPython -B -X utf8 -m capability_server --host 127.0.0.1 --port 18000 `
  --identity-scoped --push-config $publisherFile
```

### 창 B — Core

```powershell
& (Join-Path $projectRoot 'scripts\start-local-guard.ps1') `
  -PythonExe $serverPython -StateBackend postgres -PolicyBackend postgres `
  -DatabaseEnvFile $dbEnv -CapabilityUrl 'http://127.0.0.1:18000' `
  -OpaUrl 'http://127.0.0.1:8181' -MultiSourceSessions on `
  -BuiltinAgentId 'hermes-local-agent'
```

기존 Core·Capability Docker가 8200·18000을 쓰면 먼저 해당 서비스만 중지한다. 대상 확인 명령:

```powershell
docker ps --format '{{.Names}} | {{.Ports}}'
# 확인한 대상 이름으로 실행:
# docker stop <Core_컨테이너명> <Capability_컨테이너명>
```

## 8. Hermes 시작·검증

2절의 PM 활성화 준비 창에서 실행한다.

```powershell
Set-Location -LiteralPath $hermesRoot
$env:HERMES_HOME = $profileDir
.\start-hermes-local.ps1 -ProfileDirectory $profileDir -PythonExe $hermesPython
```

다른 창에서 서버 상태를 확인한다.

```powershell
Invoke-RestMethod 'http://127.0.0.1:18000/readyz'
Invoke-RestMethod 'http://127.0.0.1:8200/readyz'
```

Metadata ACK·직원/기기별 Catalogue ACTIVE를 확인하고 읽기 Tool부터 시험한다. READY만으로 전체 성공을 의미하지 않으며 Profile·판정·실행 여부·결과 ACK를 함께 확인한다.

- 모델·MCP 인증과 DB 접속값은 실제 발급값이다. 생성한 연동 토큰으로 대체하지 않는다.
- `ESCALATE / user_decision_unsupported`의 MCP 승인·재개 미지원은 별도 제한이다.
- 스키마 조회·agent-loop Tool의 모든 `intake_not_sent`가 해결된 것은 아니다.
- 코드·상태 형식 변경 뒤에는 새 Hermes 세션으로 시험한다.
- 해당 기업 ID에 정책 적용 이력이 없다면 Core 정책만 적용될 수 있다. 기존 기업 정책을 시험하려면 기업 ID를 맞춘다.

## 9. 실제 값 보관

서버 `.env`와 실제 Profile은 개인 로컬 설정이다. Git에는 소스·예시·Rego·문서만 올린다. 가상환경·Outbox·실제 토큰·모델/MCP 인증정보는 올리지 않는다.

설정 생성 명령은 임시 Profile로 검증한다. 새 PC의 PM 다운로드·계정 로그인까지 대신 완료한 결과는 아니다.
