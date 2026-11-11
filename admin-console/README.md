# Contruler Console (Admin Console)

고객 보안 관리자가 Agent의 Tool 판정 기록을 보고(Overview·Decisions·Sessions), 회사 정책 초안을 올려 PD 규칙으로 검증받는 화면.
서버 렌더링(FastAPI + Jinja2), 브라우저 쪽 JS 라이브러리 없음.

- 설계: Notion "admin-console-server-api" (페이지 주소, store 함수, DB 테이블)
- 화면 기준: `docs/figma/*.png`
- 구조·백엔드·프론트·데이터 문서: `docs/` (architecture · backend · frontend · data-model)
- 협업 규칙(커밋·브랜치·PR): 저장소 루트의 `CONTRIBUTING.md`

## 준비물

- Python **3.10 이상** (3.13에서 확인). macOS·Linux·Windows 모두 같은 코드로 동작한다.
- 저장소 전체. Console은 옆 폴더 `policy-decision/`을 읽는다 (아래 "폴더와 의존").

## 폴더와 의존

```
<저장소 루트>/
├─ admin-console/            ← 모든 명령은 이 폴더에서 실행
│  ├─ console/               app.py(주소) · store.py(조회·저장, 화면은 이것만 부름) · templates/ · static/
│  ├─ fixtures/              decisions.json(시연용 판정 74행) · policy_versions.json · policy_applies.json
│  ├─ tools/                 make_mock_rows.py(여러 날 목데이터)
│  └─ tests/
└─ policy-decision/          ← 같이 있어야 함: Core 정책(data/core-0.1.0.json)과 초안 검증(adapter/config.py)
```

`admin-console/`만 따로 떼면 켜지지 않는다. 저장소를 통째로 두거나 두 폴더를 같은 위치 관계로 둔다.

## 로컬 실행

**1. 가상환경 만들고 켜기** (OS마다 다름)

```bash
# macOS / Linux
cd admin-console
python3 -m venv .venv
source .venv/bin/activate
```

```powershell
# Windows (PowerShell)
cd admin-console
py -m venv .venv
.venv\Scripts\Activate.ps1
```

**2. 설치와 값 만들기** (가상환경이 켜져 있으면 모든 OS 같음)

```bash
python -m pip install -r requirements-dev.txt
python -m console.auth                                      # 비밀번호 입력 → scrypt 해시 출력
python -c "import secrets; print(secrets.token_hex(32))"    # 서명 키 출력
```

**3. 환경변수** (위에서 나온 해시·키를 넣는다)

```bash
# macOS / Linux
export CONSOLE_EMAIL=admin@sample.test
export CONSOLE_PASSWORD_HASH='<해시>'
export CONSOLE_SECRET='<키>'
export CONSOLE_INSECURE_COOKIE=1               # 로컬 http에서만
export CONSOLE_DATA_DIR=.console-data          # 초안 올리기가 저장소의 fixtures/를 바꾸지 않게 (git 무시)
mkdir -p "$CONSOLE_DATA_DIR" && cp fixtures/policy_*.json "$CONSOLE_DATA_DIR"/
```

```powershell
# Windows (PowerShell)
$env:CONSOLE_EMAIL = "admin@sample.test"
$env:CONSOLE_PASSWORD_HASH = '<해시>'
$env:CONSOLE_SECRET = '<키>'
$env:CONSOLE_INSECURE_COOKIE = "1"
$env:CONSOLE_DATA_DIR = ".console-data"
New-Item -ItemType Directory -Force $env:CONSOLE_DATA_DIR | Out-Null
Copy-Item fixtures\policy_*.json $env:CONSOLE_DATA_DIR
```

해시에는 `$`가 들어 있으니 작은따옴표로 감싼다.

**4. 실행과 테스트** (모든 OS 같음)

```bash
python -m uvicorn console.app:app --reload     # http://127.0.0.1:8000 , 위 이메일과 비밀번호로 로그인
python -m pytest                               # 환경변수 없이도 돈다 (tests/conftest.py가 테스트용 값을 넣음)
```

## 환경변수

| 이름 | 필수 | 설명 |
|---|---|---|
| `CONSOLE_EMAIL` | 예 | 임시 로그인 계정 1개의 이메일 (설계 13절, 2차에 Users 테이블) |
| `CONSOLE_PASSWORD_HASH` | 예 | `python -m console.auth`로 만든 scrypt 해시. 비밀번호 원문은 어디에도 두지 않는다 |
| `CONSOLE_SECRET` | 예 | 쿠키·CSRF 서명 키, 32자 이상. 없으면 서버가 켜지지 않는다 |
| `CONSOLE_DB_DSN` | 아니오 | DB 접속 문자열 (아래 "DB로 실행하기"). 있으면 파일 대신 DB에서 판정·정책을 읽고, 초안도 DB에 쓴다. 비밀번호는 `PGPASSWORD`로 |
| `CONSOLE_DATA_DIR` | 아니오 | `CONSOLE_DB_DSN`이 없을 때 정책 버전·적용 기록 JSON 폴더 (기본 `fixtures/`). 초안을 올리면 여기에 쓴다 |
| `CONSOLE_INSECURE_COOKIE` | 아니오 | `1`이면 http에서도 쿠키를 보낸다. 로컬 전용 |

## 배포

배포 위치·방식은 아직 팀 합의 전이다 (설계 14절 8번). 지금 코드 기준으로 지켜야 할 조건만 적는다.

- 서버(worker) 1개: 파일 모드는 정책 초안 번호를 프로세스 안 잠금으로만 막는다. `CONSOLE_DB_DSN`(DB 모드)이면 PK가 막아서 여러 개도 된다.
- HTTPS: 쿠키는 HTTPS에서만 보낸다.
- IP 허용 목록 (설계 13절).

## 데이터

- **판정 기록**: `CONSOLE_DB_DSN`이 없으면 `fixtures/decisions.json`(74행, 세션 26개)을 메모리에 올린다. EV를 실시간으로 돌린 결과가 아니라, 아래 순서로 한 번 만들어 둔 시연용 데이터다.
  1. EV 쪽 `execution-evaluation/`의 **ARSF 고정 시나리오** 3개와 PD 시나리오(`policy-decision/tests/fixtures/scenarios/`, `benign_*` 포함 21개)를 PD의 `tools/capture_arsf.py --scenarios`로 실행해, 호출마다 PD가 받는 요청(PEI)을 저장 (원문 인자는 저장 안 함)
  2. PD의 `tools/export_audit_rows.py`가 그 요청을 Decision Engine으로 판정(기업 설정 `enterprise.demo-1.json`)하고, `audit/record.py`로 1행씩 만들어 저장
  - 예외: `s-extra-*` 세션 2개(`bulk_relabel_150`, `label_delete`)는 EV 시나리오가 아니라 PD가 테스트용으로 만든 호출(`tests/fixtures/arsf/extra_calls.json`)이다.
- **DB 연동**: 테이블·권한은 `migrations/001_initial.sql` (판정 = PD `pd_writer` INSERT만, Console `console_app` SELECT만). `CONSOLE_DB_DSN`이 있으면 `store._rows()`(판정)와 `store._read()`(정책 버전·적용 기록)가 DB를 읽고, 초안 올리기는 `policy.enterprise_versions`에 1행 INSERT한다(CTRLAI-141). PD INSERT 연결은 CTRLAI-106.
- **시연용 판정 다시 만들기**: 두 도구 모두 PD 브랜치(`feat/policy-decision-engine`)에 있다. 그 브랜치의 policy-decision 폴더에서
  `python tools/export_audit_rows.py --out <admin-console 경로>/fixtures/decisions.json`
- **목데이터 (여러 날)**: fixture는 모두 "지금 직전"에 몰려 있어 7일·30일 화면을 시험하기 어렵다. 아래 명령은 위 판정 행을 세션째 30일에 다시 놓아 `$CONSOLE_DATA_DIR/decisions.jsonl`에 쓴다(행 내용은 그대로, 세션 ID는 `mock-…`, 시드 고정). 이 파일이 있으면 Console은 fixture 대신 이것을 읽고, 파일이 바뀌면 다시 읽는다. 지우면 fixture로 돌아간다. 시각이 만든 때 기준이라 날이 바뀌면 다시 실행한다 (서버는 그대로 두면 됨).
  `python tools/make_mock_rows.py --days 30 --seed 1`
- **PD 판정을 바로 보기**: PD를 `DECISION_AUDIT_PATH=<CONSOLE_DATA_DIR>/decisions.jsonl`로 실행하면 PD가 판정마다 같은 형식으로 한 줄씩 붙이고, Console 새로고침에 바로 나온다 (DB 전 임시 연동).
- **정책 버전·적용 기록**: `$CONSOLE_DATA_DIR/policy_versions.json`, `policy_applies.json`. 적용 중 = 가장 최근 적용 기록. 올린 버전은 고치거나 지우지 않는다.
- **초안 검증**: PD의 `adapter.config` 검사(`load` + `inspect_policy`)를 그대로 부른다 (`console/policy_check.py`, `jsonschema` 필요).

### DB로 실행하기 (로컬)

Docker로 PostgreSQL을 띄우고 migration을 적용한 뒤, 시연용 판정을 넣고 Console을 DB 모드로 켠다. 비밀번호는 예시이니 각자 정한다.

```bash
# 1) DB (호스트 5433 → 컨테이너 5432. 5432를 이미 쓰는 PostgreSQL이 있어도 겹치지 않게)
docker run -d --name console-db -e POSTGRES_PASSWORD=<관리자 비밀번호> -e POSTGRES_DB=policy -p 5433:5432 postgres:17

# 2) 계정 2개 → migration (관리자 접속, 계정 비밀번호는 \password로 입력)
psql "host=localhost port=5433 dbname=policy user=postgres"
#   CREATE ROLE pd_writer LOGIN;   \password pd_writer
#   CREATE ROLE console_app LOGIN; \password console_app
#   \set ON_ERROR_STOP on
#   \i migrations/001_initial.sql

# 3) 시연용 판정 넣기 (시각은 화면 fixture처럼 '지금 직전'으로 옮겨진다), 시드 정책 넣기
PGPASSWORD=<pd_writer 비밀번호> .venv/bin/python -m tools.load_fixture_db
PGPASSWORD=<console_app 비밀번호> .venv/bin/python -m tools.load_fixture_db policy

# 4) Console을 DB 모드로
export CONSOLE_DB_DSN="host=localhost port=5433 dbname=policy user=console_app"
export PGPASSWORD=<console_app 비밀번호>
```

Windows (PowerShell)는 3)·4)를 이렇게:

```powershell
$env:PGPASSWORD = "<pd_writer 비밀번호>"; .venv\Scripts\python -m tools.load_fixture_db
$env:PGPASSWORD = "<console_app 비밀번호>"; .venv\Scripts\python -m tools.load_fixture_db policy
$env:CONSOLE_DB_DSN = "host=localhost port=5433 dbname=policy user=console_app"
$env:PGPASSWORD = "<console_app 비밀번호>"
```

그다음 "로컬 실행"과 같이 서버를 켠다. DB에 닿지 못하면 화면은 503 "잠시 후 다시 시도"를 보인다.
테스트에서 DB 읽기까지 확인하려면 `CONSOLE_TEST_DB_DSN`(console_app, 비밀번호 포함)을 주고 `pytest`를 돌린다. 없으면 그 테스트만 건너뛴다.

## 화면

Overview `/` · Decisions `/decisions` (`/decisions.csv`) · Sessions `/sessions` (`/sessions/{id}.json`) · Policy `/policy` (1차는 보기 + 초안 올리기, 적용·되돌리기는 2차).

## 자주 막히는 곳

| 증상 | 원인과 해결 |
|---|---|
| 서버가 `CONSOLE_SECRET 환경변수가 필요합니다`로 멈춤 | 서명 키가 없거나 32자 미만. 위 "값 만들기"로 만든 키를 넣는다 |
| 로그인해도 계속 로그인 화면으로 돌아감 | http로 열었는데 `CONSOLE_INSECURE_COOKIE=1`이 없음 (쿠키가 https에서만 감) |
| `ModuleNotFoundError: No module named 'console'` | `admin-console/` 폴더가 아닌 곳에서 실행함 |
| `policy-decision/...core-0.1.0.json`을 못 찾음 | 저장소 옆 폴더 `policy-decision/`이 없음. 저장소 전체를 받는다 |
| Windows에서 `Activate.ps1`이 막힘 | PowerShell 실행 정책. `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` 후 다시 |

## 알려진 한계 (1차)

- 시연 데이터는 실행할 때마다 시각을 옮겨서 가장 최근 판정이 "1분 전"이 되게 보여준다 (`store._rows`).
- 서버 1개(worker 1개) 기준. 로그인은 계정 1개 임시 로그인이다.
- 승인 요청이 실제로 승인됐는지, EN이 실행했는지는 판정 기록에 없어서 화면에 없다 (설계 15절 나중 후보).

## 다음 작업

1. **규칙 보기**: 지금은 Decisions의 규칙 ID 옆에 이름만 보여준다(`labels.RULE`, 19개). 나중 방향은 Policy 화면에 보기 전용 "규칙" 목록을 두는 것이다.
   - 규칙마다 이름, 무엇을 막는지 한 줄, 관련 회사 설정(예: AUTH-HB-050 ↔ 외부 전송 경계), 기간 안에 걸린 횟수
   - Decisions의 규칙 ID를 누르면 그 규칙으로 이동해서, "왜 막혔나 → 어느 설정을 보면 되나"로 이어지게 한다
   - 설명은 무엇을 막는지까지만 쓰고 판단 조건·기준값은 쓰지 않는다. 규칙 관리(켜고 끄기)는 하지 않는다
2. **고객에게 보여줄 범위**: 규칙 ID, 데이터 등급('기밀', '모름'), 호출 순서처럼 우리 팀 용어에 가까운 값을 고객 화면에 그대로 둘지, 고객이 이해하는 말로 바꿀지, 숨길지 정한다.
3. **DB 연동**: 판정 기록·정책 데이터를 로컬 JSON에서 DB로 옮긴다. PD가 판정마다 1행 INSERT(CTRLAI-106), Console은 `store.py`만 SQL로 바꾼다(CTRLAI-141). 테이블 생성은 팀 합의 후.
4. **화면별 점검과 UI 다듬기**: Overview·Decisions·Sessions·Policy를 하나씩 보면서 문구·배치·세부 UI를 고친다.
5. **그래프**: 지금은 멈춘 호출 추이, 목적지·도구별 막대뿐이다. 관리자에게 실제로 쓸모 있는 그래프가 무엇인지 정한다 (예: 기간 비교, 규칙별 추이).
