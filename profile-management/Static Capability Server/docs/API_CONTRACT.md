# API Contract / 요구사항 대응 — Draft v0.1 기반 JSON prototype

출처: [Static Capability Profile Server API Requirements v0.1](https://app.notion.com/p/71328143a1268229935501712fa49933).
상위 문서: [ARSF API Interface Architecture Design v0.2](https://app.notion.com/p/40928143a1268254a89a01becaedafcf).

## 적용 범위

사용자가 명시한 1차 테스트 범위: JSON으로 DB와 MCP tools/list를 대체하고 Core에서 복사한 내부 static_classifier.classify_tools()를 전체 Corpus로 호출합니다. 외부 Core Runtime Dependency는 없습니다.
새 문서의 P1 전송 계약과 필수 Health/Readiness를 반영합니다. 기존에 제외한 관리자 API, 서명·키 관리, AWS, 전체 버전 관리 기능은 추가하지 않습니다.
문서 예제의 Capability 값은 확정값이 아니므로 실제 Core 값/자료형/Evidence를 보존합니다.

| 요구사항 | 구현/검증 | 상태 |
|---|---|---|
| CPS-REQ-01 | POST P1, JSON 조회 후 miss 시 전체 Corpus 산정 | 완료 |
| CPS-REQ-02 | 외부 mcp_server_id+tool_name, 내부 Core server+tool | 완료 |
| CPS-REQ-03 | capability 8축에 원본 detail 전체 + state/source, core_result 원본 전체 | 완료 |
| CPS-REQ-04 | 404/409/410/422/503 및 cause_code; SAFE 대체 없음 | 완료 |
| CPS-REQ-05 | Profile ID/의미적 Version/Metadata Hash/발급 시간/null 만료/digest 제공; 서명 미구현 명시 | 초안 범위 적용, 서명 제외 |
| CPS-REQ-06 | P2 Batch Resolve 구현; 과거 Version 조회는 제외 | Batch 적용 |
| CPS-REQ-07 | 로컬 기존 record overwrite 금지; 전체 버전 이력 관리 없음 | record 불변성 적용, Version Management 제외 |
| CPS-REQ-08 | healthz / 실제 dependency 기반 readyz | 완료 |

계약 테스트는 외부 Core 없이 ARSF 형태 HTTP 요청과 개발 시 확보한 로컬 기준 결과를 비교합니다. 별도 개발 명령에서만 원본 Core 전체 결과를 비교합니다. 실제 ARSF ProfileClient 네트워크 연결/서명 검증은 후속 단계입니다.

## 요청의 필수 필드

- request_id: 비어 있지 않은 문자열, correlation 용도. Profile cache key에 포함하지 않습니다.
- tool.mcp_server_id / tool.tool_name: 비어 있지 않은 문자열, 정확한 Identity.
- client.profile_schema_versions_supported: 비어 있지 않은 문자열 배열, 1.0 지원 필요.
- 선택: client.arsf_version, tool.tool_schema_hash, tool.mcp_server_version.

미지원 Profile Schema는 422 UNSUPPORTED_PROFILE_SCHEMA로 반환합니다. 이 세부 code는 문서에 확정되어 있지 않아 추가한 계약 오류입니다.
선택적 mcp_server_version은 Snapshot 자체에 버전 정보가 없으므로 기본적으로 binding할 수 없습니다. 실제 확인된 설정이 있을 때만 허용합니다.
잘못된 Identity 값은 422, 필수 항목 누락은 400입니다. 단독 tool_name이나 기존 임시 tool_identity 형식은 지원하지 않습니다.

## Profile 표현

`profile.capability[axis] = { **Core.detail[axis], state: Core.detail[axis].fill_state, source: 'metadata.classifier' }`.
원본 필드를 지우거나 값의 구조를 변경하지 않습니다. source는 classifier 경로 표시이며, 실제 evidence source 목록은 belief.*.sources에 그대로 남습니다.
`profile.core_result`는 원본 classify_tools entry를 직렬화하여 보존합니다.
따라서 ARSF 연결 시 원본 classified entry가 필요하면 `response.profile.core_result`를 사용합니다.

profile_schema_version=1.0은 이 전송 계약이며 Core taxonomy/_meta version 또는 repository format_version=2와 별개입니다.
Profile Version은 semantic classification 내용의 digest이며 source/config/전체 Corpus와 Tool binding을 함께 포함합니다.
issued_at/expires_at과 발급 envelope digest는 별도로 유지합니다. 동일 Repository의 기존 record는 overwrite할 수 없습니다.
전체 Artifact Version Registry 및 과거 발급 envelope 재조회는 구현하지 않습니다.

## 해시 정의

이번 로컬 계약의 canonical JSON:

```python
json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
```

hash 표현: `sha256:` + SHA-256 소문자 hex 64자리.
이 규칙은 로컬 계약 정의이며 RFC 8785 구현을 주장하지 않습니다.

- tool_schema_hash: `{inputSchema: ..., outputSchema: ...}`의 canonical hash. 해당 schema가 없으면 null.
  input_schema/output_schema alias를 Snapshot에 사용하는 경우 Core와 같은 우선순위로 읽습니다.
- metadata_hash: **Snapshot 전체 tools 배열**의 canonical hash. 배열의 순서를 유지합니다.
  full Corpus suppression을 사용하므로 해당 Tool 하나의 Metadata hash로 대체하지 않습니다.
- classifier.version: capability_server/static_classifier 내부 Python 및 config/taxonomy,rules,schema JSON 파일의 경로+바이트 fingerprint. 외부 Reference 파일을 읽지 않습니다.
- profile_id: server/name 배열 canonical hash에 cap- prefix를 붙인 논리 ID.
- profile_version: profile_schema_version, tool, metadata_hash, classifier, core_result 객체의 canonical hash.
- integrity.profile_digest: `profile` 객체 전체 canonical hash. request_id/source는 포함하지 않습니다.

signature_status=NOT_CONFIGURED를 명시합니다. 서명, key_id, verified=true를 조작해 내지 않습니다.
SHA-256은 변경 탐지 자료이며 공격자가 파일과 digest를 같이 수정하는 상황의 발급자 인증 수단이 아닙니다.
기존 사용자의 서명·키 관리 제외 범위와 문서의 운영용 Signature 권장은 후속 단계에서 해결할 차이입니다.

## 오류와 운영 상태

문서의 PROFILE_SERVICE_UNAVAILABLE은 503으로 사용하고, 기존 원인 구분을 error.cause_code로 보존합니다.
오류는 `request_id`, `status`, `error{code,message,retryable,cause_code?,reason_code?}`를 반환합니다.
Request JSON을 파싱하지 못하면 request_id=null입니다.
PROFILE_NOT_FOUND와 검증 실패 응답에는 Profile을 반환하지 않습니다.
PROFILE_EXPIRED도 자동 재산정하거나 SAFE로 바꾸지 않습니다.

P1은 ARSF Runtime State S(t)를 변경하지 않습니다. cache miss의 JSON 저장은 Profile Repository 쓰기이며 Runtime State 변경과 별개입니다.
readyz는 DB/key_store를 가정하지 않고 repository/metadata_snapshot/classifier를 점검합니다.
준비 상태 검사에서 classification을 수행하지 않습니다. 부족한 dependency가 있어도 저장된 정상 Profile의 P1 조회는 가능합니다.

## 기존 실제 Core와의 차이

Core는 ToolIdentity를 (server, tool)로, raw Metadata에서는 (선택적 _server, name)으로 표현합니다.
API 바깥에서는 문서의 mcp_server_id/tool_name을 사용하고 내부 adapter에서만 기존 표현을 사용합니다.
Core build_context()는 outputSchema/meta를 직접 분석하지 않습니다. 전달은 보존하되 서버에서 새로운 Capability 해석을 만들지 않습니다.
서버의 schema hash는 input/output schema binding 용도이며 산정 알고리즘에 새 evidence를 추가하지 않습니다.
Core의 실제 Yager/Shafer 결합과 원본 threshold/config를 사용합니다.

## 독립 실행 전환

Metadata 오류의 reason_code는 METADATA_NOT_FOUND, METADATA_PARSE_ERROR, METADATA_READ_ERROR, METADATA_INVALID_FORMAT을 구분합니다.
내부 Classifier 이식 파일·검증·범위는 [STANDALONE_MIGRATION.md](STANDALONE_MIGRATION.md)를 참고하십시오.


## P2 및 1차 테스트 계약

P2 요청/부분 실패/갱신 정책/상대 Core 연동 체크리스트는 [PHASE1_TEST_REQUIREMENTS.md](PHASE1_TEST_REQUIREMENTS.md)를 기준으로 합니다. P1 계약은 유지합니다. 위 JSON prototype 설명 중 저장소 관련 내용은 역사적 기록이며, 현재 기본 저장소는 README의 PostgreSQL입니다.
