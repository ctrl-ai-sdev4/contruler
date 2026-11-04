# Contruler Console (Admin Console)

고객 보안 관리자가 Agent의 Tool 판정 기록을 보고(Overview·Decisions·Sessions), 회사 정책 초안을 올려 PD 규칙으로 검증받는 화면.
서버 렌더링(FastAPI + Jinja2), 브라우저 쪽 JS 라이브러리 없음.

- 설계: Notion "admin-console-server-api" (페이지 주소, store 함수, DB 테이블)
- 화면 기준: `docs/figma/*.png`
- 협업 규칙(커밋·브랜치·PR): 저장소 루트의 `CONTRIBUTING.md`

## 준비물

- Python **3.10 이상** (3.13에서 확인). macOS·Linux·Windows 모두 같은 코드로 동작한다.
- 저장소 전체. Console은 옆 폴더 `policy-decision/`을 읽는다 (아래 "폴더와 의존").

## 폴더와 의존

```
<저장소 루트>/
├─ admin-console/            ← 모든 명령은 이 폴더에서 실행
│  ├─ console/               app.py(주소) · store.py(조회·저장, 화면은 이것만 부름) · templates/ · static/
│  ├─ fixtures/              decisions.json(시연용 판정 41행) · policy_versions.json · policy_applies.json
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
| `CONSOLE_DATA_DIR` | 배포 시 예 | 정책 버전·적용 기록 JSON 폴더 (기본 `fixtures/`). 초안을 여기에 쓰므로 쓰기 가능하고 재배포에도 남는 곳(볼륨) |
| `CONSOLE_INSECURE_COOKIE` | 아니오 | `1`이면 http에서도 쿠키를 보낸다. 로컬 전용, 배포에서는 설정하지 않는다 |

운영에서 시크릿(`CONSOLE_PASSWORD_HASH`, `CONSOLE_SECRET`)은 Secrets Manager로 넣는다.

## 배포

```bash
cd admin-console
python -m pip install -r requirements.txt
# 첫 배포만: requirements 설치 후, fixtures/policy_*.json 두 파일을 $CONSOLE_DATA_DIR 로 복사 (이미 있으면 덮지 않는다)
python -m uvicorn console.app:app --host 0.0.0.0 --port 8000 --workers 1 --proxy-headers --forwarded-allow-ips '<프록시 IP>'
```

- **worker 1개**: 정책 초안 번호를 프로세스 안 잠금으로만 막는다 (`store.create_version`의 shortcut). DB로 옮기면(CTRLAI-141) 풀린다.
- **HTTPS 필수**: 쿠키는 HTTPS에서만 보낸다. 앞단(ALB·nginx)에서 TLS를 끝내고 `X-Forwarded-*`를 넘긴다.
- **IP 허용 목록 필수**: 로그인 실패 잠금이 없다 (설계 13절). 보안 그룹·앞단에서 막는다.
- **업로드 크기**: 앱이 정책 파일을 256KB(+폼 여유 64KB)로 막지만, 앞단에도 본문 크기 제한을 둔다.
- **상태 확인**: `GET /login`이 200이면 켜진 것.
- 글꼴(Pretendard, SIL OFL)은 `console/static/fonts/`에 들어 있어 외부 CDN이 필요 없다.

배포 위치·시크릿·IP 목록은 팀 합의 항목이다 (설계 14절 8번).

## 데이터

- **판정 기록**: 지금은 DB 연결 전이라 `fixtures/decisions.json`을 메모리에 올린다. 이 파일은 PD로 EV의 고정 시나리오를 돌려 만든 실제 판정 행이다.
  실제 연동은 PD가 판정마다 `audit.decisions`에 1행 INSERT하고(CTRLAI-106), `store.py`의 조회 함수만 SQL로 바꾼다(CTRLAI-141). 화면과 `app.py`는 그대로.
- **시연용 판정 다시 만들기**: PD 브랜치(`feat/policy-decision-engine`)의 policy-decision 폴더에서
  `python tools/export_audit_rows.py --out <admin-console 경로>/fixtures/decisions.json`
- **정책 버전·적용 기록**: `$CONSOLE_DATA_DIR/policy_versions.json`, `policy_applies.json`. 적용 중 = 가장 최근 적용 기록. 올린 버전은 고치거나 지우지 않는다.
- **초안 검증**: PD의 `adapter.config` 검사(`load` + `inspect_policy`)를 그대로 부른다 (`console/policy_check.py`, `jsonschema` 필요).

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
- 서버 1개(worker 1개) 기준. 로그인은 계정 1개 임시 로그인이고 실패 잠금이 없다.
- 승인 요청이 실제로 승인됐는지, EN이 실행했는지는 판정 기록에 없어서 화면에 없다 (설계 15절 나중 후보).
