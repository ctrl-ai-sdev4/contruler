# Hermes 소스 경로 이식성 최소 수정 기록

## 기준과 현재 상태

- 날짜: 2026-10-22 (Asia/Seoul).
- 브랜치: `test/guard-integration`.
- 기준 HEAD: `e763c438127f9fbc9358d41b7da347a655262914`.
- 최초 코드 작성 승인 범위: 아래 기존 코드 2개 수정, 경로 회귀 테스트 및 본 기록 신규 작성. 당시 README와 나머지 소스·설정은 보존했다.
- 후속 승인 범위: 별도 승인된 회귀를 순차 실행했으며, 이번에는 README 3개와 본 기록만 갱신하고 공유 후보를 Staging·검토한다. 추가 테스트·Commit·Push는 수행하지 않는다.
- **최초 작성 당시 테스트 미실행:** 최초 단계는 코드·테스트 작성과 정적 점검까지였다. pytest/unittest, 격리 subprocess 시험, 실제 Hermes·Guard·Tool·OPA·OpenRouter는 실행하지 않았다. 설치·기존 프로세스 조작·Fetch·Staging·Commit·Push도 하지 않았다.

## 변경 배경

`integration_tests/terminal_metadata.py`는 `/home/yeong/.hermes/hermes-agent/tools/terminal_tool.py`, `adapter/tests/test_allow_hermes_dispatch.py`는 `/home/yeong/.hermes/hermes-agent`를 고정 사용했다. 다른 WSL 계정의 홈 또는 별도 설치 위치에서는 소스를 찾지 못했다.

Metadata 기본 경로는 `terminal_metadata.HERMES_SOURCE`에서 `two_tool_metadata.TOOLS_ROOT`와 함수 기본값으로 전파된다. Bridge가 기존 `load_demo_metadata()`를 호출하는 관계를 바꾸지 않고, 경로 정의 두 곳만 수정한다.

## 실제 수정 파일과 범위

| 파일 | 변경 |
|---|---|
| `integration_tests/terminal_metadata.py` | 표준 라이브러리 `os`와 작은 `_hermes_source_root()` 추가. import 시 선택한 루트 아래 `tools/terminal_tool.py`를 기존 `HERMES_SOURCE`에 저장한다. 추출·검증 함수의 기존 인자·본문·반환·SHA-256 계산은 유지한다. |
| `adapter/tests/test_allow_hermes_dispatch.py` | 동일한 `_hermes_source_root()`로 기존 루트 상수를 import 시 확정한다. `ADAPTER_MODULES`에 `builtin_identity` 하나만 추가한다. |
| `integration_tests/test_hermes_source_paths.py` (신규) | 경로 설정·기본값·오류·snapshot·Metadata 이동·격리 Dispatch setup 회귀 13개 test 메서드를 작성한다. subTest 조합은 별도 PASS로 세지 않는다. |
| `integration_tests/HERMES_SOURCE_PATH_CHANGELOG.md` (신규) | 본 변경의 목적·범위·검증 예정 항목·미실행 상태를 기록한다. |

## 환경변수와 해석 규칙

새 `CTRLAI_HERMES_SOURCE_ROOT`는 **Hermes 소스 저장소 루트**다. `tools/`나 `terminal_tool.py`를 직접 지정하는 값이 아니다.

1. 미설정이면 `Path.home() / ".hermes" / "hermes-agent"`를 사용한다.
2. 설정되면 공백만 있는 값인지 검사한 후 원래 문자열을 `Path(value).expanduser()`에 전달한다. 실제 경로에서 선행·후행 공백을 제거하지 않는다.
3. 빈 문자열·공백만 있는 문자열과 `~` 확장 후 상대경로는 `ValueError`다.
4. `~` 확장은 지원하며 임의 `$VARIABLE` 확장, 설치 위치 탐색, fallback은 하지 않는다.
5. 모듈 import 시 한 번 확정한다. 이후 환경변수 변경은 기존 상수·함수 기본값을 바꾸지 않는다. 다른 설정은 새 프로세스에서 import 전에 전달한다.
6. 설정 해석은 소스 파일 존재 검사·읽기·Git·Hermes import를 하지 않는다. 파일 누락·권한 등은 기존 실제 Metadata 읽기나 SourceOnlyLoader의 읽기 시점에 드러난다.

`HERMES_HOME`은 Hermes 설정·세션·상태 홈이며 위 소스 루트와 독립이다. 두 값을 결합하지 않았다. 현재 사용자에서 환경변수 미설정 시 종전과 같은 소스 경로가 선택된다.

## 기존 동작·보안 경계 보존

- `HERMES_SOURCE` 이름과 각 파일에서의 의미를 유지한다. Metadata 모듈에서는 terminal 파일, Dispatch 시험에서는 저장소 루트다.
- `two_tool_metadata.py`의 `HERMES_SOURCE.parent`, `TOOLS_ROOT` 및 함수 기본값을 수정하지 않았다. Bridge 생성자·CLI·EV/D1/PD/EN 연결도 그대로다.
- Metadata source-default AST 추출·상대 provenance·원본 소스 SHA-256·고정 Fixture/Metadata snapshot을 변경하지 않았다.
- Dispatch 루트는 `prepare_sources()`의 `os.environ.clear()` 전에 모듈 전역에서 확정된다. 환경 초기화는 삭제하거나 완화하지 않았다.
- SourceAllowlist·SourceOnlyLoader·audit hook·파일 접근 제한·`-I -S -B` 검사·네트워크 및 프로세스 제한을 유지한다. 폴더나 Plugin 패키지 전체를 허용하지 않는다.

### builtin_identity 허용 목록 보완

현재 Adapter의 `hermes_registry.py`와 `allow_hook.py`는 `.builtin_identity`를 import하지만 독립 Dispatch 시험의 `ADAPTER_MODULES`에 이 모듈이 누락되어 있었다. 허용 목록에 이 이름 하나를 추가해 기존 소스 매핑과 파일 허용 집합에 정확한 파일이 포함되도록 한다. 일반 import 허용이나 Adapter 실제 Policy 로직 변경으로 우회하지 않는다.

## 신규 회귀 테스트의 검증 목표

| test 메서드 | 검증 목표 |
|---|---|
| `test_unset_variable_uses_user_home` | 두 모듈이 미설정 시 사용자 홈 기본 경로 선택 |
| `test_explicit_absolute_root` | 명시적 절대경로 선택 |
| `test_spaces_in_absolute_root_are_preserved` | 경로 요소의 공백·후행 공백 보존 |
| `test_tilde_expands_against_home` | `~` 확장 |
| `test_empty_and_whitespace_values_are_rejected` | 빈 값·공백·탭/줄바꿈만 있는 값 거부 |
| `test_relative_paths_are_rejected` | 일반 상대경로와 문자 그대로의 `$HOME/...` 거부 |
| `test_embedded_variable_text_is_not_expanded` | 절대경로 내부 `$VARIABLE`을 임의 확장하지 않음 |
| `test_hermes_home_is_not_the_source_root` | 상태 홈과 소스 루트 독립 |
| `test_missing_root_does_not_fall_back` | 없는 루트를 선택한 상태로 실제 읽기에서 실패. 기본 소스 재선택 없음 |
| `test_import_snapshot_and_existing_function_defaults_are_retained` | import 이후 환경변수 변경에도 상수·기존 함수 기본값·TOOLS_ROOT 유지 |
| `test_import_does_not_read_hermes_sources_or_start_processes` | import 시 소스 파일 읽기·Hermes import·Git 등 subprocess 실행 없음 |
| `test_relocated_hermes_metadata_and_hashes_are_identical` | 실제 비민감 Python 소스 3개만 임시 다른 경로로 복사하여 두 Tool Metadata와 provenance 해시 비교 |
| `test_dispatch_setup_keeps_selected_root_after_environment_clear_in_isolated_child` | 허용된 Hermes Python 소스만 임시 복사. 별도 `-I -S -B` child에서 기존 guarded setup을 호출해 환경 초기화 후 경로 유지·환경변수 삭제·builtin_identity 로딩 확인 |

일반 테스트 프로세스에서는 Dispatch 모듈의 클래스·함수를 비-main 이름으로 정의할 뿐 `prepare_sources()`를 호출하지 않는다. 제거할 수 없는 audit hook과 실제 Hermes 소스 로딩은 일회성 격리 child에만 설치한다. child는 기존 SourceAllowlist·I/O guard를 그대로 사용하며 추가 인증·사용자 설정을 물려주지 않는다.

임시 복사 대상은 Metadata용 `terminal_tool.py`, `file_tools.py`, `file_operations_common.py` 또는 Dispatch의 기존 `HERMES_MODULES`에 열거된 Python 소스뿐이다. `.env`, `auth.json`, 세션·로그·캐시는 복사하지 않는다. 임시 파일은 테스트가 실행될 때 생성·정리하며 이번 작성 단계에서는 생성하지 않았다.

## 변경하지 않은 기능과 자료

README 3개, `two_tool_metadata.py`, `hermes_two_tool_bridge.py`, `test_terminal_pre_integration.py`, 실제 Adapter Policy Hook·Transport, EV·PD·EN, 시험 Policy·JSON Fixture, PD ASSUMED Schema·계약, Hermes 원본과 개인 설정은 이번 변경 대상이 아니다. 기존 미커밋 코드와 변경 이력도 보존한다.

**Hermes 버전·Commit 자동 검사는 구현하지 않았다.** 경로를 지정할 수 있는 것과 그 소스의 호환성·무결성을 검증하는 것은 별개다. 과거 기준은 Hermes 0.22.2 / `d923a5eb487a17c0a68801bba9ef0f56c81040a8`이며, 기준 버전·소스와 기존 snapshot을 원하는 결과에 맞춰 변경하지 않는다.

## 최초 작성 당시의 검증 계획 (과거 기록)

최초 작성 종료 시 PASS/FAIL/ERROR/SKIP 결과는 **없음(미실행)**이었다. 아래는 당시 후속 실행 후보이며, 이후 실제 결과는 아래의 「경로 변경 후 실행 검증 결과」에 별도로 기록한다.

```bash
# 저장소 루트, 필요한 jsonschema와 기준 소스가 준비된 별도 Python 환경
"$HOME/.venvs/ctrlai-pd-uv/bin/python" -I -B -m unittest discover \
  -s integration_tests -p test_hermes_source_paths.py -v
```

- 기본 경로와 명시적 다른 루트에서 신규 회귀의 파일별 결과·종료 코드·실제 소스 버전/Commit을 기록한다. 소스가 없으면 source-dependent 사례는 SKIP이나 fallback 대신 실패한다.
- 격리 child 결과·기존 보안 제한 준수·임시 소스 정리 여부를 확인한다. Metadata/두 Tool 테스트에는 jsonschema와 실제 기준 소스가 필요하다.
- 기존 Bridge 5개 파일의 과거 51개 사례, 필요 범위의 Adapter 회귀, 독립 Dispatch 3개와 명시 선택 HTTP Dispatch 2개를 별도 승인 후 검증한다. HTTP class 전체 선택 시 상속 사례가 함께 수집될 수 있으므로 두 메서드를 정확히 선택한다.
- 과거 Adapter 206 PASS·Bridge 51 PASS·PD 47 PASS는 이전 작업 기록이다. 이번 수정의 PASS로 옮기거나 서로 합산하지 않는다. 새 테스트 메서드 수 역시 통과 수가 아니다.
- 당시에는 README를 수정하지 않았다. 이후 승인된 경로·Metadata 이동·격리 Dispatch 검증을 반영해 이번 문서 갱신에서 절대경로 미해결·builtin_identity 미보완 문구를 바로잡는다. 다른 팀원 PC 전체 데모 완료를 뜻하지 않는다.

## 최초 코드 작성 단계의 정적 점검 (과거 기록)

- 수정 Python 2개·신규 테스트 1개와 테스트 내부 child 코드 문자열은 AST/compile 문법 점검만 했다. 모듈 import나 테스트 실행 결과가 아니다.
- 두 `_hermes_source_root()`의 AST가 일치한다. 기존 Metadata 함수 2개와 Dispatch의 기존 함수·클래스 정의 9개는 작업 전 AST와 동일하다.
- Dispatch의 허용 모듈 목록 변화는 `builtin_identity` 하나의 추가뿐이다.
- 승인 범위 밖 Git 추적·미추적 파일 378개의 경로·내용 해시 목록은 작업 전과 같다. README 3개와 기존 다른 미커밋 작업도 보존됐다.
- 공백 오류를 점검했으며 HEAD와 비어 있는 Staged 상태를 유지한다. 이 점검은 위 회귀 테스트의 PASS를 대신하지 않는다.

## 경로 변경 후 실행 검증 결과 (2026-10-22)

코드 작성 후 별도 사용자 승인으로 아래 회귀를 실제 실행했다. 이번 문서 갱신 중 재실행한 결과가 아니다. 실행 환경은 Guard Python 3.14.4, Bridge 평가의 OPA 1.21.2, 기준 Hermes 소스다.

| 묶음 | 실제 최종 PASS | FAIL | ERROR | SKIP | 종료 코드 |
|---|---:|---:|---:|---:|---:|
| 신규 경로 회귀 | 13 | 0 | 0 | 0 | 0 |
| Bridge 5개 파일 재검증 (12+10+8+17+4) | 51 | 0 | 0 | 0 | 각 파일 0 |
| 독립 `AllowHermesDispatchTests` | 3 | 0 | 0 | 0 | 0 |
| 위 세 구간 합계 | 67 | 0 | 0 | 0 | 각 명령 0 |
| HTTP `test_terminal_deny_over_http` — 별도 기록 | 1 | 0 | 0 | 0 | 0 |
| HTTP `test_gmail_deny_over_http` — 별도 기록 | 1 | 0 | 0 | 0 | 0 |

HTTP 2 PASS는 직전 별도 승인 실행의 실제 결과이며 위 67개 공유 기준과 분리한다. **변경 후 Adapter 전체 회귀는 미실행**이다. 과거 Adapter 206 PASS·PD 47 PASS를 새 결과로 표기하지 않는다.

### 최초 오류와 재실행을 구분한 기록

| 대상 | 최초 샌드박스 실행 | 승인 후 동일 명령 재실행 |
|---|---|---|
| Two-tool Bridge 12개 | 소켓 생성 PermissionError로 9 ERROR | 12 PASS, 종료 0 |
| 직접 terminal PRE 10개 | 10 PASS, 종료 0 | 재시도 없음 |
| terminal PRE HTTP 8개 | 소켓 생성 PermissionError | 8 PASS, 종료 0 |
| 단일 terminal Bridge 17개 | 소켓 생성 PermissionError | 17 PASS, 종료 0 |
| Guard Processor 4개 | 소켓 생성 PermissionError | 4 PASS, 종료 0 |
| terminal HTTP Dispatch | `setUpClass` ERROR 1, `Ran 0 tests`, 종료 1 | 1 PASS, 0.171초, 종료 0 |
| Gmail HTTP Dispatch | `setUpClass` ERROR 1, `Ran 0 tests`, 종료 1 | 1 PASS, 0.131초, 종료 0 |

오류는 `socket.socket()`의 `PermissionError: [Errno 1] Operation not permitted`였으며 Guard 정책 실패로 단정하지 않았다. 각 실패 파일/HTTP 메서드의 정확한 동일 명령을 별도로 승인받아 재실행했다. 최초 ERROR와 성공 결과를 모두 유지하고 subTest 오류 횟수나 재시도를 고유 사례 수에 더하지 않는다.

### 실제로 확인한 범위와 결과의 한계

- 신규 13개: 사용자 홈·명시 절대경로·공백·`~`·빈 값/상대경로 거부·변수 비확장·상태 홈 독립·잘못된 루트 fallback 없음·import snapshot·import 부작용 없음·비민감 소스 이동 시 Metadata/해시 보존·격리 child 환경 초기화 후 경로 및 `builtin_identity` 로딩.
- Bridge 51개: 현재 작업 트리의 수정 PD Schema, 실제 EV PRE·D1·PD/OPA·EN, 시험용 Policy ALLOW/DENY 및 기존 오류/HTTP/State 미반영 검증. 실제 Hermes 자연어 E2E는 아니다.
- 독립 Dispatch 3개: 실제 Hermes 허용 소스의 Dispatch/Hook/Registry와 메모리 Guard 응답·Handler를 사용했다. ALLOW fake Handler 1회, terminal/MCP DENY의 dispatch/Handler 미호출, 기존 ID 처리·audit 위반 없음이 통과했다. unittest 시간 0.115초였다.
- HTTP Dispatch 2개: 개발용 loopback Receiver·실제 Transport·응답/ID 파서·실제 EN에 합성 PD DENY를 연결했다. `_execute_tool`·Registry dispatch·합성 Handler 미호출과 Receiver 소켓/스레드 정리를 확인했다. 실제 EV/PD/OPA·Gmail 업무 API는 호출하지 않았다.
- 기본 소스 루트는 모듈 import 시 확정돼 `prepare_sources()`의 환경 초기화 뒤에도 유지됐다. `builtin_identity` 정확한 파일 허용과 기존 `-I -S -B`·SourceAllowlist·SourceOnlyLoader·audit hook을 완화하지 않았다.
- 각 검증 단계의 전후 Git 상태와 기존 파일 해시 비교에서 변경 보존을 확인했다. 전체 테스트·운영 보안·다른 팀원 PC 재현 완료로 확대 해석하지 않는다.

실제 명령과 파일별 범위는 [Hermes 재현 안내 10절](HERMES_REPRODUCTION.md#10-기존-테스트-명령과-과거-결과)에 모았다. 새로운 소스 루트/버전·전체 Adapter·실제 Hermes E2E·POST/State Commit 등 후속 검증은 별도 범위다.

## 남아 있는 한계

- 위 범위의 신규 테스트·격리 child·기존 회귀는 통과했지만, 다른 팀원 PC의 설치·인증·전체 데모 재현은 아직 완료하지 않았다.
- 설치 위치 자동 탐색·새 Bridge CLI 옵션·버전/Commit 자동 거부·운영 출처 인증은 추가하지 않았다.
- 지정 경로가 실제 Hermes 소스 루트인지 및 필요한 소스 버전·파일 구조인지는 실제 사용 전에 확인해야 한다. 경로 문자열이 유효해도 소스가 없거나 비호환이면 기존 읽기·AST·import·snapshot 검증에서 실패할 수 있다.
- PD `ASSUMED` 변경의 공유 의존성, Tool Call–로그의 독립 ID 대응, 실제 Handler 0회 계측, POST·Runtime State Commit 등 기존 한계는 그대로다.
- 문서 갱신·Staging·실행 테스트·Commit·Push는 각각 별도 완료 상태다. 이번 준비 단계는 Staging·검토에서 중단한다.
