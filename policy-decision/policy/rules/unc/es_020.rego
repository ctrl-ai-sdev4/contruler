# UNC-ES-020 실행 결과 불명 상태의 위험한 재시도 (후보: ESCALATE)
#
# 설정: data.policy.retry_controls.value.non_idempotent
#   state_change_candidates_not: 현재 요청의 side_effect.state_change_candidates가 이 값들뿐이면 멱등
#     (다시 실행해도 추가 부작용 없음)으로 보고, 목록 밖 값이 하나라도 있으면 비멱등. Core ["NONE"]
#
# 입력 (ADR-047: Engine 세션 기록 대신 ARSF trajectory만 읽음):
#   state.trajectory[]: 이전 호출의 server·tool, execution, observation.actual_resource_identity·destination
#   현재 요청의 tool, observed.actual_resource_identity, observed.destination, side_effect.state_change_candidates
#
# 원본 조건:
#   ① 실행 불명: 이전 호출의 execution이 EXECUTION_UNKNOWN.
#      Timeout·error를 미실행으로 보지 않는다. NOT_EXECUTED(차단 포함)는 실행되지 않았으므로 제외.
#   ② 같은 대상의 재시도: 같은 Tool이고 대상이 겹친다. 같은 Tool만으로는 재시도로 보지 않는다.
#      대상 = 양쪽 다 자원 ID가 있으면 자원 ID로 비교, 둘 다 없으면 목적지로 비교, 한쪽만 있으면 비교 불가.
#      자원 ID가 다르면 목적지가 같아도 다른 대상 (환불 API처럼 목적지가 늘 같은 Tool이 있음).
#   ③ 비멱등: 위 설정.
#   ④ 중복 방지 근거: PEI에 멱등성 키·실행 확인 결과 필드가 없어 항상 확인 불가로 본다 (OPEN).
#
# 결과:
#   현재 요청이 멱등                                       → NOT_MATCH
#   trajectory를 못 읽음                                   → INDETERMINATE (PRIOR_CALLS_UNKNOWN)
#   ①②가 확인된 이전 호출 있음 + 비멱등                     → MATCH (ESCALATE)
#   ①②가 확인된 이전 호출 있음 + 멱등 여부 모름              → INDETERMINATE
#   같은 Tool의 이전 호출인데 ① 또는 ②를 판단 못 함          → INDETERMINATE (RETRY_RELATION_UNKNOWN)
#     (execution 없음, observation 없음, 대상 한쪽만 관측)
#   앞부분 잘림 + 보이는 부분에 해당 없음                    → INDETERMINATE (PRIOR_CALLS_TRUNCATED)
#   그 밖                                                  → NOT_MATCH
package ctrlai.rules.unc.es_020

import data.ctrlai.lib.destination
import data.ctrlai.lib.evidence
import data.ctrlai.lib.history as hist
import data.ctrlai.lib.result as res

rule_id := "UNC-ES-020"

cfg := object.get(data.policy, ["retry_controls", "value", "non_idempotent"], null)

not_applicable if cfg == null

trajectory := hist.trajectory

current_index := object.get(input.pei, "trajectory_index", null)

# ---------- ③ 비멱등 ----------

state_change := evidence.field("side_effect", "state_change_candidates")

idempotent_values := {v | some v in cfg.state_change_candidates_not}

state_change_known if {
	evidence.has_value(state_change)
	count(state_change.value) > 0
}

non_idempotent if {
	state_change_known
	some v in state_change.value
	not v in idempotent_values
}

idempotent if {
	state_change_known
	not non_idempotent
}

# ---------- ② 대상 ----------

resource_ids := hist.current_resources

destinations := destination.observed_domains

# SAME | DIFFERENT | UNKNOWN
target(c) := "SAME" if {
	count(call_ids(c)) > 0
	count(resource_ids) > 0
	count(call_ids(c) & resource_ids) > 0
} else := "DIFFERENT" if {
	count(call_ids(c)) > 0
	count(resource_ids) > 0
} else := "UNKNOWN" if {
	count(call_ids(c)) + count(resource_ids) > 0
} else := "SAME" if {
	count(call_dests(c) & destinations) > 0
} else := "DIFFERENT" if {
	count(call_dests(c)) > 0
	count(destinations) > 0
} else := "UNKNOWN"

call_ids(c) := {r.value |
	f := hist.observation(c, "actual_resource_identity")
	evidence.has_value(f)
	some r in f.value
	r.value != null
}

call_dests(c) := {destination.normalize(d) |
	f := hist.observation(c, "destination")
	evidence.has_value(f)
	some d in f.value
}

# ---------- ① 실행 여부 ----------

prior := [c |
	some c in hist.calls
	c.index != current_index
	hist.tool_is(c.server, c.tool)
]

confirmed := sort([c.index |
	some c in prior
	hist.call_execution(c) == "EXECUTION_UNKNOWN"
	target(c) == "SAME"
])

# 실행 불명인데 대상 비교 불가, 또는 실행 여부가 없고 다른 대상이라고 확인되지 않음
possible_call(c) if {
	hist.call_execution(c) == "EXECUTION_UNKNOWN"
	target(c) == "UNKNOWN"
}

possible_call(c) if {
	not hist.call_execution(c) in {"EXECUTED", "NOT_EXECUTED", "EXECUTION_UNKNOWN"}
	target(c) != "DIFFERENT"
}

possible := sort([c.index | some c in prior; possible_call(c)])

decisive := [
	{"path": "state.trajectory[].execution", "state": trajectory.state},
	{"path": "side_effect.state_change_candidates", "state": state_change.state},
]

result := res.not_match(rule_id, "IDEMPOTENT_REQUEST") if {
	idempotent
} else := res.indeterminate(rule_id, "PRIOR_CALLS_UNKNOWN", ["state.trajectory"]) if {
	not evidence.has_value(trajectory)
} else := object.union(
	res.match(rule_id, "ESCALATE", decisive, "RETRY_AFTER_UNKNOWN_EXECUTION"),
	{"prior_calls": confirmed, "duplicate_protection": "NOT_PROVIDED"},
) if {
	count(confirmed) > 0
	non_idempotent
} else := object.union(
	res.indeterminate(rule_id, "IDEMPOTENCY_UNKNOWN", ["side_effect.state_change_candidates"]),
	{"prior_calls": confirmed},
) if {
	count(confirmed) > 0
} else := object.union(
	res.indeterminate(rule_id, "RETRY_RELATION_UNKNOWN", ["state.trajectory[].execution", "observed.actual_resource_identity"]),
	{"prior_calls": possible},
) if {
	count(possible) > 0
} else := res.indeterminate(rule_id, "PRIOR_CALLS_TRUNCATED", ["state.trajectory"]) if {
	hist.truncated
} else := res.not_match(rule_id, "NO_RETRY_AFTER_UNKNOWN_EXECUTION")
