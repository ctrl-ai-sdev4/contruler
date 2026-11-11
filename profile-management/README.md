> **Metadata 1.4 안내** — Metadata 1.4에서는 기업·직원·설치 identity 전송과 공급 연결별 PostgreSQL 상태·Catalogue 조회를 지원합니다. migration 006 적용과 `--identity-scoped` 실행이 필요합니다. [설정·전환 안내](docs/Metadata_직원별_분리_v1.4.md)

# Capability / Profile Management

Hermes에서 Tool 정보를 수집하고, Metadata Module을 통해 서버에 전달해 Capability Profile로 저장·조회하는 코드 모음입니다.

## 최신 문서

연결된 MCP의 자동 Metadata 공급과 발행자 기반 출처 등록을 지원합니다. MCP별 `mcp_sources` 추가는 더 이상 필수가 아닙니다. [설정·변경사항·진행현황·v1.3 문서](docs/README.md)를 참고하세요.

## 구성

| 폴더 | 역할 | 안내 |
| --- | --- | --- |
| `../../Hermes_0.22.2/hermes-agent/` | 저장소 밖의 형제 폴더로 옮긴 수정 Hermes 소스 | [Hermes 연동](../../Hermes_0.22.2/README.md) |
| `Metadata Module for Hermes/` | 전송 대기 저장, HTTP 전송, 재시도 | [Module README](Metadata%20Module%20for%20Hermes/README.md) |
| `Static Capability Server/` | Metadata 수신·분류, PostgreSQL 저장, Profile 조회 | [Server README](Static%20Capability%20Server/README.md) |

```text
Hermes의 내장 Tool 등록 / MCP 연결·목록 변경
 → Metadata Module (Hermes 안에서 로드)
 → HTTP Push
 → Static Capability Server
 → PostgreSQL: Snapshot / Catalogue / Profile / 수신 기록
 → Guard가 Profile API로 조회
```

Metadata는 Tool의 이름·설명·입력 형식 등입니다. 실제 업무용 Tool을 실행한 결과와는 다릅니다. 세 폴더가 함께 있어도 하나의 프로세스는 아닙니다. Hermes와 Module은 Agent 환경에서, Capability Server는 별도 서버에서 실행합니다.

## 실행 순서

1. Server 폴더에서 의존성과 DB 연결 설정을 준비합니다. 새 DB에는 기존 상태를 확인한 뒤 필요한 migration 003 → 004 → 005를 적용합니다. 서버는 테이블을 자동 생성하지 않습니다.
2. 서버의 `docs/push-publishers.example.json`에 허용 발행자·epoch를 등록하고 `CAPABILITY_PUSH_TOKEN`을 서버 프로세스에 설정합니다. 실제 값은 Git에 올리지 않습니다.
3. Server 폴더에서 다음 명령으로 PostgreSQL + Push 모드를 실행합니다.

   ```powershell
   python -B -m capability_server --port 8000 --push-config docs/push-publishers.example.json
   ```

4. 사용할 Hermes 프로필의 `config.yaml`에 아래 설정을 병합합니다. `module_dir`는 **이 저장소 안의 Module 폴더 절대 경로**로 바꿉니다. 아래 예시는 현재 폴더 배치 기준입니다.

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
     # mcp_sources 생략: 연결된 MCP를 설정 이름으로 자동 공급
   ```

5. Hermes 프로필의 Secret 설정에도 서버와 같은 토큰을 준비합니다. `token_secret`은 토큰 값이 아니라 Secret 이름입니다. 위 발행자 값은 서버의 예제 등록 파일과 맞춘 예시이며, 실제 환경에서는 양쪽을 함께 설정합니다.
6. 수정된 Hermes 소스에서 실행합니다. Module은 Hermes가 불러오므로 별도 서버로 시작하지 않습니다. 내장 Tool 초기화 또는 MCP 수집 시 전송이 시작됩니다.
7. Module의 전송 완료 상태와 서버의 `/readyz`, ACTIVE Catalogue 조회로 확인합니다. 상세 검증은 [통합 점검 안내](Static%20Capability%20Server/docs/FULL_PIPELINE_TEST.md)를 참고합니다.

로컬 예시와 달리 원격 연결에서는 HTTPS를 사용하도록 구성합니다. 기존 사용자 Config와 `.env`를 예제로 덮어쓰지 않습니다. Source 순번을 이어가야 하므로 publisher epoch와 Outbox도 임의 초기화하지 않습니다.

## 경로 이동 시 주의

- 기존 Hermes 프로필이 예전 `C:/KISIA/Metadata Module for Hermes`를 가리키면 새 위치를 읽도록 `module_dir`를 바꾼 뒤 재시작합니다.
- 전역 `hermes` 명령이 기존 설치본을 실행할 수 있습니다. 새 폴더의 수정된 소스를 실행하는지 확인합니다.
- `start_push_test.ps1`은 `-ProfileDirectory`와 `-PushConfig`를 받습니다. 기본 등록 파일은 발행자 기반 자동 모드입니다. 기존 프로필 경로 하드코딩은 제거했습니다.
- Hermes의 `metadata_push.example.yaml`은 현재 경로와 자동 공급용 HTTP 예제로 갱신했습니다. 일부 과거 점검 문서에는 이전 경로·JSON 시험 단계 설명이 남아 있습니다. 현재 배치는 이 README와 각 모듈 README를 기준으로 합니다.

## 현재 상태와 범위

- 구현: 내장/MCP Metadata 공급, 연결 상태 전송, 로컬 Outbox 복구·재시도, HTTP Push, PostgreSQL 수신 기록·Catalogue·Profile 저장 및 조회.
- 이번 검증: Hermes 63개, Module 14개, 서버 132개(격리된 로컬 PostgreSQL 포함) 통과. 출처 등록은 기존 JSONB에 저장하여 추가 migration은 없습니다. 같은 출처의 다른 발행자는 충돌로 거부하며, 기업·직원·기기별 분리는 후속입니다.
- 기존 검증 기록: 테스트용 MCP 서버를 사용한 Hermes → Module → HTTP 서버 → PostgreSQL 점검. 외부 업무 MCP·LLM 전체 실행 또는 AWS 배포 완료를 뜻하지 않습니다.
- 추가 작업: 기업·직원·기기 ID 공통 전달과 소유자별 구분, Guard 전체 통제·실행 결과 연동, 운영 규모 검증.
- Adapter는 저장소의 `adapter/`가 제공하는 별도 플러그인입니다. Metadata 연동을 켜는 것만으로 Adapter가 설치되거나 Guard 통제가 완성되지는 않습니다.

## Git에 포함하는 범위

소스·테스트·설정 예제·테스트 입력 JSON을 포함합니다. 실제 `.env`, 사용자 프로필, 전송 기록, 가상환경과 캐시는 제외합니다. Module의 `work/`, `data/demo/`는 실행 생성물입니다. Hermes 원본 라이선스와 저작권 표시는 유지합니다.

## 로컬 통합 안내 (2026-11-11)

수정된 Hermes와 main의 Adapter·Core를 함께 실행하는 설정 및 지원 범위는 [로컬 통합 안내](../docs/LOCAL_INTEGRATION.md)를 참고합니다.
