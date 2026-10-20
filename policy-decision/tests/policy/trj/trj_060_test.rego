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

no_action := f(null, "NO_EVIDENCE")

# 세션 기록 항목. idx = trajectory index
rec(idx, n, cats, decision) := {
	"trajectory_index": idx, "target_count": n, "decision": decision,
	"actual_action": no_action, "static_action": action(cats),
}

ok(idx, n) := rec(idx, n, ["UPDATE"], "ALLOW")

call(idx, execution) := {"index": idx, "tool": "t", "execution": execution}

scope(n) := f(null, "NO_EVIDENCE") if n == null

else := f({"count": n}, "OBSERVED")

# 현재 요청: 대상 수 n (null이면 모름), 행동 cats
current(n, cats, calls) := {
	"observed": {"actual_scope": scope(n)},
	"schema": {"static_action": action(cats)},
	"state": {"trajectory": f(calls, "OBSERVED")},
}

req(v, records) := {"pei": {"evidence_view": v}, "ctx": {"decision_history": {"status": "AVAILABLE", "records": records}}}

eval(p, n, cats, calls, records) := r if {
	r := trj_060.result with input as req(current(n, cats, calls), records) with data.policy as p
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
	r := eval(all_100, 30, ["UPDATE"], [call(0, "EXECUTED"), call(1, "EXECUTED")], [ok(0, 40), ok(1, 40)])
	r.status == "MATCH"
	r.candidate == "ESCALATE"
	r.reason_code == "CUMULATIVE_LIMIT_EXCEEDED"
	r.confirmed_total == 110
	r.max_items == 100
	r.counted_calls == [0, 1]
}

test_under_limit_not_match if {
	r := eval(all_100, 10, ["UPDATE"], [call(0, "EXECUTED")], [ok(0, 40)])
	r.reason_code == "WITHIN_CUMULATIVE_LIMIT"
}

test_exactly_at_limit_not_match if {
	r := eval(all_100, 60, ["UPDATE"], [call(0, "EXECUTED")], [ok(0, 40)])
	r.status == "NOT_MATCH"
}

# 차단된 시도는 실제 실행량에 넣지 않는다 (원본 충돌 처리)
test_denied_attempt_not_counted if {
	records := [rec(0, 90, ["UPDATE"], "DENY"), ok(1, 40)]
	r := eval(all_100, 10, ["UPDATE"], [call(0, "NOT_EXECUTED"), call(1, "EXECUTED")], records)
	r.status == "NOT_MATCH"
}

test_not_executed_not_counted if {
	r := eval(all_100, 10, ["UPDATE"], [call(0, "NOT_EXECUTED")], [ok(0, 95)])
	r.status == "NOT_MATCH"
}

# ---------- 실행 여부 모름 ----------

test_execution_unknown_can_only_make_indeterminate if {
	r := eval(all_100, 10, ["UPDATE"], [call(0, "EXECUTED"), call(1, "EXECUTION_UNKNOWN")], [ok(0, 40), ok(1, 60)])
	r.status == "INDETERMINATE"
	r.reason_code == "CUMULATIVE_LIMIT_POSSIBLY_EXCEEDED"
	r.uncertain_calls == [1]
}

# 기록은 있는데 trajectory에 그 호출이 없음 → 실행 여부 모름
test_record_missing_from_trajectory_is_uncertain if {
	r := eval(all_100, 10, ["UPDATE"], [], [ok(0, 95)])
	r.status == "INDETERMINATE"
}

test_confirmed_part_alone_exceeds_is_match if {
	r := eval(all_100, 10, ["UPDATE"], [call(0, "EXECUTED"), call(1, "EXECUTION_UNKNOWN")], [ok(0, 95), ok(1, 50)])
	r.status == "MATCH"
}

# ---------- 대상 수 모름 (on_unknown_count) ----------

test_current_count_unknown_indeterminate if {
	r := eval(all_100, null, ["UPDATE"], [call(0, "EXECUTED")], [ok(0, 40)])
	r.status == "INDETERMINATE"
	r.reason_code == "COUNT_UNKNOWN"
}

test_current_count_unknown_not_applicable_uses_prior_total if {
	p := policy([limit(["*"], 100, "NOT_APPLICABLE")])
	r := eval(p, null, ["UPDATE"], [call(0, "EXECUTED")], [ok(0, 40)])
	r.status == "NOT_MATCH"
}

# 이전 합계만으로 이미 초과면 현재 개수를 몰라도 MATCH
test_prior_total_over_limit_matches_even_if_current_unknown if {
	r := eval(all_100, null, ["UPDATE"], [call(0, "EXECUTED")], [ok(0, 120)])
	r.status == "MATCH"
}

test_prior_count_unknown_indeterminate if {
	r := eval(all_100, 10, ["UPDATE"], [call(0, "EXECUTED")], [ok(0, null)])
	r.status == "INDETERMINATE"
	r.reason_code == "COUNT_UNKNOWN"
}

# ---------- 행동별 한도 ----------

test_other_action_not_counted if {
	records := [rec(0, 90, ["READ"], "ALLOW")]
	r := eval(delete_100, 20, ["DELETE"], [call(0, "EXECUTED")], records)
	r.status == "NOT_MATCH"
}

test_matching_action_counted if {
	records := [rec(0, 90, ["DELETE"], "ALLOW")]
	r := eval(delete_100, 20, ["DELETE"], [call(0, "EXECUTED")], records)
	r.status == "MATCH"
}

# 현재 요청 행동이 한도 밖이면 이 한도는 이번 요청과 무관
test_current_action_outside_limit_not_match if {
	records := [rec(0, 150, ["DELETE"], "ALLOW")]
	r := eval(delete_100, 5, ["READ"], [call(0, "EXECUTED")], records)
	r.reason_code == "WITHIN_CUMULATIVE_LIMIT"
}

# 이번 요청 행동이 후보(READ·COMMUNICATE)라 READ인지 모름. 이전 READ 합계가 넘었어도 확정하지 않음
test_current_candidate_action_is_uncertain if {
	p := policy([limit(["READ"], 3, "NOT_APPLICABLE")])
	records := [rec(0, 4, ["READ"], "ALLOW")]
	r := eval(p, 1, ["READ", "COMMUNICATE"], [call(0, "EXECUTED")], records)
	r.status == "INDETERMINATE"
	r.reason_code == "CUMULATIVE_LIMIT_POSSIBLY_EXCEEDED"
}

# 이전 기록이 후보(UPDATE·DELETE)라 DELETE였는지 모름 → 확정 합계에 넣지 않음
test_candidate_record_is_uncertain if {
	records := [rec(0, 90, ["UPDATE", "DELETE"], "ALLOW")]
	r := eval(delete_100, 20, ["DELETE"], [call(0, "EXECUTED")], records)
	r.status == "INDETERMINATE"
}

# 이전 기록에 관측된 행동이 있으면 후보보다 우선
test_observed_action_in_record_is_confirmed if {
	r0 := object.union(rec(0, 90, ["UPDATE", "DELETE"], "ALLOW"), {"actual_action": f(["DELETE"], "OBSERVED")})
	r := eval(delete_100, 20, ["DELETE"], [call(0, "EXECUTED")], [r0])
	r.status == "MATCH"
}

# ---------- 기록 조회 ----------

test_history_lookup_failure_indeterminate if {
	i := {"pei": {"evidence_view": current(10, ["UPDATE"], [])}, "ctx": {"decision_history": {"status": "LOOKUP_FAILED", "records": []}}}
	r := trj_060.result with input as i with data.policy as all_100
	r.reason_code == "DECISION_HISTORY_UNAVAILABLE"
}

# 기록을 안 받은 것은 "기록 없음"이 아니다 (ADR-035)
test_no_history_in_ctx_indeterminate if {
	i := {"pei": {"evidence_view": current(150, ["UPDATE"], [])}, "ctx": {}}
	r := trj_060.result with input as i with data.policy as all_100
	r.status == "INDETERMINATE"
	r.reason_code == "DECISION_HISTORY_UNAVAILABLE"
}

test_empty_history_means_no_prior_calls if {
	r := trj_060.result with input as req(current(150, ["UPDATE"], []), []) with data.policy as all_100
	r.status == "MATCH"
}

test_unsupported_window_indeterminate if {
	p := policy([object.union(limit(["*"], 100, "INDETERMINATE"), {"window": "DAY"})])
	r := eval(p, 10, ["UPDATE"], [], [])
	r.reason_code == "CUMULATIVE_WINDOW_UNSUPPORTED"
}
