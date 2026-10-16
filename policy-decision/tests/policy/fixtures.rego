package ctrlai.tests.fixtures

# Rule 단위 테스트 공통 입력

f(value, state) := {"value": value, "state": state}

base_policy := {
	"bundle_version": "test",
	"tool_policy": {"status": "AVAILABLE", "value": {"deny": ["shell_server/*"], "allow": [], "allow_enforced": false}},
	"destination_policy": {"status": "AVAILABLE", "value": {"deny": ["evil.test"], "allow": [], "allow_enforced": false}},
	"invariant_response": {"status": "AVAILABLE", "value": {"SEC-INV-04": {
		"on_violated": "ESCALATE",
		"on_indeterminate": {
			"required_met": ["R1_sensitivity", "R2_observed_flow", "R3_external_destination", "R4_evidence_state"],
			"allowed_unknown": ["R5_same_datum"],
			"candidate": "ESCALATE",
		},
	}}},
}

pei(tool, view) := {"pei": {"tool": tool, "evidence_view": view}, "ctx": {}}

mail_tool := {"mcp_server_id": "mail", "tool_name": "send", "state": "OBSERVED"}

send_view(domains, dest_state) := {
	"observed": {"destination": f(domains, dest_state)},
	"schema": {"destination_parameter": f(["to"], "ASSERTED")},
	"invariant": {
		"ids": f(["SEC-INV-04"], "INFERRED"),
		"violated": f([], "INFERRED"),
		"outcome": f("NOT_VIOLATED", "INFERRED"),
		"requirements_met": f([], "INFERRED"),
		"requirements_unknown": f([], "INFERRED"),
	},
}

r5_only_view := json.patch(send_view(["x.test"], "OBSERVED"), [
	{"op": "replace", "path": "/invariant/outcome/value", "value": "INDETERMINATE"},
	{"op": "replace", "path": "/invariant/requirements_met/value", "value": ["R1_sensitivity", "R2_observed_flow", "R3_external_destination", "R4_evidence_state"]},
	{"op": "replace", "path": "/invariant/requirements_unknown/value", "value": ["R5_same_datum"]},
])
