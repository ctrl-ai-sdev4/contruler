# ARSF 실행 결과 callback 계약 (생산자용, 초안 v0.1)

대상: 실행 결과 callback을 보낼 구성요소(Adapter 또는 Enforcement 담당자).
상태: **ARSF 측 수신부는 구현·검증됨. 생산자는 아직 없음.** 이 문서는 생산자가
지켜야 할 계약이며, Hermes 자동 연동이나 Decision/Enforcement 통합이 완료됐다는
뜻이 아니다. 모든 예시는 합성(SYNTHETIC) 값이다.

## 0. 현재 사실 (2026-10-20 코드 기준)

> 2026-11-03 갱신: Adapter `guard_control` 모드에 결과 쓰기 토큰(`ctrlai_result_token`)을 설정하면
> 생산자(Adapter guard loop)가 동작한다. 실행 상태 근거는 Handler 진입·종료 관측(HandlerProbe)이며
> 계약 필드는 바뀌지 않았다. 상세는 `adapter/CHANGELOG.md` 2026-11-03 항목. 아래 표는 작성 당시 기록이다.

| 구성요소 | 확인된 사실 | 근거 |
|---|---|---|
| Adapter | `pre_tool_call` Hook **하나만** 등록. 실행 후 Hook·결과 수신·ARSF callback 코드 없음 | `adapter/hermes_plugin/ctrlai_adapter/plugin.yaml` `provides_hooks`, `__init__.py` `register()` |
| Adapter | PRE 전송은 개발용 시험뿐(terminal/pwd → Mock ACK, 또는 EN 결과 HTTP 200). ARSF의 `202`는 "receipt only" 오류로 거부하며 `evaluation_id`를 보관하지 않음 | `policy_transport.py` `_read_response`(`status != 200`), `mock_transport.py` |
| Enforcement | PD Decision → `CONTINUE`/`BLOCK` 지시만 만드는 내부 함수. HTTP·Tool 실행·결과 관측 없음 | `enforcement/ctrlai_enforcement.py` 모듈 docstring, `build_allow_deny_result` docstring, README "E1-2" |
| ARSF | `POST /v1/runtime/evaluations/{evaluation_id}/result` 수신·검증·정확히 한 번 반영 | `core/runtime_api/app.py`, `engine.py` `apply_result` |
| Hermes (2차 근거) | `post_tool_call` Hook이 존재하며 raw 결과·`tool_call_id`·`session_id`·`status`·`error_type`을 history 반영 **전에** 전달. 실행·거부 모두에서 발생 | 팀 조사 문서 `Arsf_Report/14_Integration/HERMES_AGENT_INTERNAL_TOOL_EXECUTION_ARCHITECTURE_SPEC.md` §5·§9 (Hermes 소스 체크아웃 기반, `model_tools._emit_post_tool_call_hook:680`). **이 PC에서 Hermes 소스를 직접 확인하지 못함** |

## 1. 요청

```http
POST /v1/runtime/evaluations/{evaluation_id}/result
Authorization: Bearer <ARSF_RESULT_AUTH_TOKEN>
Content-Type: application/json

{"request_id": "req-result-example-1",
 "session_id": "sess-example-1",
 "call_id": "call-example-1",
 "execution": "EXECUTED",
 "result": {"result": "Email sent! Message ID: message-example-1"}}
```

정확히 다섯 필드. 다른 필드(`verdict`, `directive`, `status` 등)가 있으면 400.

## 2. 상관관계

| 값 | 출처 | 생산자가 할 일 |
|---|---|---|
| `evaluation_id` | ARSF PRE 응답(`202`)의 `evaluation_id`(또는 `status_url`) | PRE 응답을 받는 쪽이 `(session_id, tool_call_id)` 키로 보관해 실행 후 Hook에 넘긴다. **현재 Adapter는 202를 거부하므로 이 보관 경로가 없다 — 구현 필요** |
| `session_id` | Hermes Hook의 `session_id` (PRE 요청 때와 같은 값) | 그대로 |
| `call_id` | Hermes Hook의 `tool_call_id` (PRE 요청의 `call_id`) | 그대로. ARSF는 URL의 평가에 저장된 PRE 요청과 **정확히 일치**하지 않으면 `409 IDENTITY_MISMATCH` |
| `request_id` | **생산자가 callback마다 새로 생성**(UUID). PRE의 `request_id`·Hermes `api_request_id`와 다른 값 | 생성 직후 미전송 callback과 함께 **보관**하고, 재시도에는 **같은 값·같은 본문**을 쓴다. ARSF의 중복 판정 지문은 `request_id`를 포함하므로 새 `request_id`로 재시도하면 `409 STATE_CONFLICT` |

## 3. `execution` 값과 그 근거

생산자가 **직접 아는 사실**과 Hook에서 **추론한 값**을 구분한다. 지시(`CONTINUE`/`ALLOW`/`BLOCK`)는 실행 사실이 아니다.

| 생산자가 관측한 것 | `execution` | 근거 수준 |
|---|---|---|
| 생산자가 Tool 호출을 **하위로 넘기지 않았다**(차단을 실제로 집행) | `NOT_EXECUTED` | 직접 관측 |
| `post_tool_call`의 Hook 키워드 `status="blocked"` (결과 본문 안의 `"status"` 아님) | `NOT_EXECUTED` | 관측(Hermes 소스) |
| `status="ok"` | `EXECUTED` | **추론** — 결과 값에서 파생된 상태 |
| `status="error"` | **`EXECUTION_UNKNOWN`** | 팀 E9 실험: 같은 `error`가 실행 5건·미실행 4건 |
| `status="timeout"` / `"cancelled"` | `EXECUTION_UNKNOWN` | 관측 |
| 하위 호출이 예외를 던짐 / `post_tool_call`이 오지 않음 | `EXECUTION_UNKNOWN` | — |
| Enforcement가 `CONTINUE`(ALLOW)를 냈다 | **사용 금지** — 실행 여부가 아님 | — |
| Enforcement가 `BLOCK`(DENY)을 냈다 | 지시만으로는 사용 금지. 생산자가 실제로 넘기지 않았을 때만 `NOT_EXECUTED` | — |

`execution`에 기본값은 없다. 모르면 `EXECUTION_UNKNOWN`. ARSF는 `result` 유무로 execution을
추정하지 않는다. 현재 계약에는 근거 수준(관측/추론) 필드가 없어 `EXECUTED`(추론)와
`EXECUTED`(관측)를 구별하지 못한다 — §8의 확장 제안 참고.

## 4. `result`에 넣는 것

- **Hermes `post_tool_call`이 넘기는 raw 결과를 변형 없이** 넣는다. history에 기록된 메시지는
  MCP 결과가 `<untrusted_tool_result …>`로 감싸지고 `transform_tool_result`를 거친 뒤이므로
  사용하지 않는다.
- ARSF가 식별자를 읽는 형식(google_workspace MCP v1.26.2, FastMCP 3.4.7 wire 기준):
  1. 텍스트 문자열 (121/123 tool의 `content[0].text`)
  2. `{"result": "<텍스트>"}` (그 tool들의 `structuredContent`)
  3. `get_gmail_thread_content(include_analysis=True)`: `{"result": {"content", "analysis"}}`,
     `{"content", "analysis"}`, 또는 그 JSON 문자열
  4. MCP `TextContent` 블록 목록 `[{"type": "text", "text": "…"}]`
  5. (2026-11-03 추가) Hermes MCP Registry handler가 돌려주는 **JSON 문자열**
     `"{\"result\": \"<텍스트>\"}"` — Hermes d923a5eb `tools/mcp_tool_handlers._render_call_tool_result`가
     `json.dumps({"result": text})`를 반환하고, 이 문자열이 그대로 `post_tool_call`의 `result`가 된다.
     디코드한 객체의 키가 정확히 `{"result"}`이고 값이 텍스트(또는 3의 thread 형식)일 때만 그 텍스트로
     읽는다. 다른 키가 붙은 문자열(`structuredContent`, `_meta` 등)은 이전처럼 원문 그대로 읽는다.
     이전에는 이 문자열을 원문으로 읽어 JSON 이스케이프가 식별자에 붙었다(`message-A\n`).
  6. (2026-11-22 추가, 통합 시험 TC45 TC-047) Hermes 0.22.2의 JSON 문자열
     `{"result": <텍스트>, "structuredContent": …, "_meta": …}` — `_render_call_tool_result`는 텍스트 블록이
     structuredContent JSON 자체가 아니면 structuredContent를 함께 남기고(#115430), `_meta`(예약 키 제외)를
     붙인다. 처리 규칙(`profiler/result.py` `_hermes_wrapper`):
     - 키는 `result`·`structuredContent`·`_meta`의 부분집합이고 `result`가 텍스트/thread 형식/`{"result": 텍스트}`일 때만.
     - `structuredContent`가 같은 텍스트(문자열 또는 `{"result": 텍스트}`)면 한 번만 읽는다(중복 집계 없음).
     - 인식하지 못한 형태의 `structuredContent`는 읽지 않고 `result` 텍스트만 읽는다.
     - 텍스트가 서로 **다르면 충돌**: 어느 쪽도 고르지 않고 식별자를 읽지 않는다(하한값, `read.result_form`에
       `conflict` 기록). 데이터 형태(민감도)는 두 텍스트 모두에서 읽는다.
     - `_meta`는 본문이 아니므로 읽지 않는다.
     - JSON 디코드로 인코딩된 줄바꿈은 실제 줄바꿈이 되고, 본문 속 문자 그대로의 `\n`은 바꾸지 않는다.
  7. (2026-11-22) MCP 콘텐츠 블록 목록에 비텍스트 블록이 섞인 경우: 텍스트 블록만 읽고 비텍스트 블록은
     읽지 않되 `returned_anything`은 참으로 둔다(이전에는 목록 전체를 `str()`로 평탄화).
- 식별자는 `Message ID:`·`Thread ID:` 같은 **라벨 텍스트**에서만 학습한다. 맨 JSON
  `{"id": "…"}`는 식별자로 읽지 않는다.
- **현재 지원 형식이 아닌 것**(보내면 이전처럼 평탄화되어 식별자가 깨질 수 있음): 전체
  `CallToolResult` 객체(`content`+`structuredContent`+`isError`), 위 6의 키 외 추가 키가 붙은 객체, Hermes의 multimodal dict 결과. 이 형식을 보낼 계획이면 실제 사례를
  먼저 공유해 별도 검증해야 한다.
- `NOT_EXECUTED`/`EXECUTION_UNKNOWN`이면 `null`을 권장한다. 결과 객체가 붙어도 ARSF는
  읽지 않는다(중복 판정 지문에만 포함).
- `EXECUTED` + `null`의 의미: **"실행됐으나 결과가 ARSF에 전달되지 않음"**. ARSF는 이를
  "아무것도 반환하지 않음"이 아니라 **알 수 없음**으로 읽는다(SEC-INV-04 R2 = UNKNOWN).
  다음 PRE의 `provenance.CARRIES`·`CONSUMED`·`PRODUCED`·`carries_origin`도 같은 규칙을
  따른다. 읽은 결과에서 확인한 식별자가 없으면 `[]`(OBSERVED)가 아니라 `NO_EVIDENCE`이고,
  확인한 식별자가 있으면 OBSERVED로 남기되 `read`에 "결과를 읽지 못한 호출이 있음"을 적는다.
  `EXECUTION_UNKNOWN`도 같다.
  빈 결과를 실제로 받았다면 `""`를 보낸다(이 경우에만 "반환 없음"으로 읽힘).
- **잘라내지 않는다.** 본문 상한은 256 KiB(정확히 256 KiB까지 허용).

## 5. 응답과 생산자의 처리

| 응답 | 의미 | 생산자 동작 |
|---|---|---|
| `200 RESULT_RECORDED` | 반영됨(또는 동일 본문 재전송) | 완료. 같은 본문 재전송은 같은 200 본문을 받고 상태는 다시 오르지 않음 |
| `400 INVALID_REQUEST` | 본문 계약 위반 | 재시도 금지. 생산자 버그 |
| `401 UNAUTHORIZED` | 토큰 없음/불일치 | 설정 오류. 본문을 읽기 전·평가 조회 전에 거부됨 |
| `404 EVALUATION_NOT_FOUND` | 해당 평가 없음 — ARSF 재시작으로 메모리 상태가 사라진 경우 포함 | 복구 불가. 운영 경보 |
| `409 PEI_NOT_READY` (retryable) | PRE 평가가 아직 끝나지 않음 | **같은 본문**으로 지연 재시도 |
| `409 EVALUATION_FAILED` | PRE 평가가 실패해 해소할 호출 없음 | 중단 |
| `409 IDENTITY_MISMATCH` | `session_id`/`call_id`가 이 평가의 PRE와 다름 | 생산자 상관관계 버그 |
| `409 STATE_CONFLICT` | 다른 본문이 이미 기록됨 | 중단·경보. `request_id`를 바꿔 "고치지" 않는다 |
| `413 PAYLOAD_TOO_LARGE` | 본문 > 256 KiB. **상태 변화 없음**: 평가는 `PEI_READY`, 세션은 그 호출이 pending인 채 남아 같은 세션의 다음 PRE가 `SESSION_BUSY` | §6 |
| `503 RESULT_ENDPOINT_DISABLED` | ARSF에 쓰기 토큰 미설정 | 설정 |
| 연결 실패·타임아웃 | 반영 여부 모름 | **같은 본문**으로 재시도(멱등) |

## 6. 413 복구 (합의 필요)

현재 계약만으로는 "실행됐고 결과가 컸다"를 정확히 표현할 수 없다. 조용히 잘라내거나
`null`로 바꿔 성공 처리하지 않는다. 합의할 선택지:

1. 운영자 확인 후 `EXECUTED` + `result: null`로 재전송하고 생산자 측에 "결과 미전달
   (크기 초과)"를 기록 — ARSF는 실행 사실만 남기고 출력 증거는 잃으며, 반환 여부를 알 수
   없음으로 읽는다. 출력 분석이 아니다.
2. 계약 확장: `result_status: "PROVIDED" | "NOT_CAPTURED" | "TOO_LARGE"` 같은 필드로 사유를
   명시 (ARSF 구현 필요).
3. 상한 상향: 세션별 보유 식별자 예산이 먼저 필요(측정: 동시 16건 1 MiB 복수 ID 목록 시
   세션 상태 +987 MB 잔류).

## 7. 토큰 경계

- 쓰기 토큰 `ARSF_RESULT_AUTH_TOKEN`: callback 생산자만 보유.
- 읽기 토큰 `ARSF_PEI_AUTH_TOKEN`: PEI를 읽는 구성요소만 보유.
- 두 값이 같으면 ARSF가 기동을 거부한다(읽기 권한자가 실행 사실을 쓰지 못하게).
- 둘 다 개발용 공유 비밀이다. 실행 사실을 증명하지 않으며 운영 인증 계약이 아니다.

## 8. 미해결·확장 제안

- **생산자 부재**: 실행 후 Hook 기반 callback 구현(Adapter) 또는 집행 지점에서의 관측(Enforcement가
  하위 호출을 직접 감싸는 구조)이 필요하다.
- **202와 최종 통제 응답**: ARSF PRE는 `202`(접수)만 돌려준다. (2026-10-30 갱신) 최종 통제 결과는
  `GET /v1/runtime/evaluations/{evaluation_id}/control`(통제 토큰)이 제공하고, Adapter `guard_control` 모드가
  이를 읽어 ALLOW/CONTINUE에만 계속한다(`core/README.md` 8.7절). Decision 공급자는 기본 미설정(→ FAILED)이며,
  `ARSF_DECISION_SOURCE=pd-inprocess`이면 실제 PD 서비스가 Decision을 낸다(2026-10-30, 8.8절). 이 지시는 실행
  사실이 아니므로 이 문서의 callback은 여전히 필요하다.
- **근거 수준 필드**: `execution_evidence: "OBSERVED" | "DERIVED" | "UNKNOWN"` 추가 제안
  (팀 E9 보고서 §16과 같은 분리). 현재 ARSF는 받지 않는다.
- **병렬 tool 호출**: Hermes는 한 턴의 여러 호출을 같은 세션에서 병렬로 실행할 수 있다(팀 E7
  보고서). ARSF는 세션당 미해결 호출 1개라 두 번째 PRE는 `SESSION_BUSY`로 실패한다.
  직렬화 또는 분기 모델 합의 필요.
- **지원되지 않는 결과 형식**: §4 목록 밖의 형식은 실제 사례 확보 후 검증.
