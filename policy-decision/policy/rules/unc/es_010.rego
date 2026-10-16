# UNC-ES-010 고영향 행동의 핵심 Evidence 부족 (후보: ESCALATE, 정보·기준 보완 목적)
#
# 설정 (ADR-019):
#   high_impact_definition.value.any_of: [{dimension, includes | not_only}]
#     includes: 후보에 이 값이 있으면 고영향 / not_only: 후보에 이 값 이외가 있으면 고영향
#   required_evidence.value: [{id, when: {high_impact, destination, carries_held_data}, path, min_state}]
#     path는 evidence_view 경로 "<영역>.<필드>". 그 필드의 state가 min_state 미만이면 부족.
#     path가 "state.trajectory[].returned_sensitivity"면 보유 데이터 민감도 계산값의 state (lib/sensitivity.rego).
#     아는 등급이 하나도 없으면 NO_EVIDENCE, 범주 기본값뿐이면 ASSUMED (Evidence Contract v1.1 9절).
#   destination_policy: 목적지 분류용 (lib/destination.rego)
#
# 결과:
#   고영향 아님                         → NOT_MATCH
#   고영향 여부를 판단할 후보가 없음      → INDETERMINATE
#   적용되는 필수 근거가 하나라도 부족    → MATCH (ESCALATE, escalation_kind EVIDENCE)
#   적용 여부를 정할 입력(CARRIES)이 없음 → INDETERMINATE
package ctrlai.rules.unc.es_010

import data.ctrlai.lib.destination
import data.ctrlai.lib.evidence
import data.ctrlai.lib.result as res
import data.ctrlai.lib.sensitivity

rule_id := "UNC-ES-010"

definition := data.policy.high_impact_definition.value.any_of

requirements := data.policy.required_evidence.value

# 필수 근거 항목이 하나도 없으면 확인할 것이 없다.
not_applicable if count(requirements) == 0

# ---------- 고영향 판단 ----------

candidates(dim) := evidence.field("side_effect", dim)

dimension_hit(d) if evidence.candidate_hit(d)

dimension_unknown(d) if not evidence.candidate_known(d)

high_impact if {
	some d in definition
	dimension_hit(d)
}

# 걸린 차원은 없는데 확인하지 못한 차원이 있음 → 결과가 바뀔 수 있다
high_impact_unknown if {
	not high_impact
	some d in definition
	dimension_unknown(d)
}

# ---------- 필수 근거 적용 조건 ----------

carries := evidence.field("provenance", "CARRIES")

carries_known if evidence.has_value(carries)

carries_held_data if {
	carries_known
	count(carries.value) > 0
}

destination_condition(req) if {
	some c in destination.request_classes
	c in req.when.destination
}

carries_condition(req) if not req.when.carries_held_data

carries_condition(req) if carries_held_data

# 고영향은 이미 전제다 (when.high_impact는 현재 항상 true).
applies(req) if {
	destination_condition(req)
	carries_condition(req)
}

# CARRIES를 몰라서 적용 여부를 정할 수 없는 항목
undecidable(req) if {
	req.when.carries_held_data
	not carries_known
	destination_condition(req)
}

# ---------- 근거 충족 판단 ----------

state_rank := {
	"NO_EVIDENCE": 0, "BELOW_THRESHOLD": 0, "DEFERRED": 0,
	"INFERRED": 1, "ASSUMED": 1, "ASSERTED": 2,
	"OBSERVED": 3, "VERIFIED": 3, "CONFIGURED": 3,
}

path_state(path) := sensitivity.state if {
	path == sensitivity.path
} else := s if {
	parts := split(path, ".")
	count(parts) == 2
	s := evidence.field(parts[0], parts[1]).state
} else := "NO_EVIDENCE"

satisfied(req) if state_rank[path_state(req.path)] >= state_rank[req.min_state]

missing := sort([sprintf("pei.evidence_view.%s", [req.path]) |
	some req in requirements
	applies(req)
	not satisfied(req)
])

decisive := [{"path": sprintf("pei.evidence_view.side_effect.%s", [d.dimension]), "state": candidates(d.dimension).state} |
	some d in definition
	dimension_hit(d)
]

result := res.not_match(rule_id, "NOT_HIGH_IMPACT") if {
	not high_impact
	not high_impact_unknown
} else := res.indeterminate(rule_id, "HIGH_IMPACT_UNDETERMINED", sort([sprintf("pei.evidence_view.side_effect.%s", [d.dimension]) |
	some d in definition
	dimension_unknown(d)
])) if {
	high_impact_unknown
} else := object.union(
	res.match(rule_id, "ESCALATE", decisive, "REQUIRED_EVIDENCE_MISSING"),
	{"escalation_kind": "EVIDENCE", "missing_inputs": missing},
) if {
	count(missing) > 0
} else := res.indeterminate(rule_id, "REQUIREMENT_APPLICABILITY_UNKNOWN", ["pei.evidence_view.provenance.CARRIES"]) if {
	some req in requirements
	undecidable(req)
} else := res.not_match(rule_id, "REQUIRED_EVIDENCE_PRESENT") if {
	some req in requirements
	applies(req)
} else := res.not_match(rule_id, "NO_REQUIREMENT_APPLIES")
