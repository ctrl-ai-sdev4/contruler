# 백엔드

## 주소

| 주소 | 조건 | 비고 |
|---|---|---|
| `GET /login` · `POST /login` · `POST /logout` | `next` | 로그인 뒤 돌아갈 주소 |
| `GET /` | `range` | Overview |
| `GET /decisions` | `range`, `decision`(기본 `stopped`), `fail_closed`, `has_unknown`, `rule_id`, `reason_code`, `tool_name`, `session_id`, `q`, `dest_class`, `held`, `check`, `domain`, `dest_top`, `policy_version`, `n`, `selected` | 아래 "판정 목록 조건" |
| `GET /decisions/flow` | `range` | 데이터 흐름 (가진 데이터 등급 × 목적지 분류) |
| `GET /decisions.csv` | 목록과 같은 조건 | 최대 1만 행, ×N 묶지 않음 |
| `GET /decisions/{id}` | | 목록 + 그 판정 선택으로 이동 |
| `GET /sessions` | `range`, `flag`(`needs_review`·`all`), `q`, `n`, `selected`, `focus` | `focus` = 판정에서 넘어올 때 강조할 판정 ID |
| `GET /sessions/{id}` | | 목록 + 그 세션 선택으로 이동 |
| `GET /sessions/{id}.json` | | 세션 상세 그대로 |
| `GET /reports` | `range`(`7d`·`30d`), `type`(`report`·`audit`), `end` | 운영 보고서 · 감사 근거. PDF는 브라우저 인쇄 |
| `GET /reports/audit.zip` | `range`, `end` | 감사 근거 원본 묶음 |
| `GET /policy` | `v`(버전), `all=1`(설정 전체) | 기본은 바뀐 설정만 |
| `GET /policy/rules` | `range`(`7d`·`30d`), `f`(상태) | 규칙 상태. `f` = `spike`·`indet`·`off`·`none`·`quiet` |
| `POST /policy/versions` | 파일, 메모, `csrf` | 초안 올리기 |
| `GET /users` | `tab`(`accounts`·`log`) | 계정 · 관리 작업 기록 |

`range` = `today`(KST 0시부터) · `24h` · `7d` · `30d`. 주소에 있으면 로그인 세션에 기억하고, 없으면 기억한 값을 쓴다(그 화면에 없는 기간이면 기본값). 잘못된 값은 400 화면, 없는 ID는 404 화면.

### 판정 목록 조건

| 조건 | 값 |
|---|---|
| `decision` | `stopped`(차단+승인 요청) · `ALLOW` · `DENY` · `ESCALATE` · `TRANSFORM` · 빈 값(전체) |
| `fail_closed`, `has_unknown` | `1`만 조건 (체크박스) |
| `rule_id` | 대표 사유 규칙 (판정 기록의 `rule_id`) |
| `check` | `규칙:상태`, 쉼표로 여럿이면 하나라도. 대표 사유가 아니라 함께 검사한 규칙 결과 전체에서 찾는다 |
| `held` | 그 호출 때 가진 등급 묶음: `sensitive`(기밀 이상) · `unknown`(기밀 미만인데 모르는 결과 섞임) · `normal`(기밀 미만) · `none`(가진 데이터 없음) |
| `dest_class` | 목적지 분류 하나 (`INTERNAL`·`TRUSTED_EXTERNAL`·`EXTERNAL`·`UNKNOWN`) |
| `dest_top` | 가장 바깥 목적지 기준: 분류 하나 · `outside`(등록 안 된 외부) · `beyond`(회사 밖) · `any`(목적지 있음) |
| `q`, `domain` | 세션 ID·목적지·대상 ID 검색, 목적지 도메인 |
| `n` | 앞에서부터 몇 개 ('더 보기'가 늘림, 최대 1,000) |

## store 함수

| 함수 | 화면 |
|---|---|
| `overview(range)` | Overview |
| `list_decisions(...)`, `get_decision(id)`, `patterns(id, range)`, `data_flow(range)` | Decisions (목록 · 상세 · 같은 패턴 · 데이터 흐름) |
| `list_sessions(...)`, `get_session(id)` | Sessions |
| `report(range)`, `audit_bundle(range, end)` | Reports |
| `policy_state()`, `list_versions()`, `version_settings(v, show_all)`, `policy_history()`, `create_version(raw, note, by)` | Policy (+ Overview 상단 상태) |
| `rule_health(range)` | Policy 규칙 상태 |

화면 문구 재료는 `console/explain.py`(판정 문장 · 이유 이름 · 행동 줄 · 허용 이유 · 설정 풀이), 이름표는 `console/labels.py`, 감사 기준은 `console/review.py`.

## 목적지 이름

| 이름 | 범위 |
|---|---|
| 사내 | `INTERNAL` |
| 등록된 외부 | `TRUSTED_EXTERNAL` = 정책 허용 목록에 있는 외부 도메인 |
| 등록 안 된 외부 | `EXTERNAL` + `UNKNOWN` (`dest_top=outside`) |
| 회사 밖 | 사내가 아닌 모든 곳 = 등록된 외부 + 등록 안 된 외부 (`dest_top=beyond`) |

목적지가 여러 곳이면 가장 바깥 하나로 센다: 사내 < 등록된 외부 < 분류 모름 < 외부.

## 계산 정의

| 이름 | 정의 |
|---|---|
| 멈춘 호출 | 차단(DENY) + 승인 요청(ESCALATE). 변환은 줄여서 실행되므로 뺀다 (`store.STOPPED`) |
| 대표 사유 | 판정 기록의 `rule_id`·`reason_code`. PD가 걸린 규칙을 AUTH → INV → TRJ → UNC · 규칙 ID 순으로 정렬한 첫 번째. 혼자 결정한 규칙이라는 뜻이 아님 |
| '모름' 때문에 멈춘 판정 | 대표 사유 규칙이 INDETERMINATE인 ESCALATE |
| 기밀을 가진 채 회사 밖으로 보내려 한 호출 | 허용 + 회사 밖 목적지 + 그 시점 가진 등급이 기밀(CONFIDENTIAL) 이상 (`review.held_sensitive_out`). 그중 `carried_ids`가 있는 것을 "실린 자료 확인"으로 따로 센다 |
| 세션 확인 필요 | 허용이 아닌 판정(변환 포함)이 있거나, 기밀을 가진 채 회사 밖으로 보내려 한 허용 호출이 있는 세션. 기밀이 사내로만 간 세션은 확인 필요가 아니고 "기밀 사내 이동" 참고 표시 |
| 가진 데이터 등급 | 그 호출 전까지 세션이 읽은 결과 중 아는 최고 등급. 모르는 결과가 섞이면 "(일부 미확인)" |
| 행동 | 확인된 `actions`, 없으면 도구가 할 수 있는 `action_candidates`(후보, 무엇을 했는지 기록 없음) |
| 금지 행동일 수 있음 | 확인된 행동 없음 + 후보 중 회사 정책이 금지한 행동이 있음 (PD AUTH-HB-020 `forbidden_candidates`). 행동 종류를 Console에 고정하지 않는다 |
| 허용 이유 | 목적지 있는 허용 판정에서 데이터 이동 규칙(AUTH-HB-050 · TRJ-010 · TRJ-080 · TRJ-030)의 NOT_MATCH 사유를 풀이. 풀이 없는 새 사유는 "(번역 없음) 규칙 코드" |
| 판단 불가가 많은 규칙 | 판단 불가 5건 이상이면서 그 규칙을 검사한 판정의 5% 이상 (Overview · Reports · 규칙 상태 공통) |
| 규칙 상태 | 급증(`spike`, 최근 24시간 걸림이 앞 6일 평균의 2배 이상이고 10건 이상 늘었거나 새로 나타남) · 판단 불가 많음(`indet`) · 동작 안 함(`off`, 정책에 그 규칙이 쓰는 설정이 없음) · 걸림 없음(`none`, 모두 통과 또는 대상 호출 없음) · 특이 신호 없음(`quiet`) |
| 주로 빠진 입력 | 판단 불가 판정에서 규칙이 확인하지 못한 입력 이름, 판정당 1번 |
| 정책 버전 불일치 | 판정의 `policy_version` ≠ 적용 중 버전 |
| ×N | 받은 페이지 안에서 같은 세션·도구·사유가 연속이면 한 줄 |
| 출처 호출 | 실어 간 ID마다, 같은 세션 앞 호출 중 그 ID를 대상으로 가진 **가장 이른** 호출. 목적지는 있는데 실어 간 ID 기록이 없는 호출은 "실은 자료 기록 없음" 줄 |
| 재시도 중복 | 같은 (session_id, evaluation_id)는 최신 행만 |

## 정책 초안

1. 파일(256KB 이하) → PD `adapter.config.load` (중복 키·NaN 거부)
2. 이름을 `ent-N`으로 붙임 → PD `inspect_policy` (JSON Schema + Core 결합 규칙)
3. 통과하면 `policy_versions.json`에 추가. 실패하면 아무것도 쓰지 않고 PD 메시지를 보여준다
4. 적용 중 = `policy_applies.json`의 가장 최근 기록

검사 규칙은 Console에 복사하지 않고 PD 코드를 그대로 부른다 (`console/policy_check.py`).

설정 값 풀이(`explain.setting_lines`)는 승인이 필요한 작업 · 외부 전송 경계 · 행동 허용·금지 · 도구 허용·금지만 있다. 나머지 설정은 원본만 보인다.

## 테스트

`python -m pytest`. 기능마다 테스트를 먼저 쓴다.
- `tests/factory.py`: 판정 행·정책 버전 만들기
- `tests/conftest.py`: `rows`(store가 읽는 행 바꾸기), `policy`(임시 폴더의 정책 파일)
- `test_app.py`: 화면·주소 / `test_wording.py`: 화면 문구 / 나머지: store 계산
