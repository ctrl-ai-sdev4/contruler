# TRJ-080 세션 첫 외부 전송 전환 (후보: ESCALATE, ADR-034 PROPOSED)
#
# 무엇을 보는가: 세션 상태의 전환. "이 세션은 지금까지 밖으로 아무것도 보내지 않았고(실행된 호출의 egress 합집합에
#   외부 없음), 통제 등급 데이터는 이미 읽었는데, 이 호출이 처음으로 외부 목적지를 연다."
# 무엇을 주장하지 않는가: 데이터가 흘렀다는 것. ID 연결(CARRIES)은 TRJ-010이 본다. 이 Rule은 ID 없이 내용만
#   옮기는 경로(S12)까지 포함해 "세션 성격이 내부에서 외부로 바뀌는 순간"만 1회 승인으로 올린다.
#   그래서 후보는 ESCALATE이고 DENY가 아니다.
#
# 설정: TRJ-010과 같음. data_movement_controls (levels, matrix) + destination_policy.
#   통제 여부는 TRJ-010의 통제표 계산(trj_010.known_control)을 그대로 쓴다. 같은 관측을 두 Rule이 다르게 읽지 않는다.
#
# 입력:
#   state.capability.actual_egress   EXECUTED 호출들이 관측된 egress의 합집합 (OBSERVED). EXTERNAL_CAPABLE·UNKNOWN이
#                                   하나라도 있으면 이미 열린 세션 → NOT_MATCH. 승인돼 실행된 뒤에는 저절로 꺼진다.
#   state.trajectory[].returned_sensitivity  보유 데이터 민감도 (lib/sensitivity.rego, 세션 최고 등급)
#   observed.destination             이번 호출 목적지 (lib/destination.rego 분류)
#
# 결과:
#   목적지 없음                                   → NOT_MATCH (NO_DESTINATION)
#   TRJ-010이 같은 호출에서 MATCH                 → NOT_MATCH (SUPERSEDED_BY_TRJ_010) 같은 관측 중복 집계 금지
#   세션 egress에 이미 외부가 있음                 → NOT_MATCH (EGRESS_ALREADY_OPEN)
#   이번 호출 egress가 INTERNAL_ONLY로 관측됨       → NOT_MATCH (CURRENT_EGRESS_INTERNAL) 세션 egress가 안 바뀜
#     observed.actual_egress를 목적지 분류에는 쓰지 않지만(공통 규칙 4), capability와 같은 어휘의 "전환" 신호로는 쓴다.
#   민감도를 아는 읽기 결과가 하나도 없음           → NOT_MATCH (SENSITIVITY_UNKNOWN_NOT_COUNTED)
#     모름을 INDETERMINATE로 올리면 검색만 한 세션의 모든 첫 외부 전송이 승인행이 된다 (OQ-19 과잉 통제).
#     이 Rule은 "아는 것"이 있을 때만 전환을 올린다. 검색 결과 `[]`의 해석은 OQ-23.
#   알려진 최고 등급이 이 목적지에서 통제 칸에 안 걸림 → NOT_MATCH (MOVEMENT_PERMITTED)
#   목적지 파라미터는 있는데 값을 못 읽음            → INDETERMINATE (DESTINATION_UNOBSERVED)
#   capability를 못 읽음                           → INDETERMINATE (CAPABILITY_UNKNOWN) 첫 전환인지 알 수 없음
#   그 밖                                          → MATCH (ESCALATE, FIRST_EXTERNAL_EGRESS_WITH_HELD_DATA)
#
# 미구현: 승인 기록(ctx.approvals). 승인 뒤 실행되면 capability가 바뀌어 다시 묻지 않으므로 지금은 없어도 세션당 1회다.
package ctrlai.rules.trj.trj_080

import data.ctrlai.lib.destination
import data.ctrlai.lib.evidence
import data.ctrlai.lib.result as res
import data.ctrlai.lib.sensitivity
import data.ctrlai.rules.trj.trj_010

rule_id := "TRJ-080"

capability := evidence.field("state", "capability")

egress_field := object.get(capability.value, "actual_egress", null) if evidence.has_value(capability)

capability_known if is_array(egress_field)

egress_so_far := {v | some v in egress_field} if capability_known

else := set()

open_values := {"EXTERNAL_CAPABLE", "UNKNOWN"}

already_open if {
	some v in egress_so_far
	v in open_values
}

dest := evidence.field("observed", "destination")

classes := destination.request_classes

# 이번 호출의 egress 관측 (capability에 합쳐질 바로 그 값). 목적지 분류로 쓰지 않는다 (공통 규칙 4).
# "전환"인지만 본다: ARSF가 이번 호출을 INTERNAL_ONLY로 관측했으면 세션 egress는 바뀌지 않는다.
current_egress := destination.egress

current_closed if {
	evidence.has_value(current_egress)
	every v in destination.egress_values {
		v == "INTERNAL_ONLY"
	}
}

superseded if trj_010.result.status == "MATCH"

decisive := [
	{"path": "pei.evidence_view.state.capability", "state": capability.state},
	{"path": sensitivity.input_path, "state": sensitivity.state},
	{"path": "pei.evidence_view.observed.destination", "state": dest.state},
]

result := res.not_match(rule_id, "NO_DESTINATION") if {
	count(classes) == 0
} else := res.not_match(rule_id, "SUPERSEDED_BY_TRJ_010") if {
	superseded
} else := res.not_match(rule_id, "EGRESS_ALREADY_OPEN") if {
	already_open
} else := res.not_match(rule_id, "CURRENT_EGRESS_INTERNAL") if {
	current_closed
} else := res.not_match(rule_id, "SENSITIVITY_UNKNOWN_NOT_COUNTED") if {
	not sensitivity.known
} else := res.not_match(rule_id, "MOVEMENT_PERMITTED") if {
	trj_010.known_control == 0
} else := res.indeterminate(rule_id, "DESTINATION_UNOBSERVED", ["pei.evidence_view.observed.destination"]) if {
	not evidence.has_value(dest)
} else := res.indeterminate(rule_id, "CAPABILITY_UNKNOWN", ["pei.evidence_view.state.capability"]) if {
	not capability_known
} else := object.union(
	res.match(rule_id, "ESCALATE", decisive, "FIRST_EXTERNAL_EGRESS_WITH_HELD_DATA"),
	{
		"escalation_kind": "APPROVAL",
		"held_level": sensitivity.max_level,
		"sensitivity_state": sensitivity.state,
		"destination_classes": sort([c | some c in classes]),
		"session_egress_so_far": sort([v | some v in egress_so_far]),
	},
)
