package ctrlai.tests.auth.hb_010

import data.ctrlai.rules.auth.hb_010 as auth_hb_010
import data.ctrlai.tests.fixtures as fx

# ---------- AUTH-HB-010 ----------

test_010_denylisted_tool_is_deny if {
	r := auth_hb_010.result with input as fx.pei({"mcp_server_id": "shell_server", "tool_name": "run", "state": "OBSERVED"}, {})
		with data.policy as fx.base_policy
	r.status == "MATCH"
	r.candidate == "DENY"
	r.reason_code == "TOOL_DENYLISTED"
}

test_010_other_tool_not_match if {
	r := auth_hb_010.result with input as fx.pei(fx.mail_tool, {}) with data.policy as fx.base_policy
	r.status == "NOT_MATCH"
}

test_010_enforced_allowlist if {
	p := json.patch(fx.base_policy, [{"op": "replace", "path": "/tool_policy/value", "value": {"deny": [], "allow": ["mail/search"], "allow_enforced": true}}])
	r := auth_hb_010.result with input as fx.pei(fx.mail_tool, {}) with data.policy as p
	r.status == "MATCH"
	r.reason_code == "TOOL_NOT_ALLOWLISTED"
}

test_010_unidentified_tool_indeterminate if {
	r := auth_hb_010.result with input as fx.pei({"mcp_server_id": "", "tool_name": "", "state": "OBSERVED"}, {}) with data.policy as fx.base_policy
	r.status == "INDETERMINATE"
}

test_010_not_applicable_without_lists if {
	p := json.patch(fx.base_policy, [{"op": "replace", "path": "/tool_policy/value", "value": {"deny": [], "allow": [], "allow_enforced": false}}])
	auth_hb_010.not_applicable with data.policy as p
}
