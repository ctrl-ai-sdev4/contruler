> **Metadata 1.4 안내** — 아래 본문은 기존 1.3 설정 안내입니다. 최신 Hermes는 ctrlai.identity가 필요하며, 1.4 서버는 migration 006과 --identity-scoped가 필요합니다. 기존 전역 metadata_push_state 설명과 추가 migration 불필요 문구는 1.3에만 해당합니다. [설정·전환 안내](Metadata_직원별_분리_v1.4.md)

# Hermes Metadata 연동 설정 가이드

갱신일: 2026-11-06 · 자동 등록·공급 방식

## 1. 달라진 점

**Hermes에 연결된 MCP는 `metadata_push.mcp_sources`에 이름을 다시 적지 않아도 Metadata를 공급한다.** 서버도 MCP 이름을 사전 등록하는 대신 허용할 발행자와 epoch만 한 번 설정한다.

MCP에 접속하기 위한 기존 `mcp_servers` 설정과 MCP 인증은 계속 필요하다. 자동 공급은 Tool 실행 허가를 뜻하지 않는다.

## 2. 설정할 파일

| 위치 | 설정 |
| --- | --- |
| 실제 Hermes 프로필의 `config.yaml` | Metadata 전송 활성화, Module 위치, 서버 주소, 발행자 정보 |
| 같은 프로필의 `.env` | Push 토큰 및 기존 모델·MCP Secret |
| 서버의 발행자 등록 JSON | 허용할 publisher ID와 epoch. MCP 목록은 적지 않음 |
| 서버 환경변수 | 같은 Push 토큰과 PostgreSQL 접속 설정 |

소스 폴더의 예제를 수정하는 것과 실제 실행 프로필 설정을 바꾸는 것은 다르다. 기존 사용자 설정 전체를 덮어쓰지 말고 필요한 영역만 병합한다.

## 3. Hermes Config 예시

```yaml
metadata_push:
  enabled: true
  module_dir: 'C:/KISIA/CTRL+AI-Github/contruler/profile-management/Metadata Module for Hermes'
  mode: http
  base_url: http://127.0.0.1:8000
  token_secret: CAPABILITY_PUSH_TOKEN
  publisher_id: hermes-local-test
  publisher_epoch: local-test-epoch-1
  agent_id: hermes-local-agent
  agent_version: '0.22.2'
```

| 항목 | 설명 |
| --- | --- |
| `enabled` | true면 공급 활성화. false면 전송하지 않음 |
| `module_dir` | `metadata_bridge`가 들어 있는 Module 폴더의 절대 경로 |
| `mode` | 실제 서버는 http, DB 없는 로컬 시험은 json |
| `base_url` | 서버 기본 주소. 원격 배포는 실제 HTTPS 주소 사용 |
| `token_secret` | 토큰 원문이 아니라 프로필 Secret의 이름 |
| `publisher_id` / `publisher_epoch` | 서버가 허용한 발행자와 순번 세대. 재시작마다 바꾸지 않음 |
| `agent_id` / `agent_version` | 내장 Tool 목록의 출처와 버전 |

`mcp_sources`는 이제 필수가 아니다. 생략하거나 `{}`로 두어도 연결된 MCP 전체가 대상이다. **빈 값으로 두어 MCP 공급을 끄던 기존 동작은 변경되었다.** 전체 공급을 끄려면 `enabled: false`를 사용한다.

예전 출처 이름을 유지해야 할 때만 선택적으로 쓴다.

```yaml
  # 위 metadata_push 영역 안에 선택적으로 추가
  mcp_sources:
    local_workspace: google_workspace
```

왼쪽은 Hermes의 실제 MCP 설정 이름, 오른쪽은 기존 출처 ID다. 목록에 없는 MCP도 기본적으로 자신의 설정 이름으로 공급된다. 두 서버가 같은 ID를 쓰는 별칭 충돌은 거부한다. 기존 alias를 제거하면 새 출처로 취급될 수 있으므로 이미 사용 중인 매핑은 유지한다.

## 4. Push 토큰

실제 Hermes 프로필의 `.env`에 서버와 같은 값을 준비한다.

```dotenv
CAPABILITY_PUSH_TOKEN=<서버와 동일한 실제 토큰>
```

기존 값이 있다면 편집기로 확인해서 재사용한다. 없을 때만 다음 명령으로 새 값을 생성한다.

```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

출력된 실제 값으로 예시 문구를 바꾼다. GitHub나 공유 문서에 실제 토큰을 올리지 않는다. 서버를 실행할 PowerShell 창에도 같은 값을 설정한다.

```powershell
$env:CAPABILITY_PUSH_TOKEN = 'Hermes에 저장한 것과 동일한 값'
```

## 5. 서버 자동 등록 모드

새 예제 `Static Capability Server/docs/push-publishers.example.json`:

```json
{
  "mode": "auto",
  "publishers": {
    "hermes-local-test": {"publisher_epoch": "local-test-epoch-1"}
  }
}
```

발행자만 등록하고 **MCP 이름이나 내장 출처별 행은 추가하지 않는다.** 위 이름과 epoch를 Hermes 설정과 맞춘다. 이 파일은 Secret이 아니며 토큰 원문을 넣지 않는다.

서버 폴더에서 DB 설정과 필요한 migration 003 → 004 → 005 적용 상태를 확인한 뒤 실행한다.

```powershell
python -m pip install -r requirements.txt
python -B -m capability_server --port 8000 --push-config docs/push-publishers.example.json
```

이번 자동 등록에는 추가 테이블이나 migration이 필요 없다. 소유 기록을 기존 `metadata_push_state` JSONB에 저장한다. 서버는 DB 테이블을 자동 생성하지 않는다.

편의 스크립트도 기본적으로 새 자동 등록 예제를 사용한다.

```powershell
.\start_push_test.ps1 -ProfileDirectory 'C:/path/to/your/hermes-profile'
```

이미 서버 프로세스에 토큰이 설정되어 있으면 사용하고, 없으면 지정한 프로필 `.env`의 `CAPABILITY_PUSH_TOKEN`을 읽는다. 이전의 개인 PC 절대 경로는 제거했다. 이 스크립트의 `.env` 토큰은 한 줄의 일반 KEY=VALUE 형식으로 준비한다.

예전 `docs/push-registrations.example.json`도 호환되지만 **그 파일로 실행하면 출처별 수동 등록 모드**다. 옵션 없이 실행하면 Push API가 켜지지 않는다.

## 6. 수정된 Hermes 실행

Hermes PM 환경·모델·MCP 접속 설정을 먼저 준비한다. 현재 이동된 소스 `C:\KISIA\CTRL+AI-Github\Hermes_0.22.2\hermes-agent`에서:

```powershell
.\start-hermes-local.ps1 -ProfileDirectory 'C:/path/to/your/hermes-profile'
```

실제 프로필 경로를 지정한다. 준비된 PM 환경을 자동 선택하지 못하면 `-PythonExe`로 해당 Python을 지정한다. 전역 `hermes` 명령이 예전 설치본을 실행할 수 있으므로 출력된 소스 위치를 확인한다.

설정을 바꾼 뒤 Hermes와 서버를 재시작한다. 기존 프로필이 예전 Module 경로를 가리키면 수정된 저장소 안의 Module 경로로 변경해야 한다. 이번 코드 수정에서 실사용 Config·Secret을 자동 변경하지 않았다.

## 7. 확인할 동작

| 시점 | 동작 |
| --- | --- |
| Tool 시스템 초기화 | 내장 Tool 목록 공급 |
| MCP 연결·재연결 | 전체 Tool 목록 자동 공급·최초 출처 등록 |
| MCP 목록 변경 알림 | 새 전체 목록 공급 |
| 갱신 수집 실패·연결 해제 | 실패·해제 상태 전달 |

프로필의 `metadata_push/module/outbox.json`에서 최신 이벤트가 `ACKNOWLEDGED`인지 확인한다. PostgreSQL 서버 응답은 `postgres-push`다. 서버 `/readyz`와 ACTIVE Catalogue도 확인한다. 로컬 Outbox 저장만으로 서버 저장 성공은 아니다.

| 오류 | 확인 |
| --- | --- |
| `SOURCE_FORBIDDEN` | 예전 수동 등록 JSON으로 서버를 실행했는지 |
| `PUBLISHER_FORBIDDEN` | 새 JSON의 publisher ID와 Hermes 설정이 일치하는지 |
| `EPOCH_CONFLICT` | epoch를 임의 변경하거나 이전 Outbox를 다른 epoch로 재사용했는지 |
| `SOURCE_OWNER_CONFLICT` | 같은 MCP 출처를 다른 발행자가 이미 등록했는지 |
| 전송이 없음 | enabled, 새 소스·Module 경로, 실제 MCP 연결·도구 초기화 여부 |

기존에 `SOURCE_FORBIDDEN`으로 보류된 Outbox는 설정만 바꿔도 자동 해제되지 않는다. 임의 삭제·순번 초기화 대신 기존 이벤트와 서버 수신 순번을 확인해 복구해야 한다. HELD 자동 해제 기능은 이번 범위가 아니다.

## 8. 범위

이 기능은 연결된 MCP의 Metadata 공급을 자동화한다. 목록 변경 알림이 없는 서버의 주기적 재수집, 강제 종료 감지, 기업·직원·기기별 완전한 구분, Guard 최종 통제·결과 보고는 별도다. 현재 동일 MCP 출처를 여러 발행자가 공유하면 합치지 않고 충돌로 거부한다. 자동 등록을 위해 Config·Token 설정 전체가 없어지는 것은 아니다.
