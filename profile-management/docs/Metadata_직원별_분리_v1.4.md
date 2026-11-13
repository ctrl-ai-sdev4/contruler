# Metadata 1.4 — 기업·직원·설치별 공급 연결

작성일: 2026-11-08

## 1. 바뀐 동작

같은 기업의 직원 두 명이 모두 `notion`을 사용해도 서로 다른 공급 연결로 저장한다. 한 직원의 연결 종료·목록 변경·재전송이 다른 직원의 상태를 덮어쓰지 않는다.

```text
Hermes 현재 Profile의 ctrlai.identity
 → load_ctrlai_identity()
 → Metadata Module 이벤트·Outbox
 → Capability Server의 identity-scoped 모드
 → 공급 연결별 상태·Catalogue 저장
```

기업·직원·설치 ID는 Metadata 공급 경로에 구현했다. **profile-management 밖의 Adapter·EV·PD·EN은 수정하지 않았다.** 따라서 전체 실행 통합이 완료된 상태는 아니며, 해당 담당자는 아래 조회 계약을 연결해야 한다. Session ID·Call ID를 Metadata 이벤트에 추가하지 않는다.

## 2. Hermes 설정

현재 실행할 Profile의 `config.yaml`에 다음 영역을 추가한다. 다른 모델·MCP 설정은 유지한다.

```yaml
ctrlai:
  identity:
    company_id: company-01
    user_id: emp-001
    device_id: hermes-install-001

metadata_push:
  enabled: true
  module_dir: 'C:/KISIA/CTRL+AI-Github/contruler/profile-management/Metadata Module for Hermes'
  mode: http
  base_url: http://127.0.0.1:8000
  token_secret: CAPABILITY_PUSH_TOKEN
  publisher_id: hermes-install-001-publisher
  publisher_epoch: generation-001
  agent_id: hermes
  agent_version: '0.22.2'
```

ID는 비어 있지 않은 문자열이며 앞뒤 공백·제어 문자를 허용하지 않는다. 필드명은 정확히 `company_id`, `user_id`, `device_id`를 사용한다. 직원 번호용 `employee_id`를 별도로 사용하지 않는다. `device_id`는 물리 PC가 아닌 설치·Profile 구분 번호다.

같은 설치를 재시작하면 ID와 발행자·epoch를 유지한다. 독립 Profile 복제에는 새 device ID와 발행자 ID를 부여한다. `mcp_sources`는 여전히 선택적인 별칭이며 MCP 이름을 하나씩 등록할 필요는 없다.

`load_ctrlai_identity(config=None)`는 Hermes 루트 모듈 `ctrlai_identity`에서 가져올 수 있다. 인자가 없으면 현재 Profile의 읽기 전용 Config를 사용하며, 값을 새로 발급하거나 Config를 수정하지 않고 사본을 반환한다. 향후 Adapter도 같은 함수를 사용할 수 있다.

토큰은 기존처럼 해당 Profile의 `.env` 또는 Profile Secret에 보관한다. 실제 토큰은 Config·Outbox에 저장하지 않는다.

## 3. 기존 Outbox 전환 주의

기존 1.0 이벤트에는 소유 정보가 없으므로 새 직원에게 자동 귀속시키지 않는다. 새 실행 중 Config의 직원 정보가 바뀌거나, 기존 Outbox와 새 identity가 다르면 오류로 거부한다.

1. 기존 세션·프로세스를 종료하고 Outbox·Config를 백업.
2. 미전송 기록이 있으면 기존 1.3 환경에서 전송을 마치거나 별도 보존.
3. 새 Profile 또는 명시적으로 분리한 새 Metadata 저장 경로에서 1.4 설정으로 시작. 이 구현의 기본 저장 위치는 현재 Profile의 `metadata_push` 아래다.
4. 첫 전체 Snapshot부터 새 소유 연결에 저장.

Outbox JSON을 열어 기존 이벤트에 identity를 끼워 넣거나 event ID·순번을 수정하지 않는다. 테스트 작업에서 사용자의 실제 Profile이나 기존 Outbox는 변경하지 않았다.

## 4. DB migration

`Static Capability Server/migrations/006_identity_scoped_push.sql`을 추가했다. 기존 003/004/005 및 기본 Profile 테이블이 준비된 DB에 **운영자가 대상 DB를 확인한 뒤 별도로 적용**한다. 앱이 시작 시 DDL을 실행하지 않는다.

| 새 테이블 | 역할 |
| --- | --- |
| `metadata_source_connections` | 소유 ID + origin + 원래 출처의 공급 연결. 서버 UUID와 발행자·epoch 연결 |
| `metadata_push_state_v2` | 공급 연결별 순번·수신 이벤트·ACK·상태 JSONB |
| `metadata_connection_catalogues` | 공급 연결과 현재·과거 Catalogue의 관계 |

- 기업·직원·설치·origin·Source ID 조합은 유일하다.
- 한 연결에는 ACTIVE Catalogue를 최대 하나만 허용한다.
- 기존 테이블·행·전체 `metadata_push_state`는 보존한다. 과거 소유자를 임의로 채우지 않는다.
- 내용이 같은 Snapshot·Catalogue·Profile은 기존 content-derived ID를 유지해 재사용한다.
- 새 경로는 공용 Catalogue의 전역 ACTIVE 상태를 변경하지 않는다. ACTIVE/INACTIVE는 연결 테이블에서 관리한다.
- 연결 생성·소유 확인·행 잠금·상태 갱신·Catalogue 연결·ACK 저장은 하나의 PostgreSQL 트랜잭션이다.
- 서로 다른 연결은 전체 Push JSON 한 행의 잠금을 공유하지 않는다. 같은 내용 저장에는 내용 ID 기준의 트랜잭션 잠금을 사용한다.

연결할 DB를 확인하고 TLS·비밀번호 입력을 별도로 준비한 PowerShell 예시:

```powershell
psql -X -v ON_ERROR_STOP=1 -f .\migrations\006_identity_scoped_push.sql
psql -X -v ON_ERROR_STOP=1 -f .\migrations\006_verify_readonly.sql
```

위 명령은 `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER` 등으로 **이미 선택한 대상 DB**를 사용한다. 비밀번호를 명령문·Git에 쓰지 않는다. 새 테이블의 SELECT/INSERT/UPDATE 권한도 실제 앱 DB 역할에 부여해야 한다. 실제 DB에 적용한 작업은 아니며 검증은 disposable localhost PostgreSQL에서 수행했다.

이전 코드로 되돌릴 때도 새 테이블을 바로 DROP하지 말고 1.4 송신을 중지한 뒤 새 기록을 보존한다. 기존 1.3 데이터는 별도 범위로 남아 있다.

## 5. 서버 실행과 발행자 설정

```json
{
  "mode": "auto",
  "publishers": {
    "hermes-install-001-publisher": {"publisher_epoch": "generation-001"},
    "hermes-install-002-publisher": {"publisher_epoch": "generation-001"}
  }
}
```

```powershell
python -B -m capability_server --host 127.0.0.1 --port 8000 --push-config .\docs\push-publishers.identity.example.json --identity-scoped
```

`CAPABILITY_PUSH_TOKEN` 환경변수는 기존과 동일하게 설정한다. `start_push_test.ps1`도 기본적으로 새 scoped 모드를 켠다. 발행자 설정 파일은 `-PushConfig`로 자신의 설정을 지정한다. `-LegacyUnscoped`는 옛 프로토콜의 별도 테스트용이다.

직원별 분리 환경은 `--identity-scoped` 서버만 서비스 진입점에 연결한다. 같은 DB를 사용하는 기존 unscoped 조회 서버를 함께 공개하는 구성은 사용하지 않는다. 일반 CLI에서는 `--identity-scoped`를 명시해야 새 모드가 켜진다. scoped 모드는 PostgreSQL Catalogue 모드만 지원하고 migration 006이 없으면 시작을 거부한다. 옛 서버 모드는 1.1 이벤트를 `SCOPED_MODE_REQUIRED`로 거부하며 소유 정보가 있는 이벤트를 출처별 공용 저장소에 섞지 않는다.

Scoped 모드의 조회에는 identity가 필수다. 임의의 이전 공용 Profile로 fallback하지 않는다. 기존 공유 토큰과 Config ID는 직원의 실제 신원을 증명하는 인증 시스템이 아니며, 인증·권한 매핑은 별도 후속 범위다. 같은 ID를 복사한 설치는 같은 소유 환경으로 취급되므로 초기 ID 발급 절차를 관리해야 한다.

발행자 epoch만 바꿔도 기존 연결이 초기화되지 않는다. 현재 구현은 소유 발행자·epoch 충돌을 거부하며 세대 전환은 별도 이관 절차가 필요하다.

## 6. 전송과 ACK 계약

소유 정보가 있는 Metadata 이벤트는 `delivery_schema_version: "1.1"`을 사용한다. 원래 `source`, `event_id`, `source_sequence`, `publisher_id`, `publisher_epoch`는 유지하고 최상위 `identity`를 추가한다. 재전송에는 최초 값과 내용을 유지한다.

서버는 완료 ACK에 identity, 발행자·epoch와 서버가 생성한 `source_connection_id`를 추가한다. Module은 이 값과 기존 event/source/sequence 결합을 검증한 뒤에만 ACKNOWLEDGED로 저장한다. 소유 범위별 Event ID 중복을 구분하며, 같은 연결의 같은 Event ID로 내용이 달라지면 충돌로 거부한다.

로컬 `mode: json` reference receiver도 소유별 키와 ACK를 지원하지만 PostgreSQL 운영 서버를 대신하지 않는다. standalone `Bridge(..., identity=None)`와 기존 offline demo는 명시적인 옛 1.0 테스트 경로로 유지한다.

## 7. Guard 담당자에게 전달할 조회 계약

### POST resolve

기존 요청에 다음 두 필드를 추가할 수 있다. identity는 필수, 공급 연결 UUID는 선택이다. 기존 Snapshot/Profile 내용과 digest 형식은 바꾸지 않았다.

```json
{
  "request_id": "request-001",
  "identity": {
    "company_id": "company-01",
    "user_id": "emp-001",
    "device_id": "hermes-install-001"
  },
  "tool": {"tool_origin": "MCP", "mcp_server_id": "notion", "tool_name": "read_item"},
  "client": {"profile_schema_versions_supported": ["1.1"]}
}
```

필요하면 최상위 `source_connection_id`에 서버가 반환한 UUID를 추가한다. UUID만 보내는 것은 허용하지 않으며 identity가 함께 일치해야 한다. Batch resolve에도 최상위 identity와 선택적인 공급 연결 UUID를 동일하게 전달한다.

### GET active / Catalogue / Profile version

query parameter에 `company_id`, `user_id`, `device_id`를 모두 포함한다. 선택적으로 `source_connection_id`를 추가한다.

```text
GET /v1/capability-profiles/catalogues/active?company_id=company-01&user_id=emp-001&device_id=hermes-install-001&tool_origin=MCP&mcp_server_id=notion
GET /v1/capability-profiles/catalogues/{catalogue_id}?company_id=company-01&user_id=emp-001&device_id=hermes-install-001
GET /v1/capability-profiles/{profile_id}/versions/{profile_version}?company_id=company-01&user_id=emp-001&device_id=hermes-install-001
```

다른 직원의 Catalogue ID·Profile ID를 알아도 자신의 공급 연결에 등록되지 않은 내용은 조회되지 않는다. 같은 내용이 자신의 연결에도 등록되어 있다면 해당 소유 연결을 통해 조회할 수 있다. 연결 종료나 빈 목록은 ACTIVE 조회를 막지만 소유한 과거 Catalogue의 정확한 pin 조회는 이력 기능으로 유지한다.

`GET /v1/tool-metadata/state`에도 같은 identity query와 기존 Bearer 인증이 필요하며 해당 소유 범위의 상태만 반환한다. `/healthz`, `/readyz`는 identity 없이 사용한다.

Profile 조회 응답에는 identity와 선택된 공급 연결 UUID가 추가된다. **EV/Guard의 응답 검증기가 추가 필드를 엄격하게 제한한다면 해당 계약도 담당자가 수정해야 한다.** 또한 Guard의 Profile 캐시 키에 소유 범위·공급 연결을 포함해야 한다. 새 필드를 보냈다는 이유만으로 기존 Guard가 자동 호환되는 것은 아니다.

## 8. 수정 범위

- 수정: profile-management 안의 Hermes Metadata 연결부·공통 identity 함수, Module, Capability Server, migration, 테스트, 설정 예시와 안내.
- 미수정: profile-management 밖의 Adapter·Execution Evaluation·Policy & Decision·Enforcement, Terraform, 실제 사용자 Config·Secret·Outbox, 실제 RDS.
- 후속: 외부 모듈의 identity 전달·캐시 구분·응답 계약·실행 이력 저장, 실제 DB migration 적용 및 실제 Hermes 통합 시연.


검증 결과: [Metadata 직원별 분리 검증](Metadata_직원별_분리_검증결과.md)

