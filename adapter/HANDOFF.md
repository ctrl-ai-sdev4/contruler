# CTRL+AI Adapter 개발 인수인계

작성 기준일: 2026-10-29. 이 문서는 후속 개발자가 구현·통합·검증 범위와 남은 작업을 이어받기 위한 초안입니다. 설치·설정·전체 파일 목록·상세 동작은 [Adapter README](README.md)를 기준으로 읽고, 이 문서에서는 인계 시점의 상태와 근거를 정리합니다.

## 1. 기준과 상태 표기

| 항목 | 확인 내용 |
| --- | --- |
| 통합 브랜치 | `integration/adapter-handoff` |
| 최초 인계 문서의 코드·README 기준 HEAD | `54e10a29125be82da78ac7773a5f5f5111031b43` |
| 최초 인계 문서 당시 로컬 main 및 저장된 origin/main | `719b8211ce49963aa3c283c99f75e4689c9037d3` |
| 이번 현행화 기준 HEAD | `357d0e071fa413e23166934ca8cd7c365202ed48` |
| 현재 로컬 main | `719b8211ce49963aa3c283c99f75e4689c9037d3` |
| 현재 저장된 origin/main | `0bbc7cc3ac2448880d778b96cd376e1d17568d6b` |
| 문서 작성 전 상태 | 작업 트리 Clean, 진행 중인 Merge 없음 |
| 최초 문서 작성 작업 | 새 초안 한 개 작성 및 정적 확인. 테스트·서버·Hermes CLI 실행, Commit·Push·PR 생성 없음 |
| 이번 문서 현행화 | 최신 main 병합과 추가 테스트 Commit 반영. README/HANDOFF만 수정·정적 검토. 테스트·서버·Hermes CLI 실행, Commit·Push·PR 생성 없음 |

`origin/main`은 로컬 원격 추적 참조입니다. 이번 작성에서는 네트워크로 원격 최신성을 확인하지 않았습니다. 로컬 main에는 아래 Adapter 고유 변경이 아직 포함되지 않았으며, 팀 main 반영은 별도 단계입니다.

- **완료(구현·통합):** 해당 최소 범위의 코드와 원본 이력이 통합 브랜치에 존재함. Adapter 전체 완료 또는 운영 보장을 뜻하지 않음.
- **검증 기록:** 제공된 과거 실행 결과. 이번 문서 작성에서 새로 실행한 결과와 구분함.
- **미완료:** 현재 Adapter에 구현·연결되지 않은 기능.
- **추가 결정·검증 필요:** 계약·처리 주체·환경 호환성 등을 후속으로 확인해야 함. 담당자·일정·성능 목표·새 API 계약을 이 문서에서 확정하지 않음.

## 2. 인계할 구현 범위

| 영역 | 완료된 최소 범위와 코드 근거 | 경계 |
| --- | --- | --- |
| Hermes 사용자 Plugin | [plugin.yaml](hermes_plugin/ctrlai_adapter/plugin.yaml), [register()](hermes_plugin/ctrlai_adapter/__init__.py): 정상 등록 시 PRE 1개·POST 1개·unload callback 1개, `ctx.on_unload()`로 POST 큐 정리 | POST 등록은 PRE 모드 선택과 독립적. 저장소와 실제 설치·활성 Plugin 사본은 다를 수 있음 |
| PRE 관측 | `adapter_entry()`가 Tool 이름·args·5개 실행 식별자를 받고 취득 상태를 구분 | 로그 관측은 Guard 평가·전송 완료가 아님. 상세 로그 범위는 README 9절 |
| legacy | `ctrlai_execution_mode` 생략 또는 `legacy`, G3 비활성 시 관측 후 계속 | 기본 경로는 Guard Decision을 요구하지 않음 |
| G3 개발 시험 | [g3_trial.py](hermes_plugin/ctrlai_adapter/g3_trial.py): legacy에서 `CTRLAI_ADAPTER_G3_TEST_ENABLED=1`, `CTRLAI_ADAPTER_G3_TEST_PORT` 지정. Identity가 일치하는 정확한 terminal/pwd 요청과 Mock ACK 확인 | 다른 terminal 명령·시험 실패는 차단. terminal 이외 Tool은 기존 관측 유지. ACK는 ALLOW가 아님 |
| policy 개발 경로 | `_make_policy_router()`, [allow_hook.py](hermes_plugin/ctrlai_adapter/allow_hook.py): 정확히 `policy`, 유효한 정수 `ctrlai_guard_port`, G3 비활성 조건에서 통제 | terminal/pwd 및 식별 가능한 native MCP만 지원. 미지원 Tool·부적절한 설정·port 주입·G3 충돌은 차단 |
| pre_intake 개발 경로 | 최신 main에서 추가한 [pre_intake.py](hermes_plugin/ctrlai_adapter/pre_intake.py): 명시적 모드·URL·Timeout·G3 비활성 조건으로 native MCP PRE 접수·202 검증·접수 ID 보관·별도 상태 조회 | 접수 성공·실패 모두 차단 지시. 내장 Tool 미전송. 자동 polling·최종 Decision 연결·POST 보고 없음. 상세 설정·한도·HTTPS 조건은 README 1절과 CHANGELOG |
| 요청·policy 통제 응답 | [request.py](hermes_plugin/ctrlai_adapter/request.py), [policy_transport.py](hermes_plugin/ctrlai_adapter/policy_transport.py): 독립 request_id, Session/Call ID 보존, HTTP 200의 ID 일치 및 `ALLOW/CONTINUE`·`DENY/BLOCK` 검증 | policy Hook은 검증된 ALLOW에만 계속하고 DENY·통신/응답 오류는 차단. HTTP 202 접수와 HTTP 200 Mock ACK는 최종 통제 결과가 아님. pre_intake는 202 접수 뒤에도 차단 |
| native MCP | [hermes_registry.py](hermes_plugin/ctrlai_adapter/hermes_registry.py): 로딩된 Registry·서버 매핑·Handler closure로 등록 이름과 원래 이름·서버를 구분 | Utility Handler·미확인 구조는 지원하지 않음. 내부 API·버전에 의존하며 최종 dispatch Handler·인자를 고정하지 못함 |
| POST 관측·보관 | `PostToolObservation`, `_PostObservationBuffer`: 알려진 필드 snapshot, 취득/캡처 상태, FIFO·보호 한도·진단, unload 정리 | POST callback은 보관 후 종료. `take_post_tool_observation()`은 별도 로컬 호출 시 하나씩 소비 가능하며 자동 Guard 전송은 없음 |
| POST 로컬 평가 | `assess_post_tool_execution()`: evidence·unknown_reasons, `POST_OBSERVATION_ONLY` 범위 | `handler_entry/external_request/external_effect` 모두 `EXECUTION_UNKNOWN`. `ok`·결과 존재·block 표지만으로 외부 실행·효과를 확정하지 않음 |

제품 Hook은 Handler를 직접 실행하지 않고 Hermes 기존 실행 경로에 계속/차단을 반환합니다. 개발용 응답 형식·모드별 전송 주소 제한·Timeout·보호 한도는 [README 1절](README.md#1-현재-구현-범위)의 현재 구현 규칙이며 정규 API 계약이나 성능 목표가 아닙니다. POST는 Hermes 경계의 관측이므로 원래 MCP wire 응답과 같다고 가정하지 않습니다.

PRE 접수 기록은 router별 `IntakeStore`, POST 관측은 기존 Adapter 모듈의 FIFO입니다. 두 저장소를 자동 연결하거나 evaluation_id로 POST를 자동 보고하는 코드는 없습니다. POST FIFO는 unload 시 close·정리하고 늦은 POST를 거부하지만 PRE IntakeStore에는 명시적인 unload close/clear 경로가 없습니다. router 참조 해제에 따른 회수와 명시적 즉시 정리 보장은 구분해야 하며, 이 차이만으로 메모리 누수·보안 취약점이 확정됐다고 단정하지 않습니다.

## 3. 통합 이력과 원본 Commit 보존

| 작업 | 정확한 Commit SHA | 인계 범위 |
| --- | --- | --- |
| CTRLAI-51 | `9fdd4818c6ef7abe94c4955f595480c04425ef50` | POST 관측·상태·FIFO·보호 및 관련 테스트 |
| CTRLAI-52 | `cfc205b79d8f0ff43258260893d53c7edb9f33e4` | 실행 범위·evidence·불확실성 평가 |
| feat/ctrlai-50 병합 | `7e04d6733b440f9881ab732c0ff06b1cd753ea72` | main 기준에서 Merge Commit으로 CTRLAI-51/52 이력 보존 |
| CTRLAI-56 | `0e81485277815c7d01ab85deef7633551d6397f1` | Guard Failure 5종의 실행 전 차단 테스트. 제품 코드 변경 없음 |
| feat/ctrlai-55 병합 | `a472c6819d1bf9e13a4fb2098c4e75f03f84b202` | 공통 Dispatch 테스트 충돌 조정, 기존 POST와 신규 Failure Assertion 함께 보존 |
| Hermes 시험 경로 이식성 | `7bdb6b77c57c81917b6e2e90e00c27c73128deff` | 개인 고정 경로 대신 사용자 홈 기본값·`CTRLAI_HERMES_SOURCE_ROOT` 지원 |
| README 현행화 | `54e10a29125be82da78ac7773a5f5f5111031b43` | 구현·시험·검증 이력·미완료 구분, POST 별도 소비와 모드별 Tool 처리 명확화 |
| 최초 HANDOFF 추가 | `53042ac15672231ad08a8e4b2a1313a2f333d06b` | 기존 인수인계 문서 작성·정적 검토 |
| 최신 main의 PRE 접수 구현 | `0bbc7cc3ac2448880d778b96cd376e1d17568d6b` | pre_intake·CHANGELOG 및 등록 분기 추가. 기존 CTRLAI-51/52/56 개발 범위와 구분 |
| 최신 main 병합 | `b34c4af4f19f64d63040af76ed3b1c65496d83cd` | 첫 docstring 충돌만 조정하고 기존 PRE/POST·unload와 pre_intake를 함께 보존 |
| pre_intake·POST 공존 테스트 | `357d0e071fa413e23166934ca8cd7c365202ed48` | 신규 `adapter/tests/test_pre_intake_handoff.py` 하나만 추가, 191줄. 제품 코드 변경 없음 |

정적 Git 확인에서 원본 CTRLAI-51/52/56 Commit 세 개는 모두 기준 HEAD의 조상입니다. 원본 SHA를 재작성하지 않았습니다. 첫 병합 메시지에는 초기 브랜치명 `integration/adapter-handoff-261029`가 남아 있으며, 이후 브랜치 이름만 변경한 이력과 모순되지 않습니다.

최신 main Merge Commit의 첫 부모는 `53042ac15672231ad08a8e4b2a1313a2f333d06b`, 둘째 부모는 `0bbc7cc3ac2448880d778b96cd376e1d17568d6b`입니다. 이후 `357d0e0`은 테스트 파일 추가 Commit이며 부모는 `b34c4af`입니다. main에서 추가한 pre_intake를 병합한 이력과 기존 Adapter 개발 이력을 구분합니다.

CTRLAI-56 통합 시 `drain_observations()`와 `invoke_dispatch()`를 모두 유지했습니다. Failure POST Mock도 실제 `_on_post_tool_call()`에 위임하며, 공통 차단 검사는 Handler·dispatch 미호출과 POST의 `blocked/plugin_block`, UNKNOWN 평가를 함께 확인합니다. 근거는 [통합 Dispatch 테스트](tests/test_allow_hermes_dispatch.py)입니다.

## 4. 전체 회귀 결과와 재현 명령

### 4.1 실제 검증 기록

**2026-10-29 일반 WSL에서 확보했다고 사용자가 제공한 전체 회귀 결과**입니다. 이번 문서 작성에서는 테스트를 실행하거나 실행 로그를 새로 수집하지 않았습니다.

| 구간 | 대상 | 제공된 결과 |
| --- | --- | --- |
| A1 | 일반 비HTTP 9개 파일 | 172 PASS |
| A2 | loopback을 포함한 일반 단위·통합 5개 파일 | 104 PASS |
| B | Guard 개발 Receiver 자체 | 17 PASS |
| C | Hermes 비HTTP Dispatch | 6 PASS |
| D | Hermes HTTP Dispatch 고유 사례 | 4 PASS, 의도된 6 SKIP |
| E | POST 관측·보호·실행 근거 평가 | 39 PASS |
| **전체** | **고유 테스트 342개** | **342 PASS, 의도된 6 SKIP, FAIL 0, ERROR 0** |

위 기존 회귀 대상의 정적 집계는 Adapter 16개 파일의 고유 메서드 325개와 Receiver 17개입니다. HTTP 클래스가 상속한 비HTTP 6개는 중복 실행하지 않고 Skip하므로 기존 회귀의 unittest 보고 항목 합계는 348개입니다. subTest 반복이나 기본/명시 경로 재실행을 고유 사례로 합산하지 않습니다. A1의 172 PASS는 이 전체 회귀 구간이며 README의 과거 172 PASS 이력과 동일 시험 집합이라고 가정하지 않습니다. 이전 별도 경로 검사 8 PASS도 이 합계에 추가하지 않습니다. 현재는 신규 공존 테스트 4개가 추가돼 Adapter 17개 파일·329개 정의이며 병합 후 실행 기록은 4.3절에서 별도로 구분합니다.

이 회귀는 합성 Handler·PD 응답과 loopback 시험을 포함합니다. 실제 사용자 Hermes Plugin 설치·등록·채팅 실행, 외부 MCP·Gmail·LLM, 정규 Guard E2E 완료를 증명하지 않습니다.

### 4.2 실행 명령

아래는 README와 현재 테스트 소스에 맞춘 재현 명령입니다. **이번 작성에서 실행하지 않았습니다.** 실행 위치는 내려받은 저장소 루트입니다. Python 파일을 새 프로세스에서 실행해 `sys.modules` 대역·reload 등의 간섭을 줄이며, Dispatch의 audit hook이 다른 시험 프로세스에 남지 않도록 합니다. 추가 설치나 사용자 설정 변경을 전제로 하지 않습니다.

**A1 — 파일마다 별도 discovery**

```bash
(
  for adapter_case in \
    test_request.py \
    test_synthetic_terminal.py \
    test_terminal_identity.py \
    test_hermes_registry.py \
    test_mcp_identity.py \
    test_allow_hook.py \
    test_mcp_allow_hook.py \
    test_g3_trial.py \
    test_policy_router.py
  do
    python3 -I -S -B -m unittest discover \
      -s adapter/tests -p "$adapter_case" -v || exit "$?"
  done
)
```

**A2 — loopback을 포함한 일반 회귀**

```bash
(
  for adapter_case in \
    test_mock_guard_receiver.py \
    test_live_mock_receiver.py \
    test_mock_transport.py \
    test_policy_transport.py \
    test_allow_receiver_integration.py
  do
    python3 -I -S -B -m unittest discover \
      -s adapter/tests -p "$adapter_case" -v || exit "$?"
  done
)
```

**B / C / D / E — 각각 새 프로세스**

```bash
# B: 개발 Receiver 자체
python3 -I -S -B -m unittest discover -s guard_api -p 'test_receiver.py' -v

# C: 비HTTP Dispatch
python3 -I -S -B adapter/tests/test_allow_hermes_dispatch.py AllowHermesDispatchTests -v

# D: HTTP Dispatch
python3 -I -S -B adapter/tests/test_allow_hermes_dispatch.py HttpDenyHermesDispatchTests -v

# E: POST 관측
python3 -I -S -B adapter/tests/test_post_observation.py -v
```

일반 discovery는 Dispatch를 Skip하므로 C·D의 명시적 실행을 생략하면 안 됩니다. 위 분리에서는 E를 A1/A2에서 제외했으므로 POST도 중복 실행하지 않습니다. 전체 명령을 한 번씩 실행하면 Python 프로세스는 18회이며 테스트 실행·고유 사례 수와 구분합니다.

C·D는 호환되는 Hermes 원본 소스가 필요합니다. 기본값은 `Path.home() / ".hermes" / "hermes-agent"`이고, 다른 위치는 명령 앞에 `CTRLAI_HERMES_SOURCE_ROOT="/absolute/path/to/hermes-agent"`를 붙여 해당 프로세스에만 지정합니다. 빈 값·상대 경로는 오류이며 소스 누락을 Skip으로 처리하지 않습니다. 이 변수는 `HERMES_HOME`이나 Plugin 설치 위치를 변경하지 않습니다. 상세 조건은 [README 11절](README.md#11-검증-현황-및-제한-사항)을 참고하세요.

A2·B·D는 소켓 생성이 허용된 일반 WSL에서 실행합니다. 제한 환경에서 `PermissionError`가 나면 해당 구간의 환경 제한·미실행 수를 기록하고 sudo·권한 확대·설정 변경으로 우회하지 않습니다. A1·C·E는 서버 없이 실행할 수 있지만 호환 소스·Python 및 스레드 실행 조건을 확인해야 합니다. 실행 후 FAIL/ERROR·예상 외 Skip·자원 정리 오류와 Git 작업 트리 변경 여부를 확인합니다.

### 4.3 최신 main 병합 후 제공된 검증 기록

사용자가 일반 WSL에서 **병합 HEAD `b34c4af4f19f64d63040af76ed3b1c65496d83cd`를 기준으로** 기존 회귀와 신규 Mock 공존 시험을 각각 실행했다고 제공한 기록입니다. 신규 테스트 파일을 Commit하기 전의 실행이며, 현재 HEAD `357d0e071fa413e23166934ca8cd7c365202ed48`에서는 테스트를 재실행하지 않았습니다. 이번 문서 현행화에서도 테스트를 실행하거나 로그 원문을 새로 수집하지 않았습니다.

| 구간 | PASS | 의도된 SKIP | FAIL | ERROR |
| --- | ---: | ---: | ---: | ---: |
| 기존 회귀 — 4.2절의 A1/A2/B/C/D/E | 342 | 6 | 0 | 0 |
| 신규 Mock 기반 pre_intake·POST 공존 | 4 | 0 | 0 | 0 |
| **합계** | **346** | **6** | **0** | **0** |

기존 342개를 과거 반복 실행과 다시 합산하지 않습니다. 고유 사례는 346개, 상속된 의도적 Skip을 포함한 보고 항목은 352개입니다. 신규 4개는 다음 별도 프로세스로 재현합니다. 기존 4.2절의 18회에 이 명령 1회를 추가하면 Python 프로세스는 총 19회입니다.

```bash
python3 -I -S -B adapter/tests/test_pre_intake_handoff.py -v
```

[공존 테스트](tests/test_pre_intake_handoff.py)는 유효한 설정의 실제 router·POST 등록, 합성 202 접수 후 차단·수동 POST 관측·UNKNOWN 평가, 잘못된 URL/G3 충돌 시 차단·등록 유지, POST unload·늦은 POST 거부를 검증합니다. 전송 응답과 MCP Identity는 Mock이며 POST callback은 직접 호출합니다. 실제 Hermes가 PRE 차단 뒤 POST를 자동 발생시켰다는 결과가 아니며 실제 ARSF API 종단 간 연결·실제 MCP/Gmail/LLM 호출·다른 Hermes 버전 호환성도 검증하지 않습니다. PRE IntakeStore unload 정리, 실제 HTTP/TLS, 저장소 중복·한도·상태 조회 전반은 이 신규 4개의 보장 범위가 아닙니다.

## 5. guard_api/ 인수인계

**현재 유지하는 개발·테스트용 HTTP Receiver이며 삭제가 확정된 것이 아닙니다.** [receiver.py](../guard_api/receiver.py)는 processor 미지정 시 ACK를, 주입 시 제한된 EN 정상 결과를 반환합니다. processor 예외는 응답 없이 연결을 닫습니다. Receiver 자체는 실제 EV/PD 평가 API·Runtime State 갱신 기능을 구현하지 않습니다.

직접 의존 시험은 다음과 같습니다.

- [test_allow_receiver_integration.py](tests/test_allow_receiver_integration.py): 실제 EN·HTTP·Hook 결과, ACK 거부·ID 불일치·응답 유실.
- [test_policy_transport.py](tests/test_policy_transport.py): 통제 응답·Timeout·framing·ID·재시도 금지 등.
- [test_allow_hermes_dispatch.py](tests/test_allow_hermes_dispatch.py)의 HTTP 클래스: terminal/MCP DENY, 202 ACK·PD Decision 미생성 후 Handler 차단·POST 관측.
- [test_receiver.py](../guard_api/test_receiver.py): Receiver 자체의 수신·응답·processor·binding 검증.

[mock_guard_receiver.py](tests/mock_guard_receiver.py)는 고정된 합성 Tool 2종, [live_mock_receiver.py](tests/live_mock_receiver.py)는 정확한 terminal/pwd/LIVE만 받으며 둘 다 기본적으로 ACK용입니다. 현재 개발 Receiver의 processor·EN 결과·오류 연결 종료·응답 변조·수신 ID 관측 기능을 기존 Mock에 이름만 바꿔 단순 대체할 수 없습니다.

후속 정규 API 통합 시 유지·대체·삭제를 결정하되, 실제 HTTP·EN·Failure 검증 의미를 먼저 대응시켜야 합니다. 정규 API가 생겨도 잘못된 응답·Timeout을 주입하는 시험 지원 기능은 필요할 수 있습니다. 독립 실행 `main()`의 저장소 외 수동 사용 여부도 미확인입니다. 현재 경로·구현 전체의 영구 보존이나 무조건 삭제를 이 초안에서 결정하지 않습니다.

## 6. 미완료 기능과 후속 작업

아래 CTRLAI-57/58/59 및 CTRLAI-46~49의 작업명·범위는 사용자가 별도로 검토해 제공한 **과거 WBS/Jira 스냅샷**에 근거합니다. 저장소에서 해당 WBS 원문을 확인한 것은 아니며, 실시간 Jira 상태·최신 담당자 배정·완료 여부를 뜻하지 않습니다. 현재 구현 상태는 Adapter 소스·테스트·README를 기준으로 구분합니다.

| 현재 상태 | 후속 작업 | 확인할 경계 |
| --- | --- | --- |
| **미완료** — 정규 Guard 최종 통제 API 연결 | 최종 요청·응답·Failure 계약, 실제 진입점 및 Adapter 연결 확인 | pre_intake의 EV 202 접수와 policy가 요구하는 최종 HTTP 200 통제 결과를 연결할 주체·방식은 추가 결정 필요 |
| **부분 구현 / 실제 환경 미검증** — pre_intake | main의 PRE 접수·기록·명시적 상태 조회와 기존 POST 공존을 인계 | Mock 공존 4 PASS와 실제 ARSF/Hermes 연결을 구분. 최종 Decision·자동 polling·결과 보고는 미구현 |
| **미완료** — CTRLAI-53 | POST Guard 보고 생산자·소비·전송 경로 구현 | 현재 FIFO는 자동 소비하지 않음. PRE/POST 상관관계·누락·실패 처리 등은 API·EV와 합의 필요 |
| **미완료** — CTRLAI-54 | 결과 보고 ACK와 Runtime State 반영 완료 확인 구현 | 접수·상태 반영·영속 저장의 보장 범위를 임의로 동일시하지 말고 확인 |
| **미구현 / 계약 검토 필요** — CTRLAI-57 | 실행 후 보고 실패·실행 여부 불명·Runtime State Commit 미확인 시 후속 실행 처리 개발·계약 검토 | 현재 로컬 POST 평가와 실행 전 Guard 실패 차단이 이 후속 처리의 구현을 뜻하지 않음. 재시도·보류·재개 조건은 별도 합의 필요 |
| **추가 결정·확인 필요** — CTRLAI-58 | 원격 Guard 요청 주체 인증·통신 보호 조건 확정 및 적용 상태 확인 | policy는 loopback HTTP, pre_intake는 HTTPS 인증서·호스트명 검증도 지원. 요청 주체 인증 토큰·mTLS는 미구현이며 다른 모듈의 인증 계약이 Adapter에 적용됐다고 가정하지 않음 |
| **현재 policy 미지원 / 추가 결정 필요** — CTRLAI-46~49 | ESCALATE/TRANSFORM 처리 범위·승인 대기·인자 변환 및 후속 평가 계약 검토 | 현재 `policy_transport.py::_parse_policy_response()`는 ALLOW/CONTINUE·DENY/BLOCK만 수용. ESCALATE/TRANSFORM은 응답 오류로 차단하며 전용 처리 경로는 미구현. 거부 사례는 `test_policy_transport.py::test_invalid_decisions_types_and_contradictory_pairs_are_rejected()`에 존재 |
| **수신만 구현 / 워크플로 미구현** — guard_control의 ESCALATE·TRANSFORM (2026-11-02) | 사용자 승인 API·UI, 보류 원본 재개, Agent 수정 안내 전달·새 Call 연결 | guard_control은 ARSF 응답 1.0의 ESCALATE/REQUEST_USER_DECISION·TRANSFORM/REQUEST_REVISION을 정상 결과로 검증하고 `IntakeRecord`에 decision_id·message·transform을 보관하지만 원본은 실행하지 않음. 승인 요청·대기, 재개, 수정 안내 전달은 하지 않음. 상세는 CHANGELOG 2026-11-02 |
| **문서 존재 / 환경 검증 미완료** — CTRLAI-59 | Adapter 설정·재현 안내를 다른 팀원 환경에서 확인 | README와 4.2절에 안내·명령이 존재하는 것과 실제 설치본·다른 PC에서 재현 검증을 마친 것은 구분. 이 문서로 Jira 작업 완료를 판정하지 않음 |
| **구현된 한계 / 추가 결정 필요** — 실행 증거 | Handler 진입·외부 요청·외부 효과와 EV 입력 상태의 대응 검토 | POST의 status·결과·block 표지를 실행 성공/미실행 사실로 임의 승격하지 않음 |
| **추가 결정 필요** — 테스트 Receiver 정리 | 의존 시험과 오류 주입 기능을 확인한 뒤 유지·대체·삭제 판단 | 5절의 HTTP·EN·Failure 회귀 보존 |
| **미검증** — 실제 Plugin 배포·실행 | 실제 홈·프로필의 설치 사본, 전체 파일, PRE/POST 등록·unload 및 실행 관측 확인 | 저장소 파일 변경만으로 설치 사본·실행 프로세스가 갱신되지 않음. 현재 PRE/POST 사본의 Doctor 결과는 과거 PRE 전용 기록으로 대신할 수 없음 |
| **미검증** — 다른 PC·Hermes 버전 | 호환 소스·Python·내장 Tool/MCP 식별 및 필요한 통합 회귀 확인 | 시험 경로 이식성 구현이 다른 환경 호환성 검증 완료를 뜻하지 않음 |

API 연결·보고·ACK 구현 후에는 단위 시험뿐 아니라 기존 ALLOW/DENY·Failure·POST·ID 연결 및 실제 Plugin 경계의 필요한 통합 회귀를 수행해야 합니다. 기존 342 PASS와 신규 Mock 공존 4 PASS는 새로 구현할 보고·ACK·최종 통제 연결 경로의 통과 결과가 아닙니다. 후속 작업의 담당자와 일정은 별도로 결정합니다.

### 6.1 Hook 실행 경계의 추가 검증 필요 위험

일반 Guard 통신·응답 실패 시 Adapter가 block을 반환하는 경로는 CTRLAI-56 시험 범위입니다. 이와 별도로 Hermes Hook dispatch 기반시설에서 예외가 발생해 차단 지시가 실행 경계에 전달되지 않을 가능성은 추가 검증이 필요합니다. [Dispatch 시험](tests/test_allow_hermes_dispatch.py)의 `prepare_sources()`는 설치 Hermes 원본 소스를 읽으며 `memory_config()`로 `hook_callback_timeout=0`을 공급합니다. 따라서 이 시험 결과만으로 모든 기반시설 예외·Timeout 및 worker 경계의 차단을 보장하지 않습니다.

이번 정적 확인에서 읽은 설치 Hermes의 `model_tools.py::_pre_dispatch_guards()`에는 Hook dispatch 바깥 예외를 기록한 뒤 `block_message`가 없으면 후속 경로로 진행할 수 있는 구조가 있습니다. 반면 `hermes_cli/plugins_dispatch.py::PluginDispatchMixin.invoke_hook()`에는 PRE callback 예외·Timeout을 block으로 바꾸는 처리가 있으므로 callback 실패 전체를 fail-open으로 단정하지 않습니다. 설치 원본은 저장소에 고정된 코드가 아니며 버전별 확인이 필요합니다. 해당 바깥 예외 경로의 실제 실행 허용을 이번에 재현한 것은 아니고, 제공된 전체 회귀 기록도 이를 재현·검증한 근거로 삼지 않습니다. 실제 설치 버전에서 별도 검증할 위험이며 확정된 취약점·재현 완료 결함으로 보고하지 않습니다.

### 6.2 인계 후 첫 확인 항목

- 정규 Guard 실행 전·후 API 계약과 실제 구현·진입점, 최종 통제 결과·보고 ACK·상태 반영 확인의 연결 상태를 확인합니다.
- CTRLAI-53/54/57/58/59 및 ESCALATE/TRANSFORM 후속 작업의 담당·우선순위를 팀과 확인합니다. 과거 스냅샷으로 새 배정이나 일정을 확정하지 않습니다.
- 기존 시험의 합성 Handler·메모리 설정과 실제 Plugin 설치본·PRE/POST 등록·Hermes 버전의 차이를 확인합니다.
- 정규 API 연동 후 필요한 ALLOW/DENY·Failure·POST 보고·ACK/Commit·실행 불명 처리 및 Hook 경계 회귀 범위를 합의하고, 기존 4절 시험과 새 경로 검증을 구분합니다.

### 6.3 pre_intake 관련 추가 결정 사항

- router별 PRE 접수 상태의 unload 수명·명시적 정리·진행 중 요청 및 늦은 callback 처리 계약.
- PRE의 request/evaluation ID와 POST 관측을 연결할 책임 및 evaluation_id 기반 보고 경로.
- 항상 차단된 접수 요청의 후속 상태·보고 방식과 ARSF 미해결 PRE의 해소.
- 기록 한도 제거·재시작 이후 request ID 재생성과 멱등성 범위.
- 현재 HTTPS 서버 인증서 검증과 구분되는 요청 주체 인증·통신 보호의 후속 설계.
- 명시적 상태 조회 helper를 자동으로 호출할지 여부와 호출 주체·실패 처리.

현재 코드가 가진 수명 차이와 구현 부재를 확인한 것이며 메모리 누수·보안 결함을 재현한 결과가 아닙니다. 새 모드의 구현 책임을 이 인계 문서에서 임의로 인수하거나 담당자·일정·API 계약을 확정하지 않습니다.

## 7. 근거 문서와 추가 확인

- [Adapter README](README.md): 현재 동작·모드·설치·로그·테스트 목록과 기존 검증 기록. 이 초안은 설치 설명을 대체하지 않습니다.
- [POST 관측 테스트](tests/test_post_observation.py), [policy Router 테스트](tests/test_policy_router.py), [Dispatch 테스트](tests/test_allow_hermes_dispatch.py): 구현 범위와 증거 한계의 코드 근거.
- [CHANGELOG](CHANGELOG.md), [pre_intake.py](hermes_plugin/ctrlai_adapter/pre_intake.py): 최신 main의 PRE 접수 설정·검증·저장 한도·HTTPS·상태 조회와 미구현 경계.
- [pre_intake 공존 테스트](tests/test_pre_intake_handoff.py): 실제 router와 수동 합성 POST를 연결하는 최소 Mock 시험. 4.3절의 사용자 제공 실행 기록과 함께 확인.
- [ARSF 실행 결과 callback 계약 초안](../execution-evaluation/docs/RESULT_CALLBACK_CONTRACT.md): 수신 측 참고 자료. 2026-10-20 Adapter 상태를 적은 부분은 POST 추가 전 이력이며 현재 구현 판단에 그대로 적용하지 않습니다. execution 변환 설명도 현재의 보수적 UNKNOWN 평가와 재조정이 필요합니다. 이 문서의 존재가 생산자 연결 완료를 뜻하지 않습니다.
- 위 callback 초안의 Adapter 202 거부 설명은 현재 policy 경로에 해당하며, 이후 추가된 pre_intake 접수 경로와 구분해야 합니다. 접수 기록 추가가 POST 생산자·전송 완료를 뜻하지 않습니다.
- [PD API 계약 초안](../policy-decision/docs/contract/Decision_API_계약_v0.1.md): 후속 연결 검토용. Adapter 최종 통제 API 계약으로 새로 확정하지 않습니다.
- [CONTRIBUTING.md](../CONTRIBUTING.md): 기존 Git·PR 협업 규칙. 이번 초안 작성에서 Git 변경 작업은 하지 않았습니다.

별도 개인 개발 현재상태 문서·Jira WBS 원문은 저장소 파일 검색에서 발견하지 못했습니다. Jira 실시간 상태·원격 최신성·이번 WSL 실행 로그 원문은 별도 확인 대상입니다. 사용자 제공 회귀 결과, 정적 소스 확인, Git 이력 확인을 구분해 이 초안을 검토해야 합니다.
