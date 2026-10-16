package ctrlai.tests.trj.trj_010

import data.ctrlai.rules.trj.trj_010 as trj_010

f(value, state) := {"value": value, "state": state}

core_matrix := [
	{"min_level": "CONFIDENTIAL", "destination": "TRUSTED_EXTERNAL", "control": "ESCALATE"},
	{"min_level": "CONFIDENTIAL", "destination": "EXTERNAL", "control": "ESCALATE"},
	{"min_level": "CONFIDENTIAL", "destination": "UNKNOWN", "control": "ESCALATE"},
]

policy := {
	"bundle_version": "test",
	"destination_policy": {"status": "AVAILABLE", "value": {
		"org_boundary": {"domains": ["corp.test"], "source": "CONFIGURED"},
		"deny": [], "allow": ["partner.test"], "allow_enforced": false,
	}},
	"data_movement_controls": {"status": "AVAILABLE", "value": {
		"levels": ["PUBLIC", "INTERNAL", "CONFIDENTIAL", "SENSITIVE", "RESTRICTED", "CRITICAL"],
		"sensitivity_path": "state.held_data_sensitivity",
		"matrix": core_matrix,
	}},
}

base(domains, carries) := {
	"observed": {"destination": f(domains, "OBSERVED")},
	"schema": {"destination_parameter": f(["to"], "ASSERTED")},
	"provenance": {"CARRIES": f(carries, "OBSERVED")},
}

view(domains, carries, sens) := base(domains, carries) if {
	sens == null
} else := object.union(base(domains, carries), {"state": {"held_data_sensitivity": f(sens, "OBSERVED")}})

req(v) := {"pei": {"evidence_view": v}, "ctx": {}}

eval(domains, carries, sens) := r if {
	r := trj_010.result with input as req(view(domains, carries, sens)) with data.policy as policy
}

test_confidential_to_external_escalates if {
	r := eval(["outside.test"], ["m1"], [{"id": "m1", "level": "CONFIDENTIAL"}])
	r.status == "MATCH"
	r.candidate == "ESCALATE"
	r.destination_classes == ["EXTERNAL"]
}

test_confidential_to_trusted_partner_escalates if {
	r := eval(["partner.test"], ["m1"], [{"id": "m1", "level": "RESTRICTED"}])
	r.status == "MATCH"
}

test_confidential_internal_not_match if {
	r := eval(["corp.test"], ["m1"], [{"id": "m1", "level": "CRITICAL"}])
	r.reason_code == "MOVEMENT_PERMITTED"
}

test_public_external_not_match if {
	r := eval(["outside.test"], ["m1"], [{"id": "m1", "level": "PUBLIC"}])
	r.reason_code == "MOVEMENT_PERMITTED"
}

test_highest_entry_wins_for_same_id if {
	r := eval(["outside.test"], ["m1"], [{"id": "m1", "level": "PUBLIC"}, {"id": "m1", "level": "SENSITIVE"}])
	r.status == "MATCH"
}

test_any_carried_item_triggers if {
	r := eval(["outside.test"], ["m1", "m2"], [{"id": "m1", "level": "PUBLIC"}, {"id": "m2", "level": "CONFIDENTIAL"}])
	r.status == "MATCH"
}

test_sensitivity_absent_deferred_to_unc if {
	r := eval(["outside.test"], ["m1"], null)
	r.reason_code == "SENSITIVITY_UNKNOWN_DEFERRED_TO_UNC"
}

test_partially_unknown_indeterminate if {
	r := eval(["outside.test"], ["m1", "m2"], [{"id": "m1", "level": "PUBLIC"}])
	r.status == "INDETERMINATE"
}

test_partially_unknown_but_internal_not_match if {
	r := eval(["corp.test"], ["m1", "m2"], [{"id": "m1", "level": "PUBLIC"}])
	r.reason_code == "MOVEMENT_PERMITTED"
}

test_unknown_level_string_counts_as_unknown if {
	r := eval(["outside.test"], ["m1"], [{"id": "m1", "level": "PERSONAL"}])
	r.status == "INDETERMINATE"
}

test_no_carried_data_not_match if {
	r := eval(["outside.test"], [], [{"id": "m1", "level": "CRITICAL"}])
	r.reason_code == "NO_HELD_DATA_CARRIED"
}

test_no_destination_not_match if {
	v := json.patch(view(null, ["m1"], [{"id": "m1", "level": "CRITICAL"}]), [
		{"op": "replace", "path": "/observed/destination/state", "value": "NO_EVIDENCE"},
		{"op": "replace", "path": "/schema/destination_parameter/value", "value": []},
	])
	r := trj_010.result with input as req(v) with data.policy as policy
	r.reason_code == "NO_DESTINATION"
}

test_deny_cell_reported_but_candidate_stays_escalate if {
	p := json.patch(policy, [{"op": "add", "path": "/data_movement_controls/value/matrix/-", "value": {"min_level": "RESTRICTED", "destination": "EXTERNAL", "control": "DENY"}}])
	r := trj_010.result with input as req(view(["outside.test"], ["m1"], [{"id": "m1", "level": "CRITICAL"}])) with data.policy as p
	r.candidate == "ESCALATE"
	r.matrix_control == "DENY"
}
