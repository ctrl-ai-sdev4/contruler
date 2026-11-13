# 로컬 코드 통합 결과

작성일: 2026-11-11

## 반영한 내용

- 별도로 내려받은 `contruler-main\contruler`의 모듈 파일 130개를 현재 `contruler` 작업 폴더에 반영.
- Adapter·Execution Evaluation·Policy & Decision·Enforcement·Guard API·Admin Console의 main 변경 반영. Admin Console 실제 연결 시험은 미수행.
- 기존 Metadata Module과 Static Capability Server 1.4의 수정 코드는 유지.
- 이동한 Hermes 소스의 실행 확인 및 README·설정 안내의 이동 경로 수정.
- Adapter가 Hermes 공통 함수로 기업·직원·기기 ID를 읽어 Core에 전달하도록 연결.
- Core의 Capability 조회에 identity 추가, 응답 소유자 확인, 캐시 분리.
- Core의 중복 요청·세션 상태·연속성·결과 갱신과 PD의 이력·잠금·캐시를 소유자별로 구분.
- D1의 `policy_evaluation_input.identity`와 관련 계약 설명 추가.
- 로컬 Guard 실행 스크립트와 [설치·실행 안내](LOCAL_INTEGRATION.md) 작성.

Git 명령을 통한 병합·커밋·Push는 수행하지 않았다. 실제 RDS 변경, Migration 실행, AWS 배포도 수행하지 않았다. 파일 복사 방식이므로 Git 기록상 main 병합 완료 상태로 바뀌지는 않는다.

## 확인 결과

| 확인 항목 | 결과 |
| --- | --- |
| 이동한 Hermes `start-hermes-local.ps1 -CheckOnly` | CLI 의존성 import 정상, 실제 이동 경로와 PM Python 확인 |
| 현재 Hermes Config | 세 identity 필드 존재, Metadata 활성화, module_dir 실제 폴더 존재 |
| Adapter 주요 회귀 시험 | 150 통과, 90 건너뜀, 301 subtest 통과 |
| PD 입력·설정·EN 연결·식별값 시험 | 77 통과, 12 건너뜀 |
| Core Catalogue·Runtime·결과·연속성·계약·로더·식별값 시험 | 367 통과, 7 건너뜀, 2 실패. 아래 설명 참고 |
| 수정한 운영 Python 17개 / PowerShell 실행 스크립트 | 문법 확인 통과 |

Core 실패 중 결과 정산 시험 1개는 합성 Profile 서버 통신 시간 초과가 발생했으며, 해당 시험의 단독 재실행은 통과했다. 나머지 1개는 심볼릭 링크 생성 시 Windows 권한 오류 `WinError 1314`다.

Adapter의 재전송 횟수를 고정값으로 비교하는 기존 시험은 이 환경에서 실패했고, 수정하지 않은 main에서도 동일하게 실패하는 것을 확인했다. 전체 Adapter 시험이 모두 통과했다고 판단하지 않는다. 최초 전체 실행에서 옛 Hermes 경로 및 격리 시험의 Metadata import 문제도 확인했으며, 경로 지정과 실행 흐름 시험의 Metadata 대역 추가 후 위 주요 시험을 수행했다.

식별값 시험은 동일 session_id·call_id를 사용하는 두 직원의 분리, 중복 재전송, 다른 직원의 Catalogue 응답 거부, 한 직원의 결과 정산 후 다음 호출 진행, PD 이력·결과 캐시 분리를 확인한다. Catalogue와 정책 결과 일부는 합성 자료·대역이다. 실제 업무 MCP나 RDS에 요청을 보내지 않았다.

## 아직 완료되지 않은 부분

1. **현재 실제 Hermes 프로필에 Adapter 미설치.** 안내에 따라 플러그인 파일 설치 및 `plugins.entries.ctrlai_adapter.settings` 병합 필요.
2. **실제 OPA 실행 미검증.** 이 도구 실행 환경에서 공식 Windows 실행 파일 시작이 DLL 오류로 실패. 사용자 PowerShell에서 OPA 1.x 실행 확인 필요.
3. 실제 Hermes·MCP·Capability Docker·OPA·Core를 함께 켜는 최종 통합 시험 미수행.
4. `catalogue-1.1` 경로의 built-in 실행과 guard_control 경로의 ESCALATE·TRANSFORM 대화형 처리에는 기존 제한이 있음.
5. Runtime State·PD 이력의 DB 외부 저장은 별도 작업. 이번 변경은 로컬 사용자 구분 구현.

## 담당자 간 유지할 공통 계약

- 실행 요청: `context.identity = {company_id, user_id, device_id}`
- D1: `policy_evaluation_input.identity`에 같은 값 유지
- Capability 조회: 같은 세 값을 쿼리에 포함
- 상태·이력 저장: identity + session_id, 중복 요청은 call_id/evaluation_id까지 포함
- EN이 이력을 저장할 경우 연결된 평가 레코드의 identity 함께 보관
- `publisher_id`·`publisher_epoch`·Metadata `event_id`를 실행 사용자/세션 구분값으로 대체하지 않음
- Config 식별값을 인증된 사용자 권한으로 자동 취급하지 않음

## 복구 자료

main 반영 전 파일 백업:

`C:\Users\ehguq\Documents\Codex\2026-11-02\gus\work\main-integration-analysis\file-backup-20261110-234625`

파일 반영 명세:

`C:\Users\ehguq\Documents\Codex\2026-11-02\gus\work\main-integration-analysis\local-copy-manifest.json`

식별값 연결 수정 직전 파일은 같은 작업 폴더의 `identity-backup`에 보관했다. 이 백업은 실행 프로필·DB·Git 전체 백업을 의미하지 않는다.
