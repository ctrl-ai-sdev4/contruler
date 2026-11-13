> **Metadata 1.4 안내** — Bridge에 `identity={company_id, user_id, device_id}`를 전달하면 Delivery 1.1을 생성하고 Outbox·ACK에도 소유 정보를 유지합니다. 기존 1.0 Outbox에 임의로 소유자를 덧붙이지 않습니다. [설정·전환 안내](../docs/Metadata_직원별_분리_v1.4.md)

# Hermes Metadata Module

Hermes가 수집한 Tool Metadata와 연결 상태를 받아 **로컬 저장 → 서버 전송 → 실패 시 재시도**하는 Python 모듈입니다. Python 3.10 이상에서 동작하며 Module 자체에는 DB와 외부 패키지가 필요하지 않습니다.

## 자동 공급 변경 (2026-11-06)

Hermes는 연결된 MCP를 `mcp_sources` 없이 공급합니다. HTTP 전송·Outbox는 재사용하고, 로컬 JSON 시험 수신기는 허용 발행자에 속한 출처를 자동 등록하도록 확장했습니다. 서버는 새 `push-publishers.example.json`으로 실행합니다. [최신 설정과 변경 문서](../docs/README.md)를 참고하세요.

## 현재 역할

```text
수정된 Hermes
 → Bridge: 이벤트 ID·출처별 순번과 함께 로컬 Outbox 저장
 → HttpPublisher: Capability Server Push API 전송
 → 서버 응답 확인 후 완료 기록
```

- 수집은 Hermes, 분류·Profile 생성과 PostgreSQL 저장은 Capability Server가 담당합니다.
- Module은 Tool을 실행하거나 MCP 목록을 직접 조회하지 않습니다.
- Hermes 안에서 불러와 사용합니다. 별도 Module 서버를 실행할 필요는 없습니다.
- JSON reference receiver는 DB 없는 시험용이며 실제 Capability Server와 구분합니다.

## Hermes 및 실제 서버 연결

[상위 README의 실행 순서](../README.md)를 따릅니다. Hermes 프로필의 `metadata_push.module_dir`는 **현재 이 폴더의 절대 경로**, `mode`는 `http`, `base_url`은 Capability Server 주소로 설정합니다. 토큰은 Config에 원문으로 넣지 않고 `token_secret`으로 Secret 이름을 지정합니다.

현재 서버에 구현된 전송 경로는 다음과 같습니다.

| 경로 | 내용 |
| --- | --- |
| `POST /v1/tool-metadata/snapshots` | 완전한 Tool 목록 |
| `POST /v1/tool-metadata/source-status` | 연결·수집 상태 |

`Bridge.enqueue_snapshot()` / `enqueue_status()` 성공은 로컬 저장 성공입니다. 서버 저장 완료가 아닙니다. Hermes의 Worker가 `deliver_once()`를 호출하고 서버 응답을 확인해야 완료됩니다. HTTP 202는 완료로 취급하지 않습니다.

## 저장과 재시도

- 실제 Hermes 연동은 프로필의 `metadata_push/module/outbox.json`에 전송 대기·순번·재시도·완료 기록을 보관합니다.
- 재시작 시 기존 이벤트와 순번을 복구합니다. 서버의 PostgreSQL 저장과 별도로 필요한 발신 측 대기 저장소입니다.
- 같은 출처는 앞선 이벤트부터 처리합니다. 일시적인 네트워크/5xx 오류 등은 재시도하고, 영구 오류는 `HELD`로 보류합니다.
- HTTP 대기 중에도 새 이벤트를 접수할 수 있습니다. 토큰은 Outbox에 기록하지 않습니다.
- OS 잠금으로 동일 Hermes 프로필 저장소의 중복 소유를 막습니다. JSON을 여러 프로세스의 공용 DB처럼 사용하지 않습니다.
- 기존 Outbox의 publisher ID/epoch를 임의 변경하면 시작을 거부합니다. 순번 초기화나 epoch 변경은 명시적인 이관이 필요합니다.

## DB 없는 데모와 단위 테스트

이 폴더에서 실행합니다.

```powershell
python -B -m metadata_bridge
python -B -m unittest discover -s tests -v
```

데모는 고정 입력 JSON 두 개(내장 83개·MCP 123개)를 JSON 수신기로 전송합니다. 실제 Hermes 실행이나 실시간 MCP 연결 검증이 아닙니다. 입력은 수정하지 않고 `data/demo/` 아래에 Outbox·수신 기록·요약을 생성합니다.

Hermes 수집 연결을 사용하는 fixture 시연은 아래와 같습니다. `python`은 Hermes 실행 의존성이 준비된 별도 검증 환경이어야 하며, 실행하면 Module의 `work/hermes-smoke-profile/`에 시험 프로필을 생성합니다.

```powershell
python -B scripts/hermes_push_smoke.py --hermes-root '../Hermes_0.22.2/hermes-agent'
```

이 시연도 원본 목록을 fixture로 대체하며 실제 업무 MCP 연결은 아닙니다. 테스트 환경 생성은 Hermes의 PM·테스트 환경 안내를 따릅니다.

## 범위와 제한

- Outbox 기본 한도는 10,000개 이벤트 / 32 MiB이며 완료 이력도 포함합니다. 자동 삭제하지 않고 초과 접수를 거부합니다.
- 자동 archive, HELD 해제 UI, 유실된 발행자 상태 복구는 추가 운영 설계가 필요합니다.
- 정상 빈 목록·연결 해제·수집 실패를 구분해 전달합니다. 최종 사용 가능 상태와 Profile 제공 여부는 서버가 관리합니다.
- 원본 JSON을 보존하지만 Hermes의 SDK가 수집 전에 버린 필드는 복원할 수 없습니다. 전체 JSON Schema 검증기나 모든 구현 간 정규화 호환성 인증은 아닙니다.
- 기업·직원·기기 ID 공통 전달은 현재 완료 기능이 아닙니다.

## Git에 포함할 파일

`metadata_bridge/`, `tests/`, `scripts/`, README 및 테스트 입력인 `google_workspace_tools.json`, `Hermes_v0.22.2_Builtin_Tool_Registry.json`은 포함합니다. `work/`, `data/demo/`, 실제 프로필·Secret·전송 기록은 제외합니다. JSON 전체를 무시하면 테스트가 동작하지 않습니다.

기존 설계: [Metadata 공급 모듈 가이드](https://app.notion.com/p/c1028143a12682909ea20125f57162e1). 실제 서버 구현·검증은 [Server README](../Static%20Capability%20Server/README.md)를 참고합니다.
