# AUTH-HB-040 처리 범위 제한 (후보: 절대 상한 DENY / 조정 가능 TRANSFORM)
#
# 설정: data.policy.limits.value.per_request  (입력 명세 6.3)
#   [{"actions": [행동 범주 또는 "*"], "max_targets": n, "kind": "ABSOLUTE" | "ADJUSTABLE",
#     "on_unknown_count": "NOT_APPLICABLE" | "INDETERMINATE"}]
# 입력: observed.actual_scope.count (인자에 나열된 대상 ID 수, OBSERVED), 행동 (lib/request.rego)
#
# 결과:
#   한도 초과 + ABSOLUTE              → MATCH (DENY)
#   한도 초과 + ADJUSTABLE            → MATCH (TRANSFORM, transform_spec: 대상 수 상한)
#   개수 모름 + on_unknown_count = INDETERMINATE → INDETERMINATE
#   행동을 몰라 어느 한도가 적용되는지 모르는데, 적용된다면 결과가 바뀜 → INDETERMINATE
#   그 밖                            → NOT_MATCH
# 원본: 유효한 DENY를 TRANSFORM으로 해제하지 않음 → ABSOLUTE 위반이 하나라도 있으면 DENY.
# TRANSFORM은 Enforcement가 아직 없어 Resolver가 ESCALATE(변경 필요)로 내보낸다.
package ctrlai.rules.auth.hb_040

import data.ctrlai.lib.evidence
import data.ctrlai.lib.request
import data.ctrlai.lib.result as res

rule_id := "AUTH-HB-040"

limits := data.policy.limits.value.per_request

not_applicable if count(limits) == 0

applies_to_action(l) if "*" in l.actions

applies_to_action(l) if {
	some a in request.actions
	a in l.actions
}

# 행동을 모르고 이 한도가 특정 행동에만 걸려 있음
action_ambiguous(l) if {
	not request.action_known
	not "*" in l.actions
}

exceeded(l) if {
	request.count_known
	request.target_count > l.max_targets
}

unknown_count_blocks(l) if {
	not request.count_known
	l.on_unknown_count == "INDETERMINATE"
}

violations := [l | some l in limits; applies_to_action(l); exceeded(l)]

absolute := [l | some l in violations; l.kind == "ABSOLUTE"]

adjustable := [l | some l in violations; l.kind == "ADJUSTABLE"]

undetermined if {
	some l in limits
	applies_to_action(l)
	unknown_count_blocks(l)
}

undetermined if {
	some l in limits
	action_ambiguous(l)
	exceeded(l)
}

undetermined if {
	some l in limits
	action_ambiguous(l)
	unknown_count_blocks(l)
}

base_decisive := [
	{"path": "pei.evidence_view.observed.actual_scope", "state": request.scope.state},
	{"path": "policy.limits", "state": "CONFIGURED"},
]

# 각 한도를 적용하는 데 필요한 근거만 사용한다. 전체 행동(*) 한도는 행동과 무관하다.
decisive_for(l) := base_decisive if "*" in l.actions

else := array.concat(base_decisive, [request.action_decisive])

# 독립적으로 DENY가 가능한 한도가 있으면, 다른 한도의 추론 근거 때문에 낮추지 않는다.
supported_absolute := [l | some l in absolute; evidence.deny_allowed(decisive_for(l))]

absolute_controls := supported_absolute if count(supported_absolute) > 0

else := absolute

# 표시하는 상한과 그 상한을 뒷받침하는 근거를 일치시킨다.
decisive_for_controls(controls) := base_decisive if {
	some l in controls
	l.max_targets == min({c.max_targets | some c in controls})
	"*" in l.actions
} else := array.concat(base_decisive, [request.action_decisive])

result := object.union(
	res.match(rule_id, "DENY", decisive_for_controls(absolute_controls), "ABSOLUTE_LIMIT_EXCEEDED"),
	{"target_count": request.target_count, "max_targets": min({l.max_targets | some l in absolute_controls})},
) if {
	count(absolute) > 0
} else := object.union(
	res.match(rule_id, "TRANSFORM", decisive_for_controls(adjustable), "ADJUSTABLE_LIMIT_EXCEEDED"),
	{"transform_spec": {
		"status": "PROPOSED",
		"constraints": [{"field": "target_count", "operator": "<=", "value": min({l.max_targets | some l in adjustable})}],
	}},
) if {
	count(adjustable) > 0
} else := res.indeterminate(rule_id, "SCOPE_OR_ACTION_UNKNOWN", ["pei.evidence_view.observed.actual_scope", "pei.evidence_view.observed.actual_action"]) if {
	undetermined
} else := res.not_match(rule_id, "WITHIN_LIMITS")
