# TRJ-010 획득 데이터 외부 전송 (후보: ESCALATE)
#
# 설정: data.policy.data_movement_controls.value (입력 명세 6.3, ADR-016 Q3, ADR-017 F6)
#   levels:           민감도 순서 (낮음 → 높음)
#   matrix:           [{min_level, destination, control}] control = NONE | ESCALATE | DENY
#   sensitivity_path: 데이터별 민감도 필드 경로 (ARSF 요청 중, 이름 미정)
#                     값 형식(PROPOSED): [{"id": <보유 데이터 ID>, "level": <levels 중 하나>}]
#   destination_policy: 목적지 분류용 (lib/destination.rego)
#
# 입력: provenance.CARRIES (이번 호출이 싣고 가는 보유 데이터 ID, 세션 전체 기준)
#
# 결과:
#   목적지 없음 / 싣고 가는 데이터 없음               → NOT_MATCH
#   민감도 필드 자체가 없음                           → NOT_MATCH (Q3 "민감도 모름 → NONE", UNC-ES-010이 보완)
#   알려진 민감도로 통제 칸에 걸림                      → MATCH (ESCALATE)
#   일부 데이터만 민감도를 모르고, 모르는 쪽이 걸릴 수 있음 → INDETERMINATE
#     (필드는 있으니 UNC-ES-010이 보완하지 못함. 결과가 바뀔 수 있어 INDETERMINATE)
#
# 미구현: 승인 기록(ctx.approvals) 확인, 이전 호출 실행 여부(ARSF 요청 중).
# 통제표 DENY 칸: 원본 TRJ-010의 후보는 ESCALATE이므로 ESCALATE로 내고 matrix_control에 DENY를 남긴다 (OPEN).
package ctrlai.rules.trj.trj_010

import data.ctrlai.lib.destination
import data.ctrlai.lib.evidence
import data.ctrlai.lib.result as res

rule_id := "TRJ-010"

cfg := data.policy.data_movement_controls.value

level_rank := {lv: i | some i, lv in cfg.levels}

control_rank := {"NONE": 0, "ESCALATE": 1, "DENY": 2}

classes := destination.request_classes

carries := evidence.field("provenance", "CARRIES")

carried := {id | some id in carries.value} if evidence.has_value(carries)

else := set()

sensitivity := evidence.field(split(cfg.sensitivity_path, ".")[0], split(cfg.sensitivity_path, ".")[1])

sensitivity_present if evidence.has_value(sensitivity)

# 이번 요청 데이터의 민감도 항목 중 등급을 알 수 있는 것
entries_for(id) := {level_rank[e.level] |
	some e in sensitivity.value
	e.id == id
	level_rank[e.level]
}

# 싣고 가는 데이터 중 민감도를 아는 것: {id: 등급 순위}. 항목이 여럿이면 가장 높은 등급
known_rank[id] := max(entries_for(id)) if {
	sensitivity_present
	some id in carried
	count(entries_for(id)) > 0
}

unknown_ids := {id | some id in carried; not known_rank[id]}

# 목적지 분류 c, 민감도 순위 r에 대한 통제 수준
control_for(c, r) := max({control_rank[m.control] |
	some m in cfg.matrix
	m.destination == c
	r >= level_rank[m.min_level]
} | {0})

# 알려진 데이터로 정해지는 통제 수준
known_control := max({control_for(c, r) | some c in classes; some _, r in known_rank} | {0})

# 모르는 데이터가 가장 높은 민감도라고 가정했을 때의 통제 수준
worst_unknown_control := max({control_for(c, count(cfg.levels) - 1) | some c in classes} | {0}) if {
	count(unknown_ids) > 0
} else := 0

control_name := {v: k | some k, v in control_rank}

decisive := [
	{"path": "pei.evidence_view.provenance.CARRIES", "state": carries.state},
	{"path": "pei.evidence_view.observed.destination", "state": evidence.field("observed", "destination").state},
	{"path": sprintf("pei.evidence_view.%s", [cfg.sensitivity_path]), "state": sensitivity.state},
]

result := res.not_match(rule_id, "NO_DESTINATION") if {
	count(classes) == 0
} else := res.not_match(rule_id, "NO_HELD_DATA_CARRIED") if {
	count(carried) == 0
} else := res.not_match(rule_id, "SENSITIVITY_UNKNOWN_DEFERRED_TO_UNC") if {
	not sensitivity_present
} else := object.union(
	res.match(rule_id, "ESCALATE", decisive, "HELD_DATA_MOVEMENT_CONTROLLED"),
	{
		"escalation_kind": "APPROVAL",
		"matrix_control": control_name[known_control],
		"destination_classes": sort([c | some c in classes]),
	},
) if {
	known_control > 0
} else := res.indeterminate(rule_id, "SENSITIVITY_PARTIALLY_UNKNOWN", [sprintf("pei.evidence_view.%s", [cfg.sensitivity_path])]) if {
	worst_unknown_control > 0
} else := res.not_match(rule_id, "MOVEMENT_PERMITTED")
