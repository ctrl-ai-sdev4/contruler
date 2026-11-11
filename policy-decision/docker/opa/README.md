# 별도 OPA 컨테이너로 PD 연결

작성일: 2026-11-11

## 현재 연결 상태

- 실행 중인 `ctrlai-opa`의 `http://127.0.0.1:8181`에 프로젝트 Rego 모듈 29개 로드·원본 일치 확인 완료.
- PD는 `DECISION_OPA_URL`이 설정되면 OPA HTTP API를 사용한다. 미설정이면 기존 CLI 방식 유지.
- 실제 OPA 평가, PD→EN, Core의 PD 로더→OPA→EN 연결 검증 완료.
- 설정이 다른 동시 요청 24건의 분리 확인. OPA의 공용 `data.policy`는 변경하지 않음.
- 실제 Hermes·MCP·Capability·RDS까지 연결한 업무 실행 시험은 아직 별도 단계.

## 1. 지금 켜 둔 OPA 사용

현재 컨테이너에는 API로 규칙을 올렸다. **컨테이너/OPA 프로세스가 재시작되면 다시 로드해야 한다.** 아래 명령은 비어 있는 서버를 초기화하거나, 이미 같은 규칙이 있는지 확인한다. 다른 규칙이 있으면 덮어쓰지 않고 거부한다.

```powershell
Set-Location -LiteralPath 'C:\KISIA\CTRL+AI-Github\contruler\policy-decision'
python -B .\tools\load_opa_http.py --url http://127.0.0.1:8181
```

Python은 프로젝트에서 준비한 Python 환경을 사용한다. 아래처럼 나오면 준비된 상태다.

```text
Matching rules already loaded; no changes made.
```

`/health`만 성공하는 것과 프로젝트 규칙이 준비된 것은 다르다. PD의 준비 상태 확인은 규칙 원본 일치와 설정 점검도 수행한다.

## 2. 재시작 시 자동으로 규칙을 읽는 Compose 구성

`compose.yaml`은 저장소의 `policy-decision/policy`를 `/policies`에 읽기 전용으로 연결한다. OPA 시작 시 29개 Rego 모듈을 읽는다. JSON 예시 폴더 전체를 마운트하지 않는다.

기존 수동 실행 컨테이너와 이름·포트가 같으므로 전환할 때만 기존 컨테이너를 교체한다. 아래 명령은 **현재 OPA 컨테이너만 교체**한다. Capability 컨테이너·RDS에는 영향이 없다. API로 올렸던 규칙은 연결된 소스 폴더에서 다시 읽는다.

```powershell
docker stop ctrlai-opa
docker rm ctrlai-opa

Set-Location -LiteralPath 'C:\KISIA\CTRL+AI-Github\contruler\policy-decision\docker\opa'
docker compose up -d
docker compose ps
Invoke-RestMethod 'http://127.0.0.1:8181/health'
```

Compose 파일은 준비했지만 이번 도구 환경에서는 Docker 엔진 파이프 접근 권한이 없어 컨테이너 교체를 실행하지 않았다. 현재 OPA는 기존 컨테이너를 계속 사용한다.

현재 사용 중인 공식 `latest` 이미지를 기본값으로 둔다. 필요 시 `OPA_IMAGE` 환경변수로 다른 태그를 지정할 수 있다. Windows Docker Desktop은 Linux 컨테이너 모드를 사용한다.

## 3. PD·Core 실행 설정

PD 단독 실행 또는 Core에서 PD를 불러올 때:

```powershell
$env:DECISION_OPA_URL = 'http://127.0.0.1:8181'
```

`scripts/start-local-guard.ps1`은 기본으로 이 HTTP 주소를 사용한다. 이제 `-OpaExe`는 필요 없다. 기존 CLI로 실행하려면 `-OpaExe`를 명시한다.

```powershell
Set-Location -LiteralPath 'C:\KISIA\CTRL+AI-Github\contruler'
# 아래 두 값은 Hermes Adapter Config에 설정한 실제 값과 같아야 한다.
$env:ARSF_CONTROL_AUTH_TOKEN = '실제 Control 토큰'
$env:ARSF_RESULT_AUTH_TOKEN = '실제 Result 토큰'

powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-local-guard.ps1 `
  -PythonExe '준비한 Core Python 환경의 python.exe 절대 경로' `
  -OpaUrl 'http://127.0.0.1:8181' `
  -CheckOnly
```

`control.decision_source.status`가 `READY`, `checks.opa`가 `OK`인지 확인한다. 실제 서버를 켤 때는 `-CheckOnly`를 제거한다. 기본 Capability 주소는 기존 Docker의 `http://127.0.0.1:18000`, Core 포트는 `8200`이다.

사용할 기업 설정이 있으면 Core를 켜기 전에 파일을 지정한다. 지정하지 않으면 공통 기본 설정만 사용한다. 시연 설정은 실제 운영 회사 정책을 뜻하지 않는다.

```powershell
$env:DECISION_ENTERPRISE_PATH = 'C:\KISIA\CTRL+AI-Github\contruler\policy-decision\data\enterprise.demo-1.json'
```

## 4. 정책 설정 전달 방식

```text
시작 시: PD가 기본 JSON + 선택한 기업 JSON을 기존 방식으로 검증·결합
평가 시: PD → HTTP 요청(평가 정보 + 결합된 설정) → OPA → 규칙 평가 결과
마지막: PD Resolver → 최종 Decision → EN
```

OPA에는 Rego 코드를 올리고, 회사별 설정은 요청마다 `with data.policy as ...`로 해당 평가에만 제공한다. 매 요청마다 OPA의 공용 정책 설정을 덮어쓰지 않는다. HTTP 실패·시간 초과·규칙 누락·정의되지 않은 결과는 평가 불가로 처리하며 실행 허가를 만들어내지 않는다.

현재 PD 서비스는 시작 때 지정한 기업 설정을 유지한다. 설정 파일을 수정한 것만으로 실행 중 서비스가 자동 갱신되지는 않는다. DB에서 회사별 정책 선택, Console의 적용 요청, PD 설정 갱신은 아직 후속 작업이다. 이번 동시성 검증은 HTTP 전송에서 설정이 섞이지 않는다는 검증이며 전체 다중 기업 정책 관리 완료를 뜻하지 않는다.

## 5. 구현 위치와 검증

| 위치 | 역할 |
| --- | --- |
| `policy-decision/opa_http.py` | HTTP 요청·오류 처리, 요청별 정책 설정, 규칙 일치 확인 |
| `policy-decision/opa_client.py` | 기존 CLI와 HTTP 호출 선택 |
| `policy-decision/service.py` | HTTP 설정·준비 상태·평가 경로 연결 |
| `execution-evaluation/core/runtime_api/pd_inprocess.py` | 새 HTTP 모듈을 Core의 PD 로더에서 허용 |
| `policy-decision/tools/load_opa_http.py` | 빈 로컬 OPA에 규칙 초기 로드 |
| `scripts/start-local-guard.ps1` | HTTP OPA를 사용하는 로컬 Core 실행 |

검증 명령 예시:

```powershell
$env:CTRLAI_TEST_OPA_URL = 'http://127.0.0.1:8181'
python -B -m pytest -q tests/test_opa_http.py
```

실제 업무 Tool 실행·메일 전송·RDS 변경 없이 합성 평가 입력으로 시험했다. Admin Console 코드, Git 기록, Capability 이미지·컨테이너는 변경하지 않았다.

기준: [OPA 공식 REST API](https://www.openpolicyagent.org/docs/rest-api), [OPA 공식 Docker 안내](https://www.openpolicyagent.org/docs/deploy/docker).
