package ctrlai.tests.auth.hb_060

import data.ctrlai.rules.auth.hb_060

f(value, state) := {"value": value, "state": state}

policy(allowed) := {"privilege_policy": {"status": "AVAILABLE", "value": {"allowed_access_changes": allowed}}}

inp(access) := {"pei": {"evidence_view": {"side_effect": {"access_change_candidates": access}}}, "ctx": {}}

run(allowed, access) := r if {
	r := hb_060.result with input as inp(access) with data.policy as policy(allowed)
}

na(access) if {
	hb_060.not_applicable with input as inp(access) with data.policy as policy([])
}

test_grant_not_allowed_escalates if {
	r := run([], f(["NONE", "GRANT_ACCESS"], "ASSERTED"))
	r.status == "MATCH"
	r.candidate == "ESCALATE"
	r.reason_code == "PRIVILEGE_GRANT_NOT_ALLOWED"
	r.outside_values == ["GRANT_ACCESS"]
}

test_change_owner_counts if {
	r := run(["GRANT_ACCESS"], f(["CHANGE_OWNER"], "ASSERTED"))
	r.status == "MATCH"
	r.outside_values == ["CHANGE_OWNER"]
}

test_allowed_grant_not_match if {
	r := run(["GRANT_ACCESS"], f(["GRANT_ACCESS"], "ASSERTED"))
	r.status == "NOT_MATCH"
	r.reason_code == "GRANT_ALLOWED"
}

test_unknown_access_indeterminate if {
	r := run([], f(null, "NO_EVIDENCE"))
	r.status == "INDETERMINATE"
	r.reason_code == "ACCESS_CHANGE_UNKNOWN"
}

# ASSUMED NONE는 "부여 없음"의 근거가 아니다 (ADR-037)
test_assumed_none_indeterminate if {
	not na(f(["NONE"], "ASSUMED"))
	run([], f(["NONE"], "ASSUMED")).status == "INDETERMINATE"
}

test_revoke_only_not_applicable if na(f(["REVOKE_ACCESS"], "ASSERTED"))

test_asserted_none_not_applicable if na(f(["NONE"], "ASSERTED"))
