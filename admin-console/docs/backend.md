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
| '모름' 때문에 멈춘 판정 | 대표 규칙이 INDETERMINATE인 ESCALATE |
| 기밀을 가진 채 보낸 호출 | 허용 + 목적지 있음 + 그 시점 가진 등급이 기밀(CONFIDENTIAL) 이상. 그중 `carried_ids`가 있는 것을 "근거 있음"으로 따로 센다 |
| 세션 확인 필요 | 허용이 아닌 판정(변환 포함)이 있거나, 기밀을 가진 채 보낸 호출이 있는 세션 |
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
