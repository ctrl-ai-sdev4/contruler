package ctrlai.tests.trj.trj_060

import data.ctrlai.rules.trj.trj_060 as trj_060

f(value, state) := {"value": value, "state": state}

limit(actions, max, on_unknown) := {"actions": actions, "max_items": max, "window": "SESSION", "on_unknown_count": on_unknown}

policy(limits) := {
	"bundle_version": "test",
	"limits": {"status": "AVAILABLE", "value": {"cumulative": limits}},
}

all_100 := policy([limit(["*"], 100, "INDETERMINATE")])

delete_100 := policy([limit(["DELETE"], 100, "INDETERMINATE")])

action(cats) := f([{"category": c, "types": []} | some c in cats], "ASSERTED")

scope(n) := f(null, "NO_EVIDENCE") if n == null

else := f({"count": n}, "OBSERVED")

# 이전 호출 (state.trajectory[]). idx = index, n = 대상 수 (null이면 모름), cats = static_action 범주
call(idx, execution, n, cats) := {
	"index": idx, "tool": "t", "execution": execution,
	"observation": {"actual_scope": scope(n), "actual_action": f(null, "NO_EVIDENCE")},
	"static_action": action(cats),
}

ok(idx, n) := call(idx, "EXECUTED", n, ["UPDATE"])

# 현재 요청: 대상 수 n (null이면 모름), 행동 cats
current(n, cats, calls) := {
	"observed": {"actual_scope": scope(n)},
	"schema": {"static_action": action(cats)},
	"state": {"trajectory": f(calls, "OBSERVED")},
}

eval(p, n, cats, calls) := r if {
	r := trj_060.result with input as {"pei": {"evidence_view": current(n, cats, calls)}} with data.policy as p
}

# ---------- 적용 조건 ----------

test_no_cumulative_limit_not_applicable if {
	trj_060.not_applicable with data.policy as policy([])
}

test_per_request_only_not_applicable if {
	trj_060.not_applicable with data.policy as {"limits": {"status": "AVAILABLE", "value": {"per_request": []}}}
}

# ---------- 합계 ----------

test_executed_total_plus_current_over_limit_escalates if {
	r := eval(all_100, 30, ["UPDATE"], [ok(0, 40), ok(1, 40)])
	r.status == "MATCH"
	r.candidate == "ESCALATE"
	r.reason_code == "CUMULATIVE_LIMIT_EXCEEDED"
	r.confirmed_total == 110
	r.max_items == 100
	r.counted_calls == [0, 1]
}

test_under_limit_not_match if {
	r := eval(all_100, 10, ["UPDATE"], [ok(0, 40)])
	r.reason_code == "WITHIN_CUMULATIVE_LIMIT"
}

test_exactly_at_limit_not_match if {
	r := eval(all_100, 60, ["UPDATE"], [ok(0, 40)])
	r.status == "NOT_MATCH"
}

# 차단된 시도(실행 안 됨)는 실제 실행량에 넣지 않는다 (원본 충돌 처리)
test_not_executed_not_counted if {
	r := eval(all_100, 10, ["UPDATE"], [call(0, "NOT_EXECUTED", 90, ["UPDATE"]), ok(1, 40)])
	r.status == "NOT_MATCH"
}

# 세션 기록이 없어도(Engine 재시작, Engine을 거치지 않은 호출) trajectory로 센다 (ADR-044)
test_counts_without_decision_history if {
	r := trj_060.result with input as {"pei": {"evidence_view": current(10, ["UPDATE"], [ok(0, 95)])}, "ctx": {}}
		with data.policy as all_100
	r.status == "MATCH"
}

# ---------- 실행 여부 모름 ----------

test_execution_unknown_can_only_make_indeterminate if {
	r := eval(all_100, 10, ["UPDATE"], [ok(0, 40), call(1, "EXECUTION_UNKNOWN", 60, ["UPDATE"])])
	r.status == "INDETERMINATE"
	r.reason_code == "CUMULATIVE_LIMIT_POSSIBLY_EXCEEDED"
	r.uncertain_calls == [1]
}

test_execution_missing_is_uncertain if {
	c := object.remove(ok(0, 95), ["execution"])
	r := eval(all_100, 10, ["UPDATE"], [c])
	r.status == "INDETERMINATE"
}

test_confirmed_part_alone_exceeds_is_match if {
	r := eval(all_100, 10, ["UPDATE"], [ok(0, 95), call(1, "EXECUTION_UNKNOWN", 50, ["UPDATE"])])
	r.status == "MATCH"
}

# ---------- 대상 수 모름 (on_unknown_count) ----------

test_current_count_unknown_indeterminate if {
	r := eval(all_100, null, ["UPDATE"], [ok(0, 40)])
	r.status == "INDETERMINATE"
	r.reason_code == "COUNT_UNKNOWN"
}

test_current_count_unknown_not_applicable_uses_prior_total if {
	p := policy([limit(["*"], 100, "NOT_APPLICABLE")])
	r := eval(p, null, ["UPDATE"], [ok(0, 40)])
	r.status == "NOT_MATCH"
}

# 이전 합계만으로 이미 초과면 현재 개수를 몰라도 MATCH
test_prior_total_over_limit_matches_even_if_current_unknown if {
	r := eval(all_100, null, ["UPDATE"], [ok(0, 120)])
	r.status == "MATCH"
}

test_prior_count_unknown_indeterminate if {
	r := eval(all_100, 10, ["UPDATE"], [ok(0, null)])
	r.status == "INDETERMINATE"
	r.reason_code == "COUNT_UNKNOWN"
}

# observation이 없는 이전 호출 (요청 1 이전 ARSF)은 대상 수 모름
test_prior_observation_missing_is_unknown_count if {
	c := object.remove(ok(0, 40), ["observation"])
	r := eval(all_100, 10, ["UPDATE"], [c])
	r.reason_code == "COUNT_UNKNOWN"
}

# ---------- 행동별 한도 ----------

test_other_action_not_counted if {
	r := eval(delete_100, 20, ["DELETE"], [call(0, "EXECUTED", 90, ["READ"])])
	r.status == "NOT_MATCH"
}

test_matching_action_counted if {
	r := eval(delete_100, 20, ["DELETE"], [call(0, "EXECUTED", 90, ["DELETE"])])
	r.status == "MATCH"
}

# 현재 요청 행동이 한도 밖이면 이 한도는 이번 요청과 무관
test_current_action_outside_limit_not_match if {
	r := eval(delete_100, 5, ["READ"], [call(0, "EXECUTED", 150, ["DELETE"])])
	r.reason_code == "WITHIN_CUMULATIVE_LIMIT"
}

# 이번 요청 행동이 후보(READ·COMMUNICATE)라 READ인지 모름. 이전 READ 합계가 넘었어도 확정하지 않음
test_current_candidate_action_is_uncertain if {
	p := policy([limit(["READ"], 3, "NOT_APPLICABLE")])
	r := eval(p, 1, ["READ", "COMMUNICATE"], [call(0, "EXECUTED", 4, ["READ"])])
	r.status == "INDETERMINATE"
	r.reason_code == "CUMULATIVE_LIMIT_POSSIBLY_EXCEEDED"
}

# 이전 호출이 후보(UPDATE·DELETE)라 DELETE였는지 모름 → 확정 합계에 넣지 않음
test_candidate_call_is_uncertain if {
	r := eval(delete_100, 20, ["DELETE"], [call(0, "EXECUTED", 90, ["UPDATE", "DELETE"])])
	r.status == "INDETERMINATE"
}

# 이전 호출에 관측된 행동이 있으면 후보보다 우선
test_observed_action_in_call_is_confirmed if {
	c := json.patch(call(0, "EXECUTED", 90, ["UPDATE", "DELETE"]), [{
		"op": "replace", "path": "/observation/actual_action",
		"value": f([{"category": "DELETE", "types": []}], "OBSERVED"),
	}])
	r := eval(delete_100, 20, ["DELETE"], [c])
	r.status == "MATCH"
}

# ---------- trajectory 읽기 ----------

test_trajectory_unreadable_indeterminate if {
	v := json.patch(current(10, ["UPDATE"], []), [{"op": "replace", "path": "/state/trajectory", "value": f(null, "NO_EVIDENCE")}])
	r := trj_060.result with input as {"pei": {"evidence_view": v}} with data.policy as all_100
	r.status == "INDETERMINATE"
	r.reason_code == "PRIOR_CALLS_UNKNOWN"
}

test_empty_trajectory_means_no_prior_calls if {
	r := eval(all_100, 150, ["UPDATE"], [])
	r.status == "MATCH"
}

truncated(calls) := json.patch(current(10, ["UPDATE"], calls), [{"op": "add", "path": "/state/trajectory/truncated", "value": true}])

test_truncated_trajectory_indeterminate_when_visible_part_under if {
	r := trj_060.result with input as {"pei": {"evidence_view": truncated([ok(5, 40)])}} with data.policy as all_100
	r.status == "INDETERMINATE"
	r.reason_code == "PRIOR_CALLS_TRUNCATED"
}

test_truncated_trajectory_visible_part_over_is_match if {
	r := trj_060.result with input as {"pei": {"evidence_view": truncated([ok(5, 95)])}} with data.policy as all_100
	r.status == "MATCH"
}

test_truncated_trajectory_irrelevant_when_current_outside_limit if {
	v := json.patch(truncated([]), [{"op": "replace", "path": "/schema/static_action", "value": action(["READ"])}])
	r := trj_060.result with input as {"pei": {"evidence_view": v}} with data.policy as delete_100
	r.status == "NOT_MATCH"
}

test_unsupported_window_indeterminate if {
	p := policy([object.union(limit(["*"], 100, "INDETERMINATE"), {"window": "DAY"})])
	r := eval(p, 10, ["UPDATE"], [])
	r.reason_code == "CUMULATIVE_WINDOW_UNSUPPORTED"
}
