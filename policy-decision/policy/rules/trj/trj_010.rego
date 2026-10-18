# TRJ-010 획득 데이터 외부 전송 (후보: ESCALATE)
#
# 설정: data.policy.data_movement_controls.value (입력 명세 6.3, ADR-016 Q3, ADR-017 F6)
#   levels:           민감도 순서 (낮음 → 높음)
#   matrix:           [{min_level, destination, control}] control = NONE | ESCALATE | DENY
#   destination_policy: 목적지 분류용 (lib/destination.rego)
#
# 입력:
#   싣고 가는 보유 데이터: lib/flow.rego
#     provenance.CARRIES (ID 일치, OBSERVED) 또는 edge.classes 흐름 분류 (INFERRED, inferred_flow_edge_classes)
#   보유 데이터 민감도: lib/sensitivity.rego (state.trajectory[].returned_sensitivity의 최고 등급, Evidence Contract v1.1 4.4)
#
# 결과:
#   목적지 없음 / 싣고 가는 데이터 없음                     → NOT_MATCH
#   (carry_basis: OBSERVED = CARRIES, INFERRED = 흐름 분류. 후보는 둘 다 ESCALATE)
#   민감도를 아는 이전 결과가 하나도 없음                    → NOT_MATCH (Q3 "민감도 모름 → NONE", UNC-ES-010이 보완)
#   알려진 최고 등급으로 통제 칸에 걸림                      → MATCH (ESCALATE)
#   일부 호출 결과의 민감도를 모르고, 모르는 쪽이 걸릴 수 있음  → INDETERMINATE
#     (아는 등급이 있으면 UNC-ES-010은 근거가 있다고 보므로 보완하지 못함)
#
# 미구현: 승인 기록(ctx.approvals) 확인.
# 통제표 DENY 칸: 원본 TRJ-010의 후보는 ESCALATE이므로 ESCALATE로 내고 matrix_control에 DENY를 남긴다 (OPEN).
#   DENY 칸을 후보로 쓰게 되면 sensitivity_state가 ASSUMED인 등급은 DENY 근거로 쓰지 않는다 (계약 9절).
package ctrlai.rules.trj.trj_010

import data.ctrlai.lib.destination
import data.ctrlai.lib.evidence
import data.ctrlai.lib.flow
import data.ctrlai.lib.result as res
import data.ctrlai.lib.sensitivity

rule_id := "TRJ-010"

cfg := data.policy.data_movement_controls.value

level_rank := {lv: i | some i, lv in cfg.levels}

control_rank := {"NONE": 0, "ESCALATE": 1, "DENY": 2}

classes := destination.request_classes

# 목적지 분류 c, 민감도 순위 r에 대한 통제 수준
control_for(c, r) := max({control_rank[m.control] |
	some m in cfg.matrix
	m.destination == c
	r >= level_rank[m.min_level]
} | {0})

# 알려진 최고 등급으로 정해지는 통제 수준
known_control := max({control_for(c, sensitivity.max_rank) | some c in classes} | {0}) if sensitivity.known

else := 0

# 모르는 결과가 가장 높은 민감도라고 가정했을 때의 통제 수준
worst_unknown_control := max({control_for(c, count(cfg.levels) - 1) | some c in classes} | {0}) if {
	count(sensitivity.unknown_calls) > 0
} else := 0

control_name := {v: k | some k, v in control_rank}

decisive := [
	flow.decisive,
	{"path": "pei.evidence_view.observed.destination", "state": evidence.field("observed", "destination").state},
	{"path": sensitivity.input_path, "state": sensitivity.state},
]

result := res.not_match(rule_id, "NO_DESTINATION") if {
	count(classes) == 0
} else := res.not_match(rule_id, "NO_HELD_DATA_CARRIED") if {
	not flow.carries_held_data
} else := res.not_match(rule_id, "SENSITIVITY_UNKNOWN_DEFERRED_TO_UNC") if {
	not sensitivity.known
} else := object.union(
	res.match(rule_id, "ESCALATE", decisive, "HELD_DATA_MOVEMENT_CONTROLLED"),
	{
		"escalation_kind": "APPROVAL",
		"matrix_control": control_name[known_control],
		"destination_classes": sort([c | some c in classes]),
		"held_level": sensitivity.max_level,
		"sensitivity_state": sensitivity.state,
		"carry_basis": flow.basis,
		"inferred_flow_classes": flow.inferred_hits,
	},
) if {
	known_control > 0
} else := object.union(
	res.indeterminate(rule_id, "SENSITIVITY_PARTIALLY_UNKNOWN", [sensitivity.input_path]),
	{"held_level": sensitivity.max_level, "unknown_calls": sensitivity.unknown_calls},
) if {
	worst_unknown_control > 0
} else := res.not_match(rule_id, "MOVEMENT_PERMITTED")
