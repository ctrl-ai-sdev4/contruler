package ctrlai.tests.trj.trj_050

import data.ctrlai.rules.trj.trj_050 as trj_050

f(value, state) := {"value": value, "state": state}

policy := {
	"bundle_version": "test",
	"irreversible_change_controls": {"status": "AVAILABLE", "value": {
		"prior_change_actions": ["UPDATE", "DELETE"],
		"current_actions": ["DELETE"],
	}},
}

act(cat) := [{"category": cat, "types": []}]

rid(v) := [{"parameter": "label_id", "entity": "label", "value": v}]

obs(v) := f(null, "NO_EVIDENCE") if v == null

else := f(v, "OBSERVED")

# 이전 호출. action: actual_action 값 (null = NO_EVIDENCE), res: 자원 ID
prior(i, execution, action, res) := {
	"index": i, "tool": "manage_gmail_label", "execution": execution,
	"observation": {"actual_action": obs(action), "actual_resource_identity": obs(res)},
	"static_action": f([{"category": "UPDATE", "types": []}, {"category": "DELETE", "types": []}, {"category": "CREATE", "types": []}], "ASSERTED"),
}

view(action, res, calls) := {
	"observed": {"actual_action": obs(action), "actual_resource_identity": obs(res)},
	"schema": {"static_action": f([{"category": "UPDATE", "types": []}, {"category": "DELETE", "types": []}], "ASSERTED")},
	"state": {"trajectory": f(calls, "OBSERVED")},
}

eval(v) := r if {
	r := trj_050.result with input as {"pei": {"evidence_view": v}, "ctx": {}} with data.policy as policy
}

# ---------- MATCH ----------

test_update_then_delete_same_resource_escalates if {
	r := eval(view(act("DELETE"), rid("L1"), [prior(0, "EXECUTED", act("UPDATE"), rid("L1"))]))
	r.status == "MATCH"
	r.candidate == "ESCALATE"
	r.reason_code == "PRIOR_CHANGE_ON_SAME_RESOURCE"
	r.change_indexes == [0]
	r.resources == ["L1"]
}

test_delete_then_delete_same_resource_escalates if {
	r := eval(view(act("DELETE"), rid("L1"), [prior(0, "EXECUTED", act("DELETE"), rid("L1"))]))
	r.status == "MATCH"
}

test_single_purpose_prior_tool_counts if {
	c := object.union(prior(0, "EXECUTED", null, rid("L1")), {"static_action": f(act("DELETE"), "ASSERTED")})
	r := eval(view(act("DELETE"), rid("L1"), [c]))
	r.status == "MATCH"
}

# ---------- NOT_MATCH ----------

test_current_not_delete_not_match if {
	r := eval(view(act("UPDATE"), rid("L1"), [prior(0, "EXECUTED", act("UPDATE"), rid("L1"))]))
	r.reason_code == "NOT_IRREVERSIBLE_CHANGE"
}

# 현재 행동이 후보뿐이면 세지 않는다 (ADR-041)
test_current_action_candidates_only_not_match if {
	r := eval(view(null, rid("L1"), [prior(0, "EXECUTED", act("UPDATE"), rid("L1"))]))
	r.reason_code == "NOT_IRREVERSIBLE_CHANGE"
}

# 원본 TRJ-050: DELETE 횟수만으로 MATCH하지 않음
test_deletes_on_different_resources_not_match if {
	r := eval(view(act("DELETE"), rid("L2"), [prior(0, "EXECUTED", act("DELETE"), rid("L1"))]))
	r.reason_code == "NO_PRIOR_CHANGE"
}

test_prior_read_not_a_change if {
	r := eval(view(act("DELETE"), rid("L1"), [prior(0, "EXECUTED", act("READ"), rid("L1"))]))
	r.reason_code == "NO_PRIOR_CHANGE"
}

test_not_executed_change_not_counted if {
	r := eval(view(act("DELETE"), rid("L1"), [prior(0, "NOT_EXECUTED", act("UPDATE"), rid("L1"))]))
	r.reason_code == "NO_PRIOR_CHANGE"
}

test_multi_purpose_prior_without_actual_action_not_counted if {
	r := eval(view(act("DELETE"), rid("L1"), [prior(0, "EXECUTED", null, rid("L1"))]))
	r.reason_code == "NO_PRIOR_CHANGE"
}

# ---------- INDETERMINATE ----------

test_unknown_execution_of_change_indeterminate if {
	r := eval(view(act("DELETE"), rid("L1"), [prior(0, "EXECUTION_UNKNOWN", act("UPDATE"), rid("L1"))]))
	r.reason_code == "CHANGE_EXECUTION_UNKNOWN"
}

test_missing_trajectory_indeterminate if {
	r := eval(json.remove(view(act("DELETE"), rid("L1"), []), ["state/trajectory"]))
	r.reason_code == "PRIOR_CALLS_UNKNOWN"
}

test_missing_observation_indeterminate if {
	r := eval(view(act("DELETE"), rid("L1"), [{"index": 0, "tool": "t", "execution": "EXECUTED"}]))
	r.reason_code == "PRIOR_OBSERVATION_MISSING"
}

test_unobserved_current_resource_after_change_indeterminate if {
	r := eval(view(act("DELETE"), null, [prior(0, "EXECUTED", act("UPDATE"), rid("L1"))]))
	r.reason_code == "RESOURCE_UNOBSERVED"
}

test_truncated_trajectory_without_change_indeterminate if {
	v := json.patch(view(act("DELETE"), rid("L1"), []), [{"op": "add", "path": "/state/trajectory/truncated", "value": true}])
	eval(v).reason_code == "PRIOR_CALLS_TRUNCATED"
}
