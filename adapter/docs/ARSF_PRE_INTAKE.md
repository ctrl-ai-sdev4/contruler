# ARSF PRE 접수 모드(`pre_intake`): Hermes → Adapter → 로컬 ARSF → Static Profile Server

작성 2026-10-29. 대상 코드 `hermes_plugin/ctrlai_adapter/pre_intake.py`, `__init__.py`(모드 선택), 시험 `tests/test_pre_intake.py`. 변경 이유는 [CHANGELOG](../CHANGELOG.md), 설치·사용 안내는 [README](../README.md), MCP 식별은 [HERMES_MCP_COMPATIBILITY.md](HERMES_MCP_COMPATIBILITY.md).

## 요약

| 구분 | 상태 |
| --- | --- |
| 로컬 연결 코드 | **구현 완료.** `ctrlai_execution_mode: pre_intake` + `ctrlai_arsf_url` |
| Adapter 요청 ↔ ARSF(catalogue-1.1) ↔ Profile Server ↔ PEI/D1 | **격리 환경에서 확인**(2026-10-29, Profile Server는 JSON fixture 저장소) |
| 로컬 Profile Server ↔ 기존 AWS DB 조회 | **미확인.** 검증 환경(작업 VM)에서 RDS 5432 포트가 차단됨. 사용자 PC용 절차는 별도 보고서 참조 |
| 실제 사용자 Hermes 설치본 | **미확인** |
| 202 처리 범위 | 접수 기록만. 결과 callback·DE·Enforcement 연동 없음 |

**202와 PEI_READY는 실행 허가가 아닙니다.** 이 모드의 Hook은 항상 Tool을 차단하고, 메시지에 "PRE intake trial: Tool not executed"와 접수 결과(`intake=<outcome>`)를 남깁니다. "DE가 DENY했다"는 뜻이 아닙니다.

## 1. 설정

Hermes 설정 `plugins.entries.ctrlai_adapter.settings` (Plugin 로딩 시 1회 읽음):

| 키 | 값 | 비고 |
| --- | --- | --- |
| `ctrlai_execution_mode` | `pre_intake` | 다른 값은 기존 동작(없음/`legacy`=관측, `policy`=200 ALLOW 계약, 그 밖=전부 차단) |
| `ctrlai_arsf_url` | ARSF 기본 주소 | 허용 형식: `http://127.0.0.1[:port]`, `http://localhost[:port]`, `http://[::1][:port]` (평문은 **loopback만**), `https://<host>[:port]` (시스템 CA로 검증, 끌 수 없음). 경로·query·fragment·userinfo 불가. Tool 인자·Hook 입력에서는 절대 읽지 않음 |
| `ctrlai_arsf_timeout_seconds` | 0.1~60 (기본 5) | 소켓 timeout. 전체 작업 제한 시간이 아님 |

설정이 잘못되면 등록 시 전부 차단 콜백이 등록되고 HTTP는 없습니다. `CTRLAI_ADAPTER_G3_TEST_ENABLED`가 켜져 있으면 등록·호출 모두 거부합니다(policy 모드와 같음).

**주소 변경:** 코드 수정 없이 `ctrlai_arsf_url`만 바꿉니다. 로컬 `http://127.0.0.1:8200` → 배포 시 `https://<arsf-host>`. 인증 토큰·mTLS·클라이언트 인증서는 **구현되지 않았습니다**(이 문서는 배포용 네트워크·인증 구성을 완성했다고 주장하지 않습니다).

## 2. 동작

1. `mcp__…` 이름만 대상. 그 밖의 Tool(terminal 포함)은 HTTP 없이 차단(`intake=not_sent`).
2. [식별](HERMES_MCP_COMPATIBILITY.md) 통과 시 Registry에서 확인한 원본 서버·Tool 이름으로 기존 `request.build_request`(`origin=mcp`, `data_source=LIVE`) 요청 생성.
3. `(session_id, call_id)`로 접수 저장소 조회:
   - 처음이면 저장(직렬화 바이트·request_id·입력 해시).
   - 같은 입력(tool identity + arguments)이면 **처음 만든 바이트(request_id 포함)를 그대로 재전송** → ARSF는 idempotent replay로 같은 `evaluation_id`를 돌려줌.
   - 다른 입력이면 **충돌**: 전송·덮어쓰기 없이 `intake=conflict`.
4. `POST <url>/v1/runtime/evaluations` 1회. 재시도·redirect·proxy 없음.
5. 응답 분류:

| outcome | 조건 | 기록 |
| --- | --- | --- |
| `accepted` | 202, 본문 키가 정확히 6개(`request_id, evaluation_id, session_id, call_id, status, status_url`), 세 ID가 보낸 값과 일치, `evaluation_id`가 안전한 토큰(`[A-Za-z0-9][A-Za-z0-9._-]{0,127}`), status ≠ FAILED | `evaluation_id`, `status`(RESOLVING_PROFILE·EVALUATING·PEI_READY 등) |
| `evaluation_failed` | 202이지만 status가 `FAILED` | 위와 같음(실패 코드는 후속 조회로) |
| `rejected` | 202 이외 HTTP(400·409 `IDEMPOTENCY_CONFLICT`·413·503 등) | HTTP 상태, 오류 코드 |
| `transport_failed` | 연결 실패·전송 실패·timeout·본문 형식 오류·ID 불일치·16 KiB 초과 | 단계 레이블(로그) |
| `conflict` | 같은 호출, 다른 입력 | 전송 없음 |
| `not_sent` | 식별 실패·설정 거부·MCP 아님·G3 활성 | 전송 없음 |

6. 응답의 `status_url`은 형식만 보고 **따라가지 않습니다.** 후속 조회(`fetch_evaluation_status`)는 설정한 기본 주소 + 검증한 `evaluation_id`로만 합니다. Hook은 후속 조회를 하지 않습니다(운영자·시험용 함수).
7. 로그에는 outcome·HTTP 상태·`evaluation_id`(서버 생성값)만 남기고 인자·ID 원문·응답 본문은 남기지 않습니다.

접수 저장소는 프로세스 메모리이며 상한(256건, 요청 바이트 합 8 MiB, 요청당 256 KiB)을 넘으면 가장 오래된 항목부터 제거합니다. 제거된 호출을 다시 보내면 새 `request_id`가 생기므로 ARSF가 409로 거부합니다(개발용 저장소 한계). Hermes 재시작으로 저장소가 비어도 같습니다.

## 3. 남는 한계 (이번에 구현하지 않음)

- **결과 callback 없음**: ARSF는 PRE 평가 후 `/result`를 기다립니다. callback이 없으므로 그 세션의 호출은 pending으로 남고, **같은 세션의 다음 호출은 `SESSION_BUSY`로 실패**합니다(확인됨). 이를 숨기려고 session_id를 임의로 바꾸지 않습니다.
- 202 이후의 polling·대기 정책, DE·Enforcement 연동, 최종 정책 응답으로 Tool 실행을 허용하는 경로는 없습니다.
- `policy` 모드(200 + ALLOW/CONTINUE)는 그대로이며 ARSF 202를 계속 거부합니다.

## 3a. 실제 설치본 연동 결과(2026-10-29)와 Hermes Tool Search 주의

- 실제 WSL Hermes v0.22.2 `d923a5eb` 대화 세션에서, 설치된 이 Plugin(`pre_intake`)이 `mcp__google_workspace__list_gmail_labels` 호출을 받아 로컬 ARSF(catalogue-1.1)로 PRE를 보냈고, ARSF가 로컬 Static Profile Server(기존 AWS PostgreSQL)의 P9/P8로 PEI_READY·/pei·/d1까지 생성했습니다. Tool은 차단됐습니다. 상세·증거는 `C:\googleWorkSpace\arsf_real_hermes_20261029\REAL_HERMES_REPORT.md`(저장소 밖).
- **Hermes Tool Search와의 상호작용:** MCP Tool이 많으면 Hermes는 MCP Tool을 모델에 직접 노출하지 않고 내장 브리지 `tool_search`/`tool_describe`/`tool_call`만 보여 줍니다(`tools.tool_search.enabled`, 기본 `auto`). `tool_call`은 Hook 전에 실제 이름으로 풀리지만, `tool_search`/`tool_describe`는 내장 Tool로 Hook에 들어오고 `pre_intake`(그리고 `policy`)는 MCP가 아닌 Tool을 모두 차단하므로 모델이 MCP Tool을 찾지 못합니다. 이번 시험에서는 Hermes 설정 `tools.tool_search.enabled: "off"`로 MCP Tool을 직접 노출해 진행했습니다. 브리지의 카탈로그 조회를 Adapter 모드에서 허용할지는 별도 설계 결정 사항입니다.

## 4. 시험

```bash
python3 -B -m unittest discover -s adapter/tests          # 2026-10-29: 314건 실행, 292건 통과, 22건 건너뜀(Hermes 소스 필요)
python3 -B -m unittest adapter.tests.test_pre_intake -v    # 16건: 설정·URL 형식·접수·재전송·충돌·FAILED/PEI_READY 202·409/503·형식 오류·timeout·접속 실패·상한·회귀
```
`test_pre_intake.py`는 가짜 loopback ARSF만 씁니다. 실제 Hermes 소스 + 실제 ARSF + 실제 Profile Server 코드로 연결한 결과와 재현 자료는 `C:\googleWorkSpace\arsf_local_chain_20261029\`(저장소 밖)에 있습니다.
