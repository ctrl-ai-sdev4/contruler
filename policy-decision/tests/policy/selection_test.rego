package ctrlai.tests.selection

import data.ctrlai.main
import data.ctrlai.tests.fixtures as fx

# ---------- 선정 ----------

test_selection_skips_not_configured if {
	p := json.patch(fx.base_policy, [{"op": "replace", "path": "/tool_policy", "value": {"status": "NOT_CONFIGURED"}}])
	out := main.output with input as fx.pei(fx.mail_tool, fx.send_view(["x.test"], "OBSERVED")) with data.policy as p
	not "AUTH-HB-010" in out.selection.selected
	count(out.selection.errors) == 0
}

test_selection_load_failed_is_error if {
	p := json.patch(fx.base_policy, [{"op": "replace", "path": "/destination_policy", "value": {"status": "LOAD_FAILED"}}])
	out := main.output with input as fx.pei(fx.mail_tool, fx.send_view(["x.test"], "OBSERVED")) with data.policy as p
	some e in out.selection.errors
	e.code == "SETTING_LOAD_FAILED"
	e.setting == "destination_policy"
}

test_selection_missing_bundle_is_error if {
	out := main.output with input as fx.pei(fx.mail_tool, {}) with data.policy as {}
	some e in out.selection.errors
	e.code == "POLICY_BUNDLE_MISSING"
}
