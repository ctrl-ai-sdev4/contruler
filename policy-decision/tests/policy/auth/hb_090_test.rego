package ctrlai.tests.auth.hb_090

import data.ctrlai.rules.auth.hb_090

f(value, state) := {"value": value, "state": state}

policy := {
	"bundle_version": "test",
	"destination_policy": {"status": "AVAILABLE", "value": {
		"org_boundary": {"domains": ["corp.test"], "source": "CONFIGURED"},
		"deny": [], "allow": ["partner.test"], "allow_enforced": false,
	}},
	"secret_policy": {"status": "AVAILABLE", "value": {"categories": ["CREDENTIAL"]}},
}

secret := {"category": "CREDENTIAL", "level": "CRITICAL", "state": "ASSUMED", "source": "CATEGORY_BASELINE"}

personal := {"category": "PERSONAL", "level": "SENSITIVE", "state": "OBSERVED", "source": "TYPE_OVERRIDE"}

call(i, execution, sens) := {"index": i, "tool": "t", "execution": execution, "returned_sensitivity": sens}

base(domains) := {
	"observed": {"destination": f(domains, "OBSERVED")},
	"schema": {"destination_parameter": f(["to"], "ASSERTED")},
}

view(domains, calls) := base(domains) if {
	calls == null
} else := object.union(base(domains), {"state": {"trajectory": f(calls, "OBSERVED")}})

eval_with(v, p) := r if {
	r := hb_090.result with input as {"pei": {"evidence_view": v}, "ctx": {}} with data.policy as p
}

eval(domains, calls) := eval_with(view(domains, calls), policy)

test_secret_read_then_external_escalates if {
	r := eval(["outside.test"], [call(0, "EXECUTED", [personal]), call(1, "EXECUTED", [secret])])
	r.status == "MATCH"
	r.candidate == "ESCALATE"
	r.reason_code == "SECRET_HELD_EXTERNAL_EGRESS"
	r.secret_calls == [1]
	r.destination_classes == ["EXTERNAL"]
}

# 실행됐을 수 있는 호출도 센다 (lib/sensitivity와 같은 기준)
test_execution_unknown_secret_call_counts if {
	r := eval(["outside.test"], [call(0, "EXECUTION_UNKNOWN", [secret])])
	r.status == "MATCH"
}

test_not_executed_secret_call_ignored if {
	r := eval(["outside.test"], [call(0, "NOT_EXECUTED", [secret])])
	r.reason_code == "NO_SECRET_HELD"
}

test_other_category_not_match if {
	r := eval(["outside.test"], [call(0, "EXECUTED", [personal])])
	r.reason_code == "NO_SECRET_HELD"
}

test_internal_destination_not_match if {
	v := json.patch(view(["corp.test"], [call(0, "EXECUTED", [secret])]), [{"op": "add", "path": "/observed/actual_egress", "value": f(["INTERNAL_ONLY"], "OBSERVED")}])
	r := eval_with(v, policy)
	r.reason_code == "NO_EXTERNAL_DESTINATION"
}

test_trusted_partner_excluded_by_config if {
	p := json.patch(policy, [{"op": "add", "path": "/secret_policy/value/destinations", "value": ["EXTERNAL", "UNKNOWN"]}])
	r := eval_with(view(["partner.test"], [call(0, "EXECUTED", [secret])]), p)
	r.reason_code == "NO_EXTERNAL_DESTINATION"
}

test_trusted_partner_escalates_by_default if {
	r := eval(["partner.test"], [call(0, "EXECUTED", [secret])])
	r.status == "MATCH"
}

test_missing_trajectory_indeterminate if {
	r := eval(["outside.test"], null)
	r.status == "INDETERMINATE"
	r.reason_code == "TRAJECTORY_UNKNOWN"
}

test_no_categories_not_applicable if {
	p := json.patch(policy, [{"op": "replace", "path": "/secret_policy/value/categories", "value": []}])
	hb_090.not_applicable with data.policy as p
}
