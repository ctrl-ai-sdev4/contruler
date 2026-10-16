# 요청의 Tool·행동·자원·대상 수 읽기. 여러 Rule이 공유한다.
package ctrlai.lib.request

import data.ctrlai.lib.evidence

tool := object.get(input.pei, "tool", {})

tool_ref := sprintf("%s/%s", [tool.mcp_server_id, tool.tool_name])

# Tool 참조 패턴 ("mcp_server_id/tool_name", glob)
tool_in(patterns) if {
	some p in patterns
	glob.match(p, ["/"], tool_ref)
}

# ---------- 행동 (ADR-020 순서) ----------
#   ① observed.actual_action (OBSERVED, action을 고르는 인자가 있는 Tool)
#   ② schema.static_action  (ASSERTED, ARSF 요청 중. 형식 미정: 범주 문자열 또는 {category} 목록을 모두 받음)
#   ③ Tool의 행동 후보 전체: 현재 PEI에 없음 → 사용 불가 (ADR-020 ③은 ARSF 필드가 생기면 구현)

actual_action := evidence.field("observed", "actual_action")

static_action := evidence.field("schema", "static_action")

categories_of(values) := {c |
	some v in values
	c := category_of(v)
}

category_of(v) := v if is_string(v)

category_of(v) := v.category if is_object(v)

actions := categories_of(actual_action.value) if {
	evidence.has_value(actual_action)
	count(actual_action.value) > 0
} else := categories_of(static_action.value) if {
	evidence.has_value(static_action)
	count(static_action.value) > 0
} else := set()

action_known if count(actions) > 0

# DENY 근거로서의 행동 입력. static_action(ASSERTED)은 "이 Tool은 이 행동을 한다"는 자기 선언이라
# 금지 행동과 일치하면 위험을 높이는 방향이다 (ADR-015).
action_decisive := {"path": "pei.evidence_view.observed.actual_action", "state": actual_action.state} if {
	evidence.has_value(actual_action)
	count(actual_action.value) > 0
} else := {"path": "pei.evidence_view.schema.static_action", "state": static_action.state, "risk": "UP"}

# ---------- 자원 ----------

resource_field := evidence.field("observed", "actual_resource_identity")

resources := [r | some r in resource_field.value] if evidence.has_value(resource_field)

else := []

resource_categories := {c.category |
	f := evidence.field("observed", "actual_resource")
	evidence.has_value(f)
	some c in f.value
}

# ---------- 대상 수 ----------

scope := evidence.field("observed", "actual_scope")

count_known if {
	evidence.has_value(scope)
	is_number(scope.value.count)
}

target_count := scope.value.count if count_known
