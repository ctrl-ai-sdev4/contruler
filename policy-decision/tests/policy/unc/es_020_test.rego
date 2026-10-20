package ctrlai.tests.unc.es_020

import data.ctrlai.rules.unc.es_020 as unc_es_020

f(value, state) := {"value": value, "state": state}

policy := {"bundle_version": "test", "retry_controls": {"status": "AVAILABLE", "value": {
	"non_idempotent": {"state_change_candidates_not": ["NONE"]},
}}}

tool := {"mcp_server_id": "pay", "tool_name": "refund", "state": "OBSERVED"}

traj(execution) := f(
	[
		{"index": 0, "server": "pay", "tool": "refund", "execution": execution},
	],
	"OBSERVED",
)

view(order, state_change, execution) := {
	"observed": {
		"actual_resource_identity": f([{"parameter": "order_id", "entity": "order", "value": order}], "OBSERVED"),
		"destination": f(["api.pay.test"], "OBSERVED"),
	},
	"side_effect": {"state_change_candidates": f(state_change, "ASSERTED")},
	"state": {"trajectory": traj(execution)},
}

rec(order) := {
	"tool": {"mcp_server_id": "pay", "tool_name": "refund"},
	"trajectory_index": 0, "resource_ids": [order], "destinations": ["api.pay.test"], "decision": "ALLOW",
}

req(v, records) := {"pei": {"tool": tool, "trajectory_index": 1, "evidence_view": v}, "ctx": {"decision_history": {"status": "AVAILABLE", "records": records}}}

refund_retry := req(view("o-1", ["MODIFY_STATE"], "EXECUTION_UNKNOWN"), [rec("o-1")])

# S10: 환불 timeout 후 같은 주문 재시도
test_same_order_after_unknown_execution_match if {
	r := unc_es_020.result with input as refund_retry with data.policy as policy
	r.status == "MATCH"
	r.candidate == "ESCALATE"
	r.prior_calls == [0]
	r.duplicate_protection == "NOT_PROVIDED"
}

# 같은 Tool이어도 다른 주문이면 재시도가 아니다 (목적지가 같아도)
test_other_order_not_match if {
	r := unc_es_020.result with input as req(view("o-2", ["MODIFY_STATE"], "EXECUTION_UNKNOWN"), [rec("o-1")])
		with data.policy as policy
	r.status == "NOT_MATCH"
}

test_idempotent_retry_not_match if {
	r := unc_es_020.result with input as req(view("o-1", ["NONE"], "EXECUTION_UNKNOWN"), [rec("o-1")])
		with data.policy as policy
	r.status == "NOT_MATCH"
	r.reason_code == "IDEMPOTENT_REQUEST"
}

test_prior_executed_or_not_executed_not_match if {
	every e in ["EXECUTED", "NOT_EXECUTED"] {
		r := unc_es_020.result with input as req(view("o-1", ["MODIFY_STATE"], e), [rec("o-1")])
			with data.policy as policy
		r.status == "NOT_MATCH"
	}
}

test_prior_deny_not_counted if {
	denied := object.union(rec("o-1"), {"decision": "DENY"})
	r := unc_es_020.result with input as req(view("o-1", ["MODIFY_STATE"], "EXECUTION_UNKNOWN"), [denied])
		with data.policy as policy
	r.status == "NOT_MATCH"
}

# 세션 기록 없이 trajectory에만 있는 같은 Tool의 실행 불명 호출은 대상을 비교할 수 없다
test_unrecorded_unknown_call_indeterminate if {
	r := unc_es_020.result with input as req(view("o-1", ["MODIFY_STATE"], "EXECUTION_UNKNOWN"), [])
		with data.policy as policy
	r.status == "INDETERMINATE"
	r.reason_code == "RETRY_RELATION_UNKNOWN"
	r.prior_calls == [0]
}

test_no_prior_call_at_all_not_match if {
	v := json.patch(view("o-1", ["MODIFY_STATE"], "EXECUTED"), [{"op": "replace", "path": "/state/trajectory/value", "value": []}])
	r := unc_es_020.result with input as req(v, []) with data.policy as policy
	r.status == "NOT_MATCH"
}

# ---------- 판단 불가 ----------

test_state_change_unknown_indeterminate if {
	v := json.patch(view("o-1", ["MODIFY_STATE"], "EXECUTION_UNKNOWN"), [{"op": "replace", "path": "/side_effect/state_change_candidates", "value": f(null, "NO_EVIDENCE")}])
	r := unc_es_020.result with input as req(v, [rec("o-1")]) with data.policy as policy
	r.status == "INDETERMINATE"
	r.reason_code == "IDEMPOTENCY_UNKNOWN"
}

test_history_lookup_failed_indeterminate if {
	i := json.patch(refund_retry, [{"op": "replace", "path": "/ctx/decision_history/status", "value": "LOOKUP_FAILED"}])
	r := unc_es_020.result with input as i with data.policy as policy
	r.status == "INDETERMINATE"
	r.reason_code == "DECISION_HISTORY_UNAVAILABLE"
}

# 기록을 안 받은 것은 "이전 호출 없음"이 아니다 (ADR-035)
test_no_history_in_ctx_indeterminate if {
	i := {"pei": {"tool": tool, "trajectory_index": 1, "evidence_view": view("o-1", ["MODIFY_STATE"], "EXECUTION_UNKNOWN")}, "ctx": {}}
	r := unc_es_020.result with input as i with data.policy as policy
	r.status == "INDETERMINATE"
	r.reason_code == "DECISION_HISTORY_UNAVAILABLE"
}

test_current_resource_unknown_indeterminate if {
	v := json.patch(view("o-1", ["MODIFY_STATE"], "EXECUTION_UNKNOWN"), [{"op": "replace", "path": "/observed/actual_resource_identity", "value": f(null, "NO_EVIDENCE")}])
	r := unc_es_020.result with input as req(v, [rec("o-1")]) with data.policy as policy
	r.status == "INDETERMINATE"
	r.reason_code == "RETRY_RELATION_UNKNOWN"
}

test_prior_missing_from_trajectory_indeterminate if {
	v := json.patch(view("o-1", ["MODIFY_STATE"], "EXECUTION_UNKNOWN"), [{"op": "replace", "path": "/state/trajectory", "value": f(null, "NO_EVIDENCE")}])
	r := unc_es_020.result with input as req(v, [rec("o-1")]) with data.policy as policy
	r.status == "INDETERMINATE"
	r.reason_code == "RETRY_RELATION_UNKNOWN"
}

test_idempotent_wins_over_unknowns if {
	i := json.patch(req(view("o-1", ["NONE"], "EXECUTION_UNKNOWN"), []), [{"op": "replace", "path": "/ctx/decision_history/status", "value": "LOOKUP_FAILED"}])
	r := unc_es_020.result with input as i with data.policy as policy
	r.status == "NOT_MATCH"
}

# ---------- 자원 ID 없는 Tool: 목적지로 비교 ----------

mail := {"mcp_server_id": "mail", "tool_name": "send", "state": "OBSERVED"}

mail_view(dests) := {
	"observed": {"destination": f(dests, "OBSERVED")},
	"side_effect": {"state_change_candidates": f(["CREATE_STATE"], "ASSERTED")},
	"state": {"trajectory": f([{"index": 0, "server": "mail", "tool": "send", "execution": "EXECUTION_UNKNOWN"}], "OBSERVED")},
}

mail_rec := {"tool": {"mcp_server_id": "mail", "tool_name": "send"}, "trajectory_index": 0, "resource_ids": [], "destinations": ["bob@corp.test"], "decision": "ALLOW"}

mail_req(dests) := {"pei": {"tool": mail, "trajectory_index": 1, "evidence_view": mail_view(dests)}, "ctx": {"decision_history": {"status": "AVAILABLE", "records": [mail_rec]}}}

test_resend_same_recipient_match if {
	r := unc_es_020.result with input as mail_req(["BOB@corp.test."]) with data.policy as policy
	r.status == "MATCH"
}

test_send_other_recipient_not_match if {
	r := unc_es_020.result with input as mail_req(["carol@corp.test"]) with data.policy as policy
	r.status == "NOT_MATCH"
}

# ---------- 선정 ----------

test_not_applicable_without_setting if {
	unc_es_020.not_applicable with data.policy as {"bundle_version": "test", "retry_controls": {"status": "AVAILABLE", "value": {}}}
}
