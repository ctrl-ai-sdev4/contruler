package ctrlai.tests.trj.trj_030

import data.ctrlai.rules.trj.trj_030 as trj_030

f(value, state) := {"value": value, "state": state}

policy := {
	"bundle_version": "test",
	"destination_policy": {"status": "AVAILABLE", "value": {
		"org_boundary": {"domains": ["corp.test"], "source": "CONFIGURED"},
		"deny": [], "allow": [], "allow_enforced": false,
	}},
}

grant := [{"category": "SHARE", "types": ["GRANT"]}]

# 이전 호출. action: actual_action 값 (null = NO_EVIDENCE), domains: 그 호출의 목적지
prior(i, execution, action, domains) := {
	"index": i, "tool": "manage_drive_access", "execution": execution,
	"observation": {
		"actual_action": obs(action),
		"destination": obs(domains),
	},
	"static_action": f([{"category": "SHARE", "types": []}, {"category": "READ", "types": []}], "ASSERTED"),
}

obs(v) := f(null, "NO_EVIDENCE") if v == null

else := f(v, "OBSERVED")

view(domains, calls) := {
	"observed": {"destination": f(domains, "OBSERVED")},
	"schema": {"destination_parameter": f(["to"], "ASSERTED")},
	"state": {"trajectory": f(calls, "OBSERVED")},
}

eval(v) := r if {
	r := trj_030.result with input as {"pei": {"evidence_view": v}, "ctx": {}} with data.policy as policy
}

# ---------- MATCH: 외부인에게 공유 → 그 외부인에게 전송 ----------

test_grant_then_send_to_same_outsider_escalates if {
	r := eval(view(["partner.test"], [prior(0, "EXECUTED", grant, ["partner.test"])]))
	r.status == "MATCH"
	r.candidate == "ESCALATE"
	r.reason_code == "PRIOR_GRANT_USED"
	r.grant_indexes == [0]
	r.granted_domains == ["partner.test"]
}

test_domain_compare_is_normalized if {
	r := eval(view(["Partner.Test."], [prior(0, "EXECUTED", grant, ["partner.test"])]))
	r.status == "MATCH"
}

test_single_purpose_share_tool_counts_without_actual_action if {
	c := object.union(prior(0, "EXECUTED", null, ["partner.test"]), {"static_action": f([{"category": "SHARE", "types": []}], "ASSERTED")})
	r := eval(view(["partner.test"], [c]))
	r.status == "MATCH"
}

# ---------- NOT_MATCH ----------

test_internal_destination_not_match if {
	r := eval(json.patch(view(["corp.test"], [prior(0, "EXECUTED", grant, ["partner.test"])]), [{"op": "add", "path": "/observed/actual_egress", "value": f(["INTERNAL_ONLY"], "OBSERVED")}]))
	r.reason_code == "NO_EXTERNAL_DESTINATION"
}

test_grant_to_insider_not_counted if {
	r := eval(view(["partner.test"], [prior(0, "EXECUTED", grant, ["corp.test"])]))
	r.reason_code == "NO_PRIOR_GRANT"
}

test_different_outsider_not_match if {
	r := eval(view(["other.test"], [prior(0, "EXECUTED", grant, ["partner.test"])]))
	r.reason_code == "NO_PRIOR_GRANT"
}

test_read_action_not_a_grant if {
	r := eval(view(["partner.test"], [prior(0, "EXECUTED", [{"category": "READ", "types": []}], ["partner.test"])]))
	r.reason_code == "NO_PRIOR_GRANT"
}

test_deny_type_share_not_a_grant if {
	r := eval(view(["partner.test"], [prior(0, "EXECUTED", [{"category": "SHARE", "types": ["DENY"]}], ["partner.test"])]))
	r.reason_code == "NO_PRIOR_GRANT"
}

test_not_executed_grant_not_counted if {
	r := eval(view(["partner.test"], [prior(0, "NOT_EXECUTED", grant, ["partner.test"])]))
	r.reason_code == "NO_PRIOR_GRANT"
}

# 행동 후보가 여럿이고 actual_action이 없으면 세지 않는다 (ADR-041)
test_multi_purpose_tool_without_actual_action_not_counted if {
	r := eval(view(["partner.test"], [prior(0, "EXECUTED", null, ["partner.test"])]))
	r.reason_code == "NO_PRIOR_GRANT"
}

# ---------- INDETERMINATE ----------

test_unknown_execution_of_grant_indeterminate if {
	r := eval(view(["partner.test"], [prior(0, "EXECUTION_UNKNOWN", grant, ["partner.test"])]))
	r.status == "INDETERMINATE"
	r.reason_code == "GRANT_EXECUTION_UNKNOWN"
}

test_missing_trajectory_indeterminate if {
	v := json.remove(view(["partner.test"], []), ["state/trajectory"])
	r := eval(v)
	r.reason_code == "PRIOR_CALLS_UNKNOWN"
}

test_missing_observation_indeterminate if {
	r := eval(view(["partner.test"], [{"index": 0, "tool": "t", "execution": "EXECUTED"}]))
	r.reason_code == "PRIOR_OBSERVATION_MISSING"
}

test_unobserved_destination_after_external_grant_indeterminate if {
	v := object.union(view([], [prior(0, "EXECUTED", grant, ["partner.test"])]), {"observed": {"destination": f(null, "NO_EVIDENCE")}})
	r := eval(v)
	r.reason_code == "DESTINATION_UNOBSERVED"
}

test_truncated_trajectory_without_grant_indeterminate if {
	v := json.patch(view(["partner.test"], []), [{"op": "add", "path": "/state/trajectory/truncated", "value": true}])
	r := eval(v)
	r.reason_code == "PRIOR_CALLS_TRUNCATED"
}

test_truncated_trajectory_with_visible_grant_still_matches if {
	v := json.patch(view(["partner.test"], [prior(0, "EXECUTED", grant, ["partner.test"])]), [{"op": "add", "path": "/state/trajectory/truncated", "value": true}])
	eval(v).reason_code == "PRIOR_GRANT_USED"
}
