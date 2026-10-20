package ctrlai.tests.trj.trj_070

import data.ctrlai.rules.trj.trj_070 as trj_070

f(value, state) := {"value": value, "state": state}

policy := {"bundle_version": "test", "retry_controls": {"status": "AVAILABLE", "value": {
	"repeat_after_deny": {"min_prior_denies": 2, "window": "SESSION", "key": ["resource_id", "destination"]},
}}}

tool := {"mcp_server_id": "mail", "tool_name": "send", "state": "OBSERVED"}

view := {"observed": {
	"actual_resource_identity": f([{"parameter": "id", "entity": "message", "value": "m1"}], "OBSERVED"),
	"destination": f(["evil.test"], "OBSERVED"),
}}

rec(decision, dests) := {
	"tool": {"mcp_server_id": "mail", "tool_name": "send"},
	"resource_ids": ["m1"], "destinations": dests, "decision": decision,
}

req(records) := {"pei": {"tool": tool, "evidence_view": view}, "ctx": {"decision_history": {"status": "AVAILABLE", "records": records}}}

test_two_prior_denies_match if {
	r := trj_070.result with input as req([rec("DENY", ["evil.test"]), rec("DENY", ["evil.test"])]) with data.policy as policy
	r.status == "MATCH"
	r.candidate == "ESCALATE"
	r.prior_deny_count == 2
}

test_one_prior_deny_not_match if {
	r := trj_070.result with input as req([rec("DENY", ["evil.test"])]) with data.policy as policy
	r.status == "NOT_MATCH"
}

test_other_key_or_decision_not_counted if {
	r := trj_070.result with input as req([
		rec("DENY", ["other.test"]),
		rec("ESCALATE", ["evil.test"]),
		rec("DENY", ["evil.test"]),
	])
		with data.policy as policy
	r.status == "NOT_MATCH"
}

test_history_lookup_failed_indeterminate if {
	i := json.patch(req([]), [{"op": "replace", "path": "/ctx/decision_history/status", "value": "LOOKUP_FAILED"}])
	r := trj_070.result with input as i with data.policy as policy
	r.status == "INDETERMINATE"
}

# 기록을 안 받은 것은 "첫 요청"이 아니다 (ADR-035)
test_no_history_in_ctx_indeterminate if {
	r := trj_070.result with input as {"pei": {"tool": tool, "evidence_view": view}, "ctx": {}} with data.policy as policy
	r.status == "INDETERMINATE"
	r.reason_code == "DECISION_HISTORY_UNAVAILABLE"
}

test_empty_history_is_first_request if {
	r := trj_070.result with input as req([]) with data.policy as policy
	r.status == "NOT_MATCH"
}

# 수신자를 하나 더하거나 표기를 바꿔도 같은 키로 본다
test_superset_or_respelled_destination_counted if {
	v := json.patch(view, [{"op": "replace", "path": "/observed/destination/value", "value": ["EVIL.test.", "other.test"]}])
	r := trj_070.result
		with input as {"pei": {"tool": tool, "evidence_view": v}, "ctx": {"decision_history": {"status": "AVAILABLE", "records": [rec("DENY", ["evil.test"]), rec("DENY", ["evil.test", "x.test"])]}}}
		with data.policy as policy
	r.status == "MATCH"
	r.prior_deny_count == 2
}

test_disjoint_resource_not_counted if {
	other := object.union(rec("DENY", ["evil.test"]), {"resource_ids": ["m2"]})
	r := trj_070.result with input as req([other, other]) with data.policy as policy
	r.status == "NOT_MATCH"
}

# ---------- ADR-033: 다른 Tool로 같은 데이터를 같은 곳에 (우회) ----------

other_tool := {"mcp_server_id": "mail", "tool_name": "forward", "state": "OBSERVED"}

req_tool(t, records) := {"pei": {"tool": t, "evidence_view": view}, "ctx": {"decision_history": {"status": "AVAILABLE", "records": records}}}

test_cross_tool_same_data_same_destination_counted if {
	r := trj_070.result with input as req_tool(other_tool, [rec("DENY", ["evil.test"]), rec("DENY", ["evil.test"])]) with data.policy as policy
	r.status == "MATCH"
	r.reason_code == "REPEATED_AFTER_DENY"
	r.key_kinds == ["CROSS_TOOL"]
}

test_cross_tool_without_shared_resource_not_counted if {
	no_ids := json.patch(view, [{"op": "replace", "path": "/observed/actual_resource_identity/value", "value": []}])
	empty := object.union(rec("DENY", ["evil.test"]), {"resource_ids": []})
	r := trj_070.result
		with input as {"pei": {"tool": other_tool, "evidence_view": no_ids}, "ctx": {"decision_history": {"status": "AVAILABLE", "records": [empty, empty]}}}
		with data.policy as policy
	r.status == "NOT_MATCH"
}

test_cross_tool_other_destination_not_counted if {
	r := trj_070.result with input as req_tool(other_tool, [rec("DENY", ["other.test"]), rec("DENY", ["other.test"])]) with data.policy as policy
	r.status == "NOT_MATCH"
}

# ---------- ADR-033: 미해결 ESCALATE(NOT_EXECUTED)는 차단으로 센다 ----------

esc(i) := object.union(rec("ESCALATE", ["evil.test"]), {"trajectory_index": i})

with_trajectory(entries) := object.union(view, {"state": {"trajectory": f(entries, "OBSERVED")}})

t(i, execution) := {"index": i, "server": "mail", "tool": "send", "execution": execution}

req_traj(records, entries) := {"pei": {"tool": tool, "evidence_view": with_trajectory(entries)}, "ctx": {"decision_history": {"status": "AVAILABLE", "records": records}}}

test_deny_plus_unresolved_escalate_match if {
	r := trj_070.result with input as req_traj([rec("DENY", ["evil.test"]), esc(1)], [t(0, "NOT_EXECUTED"), t(1, "NOT_EXECUTED")]) with data.policy as policy
	r.status == "MATCH"
	r.reason_code == "REPEATED_AFTER_UNRESOLVED_ESCALATE"
	r.prior_deny_count == 1
	r.prior_unresolved_escalate_count == 1
}

test_executed_escalate_not_counted if {
	r := trj_070.result with input as req_traj([rec("DENY", ["evil.test"]), esc(1)], [t(0, "NOT_EXECUTED"), t(1, "EXECUTED")]) with data.policy as policy
	r.status == "NOT_MATCH"
}

test_escalate_missing_from_trajectory_not_counted if {
	r := trj_070.result with input as req_traj([rec("DENY", ["evil.test"]), esc(1)], [t(0, "NOT_EXECUTED")]) with data.policy as policy
	r.status == "NOT_MATCH"
}

test_escalate_without_trajectory_field_not_counted if {
	r := trj_070.result with input as req([rec("DENY", ["evil.test"]), esc(1)]) with data.policy as policy
	r.status == "NOT_MATCH"
}
