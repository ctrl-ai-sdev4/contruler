# 실제 검증 결과 — 독립 Static Capability Server

실행일: 2026-10-16 (Asia/Seoul).

- 기본/회귀 테스트: **46 passed**, 13.437초.
- 격리 HTTP 검증: **통과**, Runtime Python 26개 파일 AST 검사 통과.
- 외부 Core 접근 시도: **0** (감사 hook으로 import/파일 접근 차단).
- 원본 Core 비교: **123/123 Tool의 전체 classification dict 동일**.
- 복사한 원본/설정 33개 manifest 해시: **일치**.
- Reference Core 소스/설정: 비교 전후 해시 동일.
- 원본 Metadata Snapshot: 해시 동일.

## 실제 격리 배포 검증

서버 package와 Metadata만 있는 임시 app 폴더로 실행했습니다. 인접 Reference checkout은 없습니다.
PYTHONPATH와 user site를 사용하지 않았고 외부 profiler/arsf_paths import 및 ARSF-core 파일 접근을 차단했습니다.

1. Repository가 없는 상태로 서버 시작.
2. healthz=UP / readyz=READY.
3. 준비 검사에서 Profile JSON 미생성.
4. send_gmail_message / search_gmail_messages / create_calendar의 MISS → 전체 123개 산정 → 저장 → 반환.
5. 8축의 모든 원본 detail/Evidence 보존 및 envelope digest 확인.
6. 같은 Tool 재요청 → HIT, 동일 Profile 반환.
7. 없는 Tool → 404 PROFILE_NOT_FOUND.
8. 서버 종료 후 Metadata 없는 상태로 새 프로세스 재시작.
9. 저장된 Profile은 반환, 없는 Profile 생성 시 METADATA_NOT_FOUND 반환.
10. 외부 Reference 접근을 시도한 로그 없음.

## Error 회귀

Metadata 미존재/파싱/읽기/구조 오류를 구분합니다. 손상된 Repository, 계산 실패, 미지원 Schema,
잘못된 Identity, schema hash 불일치, 만료 Profile도 정상 Profile 또는 SAFE로 대체하지 않습니다.
저장 실패 시 이전 파일 보존과 재시도, 동시 동일 Tool 1회 산정 및 서로 다른 Tool 저장 유실 없음도 통과했습니다.
권한/계산 예외는 mock으로, JSON/파일/프로세스 상태는 실제로 재현했습니다.

## 원본과의 의미 동일성

기본 테스트는 tests/fixtures/reference_profiles.json의 3개 기준 결과를 사용하며 외부 Core를 import하지 않습니다.
추가 개발 비교 명령에서만 별도 프로세스로 원본 Core의 전체 Corpus classify_tools()를 실행했습니다.
내부 Classifier와 123개 전체 결과가 일치했고, 대상 33개 원본 파일의 provenance/변경을 확인했습니다.
산정 알고리즘, Bel/Pl/ignorance, Evidence sources, threshold/deferral/resolution이 유지되었습니다.

## 증거

- test_artifacts/unittest_results.txt
- test_artifacts/independence_report.json
- test_artifacts/equivalence_report.json
- test_artifacts/reference_comparison_report.json
- test_artifacts/generated_profiles.json
- test_artifacts/send_gmail_message.response.json 및 나머지 두 Tool 응답
- test_artifacts/server-first-run.log / server-restarted.log
- capability_server/static_classifier/SOURCE_MANIFEST.json

기본 data/static_capability_profiles.json은 이번 수정에서 보존했습니다. 검증 서버 프로세스는 종료했습니다.
이전 코드는 backups/before-standalone-20261016-225737.zip에 보관했습니다. backups는 실행/테스트 대상이 아닙니다.

## 재현 명령

```powershell
Set-Location 'C:\Users\ehguq\OneDrive\Desktop\Static Capability Server'
python -B -m unittest discover -s tests -v
python -B scripts\verify_standalone.py
```

선택적인 개발용 원본 비교만 외부 Reference를 사용합니다.

```powershell
python -B scripts\compare_reference.py --reference-core 'C:\Users\ehguq\OneDrive\Desktop\ARSF-core'
```

실제 DB/MCP 연결, Profile Signature/키, 운영 배포, 전체 Version Management 또는 ARSF Runtime 평가를 검증한 것은 아닙니다.
