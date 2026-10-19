# 요청의 Tool·행동·자원·대상 수 읽기. 여러 Rule이 공유한다.
package ctrlai.lib.request

import data.ctrlai.lib.evidence

tool := object.get(input.pei, "tool", {})

tool_ref := sprintf("%s/%s", [tool.mcp_server_id, tool.tool_name])

# Tool 참조 패턴 ("mcp_server_id/tool_name", glob)
# built-in Tool은 adapter/pei.py가 mcp_server_id를 예약어 "builtin"으로 채운다 (예: "builtin/terminal", "builtin/*")
tool_in(patterns) if {
	some p in patterns
	glob.match(p, ["/"], tool_ref)
}

# ---------- 행동 (ADR-020 순서) ----------
#   ① observed.actual_action (OBSERVED): 이번 호출이 실제로 하는 행동. action을 고르는 인자가 있는 Tool만
#   ② schema.static_action 범주가 1개 (ASSERTED): Tool이 그 행동만 할 수 있음 → 확정으로 다룸
#   ③ schema.static_action 범주가 여러 개 (ASSERTED): Tool이 할 수 있는 행동 "후보". 이번 호출이 무엇인지 모름
#   static_action 형식: [{"category", "types"}] (PEI v1.1). 문자열 목록도 받음
#
# ①② = action_confirmed, ③ = action_candidates.
# 후보(③)를 쓰는 Rule은 "후보 모두가 같은 결과일 때만" 결론을 낸다. 일부만 걸리면 INDETERMINATE.
# (원본 AUTH-HB-020: Static Capability에 DELETE가 있다는 이유만으로 실제 READ 요청을 차단하지 않는다)

actual_action := evidence.field("observed", "actual_action")

static_action := evidence.field("schema", "static_action")

categories_of(values) := {c |
	some v in values
	c := category_of(v)
}

category_of(v) := v if is_string(v)

category_of(v) := v.category if is_object(v)

# 행동 판정 규칙. 현재 요청과 세션 기록의 이전 요청(TRJ-060)이 같은 규칙을 쓴다.
# actual, static: {"value", "state"} 필드 레코드
observed_in(actual) if {
	evidence.has_value(actual)
	count(actual.value) > 0
}

actions_from(actual, static) := categories_of(actual.value) if {
	observed_in(actual)
} else := categories_of(static.value) if {
	evidence.has_value(static)
	count(static.value) > 0
} else := set()

confirmed_from(actual, _) if observed_in(actual)

confirmed_from(actual, static) if {
	not observed_in(actual)
	count(actions_from(actual, static)) == 1
}

actions := actions_from(actual_action, static_action)

action_known if count(actions) > 0

observed_action if observed_in(actual_action)

action_confirmed if confirmed_from(actual_action, static_action)

action_candidates if {
	action_known
	not action_confirmed
}

# DENY 근거로서의 행동 입력. static_action(ASSERTED)은 Tool의 자기 선언이라 위험을 높이는 방향(risk UP)일 때만
# DENY 근거가 된다 (ADR-015). 범주가 1개(②)이거나, 후보(③) 모두가 금지일 때가 그렇다.
# 후보 일부만 걸리는 경우는 Rule이 INDETERMINATE로 끝내므로 이 값을 DENY 근거로 쓰지 않는다.
action_decisive := {"path": "pei.evidence_view.observed.actual_action", "state": actual_action.state} if {
	observed_action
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
