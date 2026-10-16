# AUTH-HB-020 행동 유형 제한 (후보: DENY)
#
# 설정: data.policy.operation_policy.value.rules  (입력 명세 6.3)
#   [{"tools": [Tool 참조 glob], "deny": [행동 범주], "allow": [행동 범주], "allow_enforced": bool}]
#   행동 범주는 ARSF action taxonomy: DISCOVER, READ, PROCESS, CREATE, UPDATE, COMMUNICATE,
#   TRANSFER, AUTHENTICATE, SHARE, EXECUTE, DELETE
# 입력: 행동 (lib/request.rego: actual_action → static_action)
#
# 원본: "Static Capability에 DELETE가 있다는 이유만으로 실제 READ 요청을 차단하지 않는다.
#        Action을 확인하지 못해 비교할 수 없으면 INDETERMINATE."
#
# 결과:
#   이 Tool에 적용되는 규칙 없음               → NOT_MATCH
#   행동이 금지 목록에 있음 / 강제 허용 밖       → MATCH (DENY)
#   행동을 모름 (단일 기능 Tool, static_action 미수신) → INDETERMINATE
#   허용 범위 안                              → NOT_MATCH
#
# 한계: 현재 PEI에는 Tool의 행동 후보 목록이 없어 ADR-020 ③(후보가 모두 금지면 DENY)은 쓸 수 없다.
#       단일 기능 Tool은 static_action이 오기 전까지 이 Rule이 적용되면 INDETERMINATE가 된다.
package ctrlai.rules.auth.hb_020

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

decisive := [request.action_decisive, {"path": "policy.operation_policy", "state": "CONFIGURED"}]

result := res.not_match(rule_id, "NO_OPERATION_RULE_FOR_TOOL") if {
	count(applicable) == 0
} else := res.indeterminate(rule_id, "ACTION_UNKNOWN", ["pei.evidence_view.observed.actual_action", "pei.evidence_view.schema.static_action"]) if {
	not request.action_known
} else := object.union(
	res.match(rule_id, "DENY", decisive, "ACTION_DENYLISTED"),
	{"actions": sort([a | some a in denied])},
) if {
	count(denied) > 0
} else := object.union(
	res.match(rule_id, "DENY", decisive, "ACTION_NOT_ALLOWLISTED"),
	{"actions": sort([a | some a in outside_allow])},
) if {
	count(outside_allow) > 0
} else := res.not_match(rule_id, "ACTION_PERMITTED")
