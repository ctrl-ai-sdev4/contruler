# 데이터

DB 설계(테이블·DDL·권한)는 Notion 12절. 지금은 같은 모양의 JSON 파일을 쓴다.

## 판정 기록 (`fixtures/decisions.json` = `audit.decisions` 한 행)

출처: EV의 ARSF 고정 시나리오를 캡처한 요청을 PD로 판정해 만든 시연용 41행 (`s-extra-*` 2개는 PD 테스트용 호출). 자세한 순서는 README "데이터".

| 칸 | 뜻 |
|---|---|
| `decision_id`, `decided_at`(UTC) | 판정 ID, 시각 |
| `session_id`, `trajectory_index`, `evaluation_id` | 세션, 세션 안 몇 번째 호출(0부터), 재시도 구분 |
| `tool_name`, `target_ids`, `target_count` | 도구, 대상, 대상 건수 |
| `destination_domains`, `destination_classes` | 목적지, 분류(INTERNAL·TRUSTED_EXTERNAL·EXTERNAL·UNKNOWN) |
| `carried_ids` | 이 호출이 실어 가는 데이터 ID |
| `held_level`, `held_unknown` | 아는 최고 등급(없으면 null), 모르는 결과 있음 |
| `decision`, `reason_code`, `rule_id`, `fail_closed` | 판정(ALLOW·DENY·ESCALATE·TRANSFORM), 대표 사유, 시스템 오류 차단 여부 |
| `policy_version` | `core-0.1.0+<enterprise_version>` |
| `rule_results`, `message` | 규칙별 원본, 승인 요청 문구(ESCALATE만) |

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
