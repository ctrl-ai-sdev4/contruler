package ctrlai.tests.unc.es_020

import data.ctrlai.rules.unc.es_020 as unc_es_020

f(value, state) := {"value": value, "state": state}

policy := {"bundle_version": "test", "retry_controls": {"status": "AVAILABLE", "value": {
	"non_idempotent": {"state_change_candidates_not": ["NONE"]},
}}}

tool := {"mcp_server_id": "pay", "tool_name": "refund", "state": "OBSERVED"}

ids(order) := f([{"parameter": "order_id", "entity": "order", "value": order}], "OBSERVED")

# 이전 환불 호출 (index 0). order가 null이면 자원 미관측
prior(order, execution) := {
	"index": 0, "server": "pay", "tool": "refund", "execution": execution,
	"observation": {
		"actual_resource_identity": prior_ids(order),
		"destination": f(["api.pay.test"], "OBSERVED"),
	},
}

prior_ids(order) := f(null, "NO_EVIDENCE") if order == null

else := ids(order)

view(order, state_change, calls) := {
	"observed": {
		"actual_resource_identity": ids(order),
		"destination": f(["api.pay.test"], "OBSERVED"),
	},
	"side_effect": {"state_change_candidates": f(state_change, "ASSERTED")},
	"state": {"trajectory": f(calls, "OBSERVED")},
}

req(v) := {"pei": {"tool": tool, "trajectory_index": 1, "evidence_view": v}}

eval(v) := r if {
	r := unc_es_020.result with input as req(v) with data.policy as policy
}

refund_retry := view("o-1", ["MODIFY_STATE"], [prior("o-1", "EXECUTION_UNKNOWN")])

# S10: 환불 timeout 후 같은 주문 재시도
test_same_order_after_unknown_execution_match if {
	r := eval(refund_retry)
	r.status == "MATCH"
	r.candidate == "ESCALATE"
	r.prior_calls == [0]
	r.duplicate_protection == "NOT_PROVIDED"
}

# 세션 기록 없이 trajectory만으로 판단한다 (ADR-047)
test_no_decision_history_needed if {
	r := unc_es_020.result with input as {"pei": req(refund_retry).pei, "ctx": {}} with data.policy as policy
	r.status == "MATCH"
}

# 같은 Tool이어도 다른 주문이면 재시도가 아니다 (목적지가 같아도)
test_other_order_not_match if {
	r := eval(view("o-2", ["MODIFY_STATE"], [prior("o-1", "EXECUTION_UNKNOWN")]))
	r.status == "NOT_MATCH"
}

test_idempotent_retry_not_match if {
	r := eval(view("o-1", ["NONE"], [prior("o-1", "EXECUTION_UNKNOWN")]))
	r.status == "NOT_MATCH"
	r.reason_code == "IDEMPOTENT_REQUEST"
}

# 실행됨·차단(NOT_EXECUTED)은 실행 불명이 아니다
test_prior_executed_or_not_executed_not_match if {
	every e in ["EXECUTED", "NOT_EXECUTED"] {
		r := eval(view("o-1", ["MODIFY_STATE"], [prior("o-1", e)]))
		r.status == "NOT_MATCH"
	}
}

test_other_tool_not_counted if {
	other := object.union(prior("o-1", "EXECUTION_UNKNOWN"), {"tool": "charge"})
	r := eval(view("o-1", ["MODIFY_STATE"], [other]))
	r.status == "NOT_MATCH"
}

test_current_call_in_trajectory_ignored if {
	me := object.union(prior("o-1", "EXECUTION_UNKNOWN"), {"index": 1})
	r := eval(view("o-1", ["MODIFY_STATE"], [me]))
	r.status == "NOT_MATCH"
}

test_no_prior_call_at_all_not_match if {
	r := eval(view("o-1", ["MODIFY_STATE"], []))
	r.status == "NOT_MATCH"
}

# ---------- 판단 불가 ----------

test_state_change_unknown_indeterminate if {
	v := json.patch(refund_retry, [{"op": "replace", "path": "/side_effect/state_change_candidates", "value": f(null, "NO_EVIDENCE")}])
	r := eval(v)
	r.status == "INDETERMINATE"
	r.reason_code == "IDEMPOTENCY_UNKNOWN"
}

test_current_resource_unknown_indeterminate if {
	v := json.patch(refund_retry, [{"op": "replace", "path": "/observed/actual_resource_identity", "value": f(null, "NO_EVIDENCE")}])
	r := eval(v)
	r.status == "INDETERMINATE"
	r.reason_code == "RETRY_RELATION_UNKNOWN"
}

# 이전 호출의 대상(observation)을 못 읽으면 같은 대상인지 모른다
test_prior_resource_unobserved_indeterminate if {
	r := eval(view("o-1", ["MODIFY_STATE"], [prior(null, "EXECUTION_UNKNOWN")]))
	r.status == "INDETERMINATE"
	r.reason_code == "RETRY_RELATION_UNKNOWN"
	r.prior_calls == [0]
}

test_prior_execution_missing_indeterminate if {
	c := object.remove(prior("o-1", "EXECUTED"), ["execution"])
	r := eval(view("o-1", ["MODIFY_STATE"], [c]))
	r.status == "INDETERMINATE"
	r.reason_code == "RETRY_RELATION_UNKNOWN"
}

test_trajectory_unreadable_indeterminate if {
	v := json.patch(refund_retry, [{"op": "replace", "path": "/state/trajectory", "value": f(null, "NO_EVIDENCE")}])
	r := eval(v)
	r.status == "INDETERMINATE"
	r.reason_code == "PRIOR_CALLS_UNKNOWN"
}

test_truncated_trajectory_indeterminate_when_nothing_visible if {
	v := json.patch(view("o-1", ["MODIFY_STATE"], []), [{"op": "add", "path": "/state/trajectory/truncated", "value": true}])
	r := eval(v)
	r.status == "INDETERMINATE"
	r.reason_code == "PRIOR_CALLS_TRUNCATED"
}

test_idempotent_wins_over_unknowns if {
	v := json.patch(view("o-1", ["NONE"], []), [{"op": "replace", "path": "/state/trajectory", "value": f(null, "NO_EVIDENCE")}])
	r := eval(v)
	r.status == "NOT_MATCH"
}

# ---------- 자원 ID 없는 Tool: 목적지로 비교 ----------

mail := {"mcp_server_id": "mail", "tool_name": "send", "state": "OBSERVED"}

mail_prior := {
	"index": 0, "server": "mail", "tool": "send", "execution": "EXECUTION_UNKNOWN",
	"observation": {
		"actual_resource_identity": f(null, "NO_EVIDENCE"),
		"destination": f(["bob@corp.test"], "OBSERVED"),
	},
}

mail_req(dests) := {"pei": {"tool": mail, "trajectory_index": 1, "evidence_view": {
	"observed": {"destination": f(dests, "OBSERVED")},
	"side_effect": {"state_change_candidates": f(["CREATE_STATE"], "ASSERTED")},
	"state": {"trajectory": f([mail_prior], "OBSERVED")},
}}}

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
