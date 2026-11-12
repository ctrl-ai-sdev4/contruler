> 클론 후 로컬 실행은 [팀원 설치 가이드](../docs/LOCAL_CLONE_SETUP.md)를 먼저 참고하세요. Core·Capability는 Python, OPA만 Docker로 실행하는 구성입니다.

> **Metadata 1.4 안내** — Metadata Push 활성화 시 현재 Profile의 `ctrlai.identity` 세 ID가 필요합니다. 공통 읽기 함수 `ctrlai_identity.load_ctrlai_identity()`를 추가했습니다. [설정·전환 안내](../profile-management/docs/Metadata_직원별_분리_v1.4.md)

# CTRL+AI Metadata 연동용 Hermes

`hermes-agent/`는 Metadata 공급 기능을 추가한 Hermes 소스입니다. 원본 프로젝트 소개와 설치 안내는 [Hermes README](hermes-agent/README.md)를 참고하세요.

## 자동 공급 변경 (2026-11-06)

`metadata_push.mcp_sources`가 없어도 연결된 모든 MCP를 공급합니다. 기본 출처는 MCP 설정 이름이며 기존 매핑은 이름 유지용 선택 설정입니다. `{}`도 전체 MCP 공급을 의미합니다. 서버는 발행자 기반 자동 등록 파일로 실행해야 합니다. [현재 설정·변경·검증 안내](../profile-management/docs/README.md)를 참고하세요.

## 수정한 기능

| 변경 지점 | 동작 |
| --- | --- |
| 내장 Tool 등록 | 등록된 기본 Tool 설명과 입력 형식을 복사해 Module에 공급 |
| MCP 최초 연결·재연결 | 전체 목록 확보 후 모델용 변환 전에 Module에 전달 |
| Tool 목록 변경 | 이전 캐시를 무효화하고 새 전체 목록 수집 후 전달 |
| 수집 실패·연결 종료 | 실패·연결 해제 상태 전달 |
| 목록 검증 | 페이지 오류·반복·한도 초과·중복 이름 등 불완전한 목록 거부 |
| 연동 실행 관리 | 현재 프로필 설정에 따라 Module 로드, 전송 Worker 시작·종료 |

플러그인 복사만으로 적용되는 기능이 아니라 **이 폴더의 수정된 Hermes 소스를 실행하는 방식**입니다. Tool을 실제 실행해서 Metadata를 알아내는 기능은 아닙니다. SDK가 이미 제거한 원본 필드까지 복원하지는 않습니다.

## 설정과 실행

1. Hermes의 기존 설치·모델 설정을 준비합니다. 소스 개발 환경은 `hermes-agent/`의 `activate.ps1` 또는 `activate`와 PM 안내를 따릅니다. Hermes 의존성을 임의 pip 설치로 바꾸지 않습니다.
2. [전체 실행 안내](../profile-management/README.md)의 `metadata_push` 설정을 실제 프로필 `config.yaml`에 병합합니다. `module_dir`는 같은 저장소의 `Metadata Module for Hermes` 절대 경로입니다.
3. HTTP 모드에서는 Capability Server를 먼저 실행하고, 프로필의 Secret에 Push 토큰을 준비합니다.
4. `hermes-agent/`에서 아래 스크립트로 현재 소스를 실행합니다. 기존 프로필과 PM 실행 환경이 필요합니다.

   ```powershell
   .\start-hermes-local.ps1 -ProfileDirectory 'C:/path/to/your/hermes-profile'
   ```

   PM 실행 환경이 여러 개라 자동 선택되지 않으면 `-PythonExe`로 의도한 PM Python 실행 파일을 지정합니다. 이 스크립트는 초기 설치 프로그램이 아닙니다.

Module은 Hermes 안에서 로드됩니다. 수집 시 전송할 내용을 프로필의 `metadata_push/module/outbox.json`에 보관하고, 백그라운드 Worker가 전송합니다. 이 Worker는 주기적 Tool 목록 재수집기가 아닙니다.

## 주의와 검증

- 전역 `hermes` 명령이나 원본 설치 스크립트는 다른 Hermes 소스를 실행할 수 있습니다. 출력된 소스 위치를 확인합니다.
- `metadata_push.example.yaml`을 현재 저장소 경로와 자동 공급 HTTP 예제로 갱신했습니다. 실제 프로필에는 필요한 설정만 병합합니다.
- 연동 설정이 비활성화되면 전송하지 않습니다. 전송 실패가 업무 Tool 실행을 자동 차단하는 구조는 아닙니다.
- 설정 변경 후 재시작합니다. 강제 종료 시 마지막 연결 해제 통지가 서버에 도착한다고 보장하지 않습니다.
- 상세 변경·과거 테스트 기록: [HERMES_METADATA_PUSH_CHANGES.md](hermes-agent/HERMES_METADATA_PUSH_CHANGES.md). 해당 문서의 초기 JSON 단계 설명과 옛 절대 경로는 과거 기록입니다.
- Hermes 테스트는 `hermes-agent/`의 `scripts/run_tests.sh`와 해당 테스트 환경 안내를 따릅니다. 이번 자동 공급 변경에서 관련 테스트 63개를 격리 환경에서 실행해 통과했습니다. 실사용 Agent는 실행하지 않았습니다.

기업·직원·기기 ID는 현재 프로필의 `ctrlai.identity`에서 읽으며 Metadata 공급에 포함합니다. `agent_id`, MCP 출처 ID와 직원 ID를 같은 의미로 취급하지 않습니다. 원본 라이선스와 저작권 표시는 보존합니다.

## Core 로컬 연결

현재 소스 위치는 `<클론한 저장소>/Hermes_0.22.2/hermes-agent`입니다.
Adapter 플러그인 설치와 Core 실행은 [로컬 통합 안내](../docs/LOCAL_INTEGRATION.md)를 참고합니다.
