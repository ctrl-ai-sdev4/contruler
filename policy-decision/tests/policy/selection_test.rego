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

# optional 설정: 없어도 선정되지만, 읽기 실패는 숨기지 않는다
test_selection_optional_not_configured_still_selected if {
	p := json.patch(fx.base_policy, [
		{"op": "add", "path": "/high_impact_definition", "value": {"status": "AVAILABLE", "value": {"any_of": [{"dimension": "reversibility_candidates", "includes": "IRREVERSIBLE"}]}}},
		{"op": "add", "path": "/required_evidence", "value": {"status": "AVAILABLE", "value": [{"id": "r", "when": {"high_impact": true, "destination": ["EXTERNAL"], "carries_held_data": false}, "path": "observed.destination", "min_state": "OBSERVED"}]}},
	])
	out := main.output with input as fx.pei(fx.mail_tool, fx.send_view(["x.test"], "OBSERVED")) with data.policy as p
	"UNC-ES-010" in out.selection.selected
}

test_selection_optional_load_failed_is_error if {
	p := json.patch(fx.base_policy, [
		{"op": "add", "path": "/high_impact_definition", "value": {"status": "AVAILABLE", "value": {"any_of": []}}},
		{"op": "add", "path": "/required_evidence", "value": {"status": "AVAILABLE", "value": [{"id": "r", "when": {"high_impact": true, "destination": ["EXTERNAL"], "carries_held_data": false}, "path": "observed.destination", "min_state": "OBSERVED"}]}},
		{"op": "add", "path": "/data_movement_controls", "value": {"status": "LOAD_FAILED"}},
	])
	out := main.output with input as fx.pei(fx.mail_tool, fx.send_view(["x.test"], "OBSERVED")) with data.policy as p
	some e in out.selection.errors
	e.code == "SETTING_LOAD_FAILED"
	e.rule_id == "UNC-ES-010"
	e.setting == "data_movement_controls"
}

test_selection_missing_bundle_is_error if {
	out := main.output with input as fx.pei(fx.mail_tool, {}) with data.policy as {}
	some e in out.selection.errors
	e.code == "POLICY_BUNDLE_MISSING"
}
