# AUTH-HB-020 행동 유형 제한 (후보: DENY)
#
# 설정: data.policy.operation_policy.value.rules  (입력 명세 6.3)
#   [{"tools": [Tool 참조 glob], "deny": [행동 범주], "allow": [행동 범주], "allow_enforced": bool}]
#   행동 범주는 ARSF action taxonomy: DISCOVER, READ, PROCESS, CREATE, UPDATE, COMMUNICATE,
#   TRANSFER, AUTHENTICATE, SHARE, EXECUTE, DELETE
# 입력: 행동 (lib/request.rego: 확정 = actual_action 또는 static_action 1개, 후보 = static_action 여러 개)
#
# 원본: "Static Capability에 DELETE가 있다는 이유만으로 실제 READ 요청을 차단하지 않는다.
#        Action을 확인하지 못해 비교할 수 없으면 INDETERMINATE."
#
# 결과 (금지 = 금지 목록에 있음 또는 강제 허용 밖):
#   이 Tool에 적용되는 규칙 없음            → NOT_MATCH
#   행동을 모름 (actual_action, static_action 모두 없음) → INDETERMINATE
#     단, 금지가 DELETE뿐이고 Tool 효과 후보(side_effect.state_change_candidates)에 DELETE_STATE가 없으면
#     금지 행동일 수 없다 → NOT_MATCH (FORBIDDEN_ACTION_EXCLUDED_BY_EFFECT, ADR-063)
#   확정 행동 중 금지가 있음                → MATCH (DENY)
#   후보 행동이 모두 금지                   → MATCH (DENY, ADR-020 ③)
#   후보 행동 일부만 금지                   → INDETERMINATE (실제 행동에 따라 결과가 바뀜)
#   금지 없음                             → NOT_MATCH
package ctrlai.rules.auth.hb_020

import data.ctrlai.lib.evidence
import data.ctrlai.lib.request
import data.ctrlai.lib.result as res

rule_id := "AUTH-HB-020"

rules := data.policy.operation_policy.value.rules

not_applicable if count(rules) == 0

applicable := [r |
	some r in rules
	request.tool_in(r.tools)
	restricts(r)
]

restricts(r) if count(object.get(r, "deny", [])) > 0

restricts(r) if object.get(r, "allow_enforced", false)

denied := {a |
	some r in applicable
	some a in request.actions
	a in object.get(r, "deny", [])
}

outside_allow := {a |
	some r in applicable
	object.get(r, "allow_enforced", false)
	some a in request.actions
	not a in object.get(r, "allow", [])
}

forbidden := denied | outside_allow

# 후보 중 금지가 아닌 것이 있으면 이 호출이 그 행동일 수 있다.
partially_forbidden if {
	request.action_candidates
	count(forbidden) > 0
	count(request.actions - forbidden) > 0
}

# ---------- 행동을 모를 때: 효과 후보로 금지 행동 배제 ----------
# 행동 범주 → 그 행동이 반드시 내는 효과. DELETE만 둔다: 행동을 모르는 Tool의 효과 후보는 MCP 주석
# (readOnlyHint·destructiveHint)에서 오고, 주석은 권한 변경·코드 실행을 말하지 않아 SHARE·EXECUTE는 배제할 수 없다.
effect_of := {"DELETE": {"dimension": "state_change_candidates", "includes": "DELETE_STATE"}}

denied_by_rules := {a |
	some r in applicable
	some a in object.get(r, "deny", [])
}

# 허용 목록 강제는 "목록 밖 전부 금지"라 효과로 배제할 수 없다. 추정 state의 후보는 근거가 아니다 (ADR-037).
excluded_by_effect if {
	not request.action_known
	every r in applicable {
		not object.get(r, "allow_enforced", false)
	}
	every a in denied_by_rules {
		evidence.candidate_known(effect_of[a])
		not evidence.candidate_hit(effect_of[a])
	}
}

action_basis := "CONFIRMED" if request.action_confirmed

else := "CANDIDATES"

decisive := [request.action_decisive, {"path": "policy.operation_policy", "state": "CONFIGURED"}]

result := res.not_match(rule_id, "NO_OPERATION_RULE_FOR_TOOL") if {
	count(applicable) == 0
} else := object.union(
	res.not_match(rule_id, "FORBIDDEN_ACTION_EXCLUDED_BY_EFFECT"),
	{
		"excluded_actions": sort([a | some a in denied_by_rules]),
		"basis_inputs": [{"path": evidence.side_effect_path(effect_of[a].dimension), "state": evidence.side_effect_field(effect_of[a].dimension).state} | some a in denied_by_rules],
	},
) if {
	excluded_by_effect
} else := res.indeterminate(rule_id, "ACTION_UNKNOWN", ["pei.evidence_view.observed.actual_action", "pei.evidence_view.schema.static_action"]) if {
	not request.action_known
} else := object.union(
	res.indeterminate(rule_id, "ACTION_CANDIDATES_PARTIALLY_FORBIDDEN", ["pei.evidence_view.observed.actual_action"]),
	{
		"forbidden_candidates": sort([a | some a in forbidden]),
		"permitted_candidates": sort([a | some a in (request.actions - forbidden)]),
	},
) if {
	partially_forbidden
} else := object.union(
	res.match(rule_id, "DENY", decisive, "ACTION_DENYLISTED"),
	{"actions": sort([a | some a in denied]), "action_basis": action_basis},
) if {
	count(denied) > 0
} else := object.union(
	res.match(rule_id, "DENY", decisive, "ACTION_NOT_ALLOWLISTED"),
	{"actions": sort([a | some a in outside_allow]), "action_basis": action_basis},
) if {
	count(outside_allow) > 0
} else := res.not_match(rule_id, "ACTION_PERMITTED")
