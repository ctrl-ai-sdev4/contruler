# 백엔드

> 2026-11-11: PostgreSQL mode, `GET /runtime`, `POST /policy/apply` 추가. DB 모드의 세션 URL은 회사·직원·기기·세션을 함께 식별하는 `session_ref`를 사용한다. 상세 설정·실행·정책 고정 계약은 [POSTGRES.md](POSTGRES.md) 참고.

## 주소

| 주소 | 조건 | 비고 |
|---|---|---|
| `GET /login` · `POST /login` · `POST /logout` | `next` | 로그인 뒤 돌아갈 주소 |
| `GET /` | `range` | Overview |
| `GET /decisions` | `range`, `decision`(기본 `stopped`), `fail_closed`, `has_unknown`, `rule_id`, `reason_code`, `tool_name`, `session_id`, `cursor`, `selected` | 체크박스 값은 `1`만 조건 |
| `GET /decisions.csv` | 목록과 같은 조건 | 최대 1만 행, ×N 묶지 않음 |
| `GET /decisions/{id}` | | 목록 + 그 판정 선택으로 이동 |
| `GET /sessions` | `range`, `flag`(`needs_review`·`all`), `q`(앞부분), `cursor`, `selected` | |
| `GET /sessions/{id}.json` | | 세션 상세 그대로 |
| `GET /policy` | `v`(버전), `all=1`(설정 전체) | |
| `POST /policy/versions` | 파일, 메모, `csrf` | 초안 올리기 |

`range` = `today`(KST 0시부터) · `24h` · `7d` · `30d`. 잘못된 값은 400 화면, 없는 ID는 404 화면.

## store 함수

| 함수 | 화면 |
|---|---|
| `overview(range)` | Overview |
| `list_decisions(...)`, `decision_trend(...)`, `get_decision(id)` | Decisions |
| `list_sessions(...)`, `get_session(id)` | Sessions |
| `policy_state()`, `list_versions()`, `version_settings(v)`, `policy_history()`, `create_version(raw, note, by)` | Policy (+ Overview 상단 상태) |

## 계산 정의

| 이름 | 정의 |
|---|---|
| 멈춘 호출 | 차단(DENY) + 승인 요청(ESCALATE). 변환은 줄여서 실행되므로 뺀다 (`store.STOPPED`) |
| 대표 사유 | 판정 기록의 `rule_id`·`reason_code`. PD가 일치한 규칙을 AUTH → INV → TRJ → UNC · 규칙 ID 순으로 정렬한 첫 번째. 혼자 결정한 규칙이라는 뜻이 아님 |
| '모름' 때문에 멈춘 판정 | 대표 사유 규칙이 INDETERMINATE인 ESCALATE |
| 기밀 정보가 포함된 채 외부로 나가려 한 요청 | 허용 + 회사 밖 목적지 + 그 시점 가진 등급이 기밀(CONFIDENTIAL) 이상 (`review.held_sensitive_out`). 그중 `carried_ids`가 있는 것을 "실린 자료 확인"으로 따로 센다 |
| 세션 확인 필요 | 허용이 아닌 판정(변환 포함)이 있거나, 기밀 정보가 포함된 채 외부로 나가려 한 허용 요청이 있는 세션. 기밀이 사내로만 간 세션은 확인 필요가 아니고 "기밀 사내 이동" 참고 표시 |
| 가진 데이터 등급 | 그 호출 전까지 세션이 읽은 결과 중 아는 최고 등급. 모르는 결과가 섞이면 "(일부 미확인)" |
| 행동 | 확인된 `actions`, 없으면 도구가 할 수 있는 `action_candidates`(후보, 무엇을 했는지 기록 없음) |
| 금지 행동일 수 있음 | 확인된 행동 없음 + 후보 중 회사 정책이 금지한 행동이 있음 (PD AUTH-HB-020 `forbidden_candidates`). 행동 종류를 Console에 고정하지 않는다 |
| 허용 이유 | 목적지 있는 허용 판정에서 데이터 이동 규칙(AUTH-HB-050 · TRJ-010 · TRJ-080 · TRJ-030)의 NOT_MATCH 사유를 풀이. 풀이 없는 새 사유는 "(번역 없음) 규칙 코드" |
| 판단 보류가 많은 규칙 | 판단 보류 5건 이상이면서 그 규칙을 검사한 판정의 5% 이상 (Overview · Reports · 규칙 상태 공통) |
| 규칙 상태 | 급증(`spike`, 최근 24시간 일치가 앞 6일 평균의 2배 이상이고 10건 이상 늘었거나 새로 나타남) · 판단 보류 많음(`indet`) · 동작 안 함(`off`, 정책에 그 규칙이 쓰는 설정이 없음) · 일치 없음(`none`, 모두 통과 또는 대상 호출 없음) · 정상(`quiet`) |
| 주로 빠진 입력 | 판단 보류 판정에서 규칙이 확인하지 못한 입력 이름, 판정당 1번 |
| 정책 버전 불일치 | 판정의 `policy_version` ≠ 적용 중 버전 |
| 차단 7일 평균 | 오늘 이전 7일의 차단 수 ÷ 기록이 있는 날 수(최대 7) |
| ×N | 받은 페이지 안에서 같은 세션·도구·사유가 연속이면 한 줄 |
| 출처 호출 | 실어 간 ID마다, 같은 세션 앞 호출 중 그 ID를 대상으로 가진 **가장 이른** 호출 |
| 재시도 중복 | 같은 (session_id, evaluation_id)는 최신 행만 |

## 정책 초안

1. 파일(256KB 이하) → PD `adapter.config.load` (중복 키·NaN 거부)
2. 이름을 `ent-N`으로 붙임 → PD `inspect_policy` (JSON Schema + Core 결합 규칙)
3. 통과하면 `policy_versions.json`에 추가. 실패하면 아무것도 쓰지 않고 PD 메시지를 보여준다
4. 적용 중 = `policy_applies.json`의 가장 최근 기록

검사 규칙은 Console에 복사하지 않고 PD 코드를 그대로 부른다 (`console/policy_check.py`).

## 테스트

`python -m pytest`. 기능마다 테스트를 먼저 쓴다.
- `tests/factory.py`: 판정 행·정책 버전 만들기
- `tests/conftest.py`: `rows`(store가 읽는 행 바꾸기), `policy`(임시 폴더의 정책 파일)
- `test_app.py`: 화면·주소 / 나머지: store 계산
