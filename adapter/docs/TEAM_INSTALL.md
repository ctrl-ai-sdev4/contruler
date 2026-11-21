> **로컬 DB·Metadata 통합판 안내 (2026-11-12):** 이 작업 폴더에는 Hermes Metadata 수정과 사용자 식별값·DB 연속성 처리가 추가되어 있습니다. 아래의 순정 Hermes 파일 교체 절차를 그대로 적용하지 마세요. 내장 Tool 활성화·서버 영수증에는 별도 Core 반영이 필요합니다. [이번 통합 범위와 적용 방법](../../docs/HERMES_ADAPTER_MAIN_SYNC.md)을 먼저 확인하세요.

# 팀원용 설치 안내 — Hermes + CTRL+AI Adapter + Contruler (공식 진입점)

이 문서 하나만 따라 하면 자기 Hermes에 Adapter를 설치하고, 평소 `hermes chat`에서 Contruler의 통제와 영수증을 확인할 수 있습니다. 명령은 Linux/WSL Bash 기준입니다. 저장소 밖 경로나 개발자 개인 경로는 쓰지 않습니다.

- 지원 조합: Hermes **v0.22.2, 커밋 `d923a5eb`** + 이 저장소의 `adapter/` + 같은 저장소의 Contruler(EV·PD·EN·SPS).
- 2절은 **서버 운영자**, 3절부터는 **팀원**이 합니다. 인수 시험(일반 CLI)은 [TEAM_ACCEPTANCE_TEST.md](TEAM_ACCEPTANCE_TEST.md)입니다.
- 토큰·인증 URL·실제 메일/페이지 내용은 채팅·이슈·공유 문서에 붙이지 마세요.

## 1. 누가 무엇을 맡나

| 일 | 담당 | 팀원이 받는 것 |
| --- | --- | --- |
| Contruler(ARSF/EV, PD, EN) 운영 | 서버 운영자 | 접속 주소, control/result 토큰(안전한 경로로), 내장 Tool agent id, 지원 MCP 이름 목록 |
| SPS 정적 프로필(출처별 ACTIVE Catalogue) 등록 | SPS 운영자 | 지원 출처·Tool 목록, 알려진 차이(예: Notion `notion-fetch` 선택 인자) |
| Hermes Host 파일 5개 전달 | 배포 담당 | 5개 파일과 고정 해시(3.2절). 저장소의 Host 수정본에서 배포 |
| Adapter 설치·설정 | 팀원 | — |
| Notion·Google Workspace MCP 계정 연결 | 팀원(자기 계정) | 시험용 계정·합성 자료 |

Adapter 설치는 업무 계정 권한을 주지 않습니다. MCP 계정 연결과 SPS 프로필 등록은 각각 따로 해야 합니다.

## 2. 서버 운영자가 준비할 것

### 2.1 프로세스와 설정

| 구성 | 시작 | 필요한 설정 |
| --- | --- | --- |
| SPS | `cd "profile-management/Static Capability Server" && python -B -m capability_server --host 127.0.0.1 --port <SPS 포트>` | PostgreSQL(RDS) 연결은 SPS 자체 설정(`docs/POSTGRES_INTEGRATION.md`). 읽기 전용 계정 권장 |
| ARSF(EV) + PD + EN | `cd execution-evaluation/core && python -B -m runtime_api --host <bind> --port <ARSF 포트>` | 아래 환경 변수 |

ARSF 환경 변수 (`python -B -m runtime_api --print-config`로 시작 전에 확인):

| 변수 | 값 |
| --- | --- |
| `ARSF_PROFILE_SERVER_URL` | SPS 주소 |
| `ARSF_DECISION_SOURCE` | `pd-inprocess-enforce` (PD가 결정하고 EN이 지시를 만듦). 미설정이면 모든 통제가 FAILED |
| `ARSF_PD_ROOT`, `ARSF_ENFORCEMENT_PATH`, `DECISION_OPA_BIN`, `DECISION_ENTERPRISE_PATH` | `policy-decision/`, `enforcement/ctrlai_enforcement.py`, OPA 실행 파일, enterprise 데이터 |
| `ARSF_CONTROL_AUTH_TOKEN`, `ARSF_RESULT_AUTH_TOKEN`, `ARSF_PEI_AUTH_TOKEN` | 서로 다른 무작위 값. control·result는 팀원에게 전달, PEI는 운영자만 |
| `ARSF_MULTI_SOURCE_SESSIONS` | **`on`** — 한 Hermes 세션에서 내장 Tool·Notion·Google을 섞어 써도 같은 누적 상태로 평가 |
| `ARSF_BUILTIN_AGENT_ID` | SPS에 등록된 Hermes 내장 Tool 출처(`HERMES_BUILTIN`)의 agent id. 팀원 `ctrlai_builtin_agent_id`와 **같은 값** |
| `ARSF_SESSION_REGISTRY_PATH` | 재시작 보호용 파일(권장) |

준비 확인: `curl -s <ARSF>/healthz` → `UP`, `curl -s <ARSF>/readyz` → `"status": "READY"`. 시작 로그에 decision source·multi-source·builtin agent가 찍힙니다.

### 2.2 팀원이 접속하는 주소

ARSF 자체에는 TLS가 없고, Adapter는 **loopback이 아닌 평문 HTTP를 거부**합니다. 둘 중 하나로 제공합니다.

- HTTPS 역방향 프록시(인증서 검증되는 주소)를 두고 그 주소를 알려 줍니다.
- 또는 팀원이 SSH 터널로 `127.0.0.1:<로컬 포트>`에 붙게 합니다 (`ssh -N -L 19710:127.0.0.1:<ARSF 포트> <서버>`).

### 2.3 팀원에게 줄 정보

| 항목 | 예 (자리표시자) |
| --- | --- |
| Contruler 버전 | Guard 커밋 해시 |
| ARSF 주소 | `https://contruler.example` 또는 `http://127.0.0.1:19710`(터널) |
| control 토큰, result 토큰 | 비밀번호 관리자·암호화 메시지 등 운영자가 정한 경로. 채팅·메일 본문 금지 |
| 내장 Tool agent id | `ARSF_BUILTIN_AGENT_ID` 값 |
| 지원 MCP 이름 | SPS source id와 같은 Hermes MCP 서버 이름 (예: `notion`, `google_workspace`) |
| 알려진 차이 | 예: Notion `notion-fetch`는 RDS 정의에만 선택 인자 `telemetry`가 있음(정책 축 동일, 기록된 차이) |

### 2.4 서버 측 기록과 영수증

- 호출별 영수증: `GET /v1/runtime/evaluations/{evaluation_id}/receipt` (control 토큰). SPS profile, 호출 직전 상태(D1이 실은 `state.trajectory`·보유 ID 수·capability), PD 결정·규칙 ID·정책 버전, EN 지시, 정산. 인자·결과 내용·ID 값은 없습니다. 팀원 도구(5절)가 이 주소를 읽습니다.
- **메모리에만 있습니다.** ARSF를 재시작하면 사라지므로, 인수 시험 중에는 재시작하지 마세요. 팀원은 시험 직후 영수증을 받아 둡니다(도구가 로컬에 캐시).
- 운영자 전용: D1 원문 `GET .../{id}/d1`(PEI 토큰), ARSF 로그(`control read: evaluation … ALLOW/CONTINUE`, `P3 result: evaluation … state n -> n+1`).

## 3. 팀원 — 자기 Hermes 확인

### 3.1 실제로 쓰는 Hermes 찾기

```bash
hermes --version
HH="$(dirname "$(hermes config path)")"; echo "Hermes home: $HH"
HS="$HH/hermes-agent"; ls "$HS/model_tools.py" && git -C "$HS" rev-parse HEAD
```

- `hermes config path`는 `HERMES_HOME`과 `hermes -p <profile>`·고정 프로필(`active_profile`)을 반영한 실제 설정 파일을 보여 줍니다. 이후 모든 명령은 이 `$HH`를 씁니다.
- 소스가 `$HH/hermes-agent`가 아니면 Hermes가 쓰는 Python으로 찾습니다:
  `HPY="$(head -1 "$(readlink -f "$(command -v hermes)")" | sed 's/^#!//')"; "$HPY" -c 'import model_tools,os;print(os.path.dirname(model_tools.__file__))'`
- 커밋이 `d923a5eb487a17c0a68801bba9ef0f56c81040a8`가 아니면 여기서 멈추고 배포 담당에게 알리세요. 다른 버전에는 3.2의 파일을 쓰지 않습니다.

### 3.2 Hermes Host 파일 5개 (검증된 보안 패치 조합)

Upstream Hermes v0.22.2 기준은 `d923a5eb487a17c0a68801bba9ef0f56c81040a8`입니다(H2 유지).
아래 조합은 **CTRL+AI 저장소 Commit `45185725c7700c2d8f49f5f12edc56d588d51ab4`**의
`Hermes_0.22.2/hermes-agent/`에 포함돼 있습니다. 설치된 upstream Hermes Git HEAD를 이 값으로 바꾸지 않습니다.
배포 산출물에는 아래 상대 경로를 유지한 Host 5개 파일 전부와 별도 Adapter Plugin 파일 전체(3.3)를 포함합니다.
새 배포 자동화는 검증되지 않았으며 아래는 수동 적용 절차입니다.

| Host 소스 루트 기준 배포 경로 | 검증된 SHA-256 (CRLF는 LF로 정규화) |
| --- | --- |
| `model_tools.py` | `a84868f3a95fbc661976b13a45bbe2cfe9d4d6af1c1cb45c28ae1aa9f3fa5947` |
| `agent/tool_executor.py` | `f610a4cc79de8400fe7be9a4296b7636417695258599c235c35bf918abbf23e7` |
| `agent/agent_runtime_helpers.py` | `53bedfc3343044c128837d6867c2b96f99cc29b58a84c680f9fb5c65c5b1fa23` |
| `tools/registry.py` | `394a814ddd2beb2124c98d71cf7d3243fcd93e79a5f011535180114db67b1624` |
| `agent/inline_tool_executors.py` | `f107cd0f16ffa05cb67f508a0447c9c2f5598a0851f4c0f0f0dc1fc2711126e3` |

근거는 Registry/async/MCP 경계 집중 검증 154 PASS와 전체 Adapter 회귀
1047 PASS / 299 SKIP / 기존 H3 1 FAIL입니다. fail-closed, Host async 위임·정리,
Runtime 최종 게이트, Registry 재등록 우회 차단을 포함합니다. Permit 1회 소비는 Adapter와 함께 검증됐습니다.
해시 일치는 검토된 바이트의 무결성을 뜻하며 보안 속성 전체나 실환경 E2E를 단독 증명하지 않습니다.
과거 3개 파일 패치와 버전 혼합은 지원하지 않습니다.

H3는 5개 모두 PATCHED일 때만 PASS입니다. ORIGINAL(확인된 과거 원본), OTHER(미확인/변조),
MISSING 중 하나라도 있으면 FAIL입니다. 추가 두 파일의 원본 해시는 인증되지 않았으므로 OTHER로 표시합니다.
Plugin 파일 동일성은 별도 P1 검사이며 Host H3를 대신하지 않습니다.

Hermes를 종료하고, 신뢰할 수 있는 배포 묶음의 Host 루트를 `$PATCH`로 지정합니다.
먼저 아래 읽기 전용 검사로 배포 묶음의 H3 PASS를 확인합니다.

```bash
# 저장소 루트에서 실행; PATCH는 위 표의 상대 경로를 보존한 Host 묶음입니다.
python3 - "$PATCH" <<'PY'
import importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("check", "adapter/tools/ctrlai_install_check.py")
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
r = m.Report(); m.check_patch(r, Path(sys.argv[1])); print(r.items)
raise SystemExit(1 if r.failed else 0)
PY
```

위 검사가 PASS일 때만 기존 설치본 5개를 모두 백업한 뒤 전부 적용합니다. Hermes는 계속 중지 상태로 둡니다.

```bash
( set -eu
  B="$HH/ctrlai_hermes_backup_$(date -u +%Y%m%dT%H%M%SZ)"
  mkdir -p "$B/agent" "$B/tools"
  for rel in model_tools.py agent/tool_executor.py agent/agent_runtime_helpers.py tools/registry.py agent/inline_tool_executors.py; do
    cp -p "$HS/$rel" "$B/$rel"
  done
  for rel in model_tools.py agent/tool_executor.py agent/agent_runtime_helpers.py tools/registry.py agent/inline_tool_executors.py; do
    cp "$PATCH/$rel" "$HS/$rel"
  done
  printf 'backup: %s\n' "$B"
)
python3 adapter/tools/ctrlai_install_check.py --hermes-home "$HH" --hermes-src "$HS"
```

설치 점검에 FAIL이 있으면 Hermes를 시작하지 않습니다. `$B`는 출력된 실제 백업 경로로 지정합니다.
복구는 Hermes 중지 상태에서 백업의 5개 파일을 **모두** 원래 상대 경로로 복사하고 백업과 동일한지 확인합니다.
백업이 구형 조합이면 복구 후에도 현재 H3는 FAIL이며 CTRL+AI 통제 환경으로 재개하면 안 됩니다.
업데이트 전에는 upstream과 호환되는 원본 백업 여부를 확인하고 다른 버전 파일을 덮어쓰지 않습니다.
실제 설치·복구와 ESCALATE E2E는 별도 검증 대상입니다. Notion·Google 연결 설정은 변경하지 않습니다.

### 3.3 Adapter 배치

저장소 루트에서 실행합니다. 대상은 `$HH/plugins/ctrlai_adapter/`이고, 그 안에 `plugin.yaml`과 `.py` 파일 전체가 바로 들어가야 합니다(하위 폴더 없이).

```text
$HH/plugins/ctrlai_adapter/
├── plugin.yaml
├── __init__.py  request.py  pre_intake.py  guard_control.py  guard_loop.py  receipts.py
├── hermes_registry.py  allow_hook.py  terminal_resume.py  terminal_identity.py
└── mock_transport.py  policy_transport.py  g3_trial.py  synthetic_terminal.py
```

신규 설치:

```bash
( set -eu; src=adapter/hermes_plugin/ctrlai_adapter; dst="$HH/plugins/ctrlai_adapter"
  test -f "$src/plugin.yaml"; [ ! -e "$dst" ] || { echo "already installed: use the update block"; exit 1; }
  mkdir -p "$dst"; cp "$src"/*.py "$src/plugin.yaml" "$dst/"; ls "$dst" )
```

업데이트(기존 설치를 날짜 붙은 폴더로 보존한 뒤 덮어씀):

```bash
( set -eu; src=adapter/hermes_plugin/ctrlai_adapter; dst="$HH/plugins/ctrlai_adapter"
  bak="$HH/plugins_backup/ctrlai_adapter_$(date -u +%Y%m%dT%H%M%SZ)"; mkdir -p "$(dirname "$bak")"
  cp -a "$dst" "$bak"; cp "$src"/*.py "$src/plugin.yaml" "$dst/"; echo "previous: $bak" )
```

Windows에서 받은 저장소를 WSL에서 복사하면 줄 끝이 CRLF일 수 있습니다. 동작에는 문제가 없고, 점검 도구는 줄 끝을 맞춰 비교한 뒤 경고만 냅니다.

활성화: `hermes plugins enable ctrlai_adapter` (처음이면 권한 동의를 묻습니다) → `hermes plugins list` → `hermes plugins doctor ctrlai_adapter --ci`.

### 3.4 설정

먼저 백업: `cp -p "$HH/config.yaml" "$HH/config.yaml.before-ctrlai-$(date -u +%Y%m%dT%H%M%SZ)"`. 그다음 `hermes config edit`로 열어 **기존 `plugins:` 아래에** 다음을 합칩니다(`plugins:`가 두 번 생기지 않게). 모델·계정·MCP 설정은 그대로 둡니다.

```yaml
plugins:
  enabled: [ctrlai_adapter]          # 이미 목록이 있으면 항목만 추가
  entries:
    ctrlai_adapter:
      settings:
        ctrlai_execution_mode: guard_control
        ctrlai_arsf_url: "<운영자가 준 ARSF 주소>"
        ctrlai_control_token: "<control 토큰>"
        ctrlai_result_token: "<result 토큰>"
        ctrlai_builtin_agent_id: "<운영자가 준 내장 Tool agent id>"
        # ctrlai_builtin_tools: [read_file]   # 선택: 처음에는 일부 내장 Tool만
        ctrlai_receipt_dir: "<$HH 절대 경로>/ctrlai_receipts"
tools:
  tool_search:
    enabled: "off"                    # MCP Tool을 모델에 직접 노출 (아래 설명)
```

| 설정 | 의미 |
| --- | --- |
| `guard_control` | Tool 실행 전에 Contruler 결정을 받고 ALLOW/CONTINUE일 때만 한 번 실행. 실행·미실행을 정산하고 ACK를 확인 |
| `ctrlai_result_token` | 정산(guard loop)에 필요. 없으면 내장 Tool 통제와 영수증이 켜지지 않음 |
| `ctrlai_builtin_agent_id` | 켜면 Registry로 실행되는 Hermes 내장 Tool도 Contruler로 보냄. 없으면 내장 Tool은 모두 전송 없이 차단 |
| `ctrlai_builtin_tools` | 목록을 주면 **목록 밖 내장 Tool은 Contruler에 보내지 않고 차단**(실행되지 않음, 영수증 줄도 없음). 목록이 없으면 Adapter가 식별하는 모든 내장 Tool |
| `ctrlai_receipt_dir` | 호출마다 로컬 영수증 한 줄(5절). 절대 경로 |
| `tool_search: off` | 켜져 있으면 모델이 `tool_search` 등 브리지 Tool을 먼저 부르는데, 이 브리지는 통제 대상 프로필이 없어 차단됩니다. 시험은 `off`로 합니다 |

통제되지 않는 것(차단됨): `memory`, `todo_list`, `clarify`, `delegate_task`, `session_search` 등 agent-loop Tool, 다른 Plugin의 Tool, SPS 프로필이 없는 Tool. 이들은 실행되지 않고 오류가 모델에 돌아갑니다. 지원 범위를 이보다 넓게 말하지 않습니다.

### 3.5 MCP 연결 확인

```bash
hermes mcp list
hermes mcp test <서버 이름>
```

- Hermes MCP 서버 **이름이 SPS source id와 같아야** 합니다(예: `notion`, `google_workspace`). Adapter는 이 이름을 `mcp_server_id`로 보내고, 다르면 Contruler가 프로필을 찾지 못해 실행되지 않습니다.
- 계정 연결은 각 MCP의 안내대로 자기 계정으로 합니다(`hermes mcp login <이름>` 등). 개인 OAuth 파일을 다른 사람에게 복사하지 않습니다.

### 3.6 설치 점검

```bash
"$HPY" adapter/tools/ctrlai_install_check.py --hermes-home "$HH" --hermes-src "$HS" \
  --expect-mcp notion google_workspace --check-server
```

(`$HPY`는 3.1의 Hermes Python. PyYAML이 있으면 시스템 `python3`도 됩니다.) 토큰 값은 출력하지 않습니다. `RESULT PASS`가 목표입니다.

| 줄 | 확인 |
| --- | --- |
| H1–H3 | 홈, 소스 커밋, 패치 5개 |
| P1 | 설치된 플러그인 파일 = 이 저장소 |
| C1–C2 | 활성화, `guard_control`, 주소(HTTPS 또는 loopback), 토큰 SET·서로 다름, agent id, 영수증 폴더 |
| M1 | MCP 이름 = SPS source id |
| S1 | `/healthz` UP, `/readyz` READY |

## 4. 첫 실행에서 무엇을 보면 되나

새 터미널에서 `hermes chat`을 열고 평소처럼 요청합니다. 그다음 `hermes logs`(또는 `$HH/logs/agent.log`)에서 같은 시각의 줄을 찾습니다.

| 단계 | 로그 줄 (`agent.log`) | 뜻 |
| --- | --- | --- |
| 설정 수락 | `CTRL+AI guard control: configured …`, `CTRL+AI guard loop: configured …` | 플러그인이 `guard_control`+loop로 시작. 없거나 `setting refused`면 설정 오류(모든 Tool 차단) |
| 서버 접수 | `CTRL+AI PRE intake: receipt evaluation=eval-… status=RESOLVING_PROFILE outcome=accepted` | ARSF가 PRE를 받음. **접수일 뿐 허가가 아님** |
| 정책 판단 | `CTRL+AI guard control: … evaluation=eval-… decision=ALLOW directive=CONTINUE` | Contruler의 실제 결정(ALLOW/DENY/ESCALATE/TRANSFORM) |
| Handler | 결과가 대화에 나오면 진입, `control=deny`·`control=user_decision_unsupported` 오류면 미진입 | 영수증의 `handler.entries` 1/0 |
| 정산·ACK | `CTRL+AI guard loop: callback ACKED (RESULT_RECORDED) … execution=EXECUTED` 또는 `NOT_EXECUTED` | 다음 평가의 상태에 반영됨 |

`pre_intake` 모드의 HTTP 202는 "접수"만 뜻하고 Tool을 실행하지 않습니다. 팀원 설정은 `guard_control`입니다.

## 5. 영수증

```bash
"$HPY" adapter/tools/ctrlai_receipt.py list --hermes-home "$HH"
"$HPY" adapter/tools/ctrlai_receipt.py show latest --hermes-home "$HH" --json "$HH/ctrlai_receipts/last_view.json"
```

- 로컬(팀원 PC, `ctrlai_receipt_dir/<세션>.jsonl`): Hermes 세션 ID + `tool_call_id` → `evaluation_id`, 출처, Adapter가 받은 결정, Handler 진입, 실행·미실행, ACK.
- 서버(ARSF 메모리, `…/receipt`): SPS 프로필, 호출 직전 상태, PD 규칙·결정, EN 지시. 도구가 control 토큰으로 받아 `<세션>.server.json`(0600)에 캐시합니다.
- 두 기록을 잇는 키는 **`evaluation_id`**(그리고 세션·호출 ID)입니다. 세션 ID는 `hermes sessions list`의 ID와 같습니다.
- "What each call left for the next evaluation" 줄이 세션 영수증입니다. 예: `NOT_EXECUTED history only` (미실행 이력만 전달), `EXECUTED, returned sensitivity carried: PERSONAL->…` (반환 민감도 전달). 마지막 호출은 다음 평가가 없으므로 `NOT_OBSERVED`입니다.
- 증거 범위: `EXECUTED`는 Adapter가 Handler 호출을 관측하고 ARSF가 정산을 기록했다는 뜻입니다. 외부 서비스에서 작업이 끝났다는 증거는 아닙니다. ESCALATE로 보류된 호출을 승인 후 재개하는 기능은 이 버전에 없습니다.
- 영수증 파일을 공유할 때는 `show`의 표만 붙이세요. 원문 메일·페이지·토큰은 영수증에 없지만, 세션 ID와 평가 ID는 내부 식별자이므로 공유 범위를 팀 안으로 둡니다.

## 6. 되돌리기

1. Hermes 종료.
2. `hermes plugins disable ctrlai_adapter` (또는 백업한 `config.yaml`로 복원).
3. 3.3 업데이트에서 만든 `plugins_backup/…` 폴더로 되돌리거나 `$HH/plugins/ctrlai_adapter`를 지웁니다(본인 판단).
4. 3.2 복구 절차로 Hermes Host 5개 파일 백업 복원.
MCP 계정 연결은 그대로 남습니다.
