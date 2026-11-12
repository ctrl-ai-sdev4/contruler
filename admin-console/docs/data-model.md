# 데이터

DB 설계(테이블·DDL·권한)는 Notion 12절. 지금은 같은 모양의 JSON 파일을 쓴다.

## ERD (1차 테이블 3개)

```mermaid
erDiagram
    enterprise_versions["policy.enterprise_versions"] {
        int version_no PK
        jsonb config "NOT NULL, 버전 이름 = config.policy.enterprise_version"
        text sha256 "NOT NULL"
        text core_version "NOT NULL"
        jsonb validation "NOT NULL, 검증 경고"
        text note
        text created_by "NOT NULL"
        timestamptz created_at "NOT NULL"
    }
    policy_applies["policy.policy_applies"] {
        bigint id PK
        int to_version FK "NOT NULL"
        timestamptz applied_at "NOT NULL"
        text applied_by "NOT NULL"
        text note "NOT NULL"
    }
    decisions["audit.decisions"] {
        text decision_id PK
        timestamptz decided_at "NOT NULL, UTC"
        text session_id "NOT NULL"
        int trajectory_index "0부터"
        text evaluation_id "재시도 구분"
        text tool_name "NOT NULL"
        text[] actions "확인된 행동"
        text[] action_candidates "도구가 할 수 있는 행동 (후보)"
        text[] target_ids
        int target_count
        text[] destination_domains
        text[] destination_classes
        text[] carried_ids
        text held_level "없으면 NULL"
        boolean held_unknown "NOT NULL"
        text decision "NOT NULL, ALLOW DENY ESCALATE TRANSFORM"
        text reason_code
        text rule_id
        boolean fail_closed "NOT NULL"
        text policy_version "NOT NULL, core-0.1.0+ent-3"
        jsonb rule_results "NOT NULL"
        jsonb message "ESCALATE만"
    }
    enterprise_versions ||--o{ policy_applies : "to_version (FK)"
    enterprise_versions ||..o{ decisions : "policy_version 뒤쪽 이름 (논리 연결)"
```

- 실선 = FK. 점선 = FK 없음: `policy_version`의 `+` 뒤 이름을 `config.policy.enterprise_version`과 맞춰 잇는다.
- 세션은 테이블이 없다. `decisions.session_id`로 묶고 `trajectory_index` 순으로 정렬해 계산한다.
- 쓰는 쪽: `audit.decisions` = PD INSERT만, Console SELECT만. 정책 두 테이블 = Console SELECT·INSERT, PD SELECT. 어느 테이블도 UPDATE·DELETE 하지 않는다.
- 인덱스: `decisions (decided_at DESC)`, `decisions (session_id, trajectory_index)`, `policy_applies (applied_at DESC)`.

## 판정 기록 (`fixtures/decisions.json` = `audit.decisions` 한 행)

출처: EV의 ARSF 고정 시나리오를 캡처한 요청을 PD로 판정해 만든 시연용 74행·세션 26개 (`s-extra-*` 2개는 PD 테스트용 호출). 여러 날 목데이터는 `$CONSOLE_DATA_DIR/decisions.jsonl` (README "데이터"). 자세한 순서는 README "데이터".

| 칸 | 뜻 |
|---|---|
| `decision_id`, `decided_at`(UTC) | 판정 ID, 시각 |
| `session_id`, `trajectory_index`, `evaluation_id` | 세션, 세션 안 몇 번째 호출(0부터), 재시도 구분 |
| `tool_name`, `target_ids`, `target_count` | 도구, 대상, 대상 건수 |
| `actions`, `action_candidates` | 확인된 행동(ARSF 행동 범주: READ·UPDATE·DELETE 등), 확인 못 했을 때 도구가 할 수 있는 행동 후보. 판정 목록 행동 줄 · Overview 행동 도넛 |
| `destination_domains`, `destination_classes` | 목적지, 분류(INTERNAL·TRUSTED_EXTERNAL·EXTERNAL·UNKNOWN) |
| `carried_ids` | 이 호출이 실어 가는 데이터 ID |
| `held_level`, `held_unknown` | 아는 최고 등급(없으면 null), 모르는 결과 있음 |
| `decision`, `reason_code`, `rule_id`, `fail_closed` | 판정(ALLOW·DENY·ESCALATE·TRANSFORM), 대표 사유, 시스템 오류 차단 여부 |
| `policy_version` | `core-0.1.0+<enterprise_version>` |
| `rule_results`, `message` | 규칙별 원본, 승인 요청 문구(ESCALATE만) |

`rule_results`에서 Console이 읽는 칸: 규칙별 `status`·`reason_code`(NOT_MATCH 사유 포함, 허용 이유 풀이), `missing_inputs`(주로 빠진 입력), `decisive_inputs[].state`(판단 근거 상태), AUTH-HB-020의 `forbidden_candidates`(금지 행동일 수 있음).

등급 순서는 Core 설정을 따른다: PUBLIC < INTERNAL < CONFIDENTIAL < SENSITIVE < RESTRICTED < CRITICAL. "기밀 이상" = CONFIDENTIAL 이상.

## 정책 버전 (`policy_versions.json`)

```json
{"version_no": 3, "config": {"policy": {"enterprise_version": "ent-3", "...": {}}},
 "sha256": "sha256:…", "core_version": "core-0.1.0",
 "validation": {"warnings": [], "changes": ["policy.destination_policy"]},
 "note": "거래처 추가", "created_by": "admin@…", "created_at": "2026-11-04T04:21:00+00:00"}
```

- 버전 이름 = `config.policy.enterprise_version`. 올린 초안은 `ent-N`, 시드는 PD 파일 이름 그대로(`sample-0.1.0`, `demo-1`).
- 고치거나 지우지 않는다.

## 적용 기록 (`policy_applies.json`)

```json
{"id": 2, "to_version": 2, "applied_at": "…", "applied_by": "admin@…", "note": "…"}
```

- 적용 중 = 가장 최근 기록. 되돌리기도 새 기록. 이전 버전은 바로 앞 기록의 `to_version`.
- 1차는 화면에서 적용하지 않는다 (2차).

## DB로 옮길 때

`store.py`의 `_rows()`(판정)와 `_read()`·`_write()`(정책)만 SQL로 바꾼다. 인덱스는 `(decided_at DESC)`, `(session_id, trajectory_index)`.

`audit.decisions` DDL에는 PD 감사 행(`audit/record.py` `build_row`)의 칸이 모두 있어야 한다. 특히 `actions`·`action_candidates`(text[])가 빠지면 행동 줄과 행동 도넛이 비어 보인다.
