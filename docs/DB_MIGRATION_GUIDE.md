# CTRL+AI DB 마이그레이션 통합 안내

- 기준일: **2026-11-12**
- 대상: 현재 로컬 Core·Capability Server·Admin Console이 사용하는 PostgreSQL
- 현재 DB 이름: **`staticcapability`**
- 이번 정리는 실제 DB의 테이블·migration 이력과 현재 SQL을 읽기 전용으로 확인한 문서다. **DB 변경·Terraform 실행은 하지 않았다.**

## 1. 현재 DB는 이미 적용된 상태

**지금 사용 중인 DB에는 마이그레이션을 다시 적용할 필요가 없다.** Docker 이미지를 새로 만들거나 컨테이너를 다시 켰다고 기존 DB를 초기화하지 않는다.

```text
staticcapability                         하나의 PostgreSQL 데이터베이스
├─ public                              Capability·Metadata
├─ ctrlai_runtime                      Core 상태·평가·판정·실행 기록
├─ audit                               Console용 판정·진행 상태 요약
└─ policy                              기업 정책 버전·적용 기록
```

확인 결과: **테이블 17개 + view 1개**. schema는 DB 안에서 데이터를 나누는 영역이며 별도 RDS 인스턴스가 아니다.

| 영역 | 확인 상태 |
|---|---|
| Capability | 003~006에 대응하는 테이블·주요 확장 구조 존재. 직원·기기별 Push 사용 중 |
| Runtime | migration **001·002** 적용 이력 존재, 현재 SQL 체크섬과 일치 |
| Console | migration **001** 적용 이력 존재, 현재 SQL 체크섬과 일치 |

Capability는 Runtime처럼 migration 번호·체크섬을 기록하는 공통 이력 테이블이 없다. 따라서 과거 파일 실행 이력 전체를 DB에서 증명하는 대신 현재 객체 구조와 기존 적용 기록을 함께 확인했다. **서로 다른 모듈의 001·006 번호를 하나의 연속 번호로 해석하지 않는다.**

## 2. 지금 DB에 저장하는 값

### Capability / public

| 테이블 | 저장하는 내용 |
|---|---|
| static_capability_profiles | 분류한 Tool Capability Profile |
| metadata_snapshots | 수집한 Tool Metadata와 정규화한 Snapshot |
| capability_catalogues | 전체 Profile 묶음과 버전·상태 |
| metadata_push_state | 이전 공급 방식의 이벤트·순번·ACK 상태 |
| metadata_source_connections | 기업·직원·기기·출처·발행자를 연결하는 source_connection_id |
| metadata_push_state_v2 | 연결별 현재 Push 상태·이벤트 처리 정보 |
| metadata_connection_catalogues | 각 연결이 사용하는 ACTIVE Catalogue |

현재 scoped 방식의 기준은 **회사 + 직원 + 기기 + 출처**다. 같은 내용의 Profile을 재사용하더라도 조회 대상 연결은 분리한다. 이전 metadata_push_state를 현재 v2와 같은 것으로 보고 삭제하지 않는다.

### Core / ctrlai_runtime

| 테이블 | 저장하는 내용 |
|---|---|
| runtime_sessions | 소유자·세션, State snapshot, generation/epoch, 버전, 세션 lifecycle |
| runtime_evaluations | 접수 요청·지문·평가 상태, PEI/D1, 고정 Catalogue, 재시도·결과 ACK |
| runtime_call_history | 호출별 실행·미실행·실행 불명 이력 |
| runtime_decisions | 최초 판정 context·정책 사본·버전, PD 결과·판정 이력, EN/control 결과 |
| schema_migrations | Runtime migration 번호·체크섬·적용 시각 |

세션 구분은 **company_id + user_id + device_id + session_id**. 같은 요청의 재전송은 기존 평가·결과를 재사용한다. State와 실행 이력·결과 ACK는 기존 트랜잭션·잠금 계약으로 갱신한다.

State의 작업 복사본·조회 캐시는 메모리에 남을 수 있지만 원본은 DB다. 이미 종료한 과거 메모리 세션을 자동으로 DB에 복구한 것은 아니다.

### Console / audit·policy

| 객체 | 저장·조회하는 내용 |
|---|---|
| audit.decisions | 확정 판정의 Console용 요약. evaluation_id 중복 방지, 판정 행 불변 |
| audit.runtime_status | 직원·기기·세션별 진행·실패·실행 결과의 갱신 가능한 요약 |
| audit.projection_backlog **(view)** | 아직 Console에 반영하지 않은 평가의 회사별 건수 |
| audit.schema_migrations | Console migration 번호·체크섬·적용 시각 |
| policy.enterprise_versions | 검증한 기업 정책 JSONB·불변 버전·해시·등록 정보 |
| policy.policy_applies | 적용·되돌리기 대상 버전, 관리자·시각·이유 |

Console worker가 기존 Runtime에서 요약을 만든다. worker가 꺼져도 Runtime 기록은 남지만 Console 반영은 늦어진다. ALLOW와 EXECUTED는 별개이며, PARTIAL·미수집을 정상·0건으로 채우지 않는다.

## 3. 마이그레이션 파일과 순서

아래 순서는 **빈 새 DB를 구성할 때**의 순서다. 현재 DB에 그대로 다시 실행하는 목록이 아니다.

| 순서 | 영역·파일 | 역할 |
|---|---|---|
| 1 | Capability 기본 `001_base_profiles.sql` | 기본 Profile 테이블 생성 |
| 2 | Capability `003_snapshot_catalogues.sql` | Snapshot·Catalogue와 Built-in 지원 확장 |
| 3 | Capability `004_catalogue_1_1_contract.sql` | Catalogue/Profile 공급 계약 1.1 보완 |
| 4 | Capability `005_postgres_push.sql` | 이전 Push 상태 저장 구조 |
| 5 | Capability `006_identity_scoped_push.sql` | 기업·직원·기기별 연결·Push 상태·Catalogue 연결 |
| 6 | Runtime `001_runtime_state.sql` | Runtime 4개 업무 테이블과 migration 이력 |
| 7 | Runtime `002_session_lifecycle.sql` | INITIALIZING/ACTIVE/CLOSED, 초기화 시각, Metadata 대기·재시도 필드 |
| 8 | Console `001_console.sql` | audit·policy 테이블, backlog view, 불변 제약·인덱스 |

**Runtime이 Console보다 먼저다.** Console migration의 backlog view가 Runtime 테이블을 참조한다. 전체 migration을 마친 뒤 DB 정책 모드 Core를 실행한다.

파일 위치:

- Capability 003~006 원본: `profile-management/Static Capability Server/migrations/`
- Capability 기본 생성 SQL·새 DB 순서 실행 묶음: `C:\KISIA\AWS-CTRLAI\platform-infra\db-bootstrap\`
- Runtime: `execution-evaluation/migrations/`
- Console: `admin-console/migrations/`

기본 Profile 생성 SQL은 Capability 원본 migration 폴더가 아니라 db-bootstrap 묶음에 있다. 이 묶음은 **일반 SQL 준비물**이며 사용한다고 Terraform을 실행하는 것은 아니다. 이번 확인에서 db-bootstrap의 003~006 사본은 현재 Capability 원본과 SHA-256이 일치했다. 향후 원본을 바꾸면 다시 대조한다.

`003_preflight_readonly.sql`, `004_verify_readonly.sql`, `006_verify_readonly.sql`, `900_verify_readonly.sql`은 **점검용 SQL**이다. 테이블 생성 migration과 구분한다. `scripts/migrate_repository.py`는 예전 JSON 저장소 형식 변환용이며 이번 통합 DB DDL 실행기가 아니다.

## 4. 기존 DB를 계속 사용할 때 — 조회만 수행

현재 확인된 로컬 Python·Secret 파일 경로 예시다. 다른 환경에서는 해당 위치를 맞춘다. 비밀번호는 명령행·문서에 적지 않는다.

```powershell
$repo = 'C:\KISIA\CTRL+AI-Github\contruler'
$python = 'C:\Users\ehguq\Documents\Codex\2026-11-02\gus\work\merged-verify-env\Scripts\python.exe'
$consolePython = 'C:\Users\ehguq\Documents\Codex\2026-11-02\gus\work\admin-console-env\Scripts\python.exe'
$dbEnv = 'C:\KISIA\CTRL+AI-Github\Docker\Static Capability Server\.env'

Set-Location -LiteralPath "$repo\execution-evaluation\core"
& $python -B -X utf8 -m runtime_api.migrate --env-file $dbEnv --check

Set-Location -LiteralPath "$repo\admin-console"
$env:CONSOLE_DB_ENV_FILE = $dbEnv
& $consolePython -B -X utf8 -m console.db_tools check
```

접속 설정은 환경변수가 파일보다 우선할 수 있으므로, 다른 DB URL·host 설정이 남아 있지 않은지 확인한다. 점검 대상 DB 이름이 staticcapability인지 확인한다. 새 DB는 실제로 정한 DB 이름을 사용하며 이 이름을 무조건 고정할 필요는 없다.

Runtime·Console은 적용 SQL의 체크섬을 검사한다. 변경된 파일을 같은 번호로 억지 재적용하지 않는다. **새 변경은 새 migration으로 추가**한다.

## 5. 빈 새 DB를 만들 때 — 구조와 데이터는 별개

### A. 데이터 없이 새로 시작

1. 접속 대상 DB와 백업·권한 확인. 앱·worker가 없는 새 DB에서 수행.
2. db-bootstrap의 `00_apply_all.psql`로 Capability 기본 생성 및 003~006 적용.
3. Runtime runner로 001·002 적용.
4. Console runner로 001 적용.
5. 확인 후 Capability → OPA·Core → Console·worker 순으로 실행하고 Hermes에서 Metadata 공급·실제 호출 시험.

`00_apply_all.psql`은 **psql 전용**이다. Python connection.execute에 파일 내용을 그대로 전달하지 않는다. 연결 host·DB·user·TLS CA를 설정하고 비밀번호는 프롬프트 등 별도 경로로 제공한다.

```powershell
# psql의 접속 환경을 새 DB에 맞춘 뒤 실행. SQL 생성만 하며 Terraform 실행 아님.
psql -W -v ON_ERROR_STOP=1 -f 'C:\KISIA\AWS-CTRLAI\platform-infra\db-bootstrap\00_apply_all.psql'

# 실제 새 DB Secret 파일 경로로 교체. 기존 $dbEnv와 구분한다.
$newDbEnv = '<새 DB Secret 파일의 실제 경로>'
Set-Location -LiteralPath "$repo\execution-evaluation\core"
# Console이 아직 없으므로 migration 점검 단계에서 정책 DB 의존성만 잠시 해제.
# 실행 중인 다른 Core 프로세스의 설정을 바꾸는 것은 아니다.
$env:ARSF_POLICY_BACKEND = 'file'
& $python -B -X utf8 -m runtime_api.migrate --env-file $newDbEnv --apply

Set-Location -LiteralPath "$repo\admin-console"
$env:CONSOLE_DB_ENV_FILE = $newDbEnv
& $consolePython -B -X utf8 -m console.db_tools migrate
```

실제 Core 시작에는 `-StateBackend postgres -PolicyBackend postgres`를 사용한다. Docker Core 이미지는 이 두 모드를 요구한다. 이 문서의 명령을 현재 DB에 추가로 실행할 필요는 없다.

새 DB에 기존 Tool Metadata·Runtime 이력·기업 정책이 자동 복사되지는 않는다. 005의 초기 Push 관리 상태 행을 제외하면 업무 데이터는 없는 상태다. Hermes의 새 전체 Snapshot 공급, 기업 정책의 별도 등록·적용이 필요하다. **시연 fixture를 운영 감사 기록으로 가져오지 않는다.**

### B. 현재 내용까지 보존해 이전

**전체 DB 백업·복원 경로**로 계획한다. schema-only 백업이나 DDL migration 파일만으로는 데이터가 복원되지 않는다.

- Capability의 연결·Snapshot·Catalogue·Profile·Push 이벤트/ACK를 함께 보존.
- Runtime의 세션·평가·호출 이력·판정·고정 정책 사본을 함께 보존.
- audit·policy와 양쪽 schema_migrations 이력도 함께 보존.
- 대상이 빈 DB인지 확인하고 복원한다. 전체 백업에 이미 구조가 포함됐다면 초기 생성 SQL을 먼저 무조건 적용하지 않는다.
- 복원 후 host·DB Secret·TLS 경로를 변경하고 migration 체크섬·FK·건수·정책·실제 조회 확인.

백업·복원 중 원본 쓰기가 계속되면 전환 시점 이후 기록이 빠질 수 있다. 최종 전환에서는 진행 중인 호출·결과 보고를 정리하고 쓰기 중단 또는 별도 동기화 방식을 정한다. 보존한 State도 코드 build ID·snapshot 계약이 맞아야 재개되며, 임의로 버전을 덮어쓰지 않는다.

## 6. 현재 정책 데이터 — DDL migration이 아님

2026-11-12 조회 기준 company-01:

| 버전 | 내용 | 상태 |
|---|---|---|
| ent-1 | enterprise.sample.json 기반 | 보관 |
| ent-2 | enterprise.demo-1.json 기반 | 이전 적용 버전·복원 대상 |
| ent-3 | ent-2에 notion/notion-get-self 금지 추가 | **현재 적용**, apply ID 2 |

정책 JSON 업로드·적용은 **데이터 등록 작업**이다. SQL migration 번호를 올리는 작업이 아니다. 회사 정책을 DB에 저장해도 Rego와 Core 기본 설정까지 DB로 옮긴 것은 아니며, 이들은 이미지·코드에 유지한다.

현재 ent-3는 차단 시험용 정책이다. 이번 문서 정리에서 ent-2로 복원하거나 다른 정책을 적용하지 않았다. 새 환경에 시험 정책을 무조건 가져오지 않는다.

## 7. 실패·재실행·복구 원칙

- Runtime 001·002와 Console 001은 **공식 runner**가 잠금·트랜잭션·체크섬으로 관리한다. 원시 SQL을 단독 재실행하지 않는다. 특히 Runtime 002는 단순 반복 실행용 SQL이 아니다.
- Capability SQL의 IF NOT EXISTS가 임의로 다른 기존 구조까지 고쳐 주지는 않는다. 일부 적용 후 실패했다면 현재 구조와 완료 파일부터 확인한다.
- DB migration으로 앱이 자동 전환되지는 않는다. 반대로 Docker 시작도 DB migration을 자동 수행하지 않는다.
- 테이블 삭제·이력 삭제·State 초기화로 오류를 덮지 않는다. 이 문서에는 자동 down migration이 없다.
- 정책 되돌리기는 이전 버전에 대한 **새 적용 기록**이다. policy_applies나 감사 행을 삭제하는 작업이 아니다.
- Hermes Config의 기업·직원·기기 ID, Adapter/Push 토큰과 DB Secret은 schema migration이 대신 관리하지 않는다.
- 현재 로컬 DB 연결 계정은 재사용 중이다. 새 배포의 migration·Runtime·Capability·Console·worker 계정/권한 구성은 별도 작업이며 기존 SQL이 자동으로 생성하지 않는다.

상세 근거: [Runtime 안내](RUNTIME_POSTGRES_MIGRATION.md), [Console DB 안내](../admin-console/docs/POSTGRES.md). Capability 원본과 새 DB용 SQL 위치는 위 3절 참조.
