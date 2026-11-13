# Admin Console PostgreSQL 연동

작성일: 2026-11-11. 기존 JSON 시연 모드와 실제 PostgreSQL 모드를 명시적으로 구분한다.

## 1. 이번 구현 범위

- 기존 `staticcapability` DB의 Capability·Runtime 데이터 유지.
- Console Migration 001: `audit.decisions`, `audit.runtime_status`, `audit.projection_backlog` view, `policy.enterprise_versions`, `policy.policy_applies` 추가.
- 별도 worker가 저장된 Runtime을 기존 DTO decoder로 읽어 판정·상태 요약 생성. OPA 재평가 없이 기존 기록 보충.
- Console 목록·상세·CSV·세션 JSON·보고서·정책 초안의 PostgreSQL 연결.
- 서버에 지정한 company_id로 모든 조회·정책 변경 제한. 세션은 회사·직원·기기·세션 ID를 함께 묶음.
- 정책 초안 등록, 명시적 적용, 과거 버전 재적용을 통한 되돌리기. CSRF·회사 단위 DB 잠금·expected_apply_id 충돌 검사.
- Guard의 최초 PD context에서 회사 정책을 선택하고 정책 사본·버전·apply ID를 기존 Runtime에 고정. 기존 평가 재시도는 고정한 버전 유지.
- DB 모드의 장애는 503 표시. fixture로 바꾸거나 없는 정책을 조용히 Core-only로 바꾸지 않음.

현재 로컬 RDS에는 migration을 적용했고 기존 평가 5건 중 확정 판정 3건을 최초 반영했다. 해당 시점의 판정은 모두 ALLOW였으나 실행 여부는 별도다. 시연용 정책 버전·적용 기록은 가져오지 않았으며 실제 기업 정책은 아직 등록·적용하지 않았다.

## 2. 저장 구조

| 영역 | 저장하는 값 | 변경 기준 |
|---|---|---|
| 기존 ctrlai_runtime | State, 평가, 결과 ACK, PD·EN, 정책 사본 | 기존 저장·잠금 계약 유지 |
| audit.decisions | 소유자·실행 ID, 실제 판정 시각, 판정·규칙·정책 버전, 제한된 summary JSONB | evaluation_id UNIQUE, 확정 후 수정·삭제 금지 |
| audit.runtime_status | 평가 진행·실패 코드, 결과 보고 여부, EXECUTED/NOT_EXECUTED/EXECUTION_UNKNOWN | 평가별 갱신 가능한 별도 요약 |
| audit.projection_backlog | 회사별 아직 반영되지 않은 평가 수 | Runtime과 projection을 연결하는 안전한 집계 view |
| policy.enterprise_versions | 회사별 버전 번호, 검증한 Enterprise JSONB, 해시, Core 버전, 등록자·메모 | 불변 버전 |
| policy.policy_applies | 같은 회사의 적용 대상 버전, 시각·관리자·이유 | 적용·되돌리기마다 새 행 |

설계 문서의 `runtime_status`는 읽기 전용 조회 계층이었다. 구현에서는 태그형 DTO를 화면에서 해석하지 않도록 **worker가 만드는 제한된 상태 요약 테이블**로 구성했다. Console은 이 테이블과 backlog view만 읽고 Runtime 원문을 읽지 않는다.

판정에 없는 민감도·목적지 분류를 임의로 추측하지 않는다. PEI의 관측값과 PD가 실제 반환한 규칙 근거만 사용하며, 현재 변환기의 summary는 PARTIAL 또는 NOT_PROVIDED다. `held_unknown=NULL`은 미수집이고, false·PUBLIC·데이터 없음과 다르다. 보고서의 상세 지표는 전체 탐지율·유출 건수로 해석하지 않는다.

## 3. 준비 및 설정

저장소 전체가 필요하다. Console은 PD 검증기와 Runtime decoder/DB 설정 코드를 재사용한다. 저장소 밖에 DB Secret 파일을 유지한다.

```powershell
Set-Location -LiteralPath 'C:\KISIA\CTRL+AI-Github\contruler'
$python = 'C:\Users\ehguq\Documents\Codex\2026-11-02\gus\work\admin-console-env\Scripts\python.exe'
$dbEnv = 'C:\KISIA\CTRL+AI-Github\Docker\Static Capability Server\.env'
```

다른 Python을 사용한다면 `admin-console/requirements.txt`를 먼저 설치한다. DB 파일의 `CAPABILITY_DB_*` 또는 `ARSF_DB_*`를 기존 Runtime DBSettings로 읽는다. TLS를 사용하며 비밀번호를 소스·명령 인자에 넣지 않는다.

| 환경변수 | 의미 |
|---|---|
| CONSOLE_BACKEND=postgres | 실제 DB 모드. 기본 demo는 기존 fixture 전용 |
| CONSOLE_COMPANY_ID | 로그인한 단일 관리자에게 서버가 정한 회사 범위. URL·이메일 도메인에서 추론하지 않음 |
| CONSOLE_DB_ENV_FILE | 로컬 DB Secret 파일 경로 |
| CONSOLE_DATABASE_URL | 선택적 연결 문자열. 환경변수로만 주입 |
| CONSOLE_EMAIL / CONSOLE_PASSWORD_HASH / CONSOLE_SECRET | 기존 관리자 로그인·서명 설정 |
| CONSOLE_POLICY_APPLY_ENABLED=1 | DB 정책을 읽는 Guard가 준비된 경우에만 적용 폼 활성화 |
| ARSF_POLICY_BACKEND=postgres | Guard가 최초 PD context에서 회사별 DB 정책 선택 |

Console 계정은 현재 서버 설정의 임시 관리자 1개다. 직원 ID가 관리자 로그인 계정이 되는 구조가 아니다.

## 4. 실행 순서

### Migration — 새 환경에서 한 번

기존 Runtime migration 001·002와 Capability migration은 그대로 유지한다. Console migration은 별도 번호다.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-local-console.ps1 `
  -PythonExe $python -DatabaseEnvFile $dbEnv -Migrate
```

이번 로컬 DB에는 적용 완료이므로 다시 실행하면 ALREADY_APPLIED다. SQL 파일을 수정해서 다시 적용하지 않는다. 후속 변경은 새 migration으로 작성한다.

### Worker — 별도 PowerShell

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-local-console.ps1 `
  -PythonExe $python -DatabaseEnvFile $dbEnv -Project
```

기본 3초 주기로 미반영 평가를 확인한다. worker가 꺼져도 Runtime 원본은 유지되지만 Console은 갱신되지 않는다. 다시 켜면 누락을 보충한다. `/runtime`에서 반영 대기 수와 최근 반영 시각을 확인한다. 원본은 projection을 마치기 전에 삭제하지 않는다.

### Guard

기존 `scripts/start-local-guard.ps1`에 `-PolicyBackend postgres`가 추가되었다. postgres State 모드에서 사용한다. 이번 로컬 Core는 해당 모드로 재시작 완료했다.

```powershell
$corePython = 'C:\Users\ehguq\Documents\Codex\2026-11-02\gus\work\merged-verify-env\Scripts\python.exe'
# ARSF_CONTROL_AUTH_TOKEN / ARSF_RESULT_AUTH_TOKEN은 기존 Adapter와 일치하는 환경변수 사용.
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-local-guard.ps1 `
  -PythonExe $corePython -StateBackend postgres -PolicyBackend postgres -DatabaseEnvFile $dbEnv
```

이미 8200 포트에서 실행 중이면 중복 실행하지 않는다. 이번 Core 코드 변경으로 build ID가 달라졌으므로 **기존 Hermes를 종료 후 다시 시작해 새 세션에서 시험**한다. 과거 세션 상태를 삭제하거나 무조건 새 State로 바꾸지 않았다. 이전 코드 snapshot을 새 코드로 이어 쓰는 것은 기존 안전 검사에 따라 거부될 수 있다.

### Console

현재 로컬 주소는 `http://127.0.0.1:8300`. 기존 로그인 정보 유지. 아래 수동 명령은 기존 로그인 환경변수가 준비된 별도 PowerShell에서 사용한다.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-local-console.ps1 `
  -PythonExe $python -DatabaseEnvFile $dbEnv -CompanyId company-01 -EnablePolicyApply
```

이미 실행 중이면 중복 실행하지 않는다. `-EnablePolicyApply`를 빼면 초안 조회·등록은 가능하고 실제 적용 기능은 닫힌다. 로컬 HTTP 편의 설정이며 외부 배포는 HTTPS 쿠키 설정을 유지한다.

## 5. 정책 변경 계약

1. 초안 업로드 → PD 검증기 검사 → DB에 새 회사 버전 저장. 여기서는 실제 판정이 바뀌지 않음.
2. 적용할 버전 선택·이유 입력 → policy_applies에 새 기록 추가.
3. 이후 **처음 PD context를 생성하는 평가**에서 적용 버전 조회·검증.
4. 정책 JSON·apply ID를 Runtime에 저장한 뒤 OPA HTTP 평가. OPA 공용 data를 덮어쓰지 않고 해당 요청의 정책 데이터를 전달.
5. 이미 context를 만들었거나 판정이 확정된 평가는 기존 정책 사본·결과 재사용.

정책 DB 조회·무결성·Core 호환 검사 실패 시 평가 실패로 닫는다. 이전 정책을 조용히 대신 사용하지 않는다. 적용 기록이 애초에 없는 회사는 신뢰된 Core만 사용한다. file 모드의 단일 Enterprise 파일을 다른 회사의 기본 정책으로 사용하지 않는다.

되돌리기는 과거 버전을 선택해 다시 적용한다. 최초 Core-only 동작으로 돌아가려면 `{"policy":{}}`를 새 회사 버전으로 검증·등록한 뒤 명시적으로 적용한다. Rule/Rego·Core 하한은 Console 편집 대상이 아니다. 화면의 DB 목표 버전과 최근 판정 사용 버전을 구분하며, 최근 1건을 모든 Task의 적용 완료로 표시하지 않는다.

## 6. 현재 제한·후속 운영 작업

### 정책 확인 표시

- 새 적용 이후 확인 대상 판정이 없으면 `새 정책 판정 대기`로 표시한다. 적용 전 판정은 불일치 건수에서 제외한다.
- DB 판정의 policy_apply_id가 현재 적용 ID와 같을 때 버전을 비교한다. 같은 버전이면 최근 판정에서 확인됨, 다르면 불일치다.
- 이전 적용 ID로 이미 시작한 평가가 나중에 끝나도 정상적인 정책 고정이므로 불일치로 세지 않는다.
- 적용 후 기록에 적용 ID가 없으면 `적용 확인 정보 부족`으로 표시한다. 이를 정상 반영 또는 버전 오류로 단정하지 않는다.
- 초 단위 판정 시각과 마이크로초 단위 적용 시각이 같은 초에 걸리면 적용 ID를 우선한다. 최근 판정 한 건을 모든 Task의 적용 확인으로 해석하지 않는다.
- 적용 폼은 전용 레이아웃을 사용하며 CSS 내용 버전 URL로 기존 브라우저 캐시와 구분한다.

- 회사별 저장·조회는 구현했지만 단일 관리자 설정 방식이다. 다중 관리자·Cognito·역할별 권한·영구 로그인 제한은 별도 범위다.
- 로컬에서는 기존 DB 연결 설정을 재사용한다. 배포 전 migration 관리자, Runtime, worker, Console의 실제 DB 로그인 계정과 GRANT를 분리해야 한다. 이번 migration은 DB 사용자의 비밀번호·권한을 임의 변경하지 않았다.
- 목록의 기간·상세·세션 범위는 SQL로 제한한다. 기존 보고서·추이·일부 필터 집계는 요청별 Python 계산을 유지했다. 프로세스에 권위 있는 상태를 보관하지는 않지만 대용량 운영 전 SQL 집계·keyset 페이지 처리가 후속 작업이다. 한 조회가 100,000건을 넘으면 오류로 표시하고 조용히 누락하지 않는다.
- 감사 판정은 불변이며 실행 결과는 별도 상태 요약에 반영한다. ALLOW는 EXECUTED가 아니고 결과 미보고는 EXECUTION_UNKNOWN이 아니다.
- Core에 접수되지 않은 Adapter 요청은 현재 DB에서 알 수 없다. 해당 관측에는 별도 Adapter 이벤트가 필요하다.
- 지표의 일부 근거가 미수집이므로 전체 오탐률·정탐률·실제 유출량을 보장하는 화면은 아니다.
- 데이터 보관 기간·정리 작업·Task별 정책 적용 heartbeat는 아직 자동화하지 않았다.

## 7. 검증

`tests/test_postgres_console.py`는 매번 임의의 테스트 schema 3개를 만들고 검증 후 그 schema만 제거한다. 실제 Runtime·Capability·기업 정책을 시험 데이터로 바꾸지 않는다.

- 회사·직원·기기별 같은 세션 분리, 타 회사 상세·CSV·세션 JSON 차단.
- 재실행의 audit 중복 방지, 콜백 후 실행 요약 갱신.
- 병렬 정책 버전 할당, 오래된 apply ID의 충돌, 과거 버전 되돌리기, 불변 행 수정 거부.
- PD 중단 후 정책을 변경해도 기존 평가의 정책 사본 유지.
- CSRF, 초안만 등록했을 때 미적용, DB 장애 503.
- 로컬 실제 OPA HTTP에 DB 정책을 전달해 DENY 확인, 동일 평가 재전송의 decision_id 유지, OPA 공용 data 불변 확인.

```powershell
$env:CTRLAI_TEST_DB_ENV_FILE = $dbEnv
$env:CTRLAI_TEST_OPA_URL = 'http://127.0.0.1:8181'
Set-Location -LiteralPath '.\admin-console'
& $python -B -X utf8 -m pytest tests -q
```

실제 OPA URL을 지정하지 않으면 해당 HTTP 시험은 건너뛴다. Windows에서 임시 경로 권한 문제가 있다면 쓰기 가능한 작업 폴더를 TMP/TEMP와 pytest --basetemp에 지정한다.
