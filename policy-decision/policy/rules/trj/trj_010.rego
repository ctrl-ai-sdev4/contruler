# TRJ-010 획득 데이터 외부 전송 (후보: ESCALATE)
#
# 설정: data.policy.data_movement_controls.value (입력 명세 6.3, ADR-016 Q3, ADR-017 F6)
#   levels:           민감도 순서 (낮음 → 높음)
#   matrix:           [{min_level, destination, control}] control = NONE | ESCALATE | DENY
#   destination_policy: 목적지 분류용 (lib/destination.rego)
#
# 입력:
#   싣고 가는 보유 데이터: lib/flow.rego
#     provenance.CARRIES (ID 일치, OBSERVED), provenance.recurrences (값 재등장, CTRLAI-128),
#     또는 edge.classes 흐름 분류 (INFERRED, inferred_flow_edge_classes)
#   보유 데이터 민감도: lib/sensitivity.rego (state.trajectory[].returned_sensitivity의 최고 등급, Evidence Contract v1.1 4.4)
#
# 결과:
#   목적지 없음 / 싣고 가는 데이터가 없다고 확인됨            → NOT_MATCH
#   (carry_basis: OBSERVED = CARRIES, RECURRENCE = 값 재등장, INFERRED = 흐름 분류. 후보는 모두 ESCALATE)
#   싣고 가는지 모름(CARRIES 미관측·흐름 분류 없음)이고,
#   최악의 경우 통제 칸에 걸릴 수 있음                       → INDETERMINATE (CARRY_UNKNOWN)
#   민감도를 아는 이전 결과가 하나도 없고, 걸릴 수 있음        → INDETERMINATE (SENSITIVITY_UNKNOWN)
#     모름을 NOT_MATCH로 내지 않는다. UNC-ES-010 선정 여부에 기대지 않는다
#     (기존 SENSITIVITY_UNKNOWN_DEFERRED_TO_UNC의 숨은 보완 의존 제거, 일정 초안 10/24 항목).
#     UNC-ES-010이 같은 요청을 함께 잡으면 Resolver가 ESCALATE로 합친다.
#   알려진 최고 등급으로 통제 칸에 걸림                      → MATCH (ESCALATE)
#   일부 호출 결과의 민감도를 모르고, 모르는 쪽이 걸릴 수 있음  → INDETERMINATE
#   모르는 값이 있어도 최악의 경우조차 통제 칸에 안 걸림       → NOT_MATCH (MOVEMENT_PERMITTED)
#
#   통제표 DENY 칸에 걸림 + 확정 근거                       → MATCH (DENY)
#     확정 근거 = ID 일치로 싣고 감(carry_basis OBSERVED) + OBSERVED 등급만으로도 DENY 칸에 걸림 (ADR-056).
#     재등장·흐름 추정·범주 기본값(ASSUMED)으로만 걸리면 ESCALATE (계약 9절). matrix_control에는 DENY가 남는다.
#     한계: 등급은 실어 가는 데이터가 아니라 세션 최고 등급이다. 기밀 메일 A를 읽고 공개 메일 B를 외부로 전달해도 DENY.
#
# 미구현: 승인 기록(ctx.approvals) 확인.
package ctrlai.rules.trj.trj_010

import data.ctrlai.lib.destination
import data.ctrlai.lib.evidence
import data.ctrlai.lib.flow
import data.ctrlai.lib.history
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
	sensitivity.unknown_present
} else := 0

# 이 목적지에서 최악의 경우(최고 민감도 보유 데이터를 싣고 감) 걸릴 수 있는 통제 수준.
# 싣는지/민감도를 모르는 상태가 결과를 바꿀 수 있는지 판단하는 기준 (모름 = INDETERMINATE는
# 결과를 바꿀 수 있을 때만, Rule 메타데이터 공통 규칙).
worst_case_control := max({control_for(c, count(cfg.levels) - 1) | some c in classes} | {0})

control_name := {v: k | some k, v in control_rank}

# DENY 칸을 확정 근거만으로 채우는가 (ADR-056)
deny_supported if {
	flow.basis == "OBSERVED"
	max({control_for(c, sensitivity.observed_max_rank) | some c in classes} | {0}) == control_rank.DENY
}

candidate := "DENY" if deny_supported

else := "ESCALATE"

decisive := [
	flow.decisive,
	{"path": "pei.evidence_view.observed.destination", "state": evidence.field("observed", "destination").state},
	{"path": sensitivity.input_path, "state": sensitivity.state},
]

result := res.not_match(rule_id, "NO_DESTINATION") if {
	count(classes) == 0
} else := res.not_match(rule_id, "NO_HELD_DATA_CARRIED") if {
	# 싣고 가지 않는다고 "확인"된 경우만 (CARRIES를 읽었거나 흐름 분류로 판단 가능)
	not flow.carries_held_data
	flow.known
} else := res.indeterminate(rule_id, "CARRY_UNKNOWN", ["pei.evidence_view.provenance.CARRIES"]) if {
	# 싣는지 모름 + 최악의 경우 통제 칸에 걸릴 수 있음 → 모름을 없음으로 내지 않는다
	not flow.carries_held_data
	worst_case_control > 0
} else := res.not_match(rule_id, "MOVEMENT_PERMITTED") if {
	not flow.carries_held_data
} else := res.indeterminate(rule_id, "SENSITIVITY_UNKNOWN", [sensitivity.input_path]) if {
	# 민감도 전부 모름 + 걸릴 수 있음 → UNC-ES-010 선정 여부에 기대지 않고 직접 알린다
	not sensitivity.known
	worst_case_control > 0
} else := res.not_match(rule_id, "MOVEMENT_PERMITTED") if {
	not sensitivity.known
} else := object.union(
	res.match(rule_id, candidate, decisive, "HELD_DATA_MOVEMENT_CONTROLLED"),
	{
		"matrix_control": control_name[known_control],
		"destination_classes": sort([c | some c in classes]),
		"held_level": sensitivity.max_level,
		"sensitivity_state": sensitivity.state,
		"carry_basis": flow.basis,
		"inferred_flow_classes": flow.inferred_hits,
		"recurrences": flow.recurrence_summary,
	},
) if {
	known_control > 0
} else := object.union(
	res.indeterminate(rule_id, "SENSITIVITY_PARTIALLY_UNKNOWN", [sensitivity.input_path]),
	{"held_level": sensitivity.max_level, "unknown_calls": sensitivity.unknown_calls, "trajectory_truncated": history.truncated},
) if {
	worst_unknown_control > 0
} else := res.not_match(rule_id, "MOVEMENT_PERMITTED")
