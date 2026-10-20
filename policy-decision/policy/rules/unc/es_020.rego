# UNC-ES-020 실행 결과 불명 상태의 위험한 재시도 (후보: ESCALATE)
#
# 설정: data.policy.retry_controls.value.non_idempotent
#   state_change_candidates_not: 현재 요청의 side_effect.state_change_candidates가 이 값들뿐이면 멱등
#     (다시 실행해도 추가 부작용 없음)으로 보고, 목록 밖 값이 하나라도 있으면 비멱등. Core ["NONE"]
#
# 입력:
#   ctx.decision_history.records: 이전 요청의 tool, resource_ids, destinations, trajectory_index, decision
#   state.trajectory[].execution: 이전 요청이 실제로 실행됐는지 (index로 기록과 연결)
#   현재 요청의 tool, observed.actual_resource_identity, observed.destination, side_effect.state_change_candidates
#
# 원본 조건:
#   ① 실행 불명: 연결된 trajectory 항목의 execution이 EXECUTION_UNKNOWN.
#      Timeout·error를 미실행으로 보지 않는다. DENY 기록·NOT_EXECUTED는 실행되지 않았으므로 제외.
#   ② 같은 대상의 재시도: 같은 Tool이고 대상이 겹친다. 같은 Tool만으로는 재시도로 보지 않는다.
#      대상 = 양쪽 다 자원 ID가 있으면 자원 ID로 비교, 둘 다 없으면 목적지로 비교, 한쪽만 있으면 비교 불가.
#      자원 ID가 다르면 목적지가 같아도 다른 대상 (환불 API처럼 목적지가 늘 같은 Tool이 있음).
#   ③ 비멱등: 위 설정.
#   ④ 중복 방지 근거: PEI에 멱등성 키·실행 확인 결과 필드가 없어 항상 확인 불가로 본다 (OPEN).
#
# 결과:
#   현재 요청이 멱등                                       → NOT_MATCH
#   세션 기록 조회 실패                                     → INDETERMINATE
#   ①②가 확인된 이전 요청 있음 + 비멱등                     → MATCH (ESCALATE)
#   ①②가 확인된 이전 요청 있음 + 멱등 여부 모름              → INDETERMINATE
#   같은 Tool의 이전 요청인데 ① 또는 ②를 판단 못 함          → INDETERMINATE
#   그 밖                                                  → NOT_MATCH
package ctrlai.rules.unc.es_020

import data.ctrlai.lib.destination
import data.ctrlai.lib.evidence
import data.ctrlai.lib.result as res

rule_id := "UNC-ES-020"

cfg := object.get(data.policy, ["retry_controls", "value", "non_idempotent"], null)

not_applicable if cfg == null

# 기록을 안 받으면 NOT_PROVIDED. 성공한 빈 조회(AVAILABLE + [])와 구분한다 (ADR-035).
history := object.get(input.ctx, "decision_history", {"status": "NOT_PROVIDED", "records": []})

trajectory := evidence.field("state", "trajectory")

tool := object.get(input.pei, "tool", {})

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

resource_field := evidence.field("observed", "actual_resource_identity")

resource_ids := {r.value | some r in resource_field.value; r.value != null} if evidence.has_value(resource_field)

else := set()

destinations := destination.observed_domains

# SAME | DIFFERENT | UNKNOWN
target(r) := "SAME" if {
	count(rec_ids(r)) > 0
	count(resource_ids) > 0
	count(rec_ids(r) & resource_ids) > 0
} else := "DIFFERENT" if {
	count(rec_ids(r)) > 0
	count(resource_ids) > 0
} else := "UNKNOWN" if {
	count(rec_ids(r)) + count(resource_ids) > 0
} else := "SAME" if {
	count(rec_dests(r) & destinations) > 0
} else := "DIFFERENT" if {
	count(rec_dests(r)) > 0
	count(destinations) > 0
} else := "UNKNOWN"

rec_ids(r) := {x | some x in object.get(r, "resource_ids", []); x != null}

rec_dests(r) := {destination.normalize(x) | some x in object.get(r, "destinations", [])}

# ---------- ① 실행 여부 ----------

# trajectory에 없거나 execution이 비어 있으면 UNLINKED
execution_of(i) := t.execution if {
	evidence.has_value(trajectory)
	some t in trajectory.value
	t.index == i
	t.execution
} else := "UNLINKED"

same_tool(server, name) if {
	server == tool.mcp_server_id
	name == tool.tool_name
}

prior := [r |
	some r in history.records
	r.decision != "DENY"
	same_tool(r.tool.mcp_server_id, r.tool.tool_name)
]

confirmed := sort([r.trajectory_index |
	some r in prior
	execution_of(r.trajectory_index) == "EXECUTION_UNKNOWN"
	target(r) == "SAME"
])

possible_record(r) if {
	execution_of(r.trajectory_index) == "EXECUTION_UNKNOWN"
	target(r) == "UNKNOWN"
}

possible_record(r) if {
	execution_of(r.trajectory_index) == "UNLINKED"
	target(r) != "DIFFERENT"
}

recorded_indices := {r.trajectory_index | some r in history.records}

# 세션 기록 없이 trajectory에만 있는 같은 Tool의 실행 불명 호출: 대상을 비교할 수 없다
unlinked_calls := [t.index |
	evidence.has_value(trajectory)
	some t in trajectory.value
	t.execution == "EXECUTION_UNKNOWN"
	same_tool(t.server, t.tool)
	not t.index in recorded_indices
	t.index != current_index
]

possible := sort(array.concat([r.trajectory_index | some r in prior; possible_record(r)], unlinked_calls))

decisive := [
	{"path": "state.trajectory[].execution", "state": trajectory.state},
	{"path": "ctx.decision_history", "state": "VERIFIED"},
	{"path": "side_effect.state_change_candidates", "state": state_change.state},
]

result := res.not_match(rule_id, "IDEMPOTENT_REQUEST") if {
	idempotent
} else := res.indeterminate(rule_id, "DECISION_HISTORY_UNAVAILABLE", ["ctx.decision_history"]) if {
	history.status != "AVAILABLE"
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
} else := res.not_match(rule_id, "NO_RETRY_AFTER_UNKNOWN_EXECUTION")
