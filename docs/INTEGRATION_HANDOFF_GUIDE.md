> **2026-11-12 후속 Core 통합:** 내장 Tool 공급·다중 출처 세션·서버 영수증을 Runtime DB에 연결했습니다. 이 문서의 이전 보류 사항과 구분하며, 최신 범위·저장 형식 2·적용 조건은 [Core 통합 기록](CORE_MAIN_SYNC.md)을 확인하세요. Docker 재빌드·실제 Profile 변경은 아직 실행하지 않았습니다.

# CTRL+AI 통합 변경·실행·DB·OPA 인수인계

- 기준일: **2026-11-12**
- 작업 코드: `C:\KISIA\CTRL+AI-Github\contruler`
- 목적: 작업 브랜치에 공유할 변경 내용과 다른 개발자가 실행·수정할 때 필요한 절차 정리
- 자료: Notion Integration 하위 문서 10개, 현재 코드·마이그레이션·Docker 검증 기록, 실제 Hermes 시험 결과 대조

**main 기반 코드를 작업 폴더에 반영한 뒤 공통 식별값, 오류 처리, DB 저장, OPA HTTP, Console 정책 적용을 보완했다.** 원격 main에 직접 수정·병합·Push했다는 뜻은 아니다. 이번 문서 작성에서는 코드·DB·Git·서비스 설정을 변경하지 않았다.

## 1. 현재 어디까지 연결됐나

```text
Metadata 공급
Hermes → Metadata Module → Capability Server → RDS

실행 전 통제
Hermes → Adapter → Core Runtime API
                    ├─ Capability Server: 해당 직원·기기의 Profile 조회
                    ├─ EV: 현재 세션 상태로 평가 입력 생성
                    ├─ PD → OPA HTTP: 정책 규칙 평가 → 최종 판정 조합
                    └─ EN: Adapter에 전달할 실행 지시 생성
        ← Adapter ← ALLOW / DENY / ESCALATE / TRANSFORM 결과

실행 후 기록
Hermes 실행·차단 결과 → Adapter /result → Core 상태·이력 DB 저장
                                         ↓ 별도 변환 worker
                                   Console용 audit → Admin Console

정책 관리
Admin Console → 기업 정책 초안 DB 저장 → 명시적 적용
             → 새 PD context에서 버전 선택·정책 사본 고정 → OPA 평가
```

실제 Hermes MCP 조회의 ALLOW·EXECUTED와 정책 금지에 따른 DENY·NOT_EXECUTED를 확인했다. Docker Core에서도 RDS·Capability·OPA 연결과 실제 Hermes 호출을 확인했다. **모든 Tool·정책·승인·동시 사용자 시나리오를 완성했다는 의미는 아니다.**

## 2. main 반영 이후 진행한 작업

| 단계 | 진행 내용 | 현재 결과 |
|---|---|---|
| main 코드 반영 | 별도로 받은 main 사본의 Adapter·EV·PD·EN·Guard API·Console 반영 | 기존 Metadata·Capability 수정 유지 |
| 사용자 구분 연결 | Hermes 공통 Config 함수를 Adapter·Metadata에서 사용 | 회사·직원·기기별 공급·평가·세션 구분 |
| OPA 연결 변경 | 로컬 실행 파일 호출 외에 Docker OPA HTTP 경로 추가 | Windows OPA 실행 파일 없이 연결 가능 |
| Runtime DB화 | 세션·접수·판정·실행 결과·미완료 작업 복구 상태 저장 | 같은 코드의 프로세스 재시작 후 복원·중복 처리 |
| 초기화 오류 보완 | 최초 State 미생성과 기존 State 유실 구분 | Metadata 준비 실패가 세션 전체의 영구 오류가 되지 않도록 처리 |
| Console DB 연결 | 샘플 조회를 실제 판정·상태·정책 DB에 연결 | 초안 등록·적용·되돌리기·버전 확인 |
| Docker Core 준비 | Core와 규칙 포함 OPA를 각각 이미지화 | 이미지 빌드·격리 시험·실제 Hermes 연결 확인 |

**기존 EV의 S(t)→S(t+1) 의미나 PD의 정책 결합 규칙을 새로 정의한 것은 아니다.** 현재 `evaluation.py`, `runtime/session.py`, `runtime/state.py`, PD `adapter/config.py`, EN 본체는 별도로 보관한 로컬 main 사본과 동일했다. 수정은 주로 API 연결·소유 범위·저장·복구·전송 계층에 있다. 이 대조는 로컬 main 사본 기준이며 원격 main의 최신 상태를 대신 보장하지 않는다.

Notion의 초기 문서에는 “Runtime은 메모리”, “Console 정책 적용 미구현”, “실제 OPA 미검증” 등이 남아 있다. 해당 시점의 기록이며 아래 최신 구현과 구분한다. [초기 통합 기록](https://app.notion.com/p/acf28143a126826688fa81e971cdee6a), [초기 PD·OPA 설계](https://app.notion.com/p/98c28143a12683c4b36001941e661680)

## 3. 공통 식별값과 Hermes 변경

현재 Hermes 소스는 저장소 안의 `Hermes_0.22.2/hermes-agent`다. 과거 문서의 저장소 밖 Hermes 경로와 구분한다. **소스 폴더와 실제 사용자 Profile 폴더도 서로 다르다.**

- 소스: `<repo>/Hermes_0.22.2/hermes-agent`
- 현재 실제 Profile: `C:\Users\ehguq\AppData\Local\hermes`
- Config: 위 Profile의 `config.yaml`

```yaml
ctrlai:
  identity:
    company_id: company-01
    user_id: emp-001
    device_id: hermes-install-001
```

`ctrlai_identity.load_ctrlai_identity()`가 현재 Profile에서 읽는다. device_id는 IP가 아니라 Hermes 설치·Profile 구분값이다. Config 값 자체가 인증된 신원·권한을 증명하지는 않는다.

| 구간 | 전달·구분 방식 |
|---|---|
| Metadata Module | 같은 세 식별값으로 Tool 출처·공급 연결 구분 |
| Adapter → Core | `context.identity`에 포함 |
| Core → Capability | ACTIVE·Catalogue 조회에 세 식별값 포함, 응답 소유자 검증 |
| Core → PD | D1의 `policy_evaluation_input.identity` 유지 |
| State·이력 | identity + session_id로 분리. 요청 중복은 call_id/evaluation_id까지 연결 |
| EN·실행 결과 | 원래 evaluation_id·session_id·call_id로 연결. 응답 형식에 임의 필드를 추가하지 않음 |
| Console | 서버가 지정한 company_id 범위로 조회하고 직원·기기별 세션 구분 |

Metadata의 publisher_id·publisher_epoch·event_id는 공급을 추적하는 값이며 직원·실행 세션 ID 대신 사용하지 않는다.

Hermes 소스에는 내장 Tool 등록·MCP 연결/재연결·목록 변경·실패·종료 시 Metadata Module에 전달하는 수정이 있다. **Metadata 연동은 이 수정된 Hermes가 필요하고, Adapter 자체는 Hermes 플러그인으로 설치한다.** 둘을 모두 “플러그인만 설치하면 됨”으로 설명하지 않는다.

## 4. main 기반 Runtime의 오류 처리 보완

핵심 문제는 **세션 접수 행은 있지만 Metadata 준비 실패로 첫 State가 아직 만들어지지 않은 경우**를, 사용하던 State가 유실된 경우와 혼동한 것이다. 호출 순번이 1인데 2를 요청해서 생긴 문제가 아니다.

| 상황 | 현재 처리 |
|---|---|
| 최초 상태 미생성 | INITIALIZING 유지. 실패한 요청은 보존하고, 조건이 맞는 다음 새 호출에서 최초 상태 생성 가능 |
| State 생성 완료 | State·pending·PEI·ACTIVE 전환을 한 트랜잭션으로 확정 |
| ACTIVE인데 State 없음 | SESSION_STATE_MISSING 등으로 차단. 빈 S(0)으로 초기화하지 않음 |
| 초기 상태와 기존 이력이 모순됨 | SESSION_STATE_INCONSISTENT. 정상 초기화로 덮지 않음 |
| 기존 epoch인데 DB에 세션 없음 | 실패 기록·CLOSED 표식 보존. 새 세션으로 재연결하지 않음 |
| DB 연결·저장 실패 | STATE_STORE_UNAVAILABLE. 빈 이력·샘플·ALLOW로 대체하지 않음 |
| 코드·snapshot 계약 불일치 | STATE_SNAPSHOT_UNSUPPORTED 등 복원 오류. 임의 버전 변경 금지 |
| 같은 요청·결과 재전송 | 기존 evaluation·ACK 재사용. 중복 상태 갱신 방지 |
| 같은 호출 ID인데 본문이 다름 | 지문 비교로 충돌 거부 |
| Profile 공급 중 control 조회 | 즉시 PENDING 반환. 긴 공급 작업의 잠금 대기로 Adapter 통신 기한을 소모하지 않도록 보완 |

Metadata 준비 대기는 **HTTP 428 + METADATA_REQUIRED + METADATA_NOT_AVAILABLE**인 명확한 준비 부족만 대상으로 한다. 기본은 최대 15초·1초 간격·16회이며 마감·재시도 상태는 DB에 보존한다. 다른 worker가 이어받아도 기한을 새로 늘리지 않는다. 철회·소유자 불일치·잘못된 Profile을 무조건 재시도하지 않는다.

`generation/state_epoch`는 세션 연결값, `state_version`은 DB 갱신 충돌 검사, trajectory index는 호출 시도 순서다. S(t)는 프롬프트 번호가 아니라 **세션에서 호출·실행 결과를 반영한 상태**다. 차단된 호출도 시도 이력에 남으므로 순번은 증가할 수 있지만 실행 사실로 반영하지 않는다.

Adapter가 이미 연속성 상실로 확정한 세션이나 코드 계약이 다른 snapshot을 자동 해제하지 않는다. 코드 변경 후 처음 확인할 때는 실제 session_id가 바뀐 새 Hermes 세션을 사용한다. [초기 오류 설계](https://app.notion.com/p/7f128143a12683dba66081163d4433de), [구현·검증 기록](RUNTIME_SESSION_LIFECYCLE.md)

## 5. 무엇을 DB로 옮겼나

**“모든 메모리·모든 JSON을 DB로 옮김”이 아니라, 다음 요청·재시작에서도 유지해야 하는 상태의 원본을 외부화했다.**

| DB 영역 | 저장하는 원본 |
|---|---|
| public | Capability Profile, Metadata Snapshot·Catalogue, 직원·기기별 공급 연결, Push 상태·ACK |
| ctrlai_runtime | 세션 State·epoch·버전, 접수 요청/지문, 평가 근거, Catalogue pin, 결과 ACK, 호출 이력, PD·EN 결과, 정책 사본·이전 Decision 이력 |
| audit | Console용 판정·실행 상태 요약과 반영 대기 조회 |
| policy | 회사별 불변 Enterprise 버전과 적용·되돌리기 기록 |

DB 트랜잭션·세션 잠금·버전 비교로 같은 세션 갱신을 조정한다. 실행 결과 정산과 State·호출 이력·ACK는 함께 커밋하며, PD 결과 저장 후 중단되면 저장한 결과를 재사용한다. 진행 중 공급 작업은 DB의 미완료 평가를 바탕으로 복구한다.

메모리에 남는 것은 요청 처리용 작업 복사본·재생성 가능한 캐시·코드 로더·자원 제한 등이다. Rego·Core 기본 설정은 코드/이미지에 있고, Secret은 실행 환경에서 주입한다. 사용자 PC Metadata Module의 outbox도 로컬 영속화 역할을 유지한다.

### 필요한 migration

1. Capability 기본 테이블 → 003 → 004 → 005 → 006.
2. Runtime 001 → 002.
3. Console 001. Runtime을 참조하므로 Runtime 이후 적용.

현재 `staticcapability` DB는 적용 완료다. **이미지를 시작할 때 migration을 다시 돌리지 않는다.** 새 DB의 기본 Profile 생성 SQL은 현재 저장소 밖 `C:\KISIA\AWS-CTRLAI\platform-infra\db-bootstrap`에 있으므로 새 환경 공유 시 별도로 확보해야 한다. 번호가 같은 Runtime 001과 Console 001은 다른 migration이다.

상세 순서·읽기 전용 점검·데이터 이전과 DDL의 차이는 [DB 마이그레이션 통합 안내](DB_MIGRATION_GUIDE.md) 참고. DB 초기화·백업 복원·정책 데이터 등록을 같은 작업으로 취급하지 않는다.

## 6. OPA는 무엇을 받아서 평가하나

| 항목 | 원본 | 변경 방식 |
|---|---|---|
| OPA 엔진 | 공식 openpolicyagent/opa 이미지 | 검증한 버전/digest 선택 |
| 검사 규칙 | `policy-decision/policy/**/*.rego` | 코드 수정·검증·배포 |
| 공통 기본값·하한 | `policy-decision/data/core-0.1.0.json` | Core 설정 변경·검증·배포 |
| 회사별 허용/금지·도메인·한도 | `policy.enterprise_versions` | Console에서 새 JSON 초안 등록·적용 |

**공식 OPA 이미지만 실행하면 CTRL+AI 규칙이 자동으로 들어가는 것은 아니다.** 프로젝트 Rego를 마운트·로드하거나, Rego를 포함한 전용 이미지를 사용한다. 예시 JSON 폴더 전체를 OPA에 넣지 않는다.

원래 PD의 `opa eval` CLI 경로를 보존하면서, `DECISION_OPA_URL`이 있으면 HTTP를 사용하는 경로를 추가했다. HTTP 실패·시간 초과·잘못된 응답은 평가 불가이며 허용 결과를 만들어내지 않는다.

```text
새 평가의 첫 PD context 생성
 → company_id로 DB의 적용 버전 조회
 → 기존 PD 검증·Core 결합 규칙 적용
 → 정책 사본·apply ID·판정 context를 Runtime에 저장
 → 평가 입력 + 결합 정책을 OPA HTTP 요청에 함께 전달
 → Rego 결과 → PD Resolver → 최종 판정 → EN
```

HTTP는 `/v1/query`에서 `with data.policy as input.policy`로 **그 요청에만** 설정을 제공한다. OPA가 RDS를 직접 읽거나, 회사별 설정을 공용 data.policy에 계속 덮어쓰는 방식이 아니다. PD의 임시 정책 파일은 DB에 저장된 사본에서 재생성할 수 있는 작업 파일이다.

재시도는 이미 고정한 정책을 사용한다. Console에서 정책을 바꿔도 과거 판정을 새 정책으로 다시 계산하지 않는다. [초기 OPA HTTP 안내](https://app.notion.com/p/31928143a1268229902d8128821f8b7b), 현재 구현: `opa_http.py`, `opa_client.py`, Runtime `postgres_policy.py`·`postgres_decisions.py`.

## 7. 원본 코드로 실행하기 — OPA만 Docker 사용

새 개발 환경 기준이다. 현재 PC의 Docker Core와 동시에 같은 8200 포트로 실행하지 않는다. 이 절차는 Git 작업·migration을 자동 수행하는 명령이 아니다.

### 7-1. Python·Profile 준비

```powershell
$repo = 'C:\KISIA\CTRL+AI-Github\contruler'  # 다른 clone 경로면 변경
Set-Location -LiteralPath $repo
py -3.13 -m venv .venv
$python = Join-Path $repo '.venv\Scripts\python.exe'
& $python -m pip install -r .\execution-evaluation\requirements.txt `
    -r .\policy-decision\requirements.txt -r .\admin-console\requirements.txt
```

기존 환경이 있으면 다시 만들 필요 없이 해당 Python을 지정한다. Hermes의 PM 런타임은 Core용 venv와 별도로 유지한다.

실제 Profile에서 다음을 준비한다.

- ctrlai.identity의 회사·직원·기기 ID.
- Adapter 플러그인 설치 및 guard_control 활성화, `ctrlai_use_profile_identity: true`.
- `ctrlai_arsf_url: http://127.0.0.1:8200`.
- Adapter control·result 토큰과 Core의 `ARSF_CONTROL_AUTH_TOKEN`·`ARSF_RESULT_AUTH_TOKEN` 일치. 두 토큰은 서로 달라야 함.
- Metadata Module 경로·Capability 주소·Push 토큰·발행자 설정 유지. MCP 출처는 자동 등록 방식 사용.

플러그인 소스는 `adapter/hermes_plugin/ctrlai_adapter`, 실제 설치 위치는 `<Profile>/plugins/ctrlai_adapter`다. 소스를 수정했으면 설치 사본도 갱신하고 Hermes를 재시작한다. 모델·MCP·Metadata 설정을 통째로 덮지 않는다. 실제 Config·토큰·프로필 파일은 Git에 올리지 않는다.

### 7-2. OPA 이미지 받기·규칙 준비

이번 검증에 사용한 엔진은 **OPA 1.22.3**이다. 과거 명령의 1.2.0 다운로드와 현재 실제 사용 버전을 혼동하지 않는다. 재현 시 latest 대신 아래 확인한 digest를 사용한다.

```powershell
$env:OPA_IMAGE = 'openpolicyagent/opa@sha256:c1632ced2b6726a257a075523ce4d86258b721b5512e05ee3344ae26148e9031'
docker pull $env:OPA_IMAGE

Set-Location -LiteralPath "$repo\policy-decision\docker\opa"
docker compose up -d
Invoke-RestMethod 'http://127.0.0.1:8181/health'
```

이 Compose는 저장소의 `policy-decision/policy`를 `/policies`에 읽기 전용 마운트하여 시작할 때 Rego를 읽는다. 새 환경용 명령이며, 이미 ctrlai-opa 또는 8181 서비스가 있으면 먼저 기존 서비스를 확인해 재사용·전환한다. 실행 중인 다른 컨테이너를 이름만 보고 무조건 삭제하지 않는다.

API로 띄운 빈 OPA를 초기화하거나 기존 규칙이 같은지 검증하려면:

```powershell
Set-Location -LiteralPath "$repo\policy-decision"
& $python -B -X utf8 .\tools\load_opa_http.py --url http://127.0.0.1:8181
```

빈 서버에는 규칙을 올리고, 같은 규칙이면 검증만 한다. 다른 규칙은 덮어쓰지 않고 거부한다. API 업로드만 한 규칙은 OPA 재시작 시 유지된다고 가정하지 않는다. 위의 마운트 방식이나 규칙 포함 이미지를 사용한다. `/health` 성공만으로 프로젝트 규칙 준비까지 확인한 것은 아니며 Core의 준비 상태도 확인한다.

### 7-3. 로컬 Core 시작

Capability 서버, DB schema, Secret 연결 파일을 먼저 준비한다. 아래 파일 경로는 로컬에서 준비한 실제 경로로 바꾼다. 환경변수의 기존 DB URL이 다른 DB를 가리키지 않는지 확인한다.

```powershell
$dbEnv = 'C:\local-secrets\ctrlai-db.env'
Set-Location -LiteralPath $repo
# ARSF_CONTROL_AUTH_TOKEN·ARSF_RESULT_AUTH_TOKEN은 앞서 실제 Adapter 값과 맞춰 주입.
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-local-guard.ps1 `
    -PythonExe $python -StateBackend postgres -PolicyBackend postgres `
    -DatabaseEnvFile $dbEnv -OpaUrl 'http://127.0.0.1:8181'
```

다른 창에서 `Invoke-RestMethod 'http://127.0.0.1:8200/readyz'`로 READY·postgres·Runtime schema version 2 확인. 코드만 받은 것으로 실제 RDS 접속 권한·Secret까지 제공되는 것은 아니다.

### 7-4. Console·worker·Hermes

Console의 `CONSOLE_EMAIL`, `CONSOLE_PASSWORD_HASH`, `CONSOLE_SECRET`은 [Console 안내](../admin-console/README.md)에 따라 따로 주입한다. 비밀번호·서명 키를 예시 문구로 사용하지 않는다.

```powershell
Set-Location -LiteralPath $repo
# 창 1: Console
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-local-console.ps1 `
    -PythonExe $python -DatabaseEnvFile $dbEnv -CompanyId company-01 -EnablePolicyApply

# 창 2: 실행 기록 → Console 요약 반영. 위와 같은 $repo/$python/$dbEnv 준비 후 실행.
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-local-console.ps1 `
    -PythonExe $python -DatabaseEnvFile $dbEnv -CompanyId company-01 -Project
```

수정된 Hermes를 별도 창에서 시작한다. 실제 Profile의 의존성·모델·MCP 접속 설정은 기존 [Hermes 안내](../Hermes_0.22.2/README.md)를 따른다.

```powershell
Set-Location -LiteralPath "$repo\Hermes_0.22.2\hermes-agent"
powershell -NoProfile -ExecutionPolicy Bypass -File .\start-hermes-local.ps1 `
    -ProfileDirectory "$env:LOCALAPPDATA\hermes"
```

새 세션 → Metadata ACK·ACTIVE → Tool 호출 → Decisions에서 판정·정책 버전 → Runtime에서 실행 여부 순으로 확인한다. 접수 202나 control 조회 200만으로 실행 성공이라 판단하지 않는다.

## 8. Core까지 Docker로 실행하기

현재 별도로 준비한 폴더:

```text
C:\KISIA\CTRL+AI-Github\Docker\Static Capability Server
C:\KISIA\CTRL+AI-Github\Docker\Core
```

Core Compose는 `ctrl-ai-core:local`과 `ctrl-ai-core-opa:local`을 실행한다. 후자는 공식 OPA를 기반으로 현재 Rego를 COPY한 이미지다. 이 이미지들은 로컬 Docker Desktop에 만들었으며 공용 registry/ECR에 Push한 것은 아니다.

```powershell
Set-Location -LiteralPath 'C:\KISIA\CTRL+AI-Github\Docker\Core'
# 기존 8200 로컬 Core를 먼저 종료한 경우. 같은 포트를 중복 사용하지 않음.
$env:CORE_HOST_PORT = '8200'
docker compose up -d
docker compose ps
```

포트 변수를 생략하면 기본 18200이며 Hermes Adapter 포트도 맞춰야 한다. Core 내부는 `DECISION_OPA_URL=http://opa:8181`, Capability는 Docker Desktop의 `host.docker.internal:18000`을 사용한다. OPA 컨테이너의 127.0.0.1은 호스트 PC가 아니므로 로컬 Core 설정을 그대로 복사하지 않는다.

이번 실제 이미지 시험에서는 Core·OPA·Capability가 Docker, Console·worker와 Hermes는 PC에서 실행됐다. 예전 별도 OPA 8181이 남아 있어도 Docker Core는 자체 OPA를 사용한다.

**중요: 위 Docker 폴더는 contruler Git 저장소 밖이다.** contruler 브랜치만 올리면 Docker/Core 빌드 파일·로컬 이미지가 함께 공유되지 않는다. 팀에 Docker 방식까지 공유하려면 이 폴더를 별도 배포 자료로 제공하거나 저장소 안에 포함할 위치를 정해야 한다. 이번 문서 작성에서 폴더를 이동하지 않았다. 원본 코드 실행은 위 7절로 가능하며 DB·Profile·Secret 준비는 필요하다.

## 9. 정책·OPA를 수정할 때

### A. 회사의 금지 도구·도메인·한도 변경

1. 현재 적용한 **전체 Enterprise JSON**을 복사한다. 필요한 한 설정만 담은 파일로 바꿔 다른 회사 설정을 누락하지 않는다.
2. 값 수정 → Console 새 초안 업로드 → PD 검증 → 새 ent-N 버전 생성.
3. 변경 내용을 확인하고 적용 이유와 함께 명시적으로 적용.
4. 다음 **최초 PD context 생성**부터 새 버전 선택. 과거 평가·재시도는 원래 사본 유지.
5. 확인 후 이전 버전으로 되돌리려면 그 버전을 다시 적용. 적용 이력을 삭제하지 않는다.

예: 현재 전체 설정의 tool_policy.value.deny에 추가하는 값:

```json
"deny": ["shell_server/*", "notion/notion-get-self"]
```

실제 MCP·Tool 이름과 일치해야 한다. DB에서 확인한 이름은 `notion/notion-get-self`이며 모델 화면의 underscore 표기와 구분한다. Console이 ent-N 이름을 부여한다.

**이 변경에는 OPA 규칙·이미지 재빌드나 Core 재시작이 필요 없다.** 현재 정책 DB 연결이 준비된 경우에 해당하며, 단순 JSON 파일 저장이나 초안 등록만으로 적용되는 것은 아니다.

### B. Rego 규칙 자체 변경

`policy-decision/policy`의 규칙을 수정하고 관련 PD 시험·규칙 선택 검사를 수행한다. API loader는 다른 규칙을 덮어쓰는 배포 도구가 아니다.

- **로컬 Core + 마운트 OPA:** 진행 중 호출을 정리하고 Core 종료 → 규칙 수정·검증 → OPA Compose의 `docker compose restart opa` → Core를 다시 시작해 규칙 원본 일치·READY 확인 → 새 Hermes 세션 시험.
- 현재 Compose는 `--watch`를 사용하지 않는다. 파일 수정만으로 OPA 규칙이 갱신됐다고 가정하지 않는다.
- **Docker Core + 규칙 포함 OPA:** 원본 수정·검증 → Docker/Core에서 `prepare_source.py`로 사본 갱신 → Core·OPA 둘 다 재빌드 → 서비스 교체.

```powershell
# Docker/Core 배포 자료가 있는 환경에서만 사용. $python은 준비 도구 실행 환경.
Set-Location -LiteralPath 'C:\KISIA\CTRL+AI-Github\Docker\Core'
& $python -B -X utf8 .\prepare_source.py --repo $repo
docker compose build
docker compose up -d
```

Rego는 OPA 이미지에도 있고 PD의 규칙 일치 검사·build ID에도 사용되므로 OPA만 바꾸고 Core 사본을 남기지 않는다. 코드가 달라진 snapshot은 호환 검사를 거치며, 버전 값을 강제로 맞추거나 DB를 초기화하지 않는다.

### C. Core 기본 설정 또는 OPA 엔진 버전 변경

`core-0.1.0.json` 변경은 회사 정책 초안 변경과 다르다. 기본 하한·스키마·Core 버전·기존 Enterprise 호환성을 검증하고 Core를 재배포한다. OPA 엔진을 바꾸면 선택한 이미지 버전/digest로 규칙·HTTP·PD·EN 회귀 시험 후 적용한다. 현재 동작한 최신 태그가 향후에도 같은 버전일 것이라고 가정하지 않는다.

## 10. 실제로 확인한 결과와 남은 부분

| 검증 | 확인 범위 |
|---|---|
| 실제 Hermes 조회 | ALLOW → 실제 Tool 실행 → EXECUTED → State 갱신 |
| Notion 금지 정책 | ent-3, AUTH-HB-010 / TOOL_DENYLISTED → DENY·NOT_EXECUTED |
| Docker Core 실제 5건 | 모두 core-0.1.0+ent-3 사용. 허용·실행 3건, 금지 1건, ESCALATE·미실행 1건. Console 5건 반영 |
| Docker 격리 시험 | RDS·Capability·OPA 연결, ALLOW/DENY, 중복 접수·결과 ACK, 재시작 후 State 복원, 정책 변경 후 기존 판정 보존 |
| Console DB 구현 당시 | 실제 PostgreSQL·OPA HTTP 포함 291개 통과 기록 |
| Console 후속 UI 보완 | 293개 통과·5개 조건부 건너뜀. 위 시험과 실행 조건이 달라 숫자를 합산하지 않음 |

현재 DB의 ent-1은 sample, ent-2는 demo-1, **ent-3는 notion-get-self 차단 시험 정책**이다. 최종 확인 시 ent-3가 적용돼 있었으며 원래 동작으로 복원하려면 ent-2를 다시 적용한다. 새 고객의 기본 운영 정책으로 시험 값을 그대로 쓰지 않는다.

남은 부분:

- `tool_describe`의 intake_not_sent: Core 정책 DENY가 아닌 별도 내부 스키마 조회 경로의 접수 전 차단. 원인·연동 보완 필요.
- MCP ESCALATE: 실제 검색 호출에서 TRJ-080 / DESTINATION_UNOBSERVED로 승인 요청 발생. 현재 해당 Adapter 경로는 user_decision_unsupported로 실행 중단. 정상 검색의 평가 근거와 MCP 승인 UI·응답 흐름 추가 검토 필요.
- TRANSFORM과 built-in 통제까지 전체 경로를 완료한 것은 아님. 기본 catalogue-1.1 Core 공급 경로는 built_in을 UNSUPPORTED_TOOL_ORIGIN으로 거부함. 내장 Tool Metadata 공급과 내장 Tool 실행 통제는 별개.
- Console은 기업 범위·직원/기기별 데이터 구분을 구현했지만 로그인은 임시 관리자 1개. 일부 근거는 PARTIAL·미수집.
- 대용량 SQL 집계·DB 역할 계정 분리·보관 정책·응답 지연 최적화·운영 부하/장애 시험은 후속 범위.
- AWS·Terraform·ECR 배포 완료를 의미하지 않음. Docker에서 동작한 것과 AWS 운영 검증은 구분.

## 11. 브랜치 공유 전 확인

- 수정 소스뿐 아니라 Runtime·Console SQL, 테스트, 실행 스크립트, 이 문서를 함께 공유.
- 실제 `.env`, `docker.runtime.env`, 사용자 config.yaml·토큰, Metadata outbox·개인 실행 데이터·venv·캐시는 제외. 예시 JSON·Rego·스키마·공개 RDS CA는 일괄 제외하지 않음.
- Hermes 내부 `.git`이 별도 저장소로 남아 있으면 코드 대신 Git 링크만 등록될 수 있으므로 확인. Git 이력 삭제 명령을 무작정 실행하지 않음.
- Docker/Core·Capability 이미지 폴더와 새 DB용 기본 생성 SQL은 저장소 밖이므로 별도 전달 여부 확인.
- 사용자별 경로·Secret을 새 개발자가 준비해야 함을 명시. Codex 작업 폴더의 개인 venv·백그라운드 보조 스크립트를 필수 배포물로 가정하지 않음.
- 원격 main 반영·브랜치 커밋·Push는 별도 작업. 이번 문서는 Git 작업 완료 기록이 아님.

## 12. 참고 자료

- [Notion Integration 모음](https://app.notion.com/p/41428143a12680eabbb4ea6fa987e8e0)
- [설치 및 실행 안내 — 초기 상태](https://app.notion.com/p/41428143a12680f48d82fb643751ac34)
- [초기 검증 결과와 남은 사항](https://app.notion.com/p/acf28143a126826688fa81e971cdee6a)
- [최초 로컬 전체 연동 시험](https://app.notion.com/p/f9a28143a126839ab6960102aa5ddf32)
- [Core 상태 전수조사·DB 이관 설계](https://app.notion.com/p/34d28143a1268325a9dc817c9cd366f3)
- [초기 Console·PD·OPA 설계](https://app.notion.com/p/98c28143a12683c4b36001941e661680)
- [OPA Docker·HTTP 안내 — 초기 상태](https://app.notion.com/p/31928143a1268229902d8128821f8b7b)
- [Runtime 초기화·연속성 오류 방안](https://app.notion.com/p/7f128143a12683dba66081163d4433de)
- [Console DB 구성안](https://app.notion.com/p/a8228143a12683d18ee8814f2dd70dea)
- [Console DB 초기 적용 결과](https://app.notion.com/p/c9c28143a12683c0921101b0a2062f8a)
- [Console DB 초기 테스트 기록](https://app.notion.com/p/d9028143a12683c2a50601e807f84cd1)
- 최신 세부 실행·구현 근거: [Runtime](RUNTIME_POSTGRES_MIGRATION.md), [오류 처리](RUNTIME_SESSION_LIFECYCLE.md), [DB migration](DB_MIGRATION_GUIDE.md), [Console](../admin-console/docs/POSTGRES.md), [OPA](../policy-decision/docker/opa/README.md).

Notion 자료는 진행 중 여러 시점의 기록이다. 경로 이동·DB 구현·정책 적용·Docker 실제 시험 등 이후 변경은 현재 코드와 후속 검증 결과를 우선해 종합했다. 원문 Notion 페이지는 이번 작업에서 수정하지 않았다.
