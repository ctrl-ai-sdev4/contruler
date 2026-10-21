# CTRL+AI Guard 통합 테스트 — 재현 가이드 및 결과

> **과거 검증 기준:** 2026-10-20 · Jira `CTRLAI-120` · `test/guard-integration` 브랜치 · 테스트 코드 커밋 `8384eec`
> **기록 당시 상태:** 로컬 테스트·커밋 완료, GitHub Push 전이었습니다. 현재 원격의 상태를 나타내는 문장은 아닙니다.
> **2026-10-22 문서 보완:** 로컬 HEAD는 안내 문서 커밋 `e763c438`입니다. 아래 41 PASS는 과거 결과이며 이번 문서 갱신에서 재실행하지 않았습니다. 이후 별도 승인으로 실행한 경로·Bridge·Dispatch 회귀는 아래에 분리했습니다. 원격 HEAD는 이번 문서 작업에서 조회하지 않았습니다.

**이 문서는 합성 MCP 요청 기반 통합 테스트 안내입니다.** 이후 개발한 두 내장 Tool Bridge와 실제 Hermes 자연어 비교 데모는 **[Hermes 실행 전 통제 재현 안내](HERMES_REPRODUCTION.md)**를 참고하세요. 해당 재현에는 함께 공유할 Adapter·Bridge 및 PD `ASSUMED` Schema 변경이 필요합니다. Metadata 소스는 사용자 홈 기본값 또는 import 전 `CTRLAI_HERMES_SOURCE_ROOT`로 지정합니다. `HERMES_HOME`과는 별개이며, 다른 팀원 PC 전체 재현은 아직 미검증입니다. 이 문서의 합성 MCP 결과와 실제 Hermes 실증을 하나의 E2E 검증으로 합치지 않습니다.

## 2026-10-22 경로 변경 후 별도 회귀

| 구간 | 실제 최종 결과 | 범위 |
|---|---:|---|
| Hermes 소스 경로 | 13 PASS | 경로 규칙, Metadata 이동·해시 보존, 격리 child의 환경 초기화 후 경로·builtin_identity 로딩 |
| Bridge 5개 파일 재검증 | 51 PASS | 합성 요청과 실제 EV·D1·PD/OPA·EN 및 loopback HTTP |
| 독립 Hermes Dispatch | 3 PASS | 실제 Hermes Dispatch 소스와 메모리 Guard 응답·Handler |
| 위 세 구간 합계 | 67 PASS | 서로 다른 검증 단계의 사례 수이며 E2E 수가 아님 |
| HTTP Dispatch — 별도 기록 | 2 PASS | 실제 loopback HTTP·EN, 합성 PD DENY, 메모리 Handler |

각 최종 실행은 FAIL/ERROR/SKIP 0, 종료 코드 0입니다. HTTP 관련 최초 샌드박스 실행에는 소켓 생성 `PermissionError: [Errno 1] Operation not permitted`가 있었고, 해당 파일/메서드별 권한 승인 후 같은 명령을 재실행해 통과했습니다. 최초 오류를 삭제하거나 재시도를 중복 합산하지 않습니다.

과거 Adapter 206 PASS·PD 47 PASS는 변경 후 재실행 결과가 아닙니다. **변경 후 Adapter 전체 회귀는 미실행**입니다. 이번 문서 작업에서도 추가 테스트는 실행하지 않았습니다. 명령과 최초 오류·재실행 구분은 [Hermes 재현 안내 10절](HERMES_REPRODUCTION.md#10-기존-테스트-명령과-과거-결과) 및 [경로 변경 이력](HERMES_SOURCE_PATH_CHANGELOG.md)을 참고하세요. 아래 기존 합성 MCP 절차와 41 PASS 기록은 보존합니다.

## 1. 무엇을 테스트했나요?

AI Agent가 Tool을 실행하기 **전에**, Guard가 정책을 판단하고 허용·차단 결과를 돌려주는 연결을 확인했습니다.

```text
Adapter HTTP Transport → Guard 개발용 Receiver → 임시 Processor
                                               └→ EV → D1 → PD + OPA → EN
                                                                  ↓
                                                ALLOW/CONTINUE 또는 DENY/BLOCK
                                                                  ↓
                                                   Adapter HTTP 응답 검증
```

- **EV(실행 평가):** Tool 요청을 분석하고 정책 판단 근거를 구성합니다.
- **D1:** EV의 결과를 PD에 전달하는 데이터 형식입니다.
- **PD(정책 판단):** 정책에 따라 ALLOW·DENY 등의 결정을 내립니다.
- **OPA:** PD가 정책 규칙을 계산할 때 쓰는 오픈소스 정책 엔진입니다.
- **EN(실행 통제):** ALLOW/DENY를 CONTINUE/BLOCK 지시로 처리합니다.

**검증 대상은 합성(SYNTHETIC) MCP Tool 요청입니다.** 실제 Hermes·Gmail·AWS는 실행하지 않았습니다.

## 2. 같은 환경 준비하기

### 실제 사용한 환경

| 항목 | 테스트 당시 버전·설정 |
|---|---|
| 운영체제 | WSL Ubuntu 26.04.1 LTS, x86_64 |
| Python | `/usr/bin/python3` → 3.14.4 |
| 테스트 가상환경 | `~/.venvs/ctrlai-pd-uv` (`uv`로 생성) |
| pytest / jsonschema | 9.1.1 / 4.26.0 |
| OPA | 1.21.2, Linux amd64 |
| 저장소 | 비공개 GitHub `ctrl-ai-sdev4/guard` |

**아래 명령은 Ubuntu/WSL Linux x86_64 기준**입니다. 팀원 PC의 OS·Python 버전이 다르면 결과도 달라질 수 있습니다. 프로젝트·Hermes 환경을 변경하지 않고 사용자 홈에 테스트 도구만 설치합니다.

### ① 코드 준비

이미 `guard`를 Clone했다면 해당 폴더에서 실행하세요. 저장소가 없다면 접근 권한을 확인하고 `git clone https://github.com/ctrl-ai-sdev4/guard.git ~/projects/guard`로 받은 다음 진행합니다.

```bash
cd ~/projects/guard
git status --short --branch          # 미커밋 변경이 없을 때 진행
git fetch origin
git switch --track origin/test/guard-integration
git rev-parse --short HEAD            # 받은 커밋을 기록. 8384eec는 과거 테스트 코드 기준
```

로컬에 같은 브랜치가 이미 있다면 `git switch test/guard-integration`을 사용합니다. 위 Fetch·브랜치 전환은 팀원이 자신의 작업 상태를 확인한 뒤 수행하는 준비 절차이며, 이번 문서 작성에서는 실행하지 않았습니다. 원격 브랜치의 존재와 실제 HEAD는 접근 권한을 갖춘 환경에서 확인하세요. `8384eec`는 테스트 코드, `e763c438`은 기존 안내 문서가 추가된 커밋입니다. 이후 공유 후보가 반영되면 HEAD는 달라질 수 있습니다. 다른 경로에 Clone했다면 `cd` 경로만 바꿔 주세요.

### ② OPA 설치 및 검증

```bash
OPA_DIR="$HOME/.local/opt/ctrlai/opa/v1.21.2"
mkdir -p "$OPA_DIR"
curl -fL -o "$OPA_DIR/opa_linux_amd64" \
  https://github.com/open-policy-agent/opa/releases/download/v1.21.2/opa_linux_amd64
curl -fL -o "$OPA_DIR/opa_linux_amd64.sha256" \
  https://github.com/open-policy-agent/opa/releases/download/v1.21.2/opa_linux_amd64.sha256
(cd "$OPA_DIR" && sha256sum -c opa_linux_amd64.sha256)
chmod 755 "$OPA_DIR/opa_linux_amd64"
ln -s opa_linux_amd64 "$OPA_DIR/opa"    # 최초 설치 시에만
PATH="$OPA_DIR:$PATH" opa version
```

**기대 결과:** `opa_linux_amd64: OK`, `Version: 1.21.2`. 공식 바이너리 SHA-256은 `6cfd797fba23e1ce91f0fabd57c92a8a15d47502c5ac4d603aa31c21e4df5314`입니다. 이미 OPA가 설치됐다면 중복 설치하지 말고 버전만 확인합니다.

### ③ 별도 Python 가상환경 구성

`uv`는 가상환경과 패키지를 관리하는 도구입니다. 원래 테스트 환경에는 이미 설치되어 있었습니다. 없는 경우 [uv 공식 설치 안내](https://docs.astral.sh/uv/getting-started/installation/)를 참고하세요. 기존 Python이나 Hermes에는 설치하지 않습니다.

```bash
export PATH="$HOME/.local/bin:$PATH"    # uv가 여기에 설치된 경우
command -v uv
VENV="$HOME/.venvs/ctrlai-pd-uv"
mkdir -p "$HOME/.venvs"
uv venv --python /usr/bin/python3 --no-python-downloads --no-config "$VENV"
uv pip install --no-config --python "$VENV/bin/python" \
  'pytest==9.1.1' 'jsonschema==4.26.0'
"$VENV/bin/python" --version
"$VENV/bin/python" -B -m pytest --version
"$VENV/bin/python" -B -c \
  'from importlib.metadata import version; print("jsonschema:", version("jsonschema"))'
```

**기대:** Python 3.14.4 / pytest 9.1.1 / jsonschema 4.26.0. **가상환경 디렉터리가 이미 있으면 `uv venv`는 생략**하고 버전을 확인합니다. 이 방법은 `python3-venv` 시스템 패키지를 설치하지 않아도 실제로 동작했습니다.

### ④ 테스트 전에 한 번 설정

**매번 새 터미널을 열 때** 아래 설정을 다시 적용합니다.

```bash
cd ~/projects/guard
export PATH="$HOME/.local/opt/ctrlai/opa/v1.21.2:$PATH"
export PYTHONDONTWRITEBYTECODE=1
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
PY="$HOME/.venvs/ctrlai-pd-uv/bin/python"
opa version
"$PY" -B -m pytest --version
```

## 3. 테스트 실행하기

아래 명령을 **위에서 아래로 한 구간씩** 실행하고, 각 결과가 `OK` 또는 `passed`인지 확인합니다. `-B`는 Python 캐시 생성을 억제하고 `-p no:cacheprovider`는 pytest 캐시를 비활성화합니다.

```bash
# ① EN 단위 — 기대: 13 tests / OK
(cd enforcement && /usr/bin/python3 -B -m unittest discover \
  -s tests -p 'test_allow_deny.py' -v)

# ② Adapter ↔ Receiver ↔ EN — 기대: 5 tests / OK
/usr/bin/python3 -B -m unittest discover \
  -s adapter/tests -p 'test_allow_receiver_integration.py' -v

# ③ 실제 PD → OPA → EN — 기대: 6 passed
(cd policy-decision && "$PY" -B -m pytest -p no:cacheprovider \
  tests/test_enforcement_compat.py -v -rs)

# ④ 저장된 EV 평가 결과 → PD → EN — 기대: 10 passed, 3 deselected
(cd policy-decision && "$PY" -B -m pytest -p no:cacheprovider \
  tests/test_demo_integration.py -k 'not live_arsf' -v -rs)

# ⑤ 실제 EV 평가 → PD → EN — 기대: 3 passed
(cd policy-decision && "$PY" -B -m pytest -p no:cacheprovider \
  tests/test_demo_integration.py::test_scenario_live_arsf -v -rs)

# ⑥ 신규 Guard HTTP 통합 — 기대: Ran 4 tests / OK
"$PY" -B -m unittest discover \
  -s integration_tests -p 'test_guard_processor_integration.py' -v
```

### 기록된 결과와 의미 (2026-10-20)

| 구간 | 결과 | 쉽게 말하면 |
|---|---|---|
| ① EN 단위 | **13/13 PASS** | EN이 허용·차단 결과를 규칙대로 만드는지 확인. **PD 응답은 가짜 입력** |
| ② Adapter↔Receiver↔EN | **5/5 PASS** | 실제 localhost HTTP 송수신·응답 검증 확인. **PD 판단은 가짜 응답** |
| ③ PD→OPA→EN | **6/6 PASS** | **실제 정책 평가** 결과가 EN에서 올바르게 처리되는지 확인. EV·HTTP 제외 |
| ④ 저장된 EV 결과 데모 | **10/10 PASS** | 저장된 Gmail 평가 결과가 D1·PD·OPA·EN을 지나 예상 판단과 일치. **3개는 의도적으로 제외** |
| ⑤ 실제 EV 포함 데모 | **3/3 PASS** | 실제 EV부터 정책 판단까지 확인. Tool 결과는 **JSON 시나리오의 모의 데이터** |
| ⑥ 신규 Guard HTTP 통합 | **4/4 PASS** | 실제 HTTP와 **실제 EV·PD·OPA·EN**을 임시 Processor로 연결해 검증 |
| **합계** | **41/41 PASS** | **서로 다른 여섯 구간의 테스트 통과 수 합계**. Guard 운영 기능 전체 검증은 아님 |

④의 `3 deselected`는 실패가 아니라 ⑤에서 별도로 실행한 테스트입니다. ⑥은 4개를 각각 실행한 뒤 **한 번에 재실행해 `Ran 4 tests in 1.259s / OK`**를 확인했습니다. 이 결과는 실제 터미널 로그 기준이며, 문서를 만들면서 재실행하지 않았습니다.

### 신규 테스트 ⑥의 네 가지 사례

| 요청·상황 | 기대 결과 | 의미 |
|---|---|---|
| Gmail 검색 | `ALLOW → CONTINUE` | 허용 요청과 원본 요청 ID가 HTTP로 정상 전달됨 |
| Gmail 라벨 삭제 | `DENY → BLOCK` | 데모 정책 `AUTH-HB-020`이 삭제 요청을 금지함 |
| PD 정책 파일 누락 | 응답 오류 | PD 오류를 정상적인 ALLOW 또는 DENY로 위장하지 않음 |
| 동일 Processor의 두 번째 호출 | 재사용 거부 | 단일 요청 제한 확인. 두 번째 호출은 **HTTP가 아닌 함수 직접 호출** |

정책 파일 누락 사례에서 출력되는 `Enterprise 설정 로드 실패: .../__missing_guard_integration_policy__.json`은 **의도된 오류**입니다. 파일을 실제로 지우지 않았습니다. 임시 Processor는 Tool을 실행하지 않고, `ALLOW`만으로 EV의 실행 후 상태를 `EXECUTED` 처리하지 않습니다.

## 4. 어디까지 검증된 건가요?

아래는 2026-10-20 합성 MCP 시험의 검증 범위입니다. 이후 Hermes 현장 실증과 현재 남은 한계는 [Hermes 재현 안내](HERMES_REPRODUCTION.md)에서 별도로 구분합니다.

**검증됨:** 합성 MCP의 **단일 실행 전 요청**에 대해 실제 EV→PD·OPA→EN과 Adapter HTTP Transport가 연결되고, 허용·차단·PD 준비 실패를 구분했습니다. 원본 `request_id`, `session_id`, `call_id` 일치와 실행 후 상태 미반영도 확인했습니다.

**아직 아님:** 실제 Hermes Hook 등록·실제 Gmail Tool 실행 및 차단, Static Profile Server/AWS DB 조회(이번에는 **로컬 Metadata 분류**), 연속 호출 상태 관리, 실제 POST Commit, ESCALATE/TRANSFORM 집행, 운영용 Failure API 및 실제 인증·권한 경계 검증. Profile·Boundary 식별자는 **테스트용 값**입니다.

따라서 결과를 **“Guard 완성”이 아닌 “단일 Tool 요청의 로컬 실행 전 HTTP 통합 경로 검증”**으로 표현해야 합니다. 임시 Processor는 운영 서비스가 아닙니다.

## 5. 자주 발생하는 오류

| 상황 | 확인 방법 |
|---|---|
| OPA가 없어 테스트가 `SKIP`됨 | 2-④의 `PATH` 설정과 `opa version` 확인. **SKIP은 PASS가 아닙니다.** |
| `No module named pytest/jsonschema` | `"$PY"`가 별도 가상환경의 Python인지, 패키지 설치가 되었는지 확인 |
| HTTP 테스트에서 `PermissionError: [Errno 1]` | 실제로 제한된 Codex 샌드박스에서 소켓 생성이 막힌 적 있음. 일반 WSL 터미널에서 재확인 |
| `__missing_guard_integration_policy__.json` 출력 | ⑥의 PD 장애 테스트가 의도적으로 발생시킨 로그인지 확인 |
| `integration_tests`가 없음 | 받은 브랜치/커밋과 파일 포함 여부 확인. 미추적·미커밋인 신규 Hermes 파일은 원격 반영 전까지 GitHub에서 받을 수 없음 |

**테스트 소스:** `enforcement/tests/test_allow_deny.py`, `adapter/tests/test_allow_receiver_integration.py`, `policy-decision/tests/test_enforcement_compat.py`, `policy-decision/tests/test_demo_integration.py`, `integration_tests/temporary_guard_processor.py`, `integration_tests/test_guard_processor_integration.py`
**공식 참고:** [OPA v1.21.2 릴리스](https://github.com/open-policy-agent/opa/releases/tag/v1.21.2) · [OPA 문서](https://www.openpolicyagent.org/docs) · [uv 공식 설치](https://docs.astral.sh/uv/getting-started/installation/)
