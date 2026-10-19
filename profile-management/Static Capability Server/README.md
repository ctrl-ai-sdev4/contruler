# CTRL+AI Static Capability Profile Server — PostgreSQL integration

Tool Metadata는 루트의 `google_workspace_tools.json`(123 Tool)을 계속 사용합니다. 내부 Static Classifier/8축 계산은 변경하지 않았습니다. 실행 기본 Profile 저장소는 AWS RDS PostgreSQL의 `public.static_capability_profiles`입니다. 외부 ARSF-core는 필요하지 않습니다.

## 로컬 Windows 실행

프로젝트 루트 PowerShell에서:

```powershell
# 최초 설치 또는 의존성 변경 시
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 프로젝트 루트 .env를 자동으로 읽어 실행
.\.venv\Scripts\python.exe -B -m capability_server
```

기본 주소는 `http://127.0.0.1:8000`이며 종료는 Ctrl+C입니다. 지원 옵션은 `--host`, `--port`, `--metadata`, `--server-id`, `--mcp-server-version`입니다. 이전 `--repository` 옵션은 Runtime JSON 저장소 전환을 방지하기 위해 제거했습니다.

Python 3.10 이상, psycopg 3 및 python-dotenv가 필요합니다. 이번 검증 환경은 Python 3.13, psycopg/psycopg-binary 3.3.6, python-dotenv 1.2.4입니다.

## 설정 및 Secret

기존 설정 로더가 없었으므로 `db_config.py`에서 프로젝트 루트 `.env`를 명시적으로 로드합니다. 현재 작업 디렉터리로 `.env`를 탐색하지 않습니다. 동일 이름의 프로세스 환경변수가 있으면 우선합니다. 비밀번호의 `${...}`가 변형되지 않도록 dotenv interpolation은 비활성화합니다.

필수 변수 이름은 `.env.example`에 값 없이 기록했습니다:

```text
CAPABILITY_DB_HOST
CAPABILITY_DB_PORT
CAPABILITY_DB_NAME
CAPABILITY_DB_USER
CAPABILITY_DB_PASSWORD
CAPABILITY_DB_SSLMODE
```

`.env`와 `.env.*`는 Git 제외 대상이며 `.env.example`만 예외입니다. 비밀번호는 로그, 예외 메시지, README 또는 소스에 기록하지 않습니다. DB 설정 객체의 repr에도 값을 표시하지 않습니다.

SSL mode는 require/verify-ca/verify-full만 허용합니다. require는 암호화를 요구하지만 서버 호스트명 검증을 보장하지 않습니다. verify-full을 사용할 때는 libpq가 신뢰할 RDS CA 인증서를 구성해야 합니다. 인증서 번들은 DB 비밀번호와 별개입니다.

## API

| Method | Endpoint | 역할 |
|---|---|---|
| POST | /v1/capability-profiles/resolve | Profile 조회, 없으면 기존 Classifier 산정 및 INSERT |
| POST | /v1/capability-profiles/batch-resolve | 요청한 여러 Tool Profile 조회, 항목별 부분 실패 지원 |
| GET | /healthz | 프로세스 생존 UP |
| GET | /readyz | DB 연결·컬럼 조회·SELECT/INSERT 권한, Metadata, Classifier 준비 확인 |

다른 PowerShell에서:

```powershell
$body = @{
  request_id = 'profile-req-001'
  tool = @{mcp_server_id='google_workspace'; tool_name='send_gmail_message'}
  client = @{arsf_version='1.0'; profile_schema_versions_supported=@('1.0')}
} | ConvertTo-Json -Depth 10
$uri = 'http://127.0.0.1:8000/v1/capability-profiles/resolve'
$response = Invoke-RestMethod -Method Post -Uri $uri -ContentType 'application/json' -Body $body
$response.source
$response.profile.capability | ConvertTo-Json -Depth 100
```

비어 있는 Tool은 첫 요청 generated, 이후 repository입니다. 이번 실제 검증으로 send_gmail_message/search_gmail_messages는 이미 저장되어 있으므로 재요청은 repository가 정상입니다. 이 API는 Tool 자체를 실행하거나 메일을 발송하지 않습니다.

Request/Response Contract는 기존 [API_CONTRACT.md](docs/API_CONTRACT.md)를 유지합니다. 응답의 profile/core_result, integrity 및 source 의미를 변경하지 않았습니다.

## 저장 및 복원

```text
resolve → PostgreSQL SELECT (mcp_server_id, tool_name)
  HIT → 저장 Object 검증 → 반환 source=repository (Classifier/Metadata 재조회 없음)
  MISS → Metadata JSON 전체 123 Tool → 기존 Classifier → Profile 생성
       → PostgreSQL INSERT → 반환 source=generated
```

8축은 각각 JSONB, 전체 원본 결과는 core_result JSONB, Digest는 integrity_digest TEXT에 저장합니다. 현재 unsigned Contract의 SHA-256 알고리즘은 integrity_algorithm, key/signature는 NULL로 저장하며 signature_status=NOT_CONFIGURED로 복원합니다. 실제 서명 기능은 추가하지 않았습니다.

읽은 행은 기존 validate_record로 무결성을 검증합니다. 손상된 행, 지원하지 않는 확장/서명 표현 또는 DB 장애는 RepositoryError(503, cause_code=REPOSITORY_ERROR)이며 MISS로 처리하지 않습니다. 만료 Profile은 기존처럼 410입니다.

조회는 발급 시각·생성 시각·버전 기준 최신 행을 선택합니다. 저장은 기존 JSON 저장 정책과 마찬가지로 기존 Tool Profile을 다른 내용으로 교체하지 않습니다. 동일 내용 경쟁 생성은 원래 발급 시각/Digest를 반환합니다. Tool별 트랜잭션 advisory lock 및 PK ON CONFLICT DO NOTHING을 사용하며 UPDATE/DELETE를 수행하지 않습니다. 버전 등록/폐기 정책 전체는 별도 작업입니다.

DB 연결은 작업마다 열고 context manager로 commit/rollback/close합니다. connect timeout 10초, statement timeout 15초입니다. 런타임에서 테이블/컬럼을 생성·변경하지 않습니다.

## 테스트

```powershell
# DB 접속 없이 수행하는 회귀 및 P2 계약 테스트
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v

# 읽기 전용 실제 SSL/스키마 검증
.\.venv\Scripts\python.exe -B scripts\smoke_postgres.py

# 실제 RDS에 최대 2개 미존재 Profile을 INSERT하는 명시적 통합 테스트
# 기존 행을 삭제하거나 테스트마다 초기화하지 않습니다.
.\.venv\Scripts\python.exe -B scripts\verify_postgres.py

# CLI 시작/CP949 부모 환경/UTF-8 로그/RDS HIT/123 Tool 기준 비교
# verify_postgres.py 실행 후 사용합니다.
.\.venv\Scripts\python.exe -B scripts\verify_runtime.py

# 외부 Core 독립성: 과거 JSON fixture 전용 격리 테스트
.\.venv\Scripts\python.exe -B scripts\verify_standalone.py
```

JsonProfileRepository, 기존 data/static_capability_profiles.json 및 JSON migration 스크립트는 회귀 자료용으로 유지했습니다. JSON fixture 테스트는 명시적으로 repository_backend=json-fixture를 지정하며 운영 기본값이 아닙니다. 숨김 --fixture-repository 옵션은 verify_standalone의 테스트 서버에서만 사용합니다. 격리 검증은 일회성 임시 배포를 사용하며 원본 프로젝트를 이동하거나 별도 개발 복사본을 유지하지 않습니다.

자식 Python 로그는 PYTHONIOENCODING=utf-8로 통일하고, 서버도 stdout/stderr를 UTF-8로 설정합니다. compare_reference의 별도 프로세스도 같은 인코딩을 지정합니다.

## 검증 기록과 범위

- [연동 보고서](docs/POSTGRES_INTEGRATION.md)
- test_artifacts/postgres_integration_report.json: 첫 실행의 실제 MISS/INSERT/HIT 결과
- test_artifacts/postgres_runtime_report.json: CLI 및 123 Tool 전체 비교
- test_artifacts/postgres_immutability_report.json: 기존 행 보존/충돌 거부

기존 TEST_RESULTS.md와 STANDALONE_MIGRATION.md는 PostgreSQL 전환 이전의 역사적 기록을 포함합니다. 현재 실행 방법은 이 README를 기준으로 합니다.

Terraform/AWS 네트워크/RDS 구조/Classifier/Metadata는 변경하지 않았습니다. ECS 배포, 실제 MCP Metadata 수집, Signature, 전체 Version Management, Runtime/Decision/Enforcement는 추가하지 않았습니다.


## P2 Batch 및 1차 서버 계약 검증

[1차 테스트 요구사항과 P2 계약](docs/PHASE1_TEST_REQUIREMENTS.md)에 요청 예제, 부분 실패 처리, Snapshot 갱신 정책, 성능 기준 및 상대 Core 체크리스트를 정리했습니다.

```powershell
# DB 접속 없이 기존 회귀 + P2 HTTP 계약 테스트
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v

# 임시 JSON 저장소로 전체 123 Tool HTTP 검증 및 성능 보고서 생성
.\.venv\Scripts\python.exe -B scripts\verify_phase1.py
```

검증은 임시 저장소만 사용하며 실제 RDS의 전체 Profile을 미리 생성하지 않습니다. 실제 Core 수신·평가 검증은 상대측에서 별도로 수행합니다. 실행 중 서버에는 재시작 후 P2가 적용됩니다.
