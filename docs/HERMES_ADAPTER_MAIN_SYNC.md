> **2026-11-12 후속 Core 통합:** 내장 Tool 공급·다중 출처 세션·서버 영수증을 Runtime DB에 연결했습니다. 이 문서의 이전 보류 사항과 구분하며, 최신 범위·저장 형식 2·적용 조건은 [Core 통합 기록](CORE_MAIN_SYNC.md)을 확인하세요. Docker 재빌드·실제 Profile 변경은 아직 실행하지 않았습니다.

# Hermes·Adapter main 변경 반영

- 기준일: 2026-11-12
- 대상: `C:\KISIA\CTRL+AI-Github\contruler`
- 참고: main `6bd5d12f`의 Adapter 변경 및 `7258aa61`의 Hermes 패치
- Git 병합·커밋·Push 없이 로컬 파일만 수정. 실행 중 서비스·Profile Config·설치된 플러그인·DB·Docker 이미지는 변경하지 않음.

## 반영 내용

| 영역 | 반영 내용 |
|---|---|
| Hermes | `model_tools.py`, `agent/tool_executor.py`, `agent/agent_runtime_helpers.py`에서 사전 검사 디스패처 예외가 발생하면 Tool 실행 차단 |
| Metadata | 기존 내장 Tool 수집·Module 시작·MCP 공급 코드 유지 |
| Adapter | 실제 Registry에 등록된 내장 Tool 식별·실행 게이트·실행 결과 정산 경로 추가 |
| 식별값 | `ctrlai_use_profile_identity`와 회사·직원·기기 ID를 MCP 및 내장 Tool PRE에 유지 |
| 연속성 | DB 상태 유실·불일치·종료 오류를 받으면 같은 세션을 새 상태로 다시 시작하지 않도록 기존 처리 유지 |
| 영수증 | 선택 설정 `ctrlai_receipt_dir`에 로컬 호출 영수증 기록. 인자·Tool 반환 내용·토큰 제외 |
| 설치 점검 | Metadata 수정이 포함된 통합 Hermes 파일도 알려진 해시로 점검. 임의 편집 파일은 계속 거부 |

Hermes 파일을 순정 패치 파일로 통째로 교체하지 않았다. 특히 `model_tools.py`의 Metadata 공급 코드를 보존했다. Metadata 테스트의 Module 위치도 현재 저장소 구조에 맞게 수정했다.

## 아직 활성화하지 않은 기능

이번 요청 범위는 Hermes·Adapter다. EV·Runtime API·DB codec·Docker 소스는 수정하지 않았다.

- `ctrlai_builtin_agent_id`를 지정하지 않으면 기존처럼 내장 Tool은 PRE 전송 없이 차단한다. 이번 작업에서 이 값을 실제 Profile에 추가하지 않았다.
- 내장 Tool을 활성화하려면 main의 Core 내장 Profile 공급·다중 출처 처리와 우리 DB 저장·복원 구조를 먼저 통합·검증해야 한다. 그 뒤 서버 `ARSF_BUILTIN_AGENT_ID`와 Adapter `ctrlai_builtin_agent_id`를 실제 공급 출처와 맞춘다.
- `tools/ctrlai_receipt.py`의 서버 조회에는 Core의 `/v1/runtime/evaluations/{id}/receipt`가 필요하다. 현재 Core에는 해당 기능을 추가하지 않았으므로 서버 영수증까지 조회되는 상태로 설명하면 안 된다. 로컬 영수증 기록은 별개다.
- 로컬 영수증은 보조 증빙이다. 큐가 가득 차거나 파일 쓰기가 실패하면 누락될 수 있으며 DB 실행 기록을 대신하지 않는다.
- 에이전트 루프가 직접 실행하는 일부 내장 기능은 Registry 실행 게이트의 통제 대상이 아니다. 내장 Tool 전체 지원으로 설명하지 않는다.

## 사용자 환경에 적용할 때

Hermes를 종료한 뒤 실제 Profile에 설치된 Adapter 사본을 갱신해야 한다. 저장소 소스만 바꿔서는 기존 설치 사본이 바뀌지 않는다. 아래는 기본 Profile 예시이며 다른 Profile이면 경로를 바꾼다.

```powershell
$repo = "C:\KISIA\CTRL+AI-Github\contruler"
$profileDir = "$env:LOCALAPPDATA\hermes"
$sourceDir = Join-Path $repo "adapter\hermes_plugin\ctrlai_adapter"
$pluginDir = Join-Path $profileDir "plugins\ctrlai_adapter"
$backupDir = Join-Path $profileDir ("plugins_backup\ctrlai_adapter_" + (Get-Date -Format "yyyyMMdd_HHmmss"))

if (Test-Path -LiteralPath $pluginDir) {
    New-Item -ItemType Directory -Force -Path (Split-Path $backupDir) | Out-Null
    Copy-Item -LiteralPath $pluginDir -Destination $backupDir -Recurse
}
New-Item -ItemType Directory -Force -Path $pluginDir | Out-Null
Get-ChildItem -LiteralPath $sourceDir -File |
    Where-Object { $_.Extension -in ".py", ".yaml" } |
    Copy-Item -Destination $pluginDir -Force
```

기존 Config의 MCP·회사·직원·기기·토큰 설정은 유지한다. 이 단계에서는 내장 Tool 설정을 추가하지 않는다. 수정한 Hermes 소스 경로로 재실행한 뒤 새 세션에서 기존 MCP ALLOW/DENY와 결과 ACK를 확인한다.

Core 이미지는 이번 수정으로 바뀌지 않는다. 새 Core 기능까지 통합할 때 이미지 재빌드와 상태 호환성 검증을 별도로 진행한다.

## 검증

검증 결과는 아래에 기록한다. 모의 서버·격리된 임시 Profile을 사용하며 실제 Notion 호출·운영 RDS 수정은 하지 않는다.

- Hermes 공식 러너: 예외 차단 5개 + 기존 Metadata 공급 19개, 총 24개 통과.
- 독립 내장 Tool 디스패치 검사: 20개 통과. 실제 Hermes Registry·Hook 코드를 사용하고 Tool Handler와 Core 응답은 모의 구성.
- 독립 기존 MCP 실행·정산 검사: 11개 통과.
- 추가 소유자·연속성 검사: 11개 통과. MCP와 내장 Tool이 같은 소유자·세션 generation을 사용하며 DB 연속성 거부 후 재시작하지 않는지 확인.
- 테스트 환경 보완: 격리 테스트의 Windows 표준 라이브러리 경로와 소유자 모듈 허용 목록을 수정. POSIX 파일 모드 검사는 POSIX에서만 수행하며 Windows NTFS ACL 보장을 주장하지 않음.
- 최종 Adapter 전체 회귀 검사: **691개 통과, 141개 건너뜀, subtest 1,975개 통과**. 건너뛴 검사에는 별도 실행·실서버 설정이 필요한 항목이 있으므로 전체 제품 인수 완료를 의미하지 않음. 독립 실행 가능한 내장/MCP 검사는 위와 같이 별도 수행.
