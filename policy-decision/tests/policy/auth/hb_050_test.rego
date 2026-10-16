package ctrlai.tests.auth.hb_050

import data.ctrlai.rules.auth.hb_050 as auth_hb_050
import data.ctrlai.tests.fixtures as fx

# ---------- AUTH-HB-050 ----------

test_050_denied_domain_and_subdomain if {
	r := auth_hb_050.result with input as fx.pei(fx.mail_tool, fx.send_view(["mx.evil.test"], "OBSERVED")) with data.policy as fx.base_policy
	r.status == "MATCH"
	r.candidate == "DENY"
	not r.capped
}

test_050_lookalike_domain_not_denied if {
	r := auth_hb_050.result with input as fx.pei(fx.mail_tool, fx.send_view(["notevil.test"], "OBSERVED")) with data.policy as fx.base_policy
	r.status == "NOT_MATCH"
}

test_050_inferred_destination_is_capped if {
	r := auth_hb_050.result with input as fx.pei(fx.mail_tool, fx.send_view(["evil.test"], "INFERRED")) with data.policy as fx.base_policy
	r.status == "MATCH"
	r.candidate == "ESCALATE"
	r.original_candidate == "DENY"
	r.capped
}

test_050_unknown_destination_deny_only_not_match if {
	r := auth_hb_050.result with input as fx.pei(fx.mail_tool, fx.send_view(null, "NO_EVIDENCE")) with data.policy as fx.base_policy
	r.status == "NOT_MATCH"
}

test_050_unknown_destination_enforced_allow_indeterminate if {
	p := json.patch(fx.base_policy, [{"op": "replace", "path": "/destination_policy/value", "value": {"deny": [], "allow": ["example-corp.test"], "allow_enforced": true}}])
	r := auth_hb_050.result with input as fx.pei(fx.mail_tool, fx.send_view(null, "NO_EVIDENCE")) with data.policy as p
	r.status == "INDETERMINATE"
}

test_050_outside_enforced_allow_is_deny if {
	p := json.patch(fx.base_policy, [{"op": "replace", "path": "/destination_policy/value", "value": {"deny": [], "allow": ["example-corp.test"], "allow_enforced": true}}])
	r := auth_hb_050.result with input as fx.pei(fx.mail_tool, fx.send_view(["example-corp.test", "partner.test"], "OBSERVED")) with data.policy as p
	r.reason_code == "DESTINATION_NOT_ALLOWLISTED"
}

test_050_not_applicable_without_destination_parameter if {
	view := {"schema": {"destination_parameter": fx.f([], "ASSERTED")}}
	auth_hb_050.not_applicable with input as fx.pei(fx.mail_tool, view) with data.policy as fx.base_policy
}
