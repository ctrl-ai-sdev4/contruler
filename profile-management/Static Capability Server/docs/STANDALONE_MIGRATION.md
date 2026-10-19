# 독립 Static Classifier 전환 보고 — 2026-10-16

## 1. 기존 구조

capability_server/classifier.py가 외부 Core 경로를 sys.path에 추가하고 importlib로 profiler.classifier를 로딩했습니다.
Settings와 CLI의 core_root/--core-root, Classifier/config fingerprint, 기본 테스트도 Reference checkout에 연결되어 있었습니다.
Profile HIT는 독립적이었지만 MISS 계산과 readiness에는 외부 Core가 필요했습니다.

## 2. 수정 파일

- capability_server/classifier.py: 자체 StaticClassifier와 package-relative import, 내부 config/fingerprint.
- capability_server/settings.py, __main__.py: 외부 Core 설정/CLI 제거.
- capability_server/service.py: StaticClassifier로 연결.
- capability_server/metadata.py, errors.py: Metadata 미존재/파싱/읽기/구조 reason_code 구분.
- scripts/migrate_repository.py: 자체 Classifier로 변환.
- scripts/verify_equivalence.py: 외부 Core 불필요한 독립 검증 명령으로 변경.
- tests/test_server.py: 로컬 reference fixture/내부 Classifier로 기존 40개 회귀 검증.
- README.md, TEST_RESULTS.md, docs/API_CONTRACT.md, requirements.txt: 현재 독립 구조로 갱신.

추가:
- capability_server/static_classifier/ 및 config, SOURCE_MANIFEST.json.
- scripts/verify_standalone.py: 격리 실제 HTTP 검증.
- scripts/compare_reference.py: 선택적 개발 전용 Reference 비교.
- tests/test_independence.py, tests/fixtures/reference_profiles.json.
- docs/REFERENCE_THIRD_PARTY_NOTICES.md: 원본 notices 보존.

API/Request Validation/Identity/Repository/Profile Envelope/Hash/Health는 기존 구조를 유지했습니다.

## 3. 복사한 Static 코드와 설정

원본 core/profiler에서 다음 14개 파일을 가져왔습니다.

```text
__init__.py  classifier.py  classify.py  belief.py
context.py   tokenizer.py  rule_engine.py
schema_analyzer.py  scope_enricher.py  derivation.py
relationships.py  impact.py  models.py  loader.py
```

Static import의 전이 의존성을 따라 선정했습니다. impact.py는 원본 classifier의 import를 유지하기 위해 포함합니다.
Runtime State/Runtime Observation/Runtime Evaluation/Decision/edge/flow/trajectory 모듈은 포함하지 않습니다.
models.py의 빈 Runtime slot 구조는 원본 classification 결과의 호환성에 필요한 placeholder입니다.

설정은 taxonomy 10개(_meta/action/resource/data/scope/side_effect/egress/capability/impact/oauth_scope_map),
rules 8개(_defaults/action/resource/data/egress/side_effect/annotation/derivation), static_profile.schema.json입니다.
Runtime/Relation taxonomy, runtime_event schema, policy config는 가져오지 않았습니다.

원본 33개 중 32개는 byte-for-byte이고 loader.py는 arsf_paths import를 .paths import로 바꾼 한 줄만 다릅니다.
새 paths.py는 패키지 안의 config 디렉터리를 가리킵니다. 산정 알고리즘 코드는 수정하지 않았습니다.
각 원본과 내부 사본 해시는 SOURCE_MANIFEST.json에서 확인할 수 있습니다.

## 4. 내부 구조

StaticClassifier → package-local static_classifier.classifier.classify_tools → local loader/config.
일반 상대 import이며 동적 import나 외부 sys.path 조작이 없습니다.
classifier.version은 실제 내부 source/config fingerprint로 생성합니다.

## 5. Metadata → 산정

전체 Snapshot 123개 → corpus_suppression/namespace → classify_tool → build_context → Rule/Schema/Scope Claim
→ classify_axis → 기존 Yager/Shafer belief → deferral/default/fill_state → 전체 결과 → 요청 Identity 선택.
문자열 keyword만의 새 계산이나 한 Tool만 잘라낸 별도 계산을 만들지 않았습니다.

## 6. MISS / HIT

MISS: Snapshot 전체 읽기 → 요청 Tool 확인 → 전체 산정 → Profile 생성 → JSON 저장 성공 → generated.
HIT: JSON 구조/digest/binding/만료 확인 → 저장된 Profile → repository. Snapshot/Classifier 재산정 없음.
source는 Prototype 진단 정보이며 Runtime State가 아닙니다.

## 7. 저장 위치

기본 data/static_capability_profiles.json. 원본 Snapshot은 루트 google_workspace_tools.json.
기본 저장소와 기존 record는 변경하지 않았습니다. 새 내부 Classifier로 생성한 record는 내부 fingerprint를 갖습니다.
격리 실행이 생성한 저장소 사본은 test_artifacts/generated_profiles.json에 있습니다.

## 8. 실행 / Tool 하나 요청

README.md에 실제 PowerShell 명령이 있습니다.
새 --repository 경로로 실행하면 같은 Tool에 대해 generated → repository를 확인할 수 있습니다.
외부 Core 경로는 서버 설정에 없습니다.

## 9. 실제 응답

request_id/status/profile/integrity/source 계약을 유지합니다.
profile.capability 8축은 각 원본 detail + state/source이며 profile.core_result는 원본 전체 dict입니다.
실제 생략 없는 예시는 test_artifacts/send_gmail_message.response.json에 있습니다.

## 10. 실행한 검증

- 46 tests passed, 13.437초.
- 격리 배포: app 안에 서버와 Metadata만 복사하고 외부 Reference import/파일 접근 차단.
- healthz/readyz, 3개 Tool MISS/HIT, 저장·재시작 모두 통과.
- 개발용 별도 Reference 비교: 123/123 전체 classification dict 동일.
- 복사한 33개 파일 manifest 일치, Reference 소스/config 변경 없음.

## 11. 독립성 결론

Runtime package의 Python 26개 파일 AST 검사에서 외부 profiler/arsf_paths import, sys.path 조작,
importlib.import_module 호출이 없습니다. Settings/CLI의 외부 Core 경로도 제거했습니다.
기본 unittest/verify_standalone/migrate는 Reference checkout 없이 동작합니다.
외부 Core를 사용하는 코드는 명시적으로 실행하는 개발용 scripts/compare_reference.py로만 분리했습니다.
backups는 과거 소스 보관용이며 실행/검색 검사 대상에서 제외합니다. docs의 Reference 경로 설명은 provenance입니다.
원본 ARSF-core는 수정·이동하지 않았습니다.

## 12. Prototype 제외 항목

실제 MCP tools/list, 실제 DB, AWS, Signature/Key Management, P2~P5, 전체 Version Registry,
Runtime Dynamic Capability/Risk/Evaluation/Decision/Enforcement.
Resolve와 Build가 결합된 현재 동작은 사용자가 명시한 1차 테스트 설계입니다.
