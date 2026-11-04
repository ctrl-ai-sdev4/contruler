# Admin Console

고객 관리자가 Agent의 Tool 판정 기록을 보는 화면. 서버 렌더링(FastAPI + Jinja2).
설계: Notion "admin-console-server-api" (페이지 주소, store 함수, DB 테이블).

지금은 DB 연결 전이라 `fixtures/decisions.json`을 읽는다. 이 파일은 PD로 ARSF 고정 시나리오를 돌려 만든 실제 판정 행이다.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt

# 로그인 계정 (임시 로그인, 계정 1개)
export CONSOLE_EMAIL=admin@sample.test
export CONSOLE_PASSWORD_HASH="$(.venv/bin/python -m console.auth)"   # 비밀번호 입력
export CONSOLE_SECRET="$(openssl rand -hex 32)"   # 필수 (32자 이상). 없으면 서버가 켜지지 않는다
export CONSOLE_INSECURE_COOKIE=1   # 로컬 http에서만. 배포 환경에서는 쓰지 않는다

.venv/bin/uvicorn console.app:app --reload
.venv/bin/python -m pytest
```

fixture 다시 만들기 (policy-decision 폴더에서):

```bash
python3 tools/export_audit_rows.py --out <admin-console 경로>/fixtures/decisions.json
```

- 화면: Overview `/`, Decisions `/decisions`, Sessions `/sessions`, Policy `/policy` (1차는 보기 + 초안 올리기, 적용·되돌리기는 2차).
- 정책 버전·적용 기록: `fixtures/policy_versions.json`, `fixtures/policy_applies.json`. 적용 중 = 가장 최근 적용 기록.
  초안을 올리면 이 파일에 쓰므로, 로컬 실험은 `export CONSOLE_DATA_DIR=<다른 폴더>`로 복사본을 쓴다 (서버 1개 기준).
- 초안 검증은 PD의 `adapter.config` 검사를 그대로 부른다 (`console/policy_check.py`, `jsonschema` 필요).
- 조회는 `console/store.py` 함수로만 한다. DB 버전으로 바꿀 때 이 파일만 바꾼다.
- 배포 시 IP 허용 목록 필수 (로그인 실패 잠금 없음).
