# AUTH-HB-010 허용 도구 제한 (후보: DENY)
#
# 설정: data.policy.tool_policy.value
#   deny:           Tool 참조 목록 ("mcp_server_id/tool_name", glob. 예: "shell_server/*", built-in은 "builtin/terminal")
#   allow:          Tool 참조 목록
#   allow_enforced: true면 allow 밖의 Tool은 금지
# decisive_inputs: pei.tool (Host 제공), tool_policy (ADR-020)
package ctrlai.rules.auth.hb_010

import data.ctrlai.lib.request
import data.ctrlai.lib.result as res

rule_id := "AUTH-HB-010"

cfg := data.policy.tool_policy.value

deny_list := object.get(cfg, "deny", [])

allow_list := object.get(cfg, "allow", [])

allow_enforced := object.get(cfg, "allow_enforced", false)

# deny도 강제 allow도 없으면 이 Rule이 막을 것이 없다.
not_applicable if {
	count(deny_list) == 0
	not allow_enforced
}

tool := request.tool

identified if {
	tool.mcp_server_id != ""
	tool.tool_name != ""
}

in_list(patterns) if request.tool_in(patterns)

decisive := [
	{"path": "pei.tool", "state": object.get(tool, "state", "NO_EVIDENCE")},
	{"path": "policy.tool_policy", "state": "CONFIGURED"},
]

result := res.indeterminate(rule_id, "TOOL_UNIDENTIFIED", ["pei.tool"]) if {
	not identified
} else := res.match(rule_id, "DENY", decisive, "TOOL_DENYLISTED") if {
	in_list(deny_list)
} else := res.match(rule_id, "DENY", decisive, "TOOL_NOT_ALLOWLISTED") if {
	allow_enforced
	not in_list(allow_list)
} else := res.not_match(rule_id, "TOOL_PERMITTED")
