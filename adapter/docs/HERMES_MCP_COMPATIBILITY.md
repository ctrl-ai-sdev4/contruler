# Hermes MCP 식별 호환성: 소스 기준 검증과 실제 설치본 검증

이 문서는 Adapter policy 모드가 Hermes의 MCP Tool 호출에서 **원래 MCP 서버 이름과 원래 Tool 이름**을 얻는 방법, 그 방법이 의존하는 Hermes 내부 구조, 버전별 확인 결과와 재현 방법을 정리합니다. 변경 이유와 이력은 [CHANGELOG](../CHANGELOG.md), 설치·사용 안내는 [README](../README.md)를 참고해 주세요.

## 요약

| 구분 | 상태 |
| --- | --- |
| 소스 기준 호환성 검증 | **완료**: Hermes v0.22.2 `d923a5eb` 공개 소스(2026-10-28 실행) |
| 실제 설치본 검증 | **미실시**: 사용자 Hermes 설치본, 설치된 Plugin 사본, 실제 MCP 서버, 전체 Hermes 대화 루프 |
| 비교 버전 | v0.21.4 canary `61f8365`: 현재 식별 검사와 **호환되지 않음**(모든 MCP 호출이 HTTP 없이 차단) |
| 이번 작업의 제품 코드 변경 | 없음. 식별 검사도 그대로 유지 |

공개 소스를 시험한 결과이므로, 사용자 설치본이 같은 커밋이고 같은 Plugin 사본을 쓴다는 것을 확인하기 전에는 "설치본에서 정상"이라고 보지 않습니다.

## 1. 확인 대상 Hermes 버전과 설치본 확인 여부

| Hermes | 소스 출처 | 소스 기준 결과 |
| --- | --- | --- |
| v0.22.2 `d923a5eb` ("Release 0.22.2", 2026-10-15). README 3절의 기준 환경이며 사용자가 알려 준 설치 버전 | GitHub 공개 저장소의 해당 커밋. 시험에 필요한 파일만 받아 blob 해시를 확인 | **호환.** 실제 MCP 등록 경로·handler 코드·Registry·Hook 집계로 정확한 서버·원래 Tool 이름 추출, 요청 생성, loopback HTTP 수신까지 확인. 불일치 사례는 HTTP 없이 차단 |
| v0.21.4 canary `61f8365` | 로컬 소스 clone | **비호환.** `_make_tool_handler`에 `native_images`가 없어 모든 MCP 호출이 `identity_read_failed`로 차단됨(HTTP 없음, fail-closed) |

- 다른 버전은 확인하지 않았습니다.
- 실제 설치본(README 기준 경로 `/home/yeong/.hermes/hermes-agent`)은 검증 환경에서 접근할 수 없어 설치본의 커밋, Plugin 로드 경로, 활성화 상태, 설정을 직접 확인하지 못했습니다. 이번 변경을 설치본에 배포하지도 않았습니다.

## 2. policy 모드의 설정과 적용 시점

- 설정 위치: Hermes 설정 `plugins.entries.ctrlai_adapter.settings`
  - `ctrlai_execution_mode: policy`
  - `ctrlai_guard_port: <1~65535 정수>`
- 적용 시점: `register(ctx)`가 **Plugin 로딩 시 한 번** 읽습니다. 설정을 바꾸면 Plugin을 다시 로딩(Hermes 재시작)해야 반영됩니다.
- 모드 결정:
  - 설정이 없거나 `legacy`: 관측 모드(README 1절)
  - `policy` + 올바른 포트 + G3 시험 분기 비활성(`CTRLAI_ADAPTER_G3_TEST_ENABLED` 미설정 또는 `0`): policy 라우터
  - 그 밖의 값이나 설정 조회 오류: 모든 Tool 호출 차단
- policy 모드는 terminal + 정확한 `{"command":"pwd"}`와, 아래 식별을 통과한 MCP Tool만 `127.0.0.1:<port>`의 `POST /v1/runtime/evaluations`로 보냅니다. 그 밖의 내장 Tool은 HTTP 없이 차단됩니다.
- 응답은 HTTP 200의 ID 일치 ALLOW/CONTINUE일 때만 실행을 계속하고, DENY/BLOCK이나 그 밖의 응답(202 포함)은 차단합니다.

## 3. MCP 식별에 사용하는 Hermes 등록 정보

Hook의 `tool_name`은 Hermes Registry 이름(`mcp__<서버>__<도구>`)입니다. `hermes_registry.observe_registered_mcp_identity()`는 이 이름을 `__`로 나누지 않습니다. 이미 로딩된 Hermes 내부 상태에서 다음을 모두 확인한 경우에만 원래 서버 이름과 MCP Tool 이름을 돌려줍니다.

1. **Registry**: `tools.registry.registry`의 현재 scope 등록. 이름 일치, 동기 handler, toolset `mcp-<서버>`.
2. **server map**: `tools.mcp_tool._mcp_tool_server_names[이름]`. MCP 등록 경로가 기록한 원래 서버 이름.
3. **handler**: `tools.mcp_tool_handlers._make_tool_handler`의 `_handler` 코드여야 합니다. closure의 `server_name`이 2와 같고, `tool_name`이 원래 MCP Tool 이름이며, `native_images`가 `True`여야 합니다.
4. **원래 이름 재계산**: Hermes 명명 규칙(영숫자·`_` 외 문자를 `_`로 정규화, 64자 초과 시 해시 suffix)으로 2·3의 원래 이름에서 다시 계산한 값이 Registry 이름과 같아야 합니다.

원래 이름은 handler closure의 값에서 얻고, 1·2·4로 교차 확인합니다. 따라서 다음 경우에도 원래 이름을 그대로 돌려줍니다.

- 정규화된 이름: `my-srv.v2` / `get.labels-v1` → `mcp__my_srv_v2__get_labels_v1`
- 해시 suffix가 붙은 긴 이름
- 서로 다른 서버의 같은 Tool 이름

하나라도 어긋나면 HTTP 없이 차단합니다. 차단 사유:

| 사유 | 의미 |
| --- | --- |
| `not_registered` | Registry 항목 없음 |
| `toolset_mismatch` | toolset이 `mcp-<서버>`와 다름 |
| `server_mapping_missing` | server map 항목 없음 |
| `handler_mismatch` | 기대한 handler 코드가 아님. `native_images=False`인 직접 호출용 handler 포함 |
| `handler_server_mismatch` | handler의 서버가 server map과 다름 |
| `registry_name_mismatch` | 재계산한 이름이 Registry 이름과 다름 |
| `scope_changed`, `registration_changed`, `mapping_changed` | 조회 중 등록 상태가 바뀜 |
| `identity_read_failed` | 내부 구조를 읽는 중 예외 발생. 예: `native_images` closure가 없는 버전 |

## 4. `native_images`의 의미와 버전 의존

- `native_images`는 MCP 결과 이미지를 어떤 형식으로 돌려줄지 정하는 handler 구현 옵션입니다. 서버·Tool 식별값이 아닙니다.
- v0.22.2에서는 Registry에 등록되는 MCP handler가 항상 `native_images=True`로 만들어집니다(`tools/mcp_tool_registration.py` `_tool_candidates`). Plugin의 직접 호출용 handler는 `False`입니다.
- Adapter는 이 값을 "Registry 등록 경로에서 만들어진 handler"라는 출처 표지로만 씁니다. 값이 없을 때 통과시키는 우회는 두지 않았습니다.
- 위 검사들은 공개 API가 아닌 Hermes 내부 구현(closure 변수 이름, server map, 등록 함수)에 의존합니다.
  - `61f8365`처럼 handler 형태가 다른 버전은 지원되지 않고 차단됩니다.
  - Hermes를 올리거나 내릴 때는 6절의 소스 기반 시험으로 다시 확인해야 합니다.
  - 다른 handler 형태를 지원하려면 그 버전에 맞는 출처 근거를 따로 설계해야 합니다.

## 5. 실제 소스 기반 시험과 합성 handler 시험의 차이

| 시험 파일 | Hermes 코드 | 버전 판별력 | 실행 조건 |
| --- | --- | --- | --- |
| `tests/test_hermes_source_mcp_identity.py` | 실제 등록 함수(`_tool_candidates`, `_register_candidates`)와 실제 `_make_tool_handler` 코드 객체로 Tool을 등록. 나머지 import는 메모리 stub | **있음.** 지원하지 않는 checkout에서는 `test_target_handler_shape_is_supported`가 실패하고 지원 전용 시험은 이유와 함께 건너뜀 | 독립 프로세스 + `CTRLAI_HERMES_SOURCE` |
| `tests/test_allow_hermes_dispatch.py` | 실제 dispatch·Registry·Hook 집계. MCP handler는 **합성 factory** | **없음.** 합성 handler라 `61f8365`에서도 통과 | 독립 프로세스. Hermes 소스는 `CTRLAI_HERMES_SOURCE` 또는 기본 경로 |
| 그 밖의 `tests/test_*.py` | Hermes 코드 없음. 단위 시험 | 해당 없음 | 표준 discover |

- `test_allow_hermes_dispatch.py`의 `HttpDenyHermesDispatchTests`는 실제 loopback HTTP로 DENY만 응답하고 Tool 실행 진입을 금지하는 클래스입니다.
  - 상속받은 ALLOW 시험은 이 클래스에서 성립할 수 없어 비활성화했습니다.
  - ALLOW 경로는 같은 파일의 `AllowHermesDispatchTests`(메모리 sender)와 `test_hermes_source_mcp_identity.py`의 `test_request_reaches_http_with_registry_identity`(MCP 요청이 실제 loopback HTTP에 도달하고 ALLOW/CONTINUE 응답에 Hook이 계속 실행을 반환)에서 계속 검증합니다.
- 두 시험 모두 MCP 서버·SDK·실제 Tool을 실행하지 않습니다. HTTP는 시험 프로세스 안의 loopback 수신부만 사용합니다.

## 6. 재현 명령과 환경 변수

저장소 루트에서 실행합니다. 원본 작업 폴더에 캐시를 만들지 않으려면 사본에서 실행하는 것을 권장합니다.

```bash
python3 -B -m unittest discover -s adapter/tests     # Hermes 소스 없이 실행하는 단위 시험
CTRLAI_HERMES_SOURCE=<hermes-agent checkout> python3 -I -S -B adapter/tests/test_hermes_source_mcp_identity.py -v
CTRLAI_HERMES_SOURCE_ROOT=<hermes-agent checkout> python3 -I -S -B adapter/tests/test_allow_hermes_dispatch.py AllowHermesDispatchTests -v
CTRLAI_HERMES_SOURCE_ROOT=<hermes-agent checkout> python3 -I -S -B adapter/tests/test_allow_hermes_dispatch.py HttpDenyHermesDispatchTests -v
```

- **Python 버전:** 마지막 세 명령은 Hermes 소스 파일을 바이트 그대로 읽어 실행하므로 Python 3.11 이상이 필요합니다.
- **`CTRLAI_HERMES_SOURCE`:** `test_hermes_source_mcp_identity.py`가 확인할 Hermes 소스 checkout 경로입니다. 프로세스 환경을 비우기 전에 읽습니다. 지정하지 않으면 이 시험은 건너뜁니다.
- **`CTRLAI_HERMES_SOURCE_ROOT`:** `test_allow_hermes_dispatch.py`의 소스 루트입니다(2026-10-30 병합된 원격 규칙, `_hermes_source_root()`; README "Hermes 시험 소스 경로" 절). 절대 경로만 허용하며, 지정하지 않으면 `~/.hermes/hermes-agent`를 사용합니다. 두 시험은 변수 이름이 다르므로 각각 지정해야 합니다.
- **`HttpDenyHermesDispatchTests`:** 이 클래스는 마지막 명령처럼 클래스를 명시한 별도 프로세스에서만 실행됩니다.
- **설치본 검증:** `CTRLAI_HERMES_SOURCE`(두 번째 명령)와 `CTRLAI_HERMES_SOURCE_ROOT`(세 번째·네 번째 명령)에 설치본 경로를 지정해 실행하고, 설치본 커밋을 함께 확인합니다.

## 7. 시험 결과(2026-10-28 실행 결과 인용)

이 절은 2026-10-28에 저장소 사본에서 실행한 로그를 인용합니다. 문서 정리 시점(2026-10-29)에 다시 실행하지 않았습니다. 실행 환경은 Python 3.13.15이고 `-B`로 bytecode를 만들지 않았습니다.

| 실행 | Hermes 소스 | 실행 | 통과 | 실패·오류 | 건너뜀 |
| --- | --- | ---: | ---: | ---: | ---: |
| `unittest discover -s adapter/tests` | 없음 | 298 | 276 | 0 | 22 |
| `test_hermes_source_mcp_identity.py` | `d923a5eb` | 15 | 15 | 0 | 0 |
| `test_hermes_source_mcp_identity.py` | `61f8365` | 15 | 5 | 1 (예상된 비호환 표시) | 9 |
| `test_allow_hermes_dispatch.py` (전체) | `d923a5eb` | 7 | 3 | 0 | 4 |
| `test_allow_hermes_dispatch.py HttpDenyHermesDispatchTests` | `d923a5eb` | 4 | 4 | 0 | 0 |
| `test_allow_hermes_dispatch.py` (전체) | `61f8365` | 7 | 3 | 0 | 4 |
| `test_allow_hermes_dispatch.py HttpDenyHermesDispatchTests` | `61f8365` | 4 | 4 | 0 | 0 |

- **discover의 건너뜀 22건:** 독립 실행 전용 시험입니다. `test_hermes_source_mcp_identity.py` 15건과 `test_allow_hermes_dispatch.py` 7건이며, 두 파일의 skip 조건이 `__name__ == "__main__"`이기 때문입니다.
- **dispatch 파일 전체 실행의 건너뜀 4건:** `HttpDenyHermesDispatchTests`의 4건이며, 이 4건은 다음 줄의 별도 실행에서 통과했습니다.
- **같은 시험 중복 계산 주의:** `test_allow_hermes_dispatch.py`의 서로 다른 시험은 7건(ALLOW 클래스 3 + HTTP DENY 클래스 4)이고, 두 실행을 합친 통과는 7건입니다.
  - 7 + 4 = 11건으로 세지 않습니다.
  - discover 298건에 독립 실행 건수를 더하지 않습니다(같은 22건이 discover에서는 건너뜀으로 집계됨).
- **수정 전 상태:** 같은 날 수정 전 조사 로그 기준입니다(Hermes 소스 `61f8365`).
  - `HttpDenyHermesDispatchTests` 단독 실행은 5건 중 1건이 실패했습니다. 상속된 ALLOW 시험이 DENY 응답을 받아 실패한 것입니다.
  - 파일 전체 실행은 8건 실행, 3건 통과, 5건 건너뜀이었습니다.
  - discover는 284건 실행, 276건 통과, 8건 건너뜀이었습니다.
  - 수정 후 discover 수는 284 − 1(비활성화한 상속 시험) + 15(신규 시험) = 298건, 건너뜀 8 − 1 + 15 = 22건으로 맞습니다.
- **같은 실행의 `guard_api`·`enforcement` 시험:** 최종 로그에는 `OK`만 기록되어 있고 건수가 남아 있지 않습니다. 같은 날 앞선 조사 로그에서는 각각 17건, 33건 통과였습니다.

### 이전 보고 표현 정정

| 이전 표현 | 로그 기준 정정 |
| --- | --- |
| discover "298개 통과, 22개 건너뜀"(2026-10-28 채팅 보고) | 298건 실행, 276건 통과, 22건 건너뜀, 실패·오류 0 |
| discover "298 실행 OK, skip 22"(조사 보고서) | 위와 같음. "OK"는 실패·오류가 없다는 뜻이며 298건 통과가 아님 |
| dispatch "7 실행 OK, skip 4" | 7건 실행, 3건 통과, 4건 건너뜀 |
| `61f8365` 식별 시험 "1 FAIL, 9 skip" | 15건 실행, 5건 통과, 1건 실패, 9건 건너뜀 |
| guard_api "17 OK", enforcement "33 OK" | 최종 로그에는 건수가 없음. 17·33은 같은 날 앞선 조사 로그의 값 |

과거 로그와 조사 보고서는 수정하지 않았고, 이 표로 정정합니다.

### 소스 기준 HTTP 도달 확인(`d923a5eb`, 시험 외 probe)

실제 Hermes dispatch → `pre_tool_call` → MCP 식별 → 요청 생성 → loopback HTTP 수신 경로를 합성 데이터로 확인했습니다. handler 본문은 MCP 연결 직전 stub에서 멈추고 실제 Tool은 실행하지 않았습니다.

| 사례 | 식별 결과 | HTTP 수신 | handler 진입 |
| --- | --- | ---: | ---: |
| 같은 Tool, 서로 다른 서버 3개(`ctrlai-gmail`, `other-mail`, `google_workspace`) | 각 서버 이름과 `list_gmail_labels` | 각 1 | 각 1 |
| 정규화 이름 `my-srv.v2` / `get.labels-v1` | 원래 이름 그대로 | 1 | 1 |
| 64자 초과(해시 suffix) | 원래 이름 그대로 | 1 | 1 |
| DENY 응답 | `ctrlai-gmail` / `list_gmail_labels` | 1 | 0 |
| terminal `pwd` | 내장 Tool | 1 | 1 |
| server map 불일치·누락, 직접 호출용 handler, 다른 서버 handler, 미등록 | `toolset_mismatch`, `server_mapping_missing`, `handler_mismatch`, `handler_server_mismatch`, `not_registered` | 0 | 0 |

- 요청 본문의 `tool`은 `{"origin":"mcp","tool_name":"list_gmail_labels","mcp_server_id":"ctrlai-gmail"}` 형식입니다.
- 캡처한 요청 7건은 ARSF Runtime API의 요청 검증(`parse_and_validate`)을 모두 통과했습니다.
- 프로파일 공급을 설정하지 않은 ARSF 사본에 직접 보낸 요청은 HTTP 202(접수)를 받았습니다. Adapter는 이를 계속 실행으로 보지 않고 차단했습니다(10절). 이는 식별 실패가 아닙니다.

## 8. 부가 증거 파일

다음은 검증자 로컬 폴더 `C:\googleWorkSpace\adapter_mcp_identity_compat_20261028\`의 부가 자료이며 저장소에 포함하지 않습니다. 위 결론과 재현 방법은 이 파일 없이도 6·7절로 확인할 수 있습니다.

- `MCP_IDENTITY_COMPAT_REPORT.md`, `ENVIRONMENT_AND_REPRO.md`, `UNCHANGED_CHECK.md`
- `logs/final_tests.log`: 7절 표의 원본 로그
- `outputs/probe_hermes_v0.22.2_d923a5eb.json`, `outputs/probe_hermes_v0.21.4_61f8365.json`, `outputs/arsf_parse_and_validate_captured.json`
- `hermes_source_manifest/`: 내려받은 `d923a5eb` 파일 목록과 해시. Hermes 소스 자체는 포함하지 않음

수정 전 로그는 같은 위치의 `adapter_runtime_investigation_20261028\logs\`에 있습니다.

## 9. 미검증 범위

- 실제 사용자 Hermes 설치본(커밋, Plugin 로드 경로, 활성화 상태, `settings`)
- 설치본에 배포된 Plugin 사본. 이번 변경은 배포하지 않음
- 실제 MCP 서버·SDK 연결과 실제 Tool 실행
- LLM을 포함한 전체 Hermes 대화 루프, 다중 Tool Call·다중 턴
- `d923a5eb`, `61f8365` 외 Hermes 버전

## 10. 후속 작업

- **202 접수 처리:** ARSF Runtime API는 PRE 요청에 HTTP 202(접수)를 돌려줍니다. policy 전송기는 HTTP 200의 ALLOW/CONTINUE만 계속으로 받으므로, ARSF에 직접 연결하면 요청 형식은 수용되지만 Tool은 차단됩니다. 결과 조회 또는 대기 정책이 필요합니다.
- **결과 callback:** 실행 결과를 ARSF `/result`로 보내는 경로(`post_tool_call`)가 없습니다.
- **서버 ID 대응:** Hermes MCP 서버 이름(예: `ctrlai-gmail`)이 그대로 `mcp_server_id`로 전송됩니다. ARSF·Profile이 다른 ID(예: `google_workspace`)를 기대하면 평가가 `METADATA_UNAVAILABLE`로 끝납니다. 설정 이름 통일 또는 대응 규칙을 정해야 하며, Adapter에 특정 서버 이름을 하드코딩하지 않습니다.
- **재전송 식별자:** Adapter는 호출마다 새 `request_id`를 만듭니다. 같은 `(session_id, call_id)`를 다른 본문으로 다시 보내면 ARSF가 409로 거부하므로 재시도 규칙을 정해야 합니다.
- **설치본 검증:** 6절의 방법으로 설치본 커밋과 소스 기반 시험 결과를 확인한 뒤 1절 표와 [CHANGELOG](../CHANGELOG.md)를 갱신합니다.
