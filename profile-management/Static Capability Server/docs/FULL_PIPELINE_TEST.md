> 2026-11-06: 아래는 과거 검증·적용 기록입니다. 현재 자동 공급 설정은 ../../docs/README.md를 참고하세요.

# Hermes → Module → Capability Server → PostgreSQL 테스트

## 점검 결과 — 2026-11-01

- Capability Server 테스트 123개 통과. PostgreSQL 테스트도 격리된 로컬 DB에서 실행.
- Hermes Metadata/목록 수집/Registry 테스트 59개 통과.
- Hermes MCP 연결/종료 관련 선택 테스트 10개 통과.
- 실제 Hermes 수집 코드 + 실제 stdio MCP 테스트 서버 + 실제 Module + HTTP 서버 + PostgreSQL 통합 점검 통과.
- 초기화, 연결, 목록 변경, 수집 실패, 복구, 연결 해제, 재연결 7개 이벤트 모두 ACK.
- 실제 내장 Registry에서는 이번 환경 기준 70개 수집. 기존 83개 fixture 및 실사용 DB의 기존 83개와는 구분.
- 외부 Google Workspace 서버 인증/접속과 LLM 대화 실행은 위 자동 점검에 포함하지 않음.
- 실사용 RDS는 읽기 검증만 수행. MCP 119개, 내장 83개 ACTIVE Catalogue를 정상 조회.
- 이번 진단 파일은 서버 폴더 안에만 생성. Hermes/Module 및 외부 hermes.cmd 파일 수정 없음.

## 1. PowerShell A — 서버 실행

```powershell
Set-Location 'C:\KISIA\CTRL+AI-Github\contruler\profile-management\Static Capability Server'
powershell -ExecutionPolicy Bypass -File .\start_push_test.ps1
```

기존 서버가 8000 포트를 사용한다면 해당 서버 창에서 Ctrl+C 후 다시 실행.
서버 프로젝트 .env의 PostgreSQL 설정과 Hermes profile .env의 기존 Push 토큰을 사용.
서버 창은 열어 둠.

## 2. PowerShell B — 현재 KISIA 소스의 Hermes 실행

전역 hermes.cmd에 이전 OneDrive 소스 경로가 남아 있어 아래 직접 실행을 사용.

```powershell
Set-Location 'C:\KISIA\Hermes_0.22.2\hermes-agent'
$env:HERMES_HOME = 'C:\Users\ehguq\AppData\Local\hermes'
powershell -ExecutionPolicy Bypass -File .\start-hermes-local.ps1 -ProfileDirectory 'C:\Users\ehguq\AppData\Local\hermes'
```

현재 profile의 metadata_push는 enabled=true, mode=http,
module_dir=C:/KISIA/Metadata Module for Hermes, base_url=http://127.0.0.1:8000.
Module은 Hermes 안에서 로드되므로 별도 Module 명령은 실행하지 않음.
Google Workspace MCP의 인증/네트워크 연결이 성공해야 MCP Snapshot도 생성됨.

## 3. PowerShell C — 전송 상태 확인

```powershell
Set-Location 'C:\KISIA\CTRL+AI-Github\contruler\profile-management\Static Capability Server'
powershell -ExecutionPolicy Bypass -File .\scripts\check_push_status.ps1
```

새 이벤트의 State=ACKNOWLEDGED, Backend=postgres-push를 확인.
과거 이벤트의 Backend=json-push는 이전 전송 기록일 수 있음. 최신 시각과 순번으로 판단.
QUEUED/RETRY는 아직 완료되지 않은 상태, HELD는 LastError 확인 필요.

## 4. Hermes 입력창 — 연결 해제/재연결 테스트

```text
/reload-mcp
```

확인 UI가 나오면 이번 실행을 승인.
이 명령은 MCP 연결을 종료한 뒤 설정을 다시 읽고 재연결함.
PowerShell C에서 상태 확인 명령을 다시 실행해 다음 최신 이벤트를 확인.

- MCP_SESSION_ENDED → 연결 해제
- MCP_CONNECTED 또는 MCP_RECONNECTED → 연결/재연결
- 각 이벤트가 ACKNOWLEDGED이고 postgres-push인지 확인

재연결이 빠르면 현재 DB 상태는 이미 ACTIVE일 수 있음. 연결 해제 증빙은 아래 수신 이력으로 확인.
정상 종료 직후 바로 Hermes 프로세스를 닫으면 마지막 이벤트 전송이 완료되지 않을 수 있으므로,
프로세스를 유지한 상태에서 /reload-mcp로 시험하고 ACK를 확인.

## 5. psql — DB 저장/상태 확인

```sql
SELECT c.source_key, c.status, c.tool_count, c.profile_count,
       COUNT(p.profile_id) AS actual_profiles, c.activated_at
FROM public.capability_catalogues c
LEFT JOIN public.static_capability_profiles p USING (catalogue_id)
GROUP BY c.catalogue_id
ORDER BY c.created_at DESC;
```

ACTIVE 행은 tool_count = profile_count = actual_profiles여야 함.
동일 Metadata이면 기존 Catalogue를 재사용하므로 행 개수가 늘지 않아도 정상.

```sql
SELECT e.value->'request'->>'collected_at' AS collected_at,
       e.value->'request'->>'trigger' AS trigger,
       e.value->'request'->>'source_sequence' AS sequence,
       e.value->'request'->'source' AS source,
       e.value->'request'->>'status' AS source_status,
       e.value->'response'->>'storage_backend' AS backend
FROM public.metadata_push_state p
CROSS JOIN LATERAL jsonb_each(p.state->'events') AS e
ORDER BY (e.value->'request'->>'collected_at')::timestamptz DESC
LIMIT 12;
```

이 SQL 결과에서 최신 HERMES_INITIALIZED, MCP_CONNECTED,
MCP_SESSION_ENDED 등의 수신 이력을 확인. 데이터를 지울 필요 없음.

## 로그와 재실행

서버 폴더 기준:
- work/full-check-server-results.txt — 서버 123개 테스트
- work/hermes-trigger-test-results.txt — Hermes 59개 테스트
- work/hermes-lifecycle-test-results.txt — Hermes 10개 테스트
- work/full-pipeline-results.txt — 실제 stdio 통합 점검

통합 점검 재실행(실사용 RDS 변경 없음):

```powershell
Set-Location 'C:\KISIA\CTRL+AI-Github\contruler\profile-management\Static Capability Server'
python -B -u work/run_full_pipeline_check.py
```

이 진단은 PostgreSQL 17 로컬 테스트 클러스터와 현재 Hermes 테스트 의존성을 사용.
테스트용 profile, 수신 서버, DB는 실사용 profile/RDS와 분리.
Module outbox.json은 송신 재시도 큐로 유지되며, 서버의 데이터 저장소는 PostgreSQL.

## CLI 실행 환경 정정

metadata-test-env는 수집/전송 테스트용으로 prompt_toolkit 등 CLI 의존성이 빠져 있다. 실제 CLI는 start-hermes-local.ps1로 PM이 기록한 정식 실행 환경을 선택해 실행한다. 스크립트는 현재 폴더의 소스를 실행하며, 별도 테스트 profile에서 prompt_toolkit·mcp·cli 전체 import를 확인한다. 새 패키지를 설치하거나 기존 환경을 변경하지 않는다. PM 환경 기록이 여러 개라면 -PythonExe로 사용할 환경을 명시해야 한다.
