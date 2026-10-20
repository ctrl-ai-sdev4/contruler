# 평가 대상 Rule 선정 (원본 공통 4절).
#
# - 설정이 NOT_CONFIGURED인 Rule은 선정하지 않는다.
# - 설정이 LOAD_FAILED면 선정 오류. 가상의 Rule ERROR로 바꾸지 않는다.
# - Rule이 not_applicable을 정의하고 그것이 참이면 선정하지 않는다.
#   명확히 비적용인 경우에만 쓴다. 적용 여부가 불명확하면 포함한다.
package ctrlai.selection

import data.ctrlai.registry

setting_status(key) := s if {
	s := data.policy[key].status
} else := "NOT_CONFIGURED"

errors contains {"code": "POLICY_BUNDLE_MISSING"} if {
	not data.policy.bundle_version
}

# optional 설정도 읽기 실패는 오류다. 기본값으로 조용히 넘어가지 않는다.
errors contains {"code": "SETTING_LOAD_FAILED", "rule_id": id, "setting": key} if {
	some id, rule in registry.rules
	some key in array.concat(rule.settings, object.get(rule, "optional", []))
	setting_status(key) == "LOAD_FAILED"
}

configured(id) if {
	rule := registry.rules[id]
	every key in rule.settings {
		setting_status(key) == "AVAILABLE"
	}
}

not_applicable(id) if {
	p := registry.rules[id].pkg
	data.ctrlai.rules[p[0]][p[1]].not_applicable
}

selected contains id if {
	some id, _ in registry.rules
	configured(id)
	not not_applicable(id)
}
