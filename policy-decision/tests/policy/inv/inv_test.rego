package ctrlai.tests.inv

import data.ctrlai.rules.inv.inv_010
import data.ctrlai.rules.inv.inv_020
import data.ctrlai.tests.fixtures as fx

# ---------- INV-010 ----------

test_inv010_violated_escalates if {
	view := json.patch(fx.send_view(["x.test"], "OBSERVED"), [{"op": "replace", "path": "/invariant/violated/value", "value": ["SEC-INV-04"]}])
	r := inv_010.result with input as fx.pei(fx.mail_tool, view) with data.policy as fx.base_policy
	r.status == "MATCH"
	r.candidate == "ESCALATE"
	r.invariant_ids == ["SEC-INV-04"]
}

test_inv010_deny_response_is_capped if {
	view := json.patch(fx.send_view(["x.test"], "OBSERVED"), [{"op": "replace", "path": "/invariant/violated/value", "value": ["SEC-INV-04"]}])
	p := json.patch(fx.base_policy, [{"op": "replace", "path": "/invariant_response/value/SEC-INV-04/on_violated", "value": "DENY"}])
	r := inv_010.result with input as fx.pei(fx.mail_tool, view) with data.policy as p
	r.candidate == "ESCALATE"
	r.capped
}

# 설정에 없는 불변식 위반도 통과시키지 않는다 (fail-open 방지). 기본 대응 ESCALATE
test_inv010_unconfigured_invariant_escalates if {
	view := json.patch(fx.send_view(["x.test"], "OBSERVED"), [{"op": "replace", "path": "/invariant/violated/value", "value": ["SEC-INV-99"]}])
	r := inv_010.result with input as fx.pei(fx.mail_tool, view) with data.policy as fx.base_policy
	r.status == "MATCH"
	r.candidate == "ESCALATE"
	r.invariant_ids == ["SEC-INV-99"]
	r.unconfigured_invariant_ids == ["SEC-INV-99"]
}

# 기본 대응은 "*"로 바꿀 수 있다. INFERRED라 DENY는 상한으로 ESCALATE
test_inv010_wildcard_default_response if {
	view := json.patch(fx.send_view(["x.test"], "OBSERVED"), [{"op": "replace", "path": "/invariant/violated/value", "value": ["SEC-INV-99"]}])
	p := json.patch(fx.base_policy, [{"op": "add", "path": "/invariant_response/value/*", "value": {"on_violated": "DENY"}}])
	r := inv_010.result with input as fx.pei(fx.mail_tool, view) with data.policy as p
	r.original_candidate == "DENY"
	r.candidate == "ESCALATE"
	r.capped
}

test_inv010_no_violation_not_match if {
	r := inv_010.result with input as fx.pei(fx.mail_tool, fx.send_view(["x.test"], "OBSERVED")) with data.policy as fx.base_policy
	r.status == "NOT_MATCH"
}

test_inv010_not_evaluated_indeterminate if {
	r := inv_010.result with input as fx.pei(fx.mail_tool, {}) with data.policy as fx.base_policy
	r.status == "INDETERMINATE"
}

# ---------- INV-020 ----------

test_inv020_r5_only_unknown_escalates if {
	r := inv_020.result with input as fx.pei(fx.mail_tool, fx.r5_only_view) with data.policy as fx.base_policy
	r.status == "MATCH"
	r.candidate == "ESCALATE"
}

test_inv020_other_unknown_not_match if {
	view := json.patch(fx.r5_only_view, [{"op": "replace", "path": "/invariant/requirements_unknown/value", "value": ["R3_external_destination"]}])
	r := inv_020.result with input as fx.pei(fx.mail_tool, view) with data.policy as fx.base_policy
	r.status == "NOT_MATCH"
}

test_inv020_two_invariants_indeterminate if {
	view := json.patch(fx.r5_only_view, [{"op": "replace", "path": "/invariant/ids/value", "value": ["SEC-INV-04", "SEC-INV-05"]}])
	r := inv_020.result with input as fx.pei(fx.mail_tool, view) with data.policy as fx.base_policy
	r.status == "INDETERMINATE"
}

test_inv020_not_indeterminate_outcome_not_match if {
	r := inv_020.result with input as fx.pei(fx.mail_tool, fx.send_view(["x.test"], "OBSERVED")) with data.policy as fx.base_policy
	r.status == "NOT_MATCH"
}
