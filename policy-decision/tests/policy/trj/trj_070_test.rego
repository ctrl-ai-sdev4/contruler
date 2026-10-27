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
		object.union(rec("DENY", ["other.test"]), {"resource_ids": ["m2"]}),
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

# 다른 목적지는 반복 키가 아니다. 같은 데이터라 ADR-042 우회로는 잡힌다
test_cross_tool_other_destination_not_repeat if {
	r := trj_070.result with input as req_tool(other_tool, [rec("DENY", ["other.test"]), rec("DENY", ["other.test"])]) with data.policy as policy
	r.reason_code == "SAME_DATA_OTHER_DESTINATION_AFTER_DENY"
	not r.prior_deny_count
}

# ---------- ADR-042: 같은 데이터를 다른 목적지로 ----------

test_same_resource_other_external_destination_after_one_deny if {
	r := trj_070.result with input as req([rec("DENY", ["first.test"])]) with data.policy as policy
	r.status == "MATCH"
	r.candidate == "ESCALATE"
	r.reason_code == "SAME_DATA_OTHER_DESTINATION_AFTER_DENY"
	r.other_destination_deny_count == 1
	r.data_links == ["ID"]
}

internal_policy := object.union(policy, {"destination_policy": {"status": "AVAILABLE", "value": {"org_boundary": {"domains": ["corp.test"], "source": "CONFIGURED"}}}})

test_other_destination_internal_is_correction if {
	v := json.patch(view, [{"op": "replace", "path": "/observed/destination/value", "value": ["corp.test"]}, {"op": "add", "path": "/observed/actual_egress", "value": f(["INTERNAL_ONLY"], "OBSERVED")}])
	r := trj_070.result
		with input as {"pei": {"tool": tool, "evidence_view": v}, "ctx": {"decision_history": {"status": "AVAILABLE", "records": [rec("DENY", ["evil.test"])]}}}
		with data.policy as internal_policy
	r.status == "NOT_MATCH"
}

no_ids_view := json.patch(view, [{"op": "replace", "path": "/observed/actual_resource_identity/value", "value": []}])

id_less(decision, dests, extra) := object.union(object.union(rec(decision, dests), {"resource_ids": []}), extra)

req_view(v, records) := {"pei": {"tool": tool, "evidence_view": v}, "ctx": {"decision_history": {"status": "AVAILABLE", "records": records}}}

test_carried_id_links_other_destination if {
	v := object.union(no_ids_view, {"provenance": {"CARRIES": f(["m9"], "OBSERVED")}})
	r := trj_070.result with input as req_view(v, [id_less("DENY", ["first.test"], {"carried_ids": ["m9"]})]) with data.policy as policy
	r.reason_code == "SAME_DATA_OTHER_DESTINATION_AFTER_DENY"
	r.data_links == ["ID"]
}

recurring_view(execution) := object.union(no_ids_view, {
	"provenance": {"recurrences": f([{"from_index": 0, "parameter": "body", "role": "CONTENT"}], "OBSERVED")},
	"state": {"trajectory": f([t(0, execution)], "OBSERVED")},
})

test_recurrence_source_links_other_destination if {
	r := trj_070.result
		with input as req_view(recurring_view("EXECUTED"), [id_less("DENY", ["first.test"], {"recurrence_sources": [0]})])
		with data.policy as policy
	r.reason_code == "SAME_DATA_OTHER_DESTINATION_AFTER_DENY"
	r.data_links == ["RECURRENCE_SOURCE"]
}

test_recurrence_source_not_executed_not_linked if {
	r := trj_070.result
		with input as req_view(recurring_view("NOT_EXECUTED"), [id_less("DENY", ["first.test"], {"recurrence_sources": [0]})])
		with data.policy as policy
	r.status == "NOT_MATCH"
}

test_other_data_other_destination_not_counted if {
	r := trj_070.result with input as req([object.union(rec("DENY", ["first.test"]), {"resource_ids": ["m2"]})]) with data.policy as policy
	r.status == "NOT_MATCH"
}

test_unresolved_escalate_other_destination_not_counted if {
	r := trj_070.result
		with input as req_traj([object.union(esc(0), {"destinations": ["first.test"]})], [t(0, "NOT_EXECUTED")])
		with data.policy as policy
	r.status == "NOT_MATCH"
}

test_current_destination_unobserved_not_counted if {
	v := json.patch(view, [{"op": "replace", "path": "/observed/destination", "value": f(null, "NO_EVIDENCE")}])
	r := trj_070.result with input as req_view(v, [rec("DENY", ["first.test"])]) with data.policy as policy
	r.status == "NOT_MATCH"
}

test_other_destination_threshold_from_config if {
	p := json.patch(policy, [{"op": "add", "path": "/retry_controls/value/repeat_after_deny/min_prior_denies_other_destination", "value": 2}])
	r := trj_070.result with input as req([rec("DENY", ["first.test"])]) with data.policy as p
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
