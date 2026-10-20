# TRJ-060 누적 실행 한도 초과 (후보: ESCALATE)
#
# 설정: data.policy.limits.value.cumulative  (입력 명세 6.3)
#   [{"actions": [행동 범주 또는 "*"], "max_items": n, "window": "SESSION",
#     "on_unknown_count": "NOT_APPLICABLE" | "INDETERMINATE"}]
#   window는 SESSION만 지원 (세션 간 누적은 별도 저장소 필요, OPEN).
#
# 단위: 처리 대상 수 = 요청별 observed.actual_scope.count (인자에 나열된 대상 ID 수, OBSERVED).
#   ARSF returned_cardinality(결과 속 식별자 수의 하한)는 쓰지 않는다. 처리 건수와 단위가 다르고,
#   하한이라 "한도 안"을 증명하지 못한다 (Evidence Contract v1.1 4.3).
#
# 입력:
#   ctx.decision_history.records: Engine 세션 기록 (audit/history.py). 요청별 trajectory_index, target_count,
#     decision, actual_action, static_action
#   state.trajectory[].execution: 그 요청이 실제로 실행됐는지 (index로 기록과 연결)
#   현재 요청의 actual_scope.count와 행동 (lib/request.rego)
#
# 이전 요청 집계:
#   decision DENY                         → 제외 (차단된 시도는 실제 실행량이 아님, 원본 충돌 처리)
#   EXECUTED                              → 확정 합계
#   EXECUTION_UNKNOWN / trajectory에 없음   → 가능 합계에만
#   NOT_EXECUTED                          → 제외
# 행동: 한도 행동에 확정적으로 해당 → 확정 합계, 후보 일부만 해당 또는 행동 모름 → 가능 합계에만.
#
# 결과 (한도별로 구하고, 하나라도 MATCH면 MATCH):
#   확정 합계 + 이번 대상 수 > max_items       → MATCH (ESCALATE)
#   가능 합계 + 이번 대상 수 > max_items       → INDETERMINATE (실행·행동이 확인되면 초과)
#   대상 수 모름 + on_unknown_count INDETERMINATE → INDETERMINATE
#   그 밖                                     → NOT_MATCH
#
# 미구현: 승인 기록 확인 (원본 조건 ④). 절대 상한(승인 불가)은 AUTH-HB-040 per_request가 담당.
package ctrlai.rules.trj.trj_060

import data.ctrlai.lib.evidence
import data.ctrlai.lib.request
import data.ctrlai.lib.result as res

rule_id := "TRJ-060"

limits := object.get(data.policy, ["limits", "value", "cumulative"], [])

not_applicable if count(limits) == 0

# 기록을 안 받으면 NOT_PROVIDED. 성공한 빈 조회(AVAILABLE + [])와 구분한다 (ADR-035).
history := object.get(input.ctx, "decision_history", {"status": "NOT_PROVIDED", "records": []})

trajectory := evidence.field("state", "trajectory")

no_field := {"value": null, "state": "NO_EVIDENCE"}

# ---------- 이전 요청의 실행 여부 ----------

execution_of(i) := t.execution if {
	evidence.has_value(trajectory)
	some t in trajectory.value
	t.index == i
	t.execution
}

exec_state(r) := e if {
	e := execution_of(r.trajectory_index)
} else := "NOT_IN_TRAJECTORY"

blocked(r) if r.decision == "DENY"

blocked(r) if exec_state(r) == "NOT_EXECUTED"

# ---------- 행동이 한도에 해당하는지: ALL | SOME | NONE ----------

coverage(l, acts, confirmed) := "ALL" if {
	"*" in l.actions
} else := "SOME" if {
	count(acts) == 0
} else := "ALL" if {
	confirmed
	some a in acts
	a in l.actions
} else := "NONE" if {
	confirmed
} else := "ALL" if {
	every a in acts {
		a in l.actions
	}
} else := "SOME" if {
	some a in acts
	a in l.actions
} else := "NONE"

record_actual(r) := object.get(r, "actual_action", no_field)

record_static(r) := object.get(r, "static_action", no_field)

record_acts(r) := request.actions_from(record_actual(r), record_static(r))

record_confirmed(r) if request.confirmed_from(record_actual(r), record_static(r))

else := false

record_coverage(l, r) := coverage(l, record_acts(r), record_confirmed(r))

current_confirmed if request.action_confirmed

else := false

current_coverage(l) := coverage(l, request.actions, current_confirmed)

count_of(r) := r.target_count if is_number(object.get(r, "target_count", null))

# ---------- 합계 ----------

confirmed_record(l, r) if {
	not blocked(r)
	exec_state(r) == "EXECUTED"
	record_coverage(l, r) == "ALL"
}

possible_record(l, r) if {
	not blocked(r)
	record_coverage(l, r) != "NONE"
}

current_n := request.target_count if request.count_known

else := 0

current_part(l, wanted) := current_n if {
	current_coverage(l) in wanted
} else := 0

confirmed_total(l) := sum([count_of(r) | some r in history.records; confirmed_record(l, r); count_of(r)]) + current_part(l, {"ALL"})

possible_total(l) := sum([count_of(r) | some r in history.records; possible_record(l, r); count_of(r)]) + current_part(l, {"ALL", "SOME"})

unknown_count(l) if {
	current_coverage(l) != "NONE"
	not request.count_known
}

unknown_count(l) if {
	some r in history.records
	possible_record(l, r)
	not count_of(r)
}

counted_calls(l) := sort([r.trajectory_index | some r in history.records; confirmed_record(l, r)])

uncertain_calls(l) := sort([r.trajectory_index |
	some r in history.records
	possible_record(l, r)
	not confirmed_record(l, r)
])

# ---------- 한도별 결과 ----------

unsupported_window(l) if object.get(l, "window", "SESSION") != "SESSION"

# 이번 요청이 이 한도의 행동이 아니면 누적에 보태는 것이 없다. 이전 합계가 넘었어도 이번 요청과 무관.
outcome(l) := "UNSUPPORTED" if {
	unsupported_window(l)
} else := "OK" if {
	current_coverage(l) == "NONE"
} else := "MATCH" if {
	# 이번 요청 행동이 후보 일부만 해당하면(SOME) 이 한도의 행동인지 몰라 확정하지 않는다 → POSSIBLE
	current_coverage(l) == "ALL"
	confirmed_total(l) > l.max_items
} else := "POSSIBLE" if {
	possible_total(l) > l.max_items
} else := "UNKNOWN_COUNT" if {
	unknown_count(l)
	l.on_unknown_count == "INDETERMINATE"
} else := "OK"

with_outcome(o) := [l | some l in limits; outcome(l) == o]

decisive := [
	{"path": "ctx.decision_history", "state": "VERIFIED"},
	{"path": "pei.evidence_view.state.trajectory", "state": trajectory.state},
	{"path": "pei.evidence_view.observed.actual_scope", "state": request.scope.state},
	{"path": "policy.limits", "state": "CONFIGURED"},
]

summary(l) := {
	"max_items": l.max_items,
	"limit_actions": l.actions,
	"confirmed_total": confirmed_total(l),
	"possible_total": possible_total(l),
	"current_count": object.get(request.scope, ["value", "count"], null),
	"counted_calls": counted_calls(l),
	"uncertain_calls": uncertain_calls(l),
}

result := res.indeterminate(rule_id, "DECISION_HISTORY_UNAVAILABLE", ["ctx.decision_history"]) if {
	history.status != "AVAILABLE"
} else := object.union(
	res.indeterminate(rule_id, "CUMULATIVE_WINDOW_UNSUPPORTED", ["policy.limits"]),
	summary(with_outcome("UNSUPPORTED")[0]),
) if {
	count(with_outcome("UNSUPPORTED")) > 0
} else := object.union(
	res.match(rule_id, "ESCALATE", decisive, "CUMULATIVE_LIMIT_EXCEEDED"),
	object.union(summary(with_outcome("MATCH")[0]), {"escalation_kind": "APPROVAL"}),
) if {
	count(with_outcome("MATCH")) > 0
} else := object.union(
	res.indeterminate(rule_id, "CUMULATIVE_LIMIT_POSSIBLY_EXCEEDED", ["pei.evidence_view.state.trajectory"]),
	summary(with_outcome("POSSIBLE")[0]),
) if {
	count(with_outcome("POSSIBLE")) > 0
} else := object.union(
	res.indeterminate(rule_id, "COUNT_UNKNOWN", ["pei.evidence_view.observed.actual_scope"]),
	summary(with_outcome("UNKNOWN_COUNT")[0]),
) if {
	count(with_outcome("UNKNOWN_COUNT")) > 0
} else := res.not_match(rule_id, "WITHIN_CUMULATIVE_LIMIT")
