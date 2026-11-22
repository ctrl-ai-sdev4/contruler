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

### ACK 완료 이력 자동 보관

`ACKNOWLEDGED`는 단순 HTTP 성공이 아니라 이벤트 ID·출처·순번(Delivery 1.1에서는 소유 신원·발행자·연결 ID도 포함)이 맞고, 응답 결과가 `APPLIED` 또는 `NO_CHANGE`임을 확인한 상태입니다. Tool 실행 성공을 뜻하는 상태와 구분합니다.

활성 Outbox가 기본 **8 MiB 또는 1,000건**에 도달하면 과거 완료 이력을 `metadata_push/module/ack-history/ack-<SHA256>.json.gz`로 자동 보관합니다. 새 이벤트 접수 직전과 전송 결과 저장 직후에 확인하므로, 재시작 후 기존 파일이 큰 경우에도 새 Snapshot 접수 과정에서 정리합니다.

- 완료 상태와 ACK 결속을 다시 검증한 기록만 보관 대상으로 삼습니다. `QUEUED`·`RETRY`·`HELD`·`STALE` 및 ACK가 불확실한 기록은 자동 제거하지 않습니다.
- 출처별 최신 완료 Snapshot과 최신 완료 상태 이벤트를 각각 유지합니다. 새 이벤트와 함께 최대 용량에 들어가지 않으면 최신 완료 이력도 검증된 보관 파일로 옮길 수 있습니다.
- `sources`의 sequence·generation·epoch와 identity 등 이벤트 외 필드는 유지합니다. 서버 재전송 계약·DB 스키마는 변경하지 않습니다.
- 압축 파일 복원 내용과 체크섬을 확인하고 원자적으로 저장한 뒤 활성 파일을 교체합니다. Linux에서는 보관 디렉터리와 부모 디렉터리의 fsync도 수행합니다. Windows의 전원 장애 시 디렉터리 내구성은 OS·파일시스템 보장 범위에 따릅니다.
- 보관 후 활성 파일 교체 전에 중단돼도 동일 내용의 SHA256 파일을 검증·재사용합니다. 활성 파일의 ACK 저장을 먼저 완료하므로 부가 보관 실패가 ACK를 대기 상태로 되돌리지 않습니다.
- 보관 실패는 내용이나 인증값 없이 예외 유형만 경고하고 `bridge.archive_error`에 남깁니다. 최대 용량까지 공간이 있으면 공급을 계속하며, 한도를 넘으면 새 이벤트를 거부합니다. 한 번에 들어갈 수 없는 Snapshot이나 미완료 기록만으로 가득 찬 경우에도 이력을 임의 삭제하지 않습니다.

`Bridge(..., archive_after_bytes=..., archive_after_events=...)`로 보관 시작 기준을 조정할 수 있습니다. 기존 최대 한도 32 MiB / 10,000건은 유지하며, 시작 기준은 해당 최대 한도 이하로 제한합니다.

보관 파일에는 완료된 원본 Metadata가 포함되므로 Profile과 같은 접근 보호·디스크 용량 관리가 필요합니다. **자동 삭제·보관 기간 정책은 포함하지 않습니다.** 보관 파일을 활성 `outbox.json` 위에 복원하면 순번이 되돌아갈 수 있으므로 덮어쓰지 마세요. 보관 파일은 완료 이력이며, 현재 발행자 상태의 복구 체크포인트가 아닙니다. 별도 관리 스크립트로 실행 중 파일을 정리하지 말고 기존 단일 owner 경로에서 사용합니다.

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

- 활성 Outbox 기본 한도는 10,000개 이벤트 / 32 MiB입니다. 검증된 과거 ACK 이력을 자동 보관한 뒤에도 한도를 넘으면 초과 접수를 거부합니다.
- 보관 이력의 삭제·보존 기간, HELD 해제 UI, 유실된 발행자 상태 복구는 별도 운영 정책이 필요합니다.
- 정상 빈 목록·연결 해제·수집 실패를 구분해 전달합니다. 최종 사용 가능 상태와 Profile 제공 여부는 서버가 관리합니다.
- 원본 JSON을 보존하지만 Hermes의 SDK가 수집 전에 버린 필드는 복원할 수 없습니다. 전체 JSON Schema 검증기나 모든 구현 간 정규화 호환성 인증은 아닙니다.
- 기업·직원·기기 ID 공통 전달은 현재 완료 기능이 아닙니다.

## Git에 포함할 파일

`metadata_bridge/`, `tests/`, `scripts/`, README 및 테스트 입력인 `google_workspace_tools.json`, `Hermes_v0.22.2_Builtin_Tool_Registry.json`은 포함합니다. `work/`, `data/demo/`, 실제 프로필·Secret·전송 기록은 제외합니다. JSON 전체를 무시하면 테스트가 동작하지 않습니다.

기존 설계: [Metadata 공급 모듈 가이드](https://app.notion.com/p/c1028143a12682909ea20125f57162e1). 실제 서버 구현·검증은 [Server README](../Static%20Capability%20Server/README.md)를 참고합니다.
