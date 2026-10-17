# Static Capability Server PostgreSQL 연동 결과

검증일: 2026-10-17 (Asia/Seoul)

대상: C:\Users\ehguq\OneDrive\바탕 화면\Static Capability Server

실제 RDS 연결, API MISS/INSERT/HIT, Object 왕복 보존 및 회귀 테스트를 완료했습니다. Terraform 및 AWS 인프라를 변경하지 않았습니다.

## 1. Environment Variable / .env 전달 확인

프로젝트 루트 .env를 명시적으로 로드한 결과:

```text
CAPABILITY_DB_HOST: SET
CAPABILITY_DB_PORT: SET
CAPABILITY_DB_NAME: SET
CAPABILITY_DB_USER: SET
CAPABILITY_DB_PASSWORD: SET
CAPABILITY_DB_SSLMODE: SET
```

.env는 작업 시작 시 이미 .gitignore에 포함되어 있었습니다. .env.* 제외와 .env.example 예외를 추가했습니다. 현재 폴더는 Git 저장소가 아니며 git add/commit은 하지 않았습니다. .env 내용을 출력하거나 수정하지 않았습니다.

기존에는 DB 환경설정 로더가 없었으므로 python-dotenv를 사용했습니다. 프로젝트 루트 기준으로 로드하고 프로세스 환경변수가 우선합니다. interpolation=False로 비밀번호 문자열의 ${...}를 변형하지 않습니다. 설정 객체 repr 및 DB 예외에서 실제 값을 표시하지 않습니다.

## 2. DB 연결 검증

- 프로젝트 전용 .venv에 psycopg/psycopg-binary 3.3.6, python-dotenv 1.2.4 설치.
- RDS 실제 SSL 연결: 성공 (libpq ssl_in_use 확인).
- SELECT 1 및 current_database() 일치: 성공.
- public.static_capability_profiles SELECT: 성공; 최초 0개 행 확인.
- 8개 Axis JSONB: 모두 존재.
- core_result JSONB 및 integrity_digest TEXT: 존재 확인.
- 실제 정보는 information_schema.columns로 확인했으며 ALTER/CREATE를 실행하지 않았습니다.

SSL 연결 암호화는 확인했습니다. CA/호스트명 검증 수준은 사용자의 SSLMODE 및 libpq 인증서 설정에 따릅니다.

## 3. 수정/추가 파일

수정: requirements.txt, .gitignore, capability_server/settings.py, capability_server/service.py, capability_server/__main__.py, scripts/verify_standalone.py, scripts/compare_reference.py, tests/test_server.py, README.md.

추가: .env.example, capability_server/db_config.py, capability_server/postgres_repository.py, scripts/smoke_postgres.py, scripts/verify_postgres.py, scripts/verify_runtime.py, tests/test_postgres_repository.py, docs/POSTGRES_INTEGRATION.md.

검증 산출물: test_artifacts/postgres_integration_report.json, postgres_runtime_report.json, postgres_immutability_report.json, postgres-runtime-utf8.log.

## 4. 파일별 변경 이유

| 파일 | 변경 내용 / 이유 |
|---|---|
| requirements.txt | psycopg 3, python-dotenv 의존성 선언 |
| .gitignore / .env.example | 로컬 Secret 제외, 변수 이름만 제공 |
| db_config.py | 프로젝트 루트 dotenv 로딩, 환경변수 우선, SSL 강제, timeout 및 안전한 연결 오류 |
| postgres_repository.py | 기존 Object↔행 매핑, JSONB 원본 보존, SELECT/INSERT, 불변 버전 및 충돌 처리 |
| settings.py | 기본 backend를 postgres로 설정, json-fixture를 명시적인 테스트용으로 구분 |
| service.py | Repository 주입 교체, 경쟁 INSERT 시 저장된 원본 Object 수용 |
| __main__.py | 기본 PostgreSQL 실행, Runtime --repository 옵션 제거, UTF-8 stdout/stderr |
| verify_standalone.py | fixture 전용 옵션 사용, 자식 Python 출력 UTF-8 지정 |
| compare_reference.py | 별도 Python 출력 인코딩 UTF-8 지정 |
| test_server.py | 기존 JSON 저장소 회귀 테스트를 명시적으로 json-fixture로 실행 |
| smoke_postgres.py | 읽기 전용 SSL/DB/스키마 검사 |
| verify_postgres.py | 실제 HTTP와 RDS를 통한 MISS/INSERT/HIT/장애 검증 |
| verify_runtime.py | 실제 CLI 시작, CP949 부모 환경/UTF-8 로그, 전체 123 Tool 비교 |
| test_postgres_repository.py | 왕복 보존, 오류 구분, 충돌, dotenv 처리 등 12개 추가 테스트 |
| README.md / 본 보고서 | 현재 실행법과 증거, 제한사항 기록 |

api.py, profiles.py, Metadata Provider, Classifier adapter 및 내부 static_classifier 소스/설정은 변경하지 않았습니다.

## 5. PostgreSQL Repository 구조

- SELECT는 항상 mcp_server_id와 tool_name을 함께 사용합니다.
- 8축 상세를 각각 JSONB에 저장하고 core_result에는 기존 전체 원본을 보존합니다.
- integrity_digest는 기존 integrity.profile_digest와 동일합니다.
- 현재 미서명 Contract에서는 integrity_algorithm=SHA-256, key/signature=NULL이며 NOT_CONFIGURED 상태로 복원합니다. 서명 필드가 있는 지원하지 않는 행은 조용히 제거하지 않고 오류로 처리합니다.
- TIMESTAMPTZ는 기존 생산자의 UTC ISO-8601 Z 표현으로 복원하여 Digest를 검증합니다. 현재 스키마로 정확히 표현할 수 없는 추가 필드/타임스탬프 표현은 저장 전에 거부합니다.
- 연결별 context manager로 commit/rollback/close, 연결 10초/SQL 15초 timeout을 사용합니다.
- readiness는 연결/컬럼 조회/SELECT·INSERT 권한을 검사합니다. 실데이터 쓰기 probe는 하지 않습니다.

## 6. JSON 저장 흐름과 비교

이전: Metadata JSON → 기존 Classifier → JSON Profile 저장/조회.

현재: PostgreSQL SELECT → HIT 시 검증 후 반환. MISS일 때만 Metadata JSON 전체 123 Tool → 기존 Classifier → Profile 생성 → PostgreSQL INSERT → 반환.

source=generated / source=repository 의미는 유지했습니다. JSON 파일은 삭제하지 않았고 실제 RDS 검증 전후 바이트가 동일했습니다. JSON Repository는 회귀 테스트 및 fixture 전용으로만 유지합니다.

## 7. 한글 경로 및 CP949 수정

원인은 경로 해석 문제가 아니라 자식 프로세스 CP949 출력과 부모 UTF-8 읽기의 불일치였습니다. 자식 PYTHONIOENCODING을 UTF-8로 지정하고 서버 stdout/stderr도 명시적으로 UTF-8로 설정했습니다. 기존 pathlib와 인자 목록 기반 subprocess 호출은 유지했습니다.

현재 원본 한글/공백 경로에서 실제 CLI를 시작했습니다. 부모 PYTHONIOENCODING=cp949 상태에서도 로그를 UTF-8로 정상 디코딩하고 원본 한글 경로 문자열을 확인했습니다. 프로젝트 이동/개발 복사본/Junction은 만들지 않았습니다. 기존 독립성 테스트의 임시 격리 배포 동작은 유지했습니다.

## 8. MISS → Classify → INSERT

실제 POST /v1/capability-profiles/resolve로 다음 Tool을 검증했습니다.

| Tool | 최초 요청 | Corpus | DB 행 확인 |
|---|---|---|---|
| send_gmail_message | generated | 123 | 성공 |
| search_gmail_messages | generated | 123 | 성공 |

행 생성은 실제 SELECT로 확인했습니다. DB에는 2개의 Profile이 남아 있습니다. 테스트 행을 DELETE하거나 기존 Profile을 UPDATE하지 않았습니다. 이 요청은 Gmail Tool을 실행하거나 메일을 전송하지 않습니다.

## 9. HIT

동일 Tool 재요청은 repository였습니다. HIT 동안 Classifier 호출 시 실패하도록 검증했으며 재실행 없이 성공했습니다. 새 Service 인스턴스에서도 Metadata 및 Classifier 호출을 금지한 상태로 DB HIT를 확인했습니다. 별도 CLI 프로세스에서도 /readyz=READY 및 실제 RDS HIT가 성공했습니다.

## 10. Round-trip 정보 보존

두 Tool 모두 저장 전후 Profile/Integrity 전체 Object equality를 확인했습니다.

- 8 Axis JSONB 상세 동일.
- core_result 전체 동일: possible, resolution, ignorance, belief, sources, relationships 등을 포함.
- integrity_digest 동일.
- Tool Identity, Profile ID/Version, Metadata Hash 및 발급 시각 동일.
- 원본 Core 결과는 기존 reference fixture와 동일.
- 별도로 123개 Tool 전체 산정 결과를 기존 fixture와 비교하여 전부 일치 확인.

## 11. DB 장애와 MISS / 불변 버전

- 실제 접속 실패(검증용 127.0.0.1:1 연결)를 통해 HTTP 503, cause_code=REPOSITORY_ERROR 확인. Classifier 호출 없음.
- 정상 DB에서 모르는 Tool 요청은 HTTP 404 PROFILE_NOT_FOUND.
- 다른 server와 동일 tool_name으로 조회한 결과가 섞이지 않음 확인.
- 동일 내용 재저장은 기존 Object 반환.
- 경쟁 생성으로 발급 시각만 달라져도 최초 행/시각/Digest 유지.
- 기존 Version과 충돌하는 다른 내용은 RepositoryError로 거부, 원본 행 불변.
- Tool별 transaction advisory lock 및 PK ON CONFLICT DO NOTHING 사용. UPDATE/DELETE 없음.

## 12. 회귀 테스트

명령:

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
```

실제 결과: Ran 58 tests in 6.380s / OK.

기존 46개와 신규 PostgreSQL/config 테스트 12개가 통과했습니다. 독립성 테스트의 내부 Classifier/config manifest 검증도 통과했습니다. 오프라인 회귀 테스트는 RDS나 실제 Secret 없이 실행 가능합니다.

소스/문서/테스트/검증 로그에서 실제 DB 비밀번호와 동일한 바이트가 있는지 검사했으며 .env를 제외한 대상에서 일치 0개였습니다. 비밀번호나 .env 전체 내용은 출력하지 않았습니다.

## 13. 남은 제한사항 및 실행

- 1차 DB 연동 환경이며 Signature와 전체 Version 등록/폐기 정책은 구현하지 않았습니다. 기존 Tool Profile을 다른 내용으로 자동 교체하지 않습니다.
- 현재 저장 정책은 기존 JSON과 같은 단일 활성 Tool Profile 지향입니다. 다중 버전 선택 API/관리 정책은 별도 작업입니다.
- Connection Pool은 없으며 작업별 연결을 사용합니다.
- SSL CA/호스트명 검증을 강화하려면 verify-full 및 RDS CA 신뢰 설정이 필요합니다.
- 실행에는 프로젝트 .venv 또는 requirements.txt가 설치된 Python을 사용해야 합니다. 시스템 Python의 패키지는 변경하지 않았습니다.
- 테스트는 임시 서버를 실행한 후 종료했습니다. 상시 서버 프로세스는 남기지 않았습니다.
- Terraform, RDS 스키마, AWS 네트워크, ECS/Fargate/EC2, Runtime/Decision/Enforcement는 변경하지 않았습니다.

프로젝트 루트에서 실행:

```powershell
.\.venv\Scripts\python.exe -B -m capability_server
```

읽기 전용 연결 재검증:

```powershell
.\.venv\Scripts\python.exe -B scripts\smoke_postgres.py
```

근거 문서: https://app.notion.com/p/d3428143a126823eb52681e65704e15c
