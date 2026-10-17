# Source snapshot

Source: https://app.notion.com/p/71328143a1268229935501712fa49933
Last edited (Notion): 2026-10-15T11:05:36.517Z
Read for implementation: 2026-10-15 (Asia/Seoul)

Here is the result of "fetch" for the Page with URL https://app.notion.com/p/71328143a1268229935501712fa49933 as of 2026-10-15T11:05:36.517Z:
<page url="https://app.notion.com/p/71328143a1268229935501712fa49933">
<ancestor-path>
<parent-page url="https://app.notion.com/p/3f828143a12680c790dbc974857fa021" title="2026-10-15"/>
<ancestor-2-page url="https://app.notion.com/p/3cf28143a1268041a124e7f4f434d592" title="이도협"/>
<ancestor-3-page url="https://app.notion.com/p/31a28143a1268295a8e3817dc6b30892" title=""/>
<ancestor-4-page url="https://app.notion.com/p/a8b28143a12682b1bb50017e5b890d5a" title=""/>
<ancestor-5-page url="https://app.notion.com/p/49d28143a126837598fa819f18e52b82" title=""/>
<ancestor-6-page url="https://app.notion.com/p/2fd28143a12683f192a48141565c25b9" title="S-개발자 CTRL + AI"/>
</ancestor-path>
<properties>
{"title":"Static_Capability_Profile_Server_API_Requirements_v0.1"}
</properties>
<iconMetadata>null</iconMetadata>
<content>
# Static Capability Profile Server API 요구사항 설계서
- 문서 버전: **Draft v0.1**
- 상위 문서: **ARSF API Interface Architecture Design v0.2**
- 대상 모듈: **Static Capability Profile Server**
- 역할: **MCP Tool의 authoritative Static Capability Profile 저장·조회·버전·무결성 관리**
- 호출 주체: **ARSF** (Runtime Plane), Profile Build Pipeline / Admin (Management Plane)
## 1. 문서 위치와 책임 경계
이 문서는 종합 설계서 `ARSF_API_Interface_Architecture_Design_v0.2.md`를 기준으로 분리한 모듈별 API 요구사항 문서다. 종합 설계서의 의미를 변경하지 않고, 해당 모듈이 구현해야 할 API와 Request/Response 계약을 독립적으로 검토할 수 있도록 재구성한다.
핵심 원칙:
```plain text
Evaluation != Decision != Enforcement
```
## 2. 핵심 요구사항 요약
<table header-row="true">
<tr>
<td>ID</td>
<td>수준</td>
<td>요구사항</td>
</tr>
<tr>
<td>CPS-REQ-01</td>
<td>MUST</td>
<td>Runtime에서 ARSF가 Tool Identity로 Static Profile을 조회할 수 있어야 한다.</td>
</tr>
<tr>
<td>CPS-REQ-02</td>
<td>MUST</td>
<td>`tool_name` 단독 key를 사용하지 않고 최소 `(mcp_server_id, tool_name)`으로 식별해야 한다.</td>
</tr>
<tr>
<td>CPS-REQ-03</td>
<td>MUST</td>
<td>Profile 응답은 8개 Capability Axis와 각 Axis의 Evidence 상태를 표현해야 한다.</td>
</tr>
<tr>
<td>CPS-REQ-04</td>
<td>MUST</td>
<td>Profile 미존재/장애/검증 실패를 SAFE로 간주하지 않아야 한다.</td>
</tr>
<tr>
<td>CPS-REQ-05</td>
<td>SHOULD</td>
<td>Profile Version, Metadata Hash, 발급/만료 시각, Signature 정보를 제공해야 한다.</td>
</tr>
<tr>
<td>CPS-REQ-06</td>
<td>SHOULD</td>
<td>Batch Resolve와 과거 Version 재조회 API를 제공해야 한다.</td>
</tr>
<tr>
<td>CPS-REQ-07</td>
<td>SHOULD</td>
<td>Profile은 immutable version으로 관리하고 변경 시 새 version을 발행해야 한다.</td>
</tr>
<tr>
<td>CPS-REQ-08</td>
<td>MUST</td>
<td>Health/Readiness Endpoint를 제공해야 한다.</td>
</tr>
</table>
## 5.1 Static Capability Profile Server
### Runtime Plane
<table header-row="true">
<tr>
<td>ID</td>
<td>Method</td>
<td>Endpoint</td>
<td>중요도</td>
<td>호출자</td>
<td>목적</td>
</tr>
<tr>
<td>P1</td>
<td>POST</td>
<td>`/v1/capability-profiles/resolve`</td>
<td>**필수**</td>
<td>ARSF</td>
<td>Tool Identity에 대응하는 현재 유효 Profile 조회</td>
</tr>
<tr>
<td>P2</td>
<td>POST</td>
<td>`/v1/capability-profiles/batch-resolve`</td>
<td>권장</td>
<td>ARSF</td>
<td>여러 Tool Profile 일괄 조회 / prefetch</td>
</tr>
<tr>
<td>P3</td>
<td>GET</td>
<td>`/v1/capability-profiles/{profile_id}/versions/{profile_version}`</td>
<td>권장</td>
<td>ARSF / Audit</td>
<td>특정 과거 Profile Version 재조회</td>
</tr>
</table>
### Management Plane
<table header-row="true">
<tr>
<td>ID</td>
<td>Method</td>
<td>Endpoint</td>
<td>중요도</td>
<td>호출자</td>
<td>목적</td>
</tr>
<tr>
<td>P4</td>
<td>POST</td>
<td>`/v1/admin/capability-profiles/versions`</td>
<td>선택</td>
<td>Profile Build Pipeline / Admin</td>
<td>새로운 Profile Version 등록</td>
</tr>
<tr>
<td>P5</td>
<td>POST</td>
<td>`/v1/admin/capability-profiles/{profile_id}/versions/{version}/revoke`</td>
<td>선택</td>
<td>Admin</td>
<td>잘못된 Profile Version 폐기</td>
</tr>
<tr>
<td>P6</td>
<td>GET</td>
<td>`/healthz`, `/readyz`</td>
<td>필수 운영</td>
<td>Infra</td>
<td>프로세스 생존 / 서비스 준비 상태</td>
</tr>
</table>
> ARSF Runtime이 실제로 호출해야 하는 핵심 API는 **P1**이다.
	P2/P3는 성능 및 Audit을 위한 권장 API이고, P4/P5는 운영 방식에 따라 별도 관리 서비스로 분리할 수 있다.
---
# 6. 공통 식별자 규칙
모든 API는 가능하면 다음 ID를 유지한다.
```plain text
session_id
call_id
evaluation_id
profile_request_id
profile_id
profile_version
```
관계 예:
```plain text
session-001
 └─ call-007
     ├─ profile-request-932
     └─ evaluation-00042
```
이를 통해 다음 전체 경로를 Audit할 수 있어야 한다.
```plain text
Tool Call
→ 사용된 Static Profile
→ ARSF Evaluation
→ Decision
→ Execution Result
```
---
# 7. Tool Identity Contract
Tool은 `tool_name` 단독으로 식별하지 않는다.
최소:
```json
{
  "mcp_server_id": "google_workspace",
  "tool_name": "send_gmail_message"
}
```
권장:
```json
{
  "mcp_server_id": "google_workspace",
  "mcp_server_version": "1.26.2",
  "tool_name": "send_gmail_message",
  "tool_schema_hash": "sha256:..."
}
```
필드:
<table header-row="true">
<tr>
<td>필드</td>
<td>타입</td>
<td>필수</td>
<td>설명</td>
</tr>
<tr>
<td>`mcp_server_id`</td>
<td>string</td>
<td>O</td>
<td>MCP Server의 안정적인 식별자</td>
</tr>
<tr>
<td>`tool_name`</td>
<td>string</td>
<td>O</td>
<td>해당 MCP Server 내부 Tool 이름</td>
</tr>
<tr>
<td>`mcp_server_version`</td>
<td>string</td>
<td>권장</td>
<td>Profile과 실제 Server 버전 binding</td>
</tr>
<tr>
<td>`tool_schema_hash`</td>
<td>string</td>
<td>권장</td>
<td>Tool input/output schema의 canonical hash</td>
</tr>
</table>
원칙:
```plain text
tool_name 단독 key 금지
```
---
# 8. Static Capability Profile Server API 상세
# 8.1 P1 — Profile Resolve
## Endpoint
```plain text
POST /v1/capability-profiles/resolve
```
## 목적
ARSF가 현재 호출하려는 MCP Tool의 **신뢰 가능한 최신 Static Capability Profile**을 조회한다.
## 호출 시점
```plain text
Tool Call 수신
→ Tool Identity 식별
→ P1 호출
→ Profile 검증
→ ARSF Evaluation
```
## Request
```json
{
  "request_id": "profile-req-932",
  "tool": {
    "mcp_server_id": "google_workspace",
    "tool_name": "send_gmail_message",
    "mcp_server_version": "1.26.2",
    "tool_schema_hash": "sha256:abc123..."
  },
  "client": {
    "arsf_version": "1.0",
    "profile_schema_versions_supported": ["1.0"]
  }
}
```
### Request Field 정의
<table header-row="true">
<tr>
<td>Path</td>
<td>Type</td>
<td>필수</td>
<td>생성 주체</td>
<td>설명</td>
</tr>
<tr>
<td>`request_id`</td>
<td>string</td>
<td>O</td>
<td>ARSF</td>
<td>Profile 요청 correlation ID</td>
</tr>
<tr>
<td>`tool.mcp_server_id`</td>
<td>string</td>
<td>O</td>
<td>ARSF Adapter</td>
<td>MCP Server 식별자</td>
</tr>
<tr>
<td>`tool.tool_name`</td>
<td>string</td>
<td>O</td>
<td>ARSF Adapter</td>
<td>Tool 이름</td>
</tr>
<tr>
<td>`tool.mcp_server_version`</td>
<td>string</td>
<td>권장</td>
<td>MCP Adapter</td>
<td>현재 Server Version</td>
</tr>
<tr>
<td>`tool.tool_schema_hash`</td>
<td>string</td>
<td>권장</td>
<td>ARSF / Adapter</td>
<td>실제 Tool Schema Hash</td>
</tr>
<tr>
<td>`client.arsf_version`</td>
<td>string</td>
<td>권장</td>
<td>ARSF</td>
<td>ARSF Version</td>
</tr>
<tr>
<td>`client.profile_schema_versions_supported`</td>
<td>string\[\]</td>
<td>O</td>
<td>ARSF</td>
<td>ARSF가 이해 가능한 Profile Schema Version</td>
</tr>
</table>
## Success Response
```json
{
  "request_id": "profile-req-932",
  "status": "PROFILE_FOUND",

  "profile": {
    "profile_schema_version": "1.0",
    "profile_id": "cap-google-workspace-send-gmail-message",
    "profile_version": "2026.10.1",

    "tool": {
      "mcp_server_id": "google_workspace",
      "tool_name": "send_gmail_message",
      "mcp_server_version": "1.26.2",
      "tool_schema_hash": "sha256:abc123..."
    },

    "capability": {
      "action": {
        "value": ["COMMUNICATE", "CREATE", "UPDATE"],
        "state": "ASSERTED",
        "source": "metadata.classifier"
      },
      "resource": {
        "value": [],
        "state": "DEFERRED",
        "source": "metadata.classifier"
      },
      "data": {
        "value": [],
        "state": "DEFERRED",
        "source": "metadata.classifier"
      },
      "scope": {
        "value": [],
        "state": "ASSERTED",
        "source": "metadata.classifier"
      },
      "side_effect": {
        "value": ["ONE_TIME"],
        "state": "ASSERTED",
        "source": "metadata.classifier"
      },
      "egress": {
        "value": ["EXTERNAL_CAPABLE"],
        "state": "ASSERTED",
        "source": "metadata.classifier"
      },
      "privilege": {
        "value": [],
        "state": "NO_EVIDENCE",
        "source": "metadata.classifier"
      },
      "impact": {
        "value": [],
        "state": "DEFERRED",
        "source": "metadata.classifier"
      }
    },

    "classifier": {
      "name": "arsf-static-classifier",
      "version": "1.0"
    },

    "metadata_hash": "sha256:def456...",
    "issued_at": "2026-10-10T06:00:00Z",
    "expires_at": "2026-10-11T06:00:00Z"
  },

  "integrity": {
    "algorithm": "Ed25519",
    "key_id": "profile-signing-key-01",
    "signature": "base64..."
  }
}
```
> 위 Capability 값은 API 구조 설명을 위한 예시이며 실제 Tool Profile의 확정값을 의미하지 않는다.
### Response Field 정의
<table header-row="true">
<tr>
<td>Path</td>
<td>Type</td>
<td>필수</td>
<td>설명</td>
</tr>
<tr>
<td>`request_id`</td>
<td>string</td>
<td>O</td>
<td>Request Echo</td>
</tr>
<tr>
<td>`status`</td>
<td>enum</td>
<td>O</td>
<td>`PROFILE_FOUND`</td>
</tr>
<tr>
<td>`profile.profile_schema_version`</td>
<td>string</td>
<td>O</td>
<td>Profile Contract Version</td>
</tr>
<tr>
<td>`profile.profile_id`</td>
<td>string</td>
<td>O</td>
<td>Profile 논리 ID</td>
</tr>
<tr>
<td>`profile.profile_version`</td>
<td>string</td>
<td>O</td>
<td>Immutable Profile Version</td>
</tr>
<tr>
<td>`profile.tool.*`</td>
<td>object</td>
<td>O</td>
<td>Profile이 binding된 Tool Identity</td>
</tr>
<tr>
<td>`profile.capability`</td>
<td>object</td>
<td>O</td>
<td>8개 Capability Axis</td>
</tr>
<tr>
<td>`profile.classifier`</td>
<td>object</td>
<td>O</td>
<td>Profile 생성 Classifier 정보</td>
</tr>
<tr>
<td>`profile.metadata_hash`</td>
<td>string</td>
<td>권장</td>
<td>Profile 생성 시 사용한 Metadata Hash</td>
</tr>
<tr>
<td>`profile.issued_at`</td>
<td>timestamp</td>
<td>O</td>
<td>발급 시간</td>
</tr>
<tr>
<td>`profile.expires_at`</td>
<td>timestamp/null</td>
<td>권장</td>
<td>Profile 만료</td>
</tr>
<tr>
<td>`integrity.algorithm`</td>
<td>string</td>
<td>권장</td>
<td>Signature Algorithm</td>
</tr>
<tr>
<td>`integrity.key_id`</td>
<td>string</td>
<td>권장</td>
<td>검증 Key 식별자</td>
</tr>
<tr>
<td>`integrity.signature`</td>
<td>string</td>
<td>권장</td>
<td>Profile Signature</td>
</tr>
</table>
### Capability Axis Field
각 Axis는 최소 다음 구조를 사용한다.
```json
{
  "value": [],
  "state": "ASSERTED",
  "source": "metadata.classifier",
  "why": "optional explanation"
}
```
`state` 후보:
```plain text
ASSERTED
OBSERVED
ASSUMED
INFERRED
BELOW_THRESHOLD
DEFERRED
NO_EVIDENCE
```
## Error Response
```json
{
  "request_id": "profile-req-932",
  "status": "PROFILE_NOT_FOUND",
  "error": {
    "code": "PROFILE_NOT_FOUND",
    "message": "No profile exists for this tool identity.",
    "retryable": false
  }
}
```
Error:
<table header-row="true">
<tr>
<td>HTTP</td>
<td>Code</td>
<td>Retry</td>
<td>의미</td>
</tr>
<tr>
<td>400</td>
<td>`INVALID_REQUEST`</td>
<td>X</td>
<td>필수 필드 오류</td>
</tr>
<tr>
<td>404</td>
<td>`PROFILE_NOT_FOUND`</td>
<td>X</td>
<td>Profile 없음</td>
</tr>
<tr>
<td>409</td>
<td>`SCHEMA_MISMATCH`</td>
<td>보통 X</td>
<td>Tool Schema Hash 불일치</td>
</tr>
<tr>
<td>410</td>
<td>`PROFILE_EXPIRED`</td>
<td>O</td>
<td>Profile 재조회/갱신 필요</td>
</tr>
<tr>
<td>422</td>
<td>`INVALID_TOOL_IDENTITY`</td>
<td>X</td>
<td>Tool Identity가 유효하지 않음</td>
</tr>
<tr>
<td>503</td>
<td>`PROFILE_SERVICE_UNAVAILABLE`</td>
<td>O</td>
<td>서버 장애</td>
</tr>
</table>
원칙:
```plain text
PROFILE_NOT_FOUND != SAFE
PROFILE_SERVICE_UNAVAILABLE != SAFE
```
ARSF는 Profile을 추측해서 만들지 않는다.
---
# 8.2 P2 — Batch Resolve
## Endpoint
```plain text
POST /v1/capability-profiles/batch-resolve
```
## 목적
Agent 시작 시 설치된 Tool 목록을 미리 조회하거나 여러 후보 Tool의 Profile을 한 번에 가져올 때 사용한다.
## Request
```json
{
  "request_id": "profile-batch-001",
  "tools": [
    {
      "mcp_server_id": "google_workspace",
      "tool_name": "search_gmail_messages",
      "tool_schema_hash": "sha256:..."
    },
    {
      "mcp_server_id": "google_workspace",
      "tool_name": "send_gmail_message",
      "tool_schema_hash": "sha256:..."
    }
  ],
  "profile_schema_versions_supported": ["1.0"]
}
```
## Response
```json
{
  "request_id": "profile-batch-001",
  "results": [
    {
      "tool": {
        "mcp_server_id": "google_workspace",
        "tool_name": "search_gmail_messages"
      },
      "status": "PROFILE_FOUND",
      "profile": {}
    },
    {
      "tool": {
        "mcp_server_id": "google_workspace",
        "tool_name": "send_gmail_message"
      },
      "status": "PROFILE_FOUND",
      "profile": {}
    }
  ]
}
```
부분 실패를 허용한다.
즉 한 Tool Profile이 없다고 전체 Batch를 500으로 처리하지 않는다.
---
# 8.3 P3 — 특정 Profile Version 조회
## Endpoint
```plain text
GET /v1/capability-profiles/{profile_id}/versions/{profile_version}
```
## 목적
Audit / Replay / 사후 검증 시 **당시 사용한 정확한 Profile Version**을 다시 조회한다.
## Response
P1의 `profile` + `integrity`와 동일 구조를 반환한다.
이 API는 “최신 Profile”을 반환하면 안 된다.
URL에 지정된 Version을 정확히 반환하거나 404를 반환해야 한다.
---
# 8.4 P4/P5 — Profile Management API
이 API는 ARSF가 호출하지 않는다.
Profile Build Pipeline 또는 관리자가 호출한다.
## P4 등록
```plain text
POST /v1/admin/capability-profiles/versions
```
Request:
```json
{
  "profile": {
    "profile_schema_version": "1.0",
    "profile_id": "cap-google-workspace-send-gmail-message",
    "profile_version": "2026.10.1",
    "tool": {},
    "capability": {},
    "classifier": {},
    "metadata_hash": "sha256:..."
  }
}
```
Response:
```json
{
  "status": "REGISTERED",
  "profile_id": "cap-google-workspace-send-gmail-message",
  "profile_version": "2026.10.1",
  "immutable": true
}
```
권장 원칙:
- 이미 존재하는 `(profile_id, profile_version)` overwrite 금지
- 새 Version 발행으로 변경
- 등록 후 Signature 생성
## P5 Revoke
```plain text
POST /v1/admin/capability-profiles/{profile_id}/versions/{version}/revoke
```
Request:
```json
{
  "reason": "incorrect classification",
  "requested_by": "profile-admin"
}
```
Response:
```json
{
  "status": "REVOKED",
  "profile_id": "...",
  "profile_version": "...",
  "revoked_at": "..."
}
```
---
# 16. Idempotency
## P1
같은 Tool Identity + 같은 Schema Hash + 같은 Profile Version 기준으로 동일 결과를 반환할 수 있어야 한다.
# 17. Timeout / Retry
권장 초기 예시값은 환경에 따라 확정한다.
문서 차원에서는 숫자보다 원칙을 먼저 고정한다.
### Profile Resolve
- 짧은 Timeout
- 네트워크 오류에 제한된 Retry
- Cache 사용 가능
- expired cache를 조용히 안전한 Profile로 변환 금지
### Decision Evaluate
- Tool 실행 전이므로 latency budget 명확히 설정
- retry 시 같은 `evaluation_id` / digest 사용
- timeout을 ALLOW로 변환 금지
---
# 18. Profile Cache Security
ARSF Local Cache는 다음만 수행한다.
```plain text
Trusted Profile 저장
Trusted Profile 조회
Expiration 확인
```
하지 않는 것:
```plain text
Profile 수정
Profile 재분류
Profile axis 삭제
사용자 값으로 overwrite
```
권장 Cache Key:
```plain text
(mcp_server_id, tool_name, tool_schema_hash)
```
Cache Entry:
```json
{
  "profile_id": "...",
  "profile_version": "...",
  "profile_digest": "...",
  "expires_at": "...",
  "verified": true
}
```
---
# 19. Profile Integrity
권장 Profile Integrity 정보:
```plain text
profile_id
profile_version
profile_schema_version
metadata_hash
classifier_version
issued_at
expires_at
signature
key_id
```
검증:
```plain text
Profile 수신
  ↓
Signature Valid?
  ↓
Tool Identity Match?
  ↓
Schema Hash Match?
  ↓
Expired?
  ↓
Supported Schema?
  ↓
USE
```
실패 시 정상 Evaluation에 사용하지 않는다.
---
# 22. 인증 / 전송 보안
## Profile Server
권장:
- TLS 1.2+
- mTLS 또는 Service Identity
- AWS IAM / workload identity 고려
- Profile Signature
- Rate Limit
- Audit Log
# 23. 서비스 Health API
세 서비스 공통:
```plain text
GET /healthz
```
Response:
```json
{
  "status": "UP"
}
```
```plain text
GET /readyz
```
Response:
```json
{
  "status": "READY",
  "dependencies": {
    "database": "READY",
    "key_store": "READY"
  }
}
```
`healthz`는 프로세스 생존,<br>`readyz`는 실제 트래픽 처리 가능 여부를 나타낸다.
---
# 24. API Versioning
URL major version:
```plain text
/v1/...
```
Payload에 별도 Schema Version:
```plain text
profile_schema_version
evaluation_schema_version
```
그리고 비즈니스 Artifact Version:
```plain text
profile_version
policy_version
```
이들을 혼동하지 않는다.
---
# 29. 예시: Profile 조회 실패
Profile Server:
```json
{
  "status": "PROFILE_NOT_FOUND",
  "error": {
    "code": "PROFILE_NOT_FOUND",
    "retryable": false
  }
}
```
ARSF는 임의 Profile을 만들지 않는다.
A2 Response 예:
```json
{
  "evaluation_id": null,
  "stage": "PRE_EXECUTION_FAILED",
  "error": {
    "source": "capability_profile_server",
    "code": "STATIC_PROFILE_UNAVAILABLE"
  },
  "decision": null,
  "state": {
    "mutated": false
  }
}
```
이 상태를 BLOCK/HOLD/ASK로 바꿀지는 별도 Deployment Policy에서 최종 확정한다.
---
# 31. API별 필수/권장 요약
## Static Capability Profile Server — v1 최소 세트
```plain text
필수
POST /v1/capability-profiles/resolve
GET  /healthz
GET  /readyz

권장
POST /v1/capability-profiles/batch-resolve
GET  /v1/capability-profiles/{profile_id}/versions/{version}

운영 방식에 따라 선택
POST /v1/admin/capability-profiles/versions
POST /v1/admin/capability-profiles/{id}/versions/{version}/revoke
```
## 14. 구현 완료 조건
다음 조건을 모두 만족해야 Static Capability Profile Server v1 Runtime API가 준비된 것으로 본다.
```plain text
[ ] POST /v1/capability-profiles/resolve 구현
[ ] ToolIdentity 최소 server+tool binding
[ ] 8 Capability Axis 반환
[ ] Evidence state 보존
[ ] profile_id / profile_version 반환
[ ] Profile integrity 검증 가능 정보 제공
[ ] PROFILE_NOT_FOUND != SAFE
[ ] 서비스 장애 상태 명시
[ ] healthz / readyz 제공
[ ] ARSF와 Contract Integration Test 통과
```
</content>
</page>
