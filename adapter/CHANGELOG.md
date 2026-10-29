# Changelog

Adapter의 Git 공유 대상 제품 코드 변경을 기록합니다. 테스트 자산, 실행 로그, 개인 환경 설정, 설치 사본 및 일회성 산출물은 이 문서의 변경 목록에 포함하지 않습니다.

## Unreleased

### 2026-10-29 — ARSF PRE 접수 모드 추가

#### 변경 파일과 이유

- 신규 `hermes_plugin/ctrlai_adapter/pre_intake.py`
  - 기존 `policy` 모드는 HTTP 200의 최종 ALLOW/CONTINUE 응답을 요구하지만, ARSF PRE API는 HTTP 202 접수증을 반환합니다. 두 응답의 의미를 혼동하지 않고 ARSF에 Tool 호출 요청을 전달하기 위해 별도 `pre_intake` 모드를 추가했습니다.
  - Hermes Registry에서 확인한 MCP 서버 식별자와 원본 Tool 이름을 사용하고, 기존 `request.py`의 요청 생성·직렬화를 재사용합니다.
  - ARSF 응답의 request_id/session_id/call_id를 확인한 뒤 evaluation_id와 접수 상태를 메모리에 보관합니다. 접수, 평가 실패, HTTP 거부, 통신 실패, 입력 충돌 및 미전송을 구분합니다.
  - 같은 session_id/call_id와 같은 입력을 다시 받으면 최초 요청 바이트와 request_id를 재사용합니다. 다른 입력이면 전송하지 않고 충돌로 처리합니다.
  - 응답의 status_url을 따라가지 않습니다. 상태 조회 helper는 설정된 ARSF 주소와 검증된 evaluation_id를 사용하며, Hook 자체의 자동 polling은 구현하지 않았습니다.
- 수정 `hermes_plugin/ctrlai_adapter/__init__.py`
  - Plugin 등록 시 pre_intake 모드를 선택하고 ARSF 주소·시간 제한을 전달하는 분기를 추가했습니다. 기존 legacy/policy 모드의 계약은 유지합니다.

#### 실행 설정과 적용 조건

- 설정 위치: `plugins.entries.ctrlai_adapter.settings`.
- `ctrlai_execution_mode`: `pre_intake`를 명시해야 새 경로가 선택됩니다. 설정이 없으면 기존 legacy 모드입니다.
- `ctrlai_arsf_url`: 접속 가능한 ARSF 기본 주소. 평문 HTTP는 loopback에만 허용하며, 그 외 주소는 시스템 CA로 인증서를 검증하는 HTTPS를 사용합니다. 주소를 Tool 입력에서 받지 않습니다.
- `ctrlai_arsf_timeout_seconds`: 선택 항목, 기본 5초, 허용 범위 0.1~60초. 소켓 시간 제한이며 전체 평가 완료 대기 시간은 아닙니다.
- G3 시험 환경 변수 `CTRLAI_ADAPTER_G3_TEST_ENABLED`는 미설정 또는 `0`이어야 합니다.
- 기존 Adapter 패키지 전체와 plugin.yaml이 필요합니다. pre_intake.py만 독립 실행하거나 설치하는 방식은 지원하지 않습니다. 새 파일과 수정된 __init__.py를 함께 반영하고 실제 Hermes Plugin 설치 사본도 갱신한 뒤 Hermes를 재시작해야 합니다.
- ARSF와 Static Profile Server는 별도로 실행·설정해야 합니다. MCP source 식별자와 실제 Tool 정의에 대응하는 Catalogue가 서버에 준비돼 있어야 합니다. 저장소를 받는 것만으로 서비스·DB·MCP 연결 설정이 자동 생성되지는 않습니다.
- 추가한 Adapter 모듈은 Python 표준 라이브러리와 기존 패키지 모듈을 사용합니다. 실제 Hook은 Hermes 내부 Registry 구조에 의존합니다. 확인된 Hermes 기준은 v0.22.2, commit d923a5eb487a17c0a68801bba9ef0f56c81040a8이며 다른 버전의 호환성을 보장하지 않습니다.

#### 동작 범위와 제한

- pre_intake는 MCP PRE 접수용 개발 모드이며 Tool 실행을 항상 차단합니다. HTTP 202와 PEI_READY는 실행 허가가 아니며, 이 차단을 DE의 DENY 결정으로 표현하지 않습니다.
- built-in Tool은 이 모드에서 전송하지 않습니다. Hermes의 Tool Search 브리지(tool_search/tool_describe)도 차단 대상이므로, 이번 MCP 직접 호출 확인은 tools.tool_search.enabled를 "off"로 둔 조건입니다. 기본 브리지 경로 지원은 후속 작업입니다.
- 접수 기록은 프로세스 메모리에 최대 256건·요청 바이트 합 8 MiB로 보관합니다. 한도 초과 시 오래된 기록을 제거합니다. 제거 또는 Plugin 재시작 후 같은 호출을 다시 보내면 request_id가 바뀌어 ARSF에서 409로 거부될 수 있습니다.
- 최종 정책 결과 대기, DE·Enforcement 연결, 실행 결과 callback은 포함하지 않습니다. ARSF에서 미해결 PRE가 남아 있으면 같은 세션의 다음 호출은 SESSION_BUSY가 될 수 있습니다.
- 서비스 인증 토큰·mTLS는 구현하지 않았습니다. HTTPS 주소 설정 지원만으로 운영 배포 준비가 완료된 것은 아닙니다.
