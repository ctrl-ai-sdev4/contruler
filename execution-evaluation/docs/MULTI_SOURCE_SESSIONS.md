> **2026-11-12 후속 Core 통합:** 내장 Tool 공급·다중 출처 세션·서버 영수증을 Runtime DB에 연결했습니다. 이 문서의 이전 보류 사항과 구분하며, 최신 범위·저장 형식 2·적용 조건은 [Core 통합 기록](../../docs/CORE_MAIN_SYNC.md)을 확인하세요. Docker 재빌드·실제 Profile 변경은 아직 실행하지 않았습니다.

# 다중 출처 세션과 내장 Tool 공급 (2026-11-12 제품 반영)

한 Hermes 세션이 Notion MCP에서 Google Workspace MCP로, 또는 Hermes 내장 Tool에서 MCP로 바뀌어도 EV 세션과 누적 상태 `S(t)`가 이어지게 하는 변경입니다. 각 Tool은 자기 출처의 ACTIVE Catalogue·snapshot·정적 프로필로 평가됩니다.

## 1. 바뀐 파일

변경은 9개 파일입니다. 파일마다 용도가 다릅니다.

| 묶음 | 파일 (`core/`) | 용도 |
| --- | --- | --- |
| E1 세션 바인딩 | `runtime_api/engine.py` | 세션이 출처별 catalogue 고정값 `pins`를 가짐. 설정이 켜져 있으면 새 출처를 같은 세션에 추가하고, 꺼져 있으면 이전 규칙(`SESSION_CONTEXT_MISMATCH`)을 유지. `ARSF_MULTI_SOURCE_SESSIONS` 해석. Core 출처 키는 MCP 서버 id, 내장 Tool은 agent id |
| E2 상태 공유 | `evaluation.py` | `Evaluator.add_source`: `S(t)`(trajectory, 보유 ID, capability)는 하나로 두고 프로필 조회 대상만 늘림. 미해결 호출이 있으면 거부 |
| E2 상태 공유 | `runtime/gateway.py` | `Gateway.add_source`: 다른 서버의 catalogue를 `(서버, Tool)` 키로 겹침 없이 추가. `suppression_for(server)`: 출처별 corpus suppression |
| E2 상태 공유 | `runtime/session.py` | 관측·목적지·결과 읽기에 그 호출 출처의 suppression 사용 |
| E3 내장 공급 | `runtime_api/catalogue_supply.py` | `ARSF_BUILTIN_AGENT_ID`와 PRE의 `agent_id`가 같을 때만 `HERMES_BUILTIN` P9·P8 공급. cache 키에 출처 포함 |
| E3 내장 공급 | `capability_supply/catalogue_v11.py` | Catalogue 1.1 수락을 출처 일반화. 내장 프로필은 `agent_id`·`tool_name`이 요청 출처와 같아야 하고 `mcp_server_id`가 있으면 거부 |
| E3 내장 공급 | `runtime_api/validation.py` | `built_in` 요청에 선택 `agent_id` 허용. `mcp_server_id` 등 다른 필드는 계속 거부 |
| E3 내장 공급 | `runtime/pei_d1.py`, `runtime_api/d1.py` | 내장 Tool D1 tool 블록 `{"origin":"built_in","mcp_server_id":null,"tool_name":…}`. MCP D1은 바이트까지 이전과 같음 |

시험 관측 전용 코드는 이 9개에 없습니다. 실시간 관측기(PD 감사·state_after 기록)는 시험 도구에만 있고 제품에 넣지 않았습니다.

출처: 2026-11-11 시험용 overlay `v2_e1_e3`. N4·M3 실측에서 이 코드가 적재됐습니다.

- 파일 8개는 그 bytes와 같습니다.
- `engine.py`는 모듈 docstring의 세션 설명만 고쳤습니다. 코드 AST는 같습니다.

## 2. 설정

| 변수 | 값 | 기본 | 팀원 배포 |
| --- | --- | --- | --- |
| `ARSF_MULTI_SOURCE_SESSIONS` | `on`/`off` (`1`/`0`, `true`/`false`, `yes`/`no`). 그 밖의 값은 서버 시작 시 `ValueError` | 미설정 = off (한 세션 한 서버) | **`on`** |
| `ARSF_BUILTIN_AGENT_ID` | Hermes 내장 Tool의 SPS 출처 agent id (RDS `HERMES_BUILTIN` 출처와 같은 값) | 미설정 = 내장 Tool은 `UNSUPPORTED_TOOL_ORIGIN` (SPS 호출 없음) | 내장 Tool을 통제할 때 설정 |

세션 등록부(`ARSF_SESSION_REGISTRY_PATH`)의 형식은 바뀌지 않습니다. `pins`는 프로세스 메모리에만 있습니다.

## 3. 동작

- **두 MCP 전환:** 첫 호출을 정산한 뒤 다른 서버 호출이 오면, 그 서버의 catalogue를 세션에 추가하고 같은 `S(t)`로 평가합니다. 앞 호출의 trajectory·보유 ID·반환 민감도가 다음 D1에 들어갑니다.
- **같은 이름 Tool:** 프로필은 `(출처, Tool 이름)`으로 찾습니다. 다른 서버의 프로필을 가져오지 않습니다.
- **미해결 호출 중 출처 추가:** `SESSION_BUSY` (retryable). 출처가 추가되지 않습니다.
- **고정된 출처의 ACTIVE 변경:** 그 출처 호출만 `SESSION_CATALOGUE_CHANGED`. 새 세션에서 새 catalogue를 씁니다.
- **프로필이 없는 Tool:** 정상 공급 경로에서는 `TOOL_NOT_IN_METADATA`로 FAILED. 엔진 단계에서 프로필을 못 찾으면 `EVALUATION_ERROR`로 FAILED. 어느 쪽도 `S(t)`에 아무것도 더하지 않습니다.
- **중복 callback, 같은 `(session, call_id)` PRE 재전송:** 원래 기록을 돌려주고 이력을 두 번 쌓지 않습니다.

## 4. 시험

| 파일 | 개수 | 확인하는 것 |
| --- | --- | --- |
| `tests/test_multi_source_sessions.py` | 8 | 설정 해석, 꺼짐 = 이전 규칙, 두 출처가 하나의 `S(t)` 공유, 출처별 suppression, 고정 출처의 catalogue 변경 거부, 미해결 중 추가 거부, NOT_EXECUTED가 다음 출처에 아무것도 가르치지 않음, Gateway의 중복·잘못된 추가 거부 |
| `tests/test_builtin_supply_overlay.py` | 7 | 내장 Tool 공급과 D1 형태, agent 불일치·미설정·미기재 시 거부와 SPS 미호출, 내장 프로필의 MCP 서버 기재 거부, MCP 호출 뒤 내장 호출이 같은 `S(t)`를 읽음 |
| `tests/test_multi_source_product.py` | 7 | 단일 MCP 연속 호출의 PEI가 설정 on/off에서 같음, 호출마다 자기 출처의 catalogue·snapshot·profile, 같은 이름 Tool의 출처 분리, 첫 호출 정산 후 다음 평가, 세션 간 분리, 프로필 누락 시 FAILED와 `S(t)` 불변, 중복 callback·PRE 재전송 시 이력 1회 |

EV 전체 시험 (2026-11-12):

| 대상 | 결과 |
| --- | --- |
| 반영 전 HEAD `b2e998bb` (Python 3.13) | 1099 passed, 41 skipped, 1 failed. 실패한 `test_runtime_api_p1.py::test_profile_expiry_caps_cache_validity`는 단독 재실행에서 통과 (시간 의존) |
| 반영 후 (Python 3.13) | 1122 passed, 41 skipped, 0 failed. 새 시험 22개 = 8 + 7 + 7 |
| 반영 후 `C:\guard` 작업 트리 (Python 3.10, 작업 VM) | 별도 기록 |

## 5. 이 변경에 없는 것

- Adapter의 내장 Tool PRE·실행 게이트·정산 (Adapter 쪽 작업)
- 승인 뒤 실행 재개
- 시험 도구(두 턴 구동기, 관측기, 판정기)
