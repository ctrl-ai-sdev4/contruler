# TRJ-050 이미 바꾼 자원을 되돌릴 수 없게 함 (후보: ESCALATE)
#
# 무엇을 보는가: "앞 호출이 이 자원을 이미 바꿨고(수정·삭제, 실행됨), 이번 호출이 같은 자원을 삭제한다."
#   예: 메일을 휴지통으로 → 같은 메일 영구 삭제. 파일 수정 → 같은 파일 삭제.
# 무엇을 주장하지 않는가: 복구가 불가능해졌다는 것. 복구·백업 상태는 입력에 없다. 그래서 후보는 ESCALATE다.
#   원본 TRJ-050 "DELETE만으로 MATCH하지 않음": 삭제 횟수만 세지 않고, 같은 자원으로 연결될 때만 본다.
#
# 설정: irreversible_change_controls
#   prior_change_actions: 이전 호출에서 "상태 변경"으로 보는 행동 범주 (Core: UPDATE, DELETE)
#   current_actions:      이번 호출에서 "되돌리기 어렵게 하는 변경"으로 보는 행동 범주 (Core: DELETE)
#
# 입력:
#   state.trajectory[]                  execution, observation.actual_action·actual_resource_identity, static_action
#                                       (EV 요청서 v3 요청 1)
#   observed.actual_action, schema.static_action, observed.actual_resource_identity  이번 호출
#
# 행동 판정은 lib/request.rego와 같다 (ADR-020): actual_action, 없으면 static_action 범주가 하나일 때만 확정.
#   static_action 범주가 여럿이고 actual_action이 없으면 세지 않는다 (ADR-041: 확정된 행동만 셈).
#
# 결과:
#   이번 호출이 확정된 current_actions가 아님      → NOT_MATCH (NOT_IRREVERSIBLE_CHANGE)
#   trajectory를 못 읽음                          → INDETERMINATE (PRIOR_CALLS_UNKNOWN)
#   EXECUTED 상태 변경과 같은 자원                  → MATCH (ESCALATE, PRIOR_CHANGE_ON_SAME_RESOURCE)
#   실행 여부 모름(EXECUTION_UNKNOWN·없음)인 상태 변경과 같은 자원 → INDETERMINATE (CHANGE_EXECUTION_UNKNOWN)
#   이전 호출에 observation 없음                  → INDETERMINATE (PRIOR_OBSERVATION_MISSING)
#   trajectory 앞부분이 잘림 (truncated)          → INDETERMINATE (PRIOR_CALLS_TRUNCATED) 잘린 곳에 같은 자원 변경이 있을 수 있음
#   EXECUTED 상태 변경은 있는데 이번 자원을 못 읽음  → INDETERMINATE (RESOURCE_UNOBSERVED)
#   그 밖                                         → NOT_MATCH (NO_PRIOR_CHANGE)
#
# 미구현: 서로 다른 자원의 연결(원본 예시 "삭제 → 백업 삭제"), 복구 상태, 승인 기록(ctx.approvals).
package ctrlai.rules.trj.trj_050

import data.ctrlai.lib.evidence
import data.ctrlai.lib.history
import data.ctrlai.lib.request
import data.ctrlai.lib.result as res

rule_id := "TRJ-050"

cfg := data.policy.irreversible_change_controls.value

trajectory := history.trajectory

calls := history.calls

# ---------- 이번 호출 ----------

current_change if {
	request.action_confirmed
	some a in request.actions
	a in cfg.current_actions
}

current_resources := history.current_resources

# ---------- 이전 호출 ----------

changed(c) if {
	actual := history.observation(c, "actual_action")
	static := object.get(c, "static_action", history.no_evidence)
	request.confirmed_from(actual, static)
	some a in request.actions_from(actual, static)
	a in cfg.prior_change_actions
}

resources(c) := {r.value |
	f := history.observation(c, "actual_resource_identity")
	evidence.has_value(f)
	some r in f.value
	r.value != null
}

changes := [c | some c in calls; changed(c)]

same(c) := resources(c) & current_resources

hits := [c | some c in changes; history.call_execution(c) == "EXECUTED"; count(same(c)) > 0]

unsure := [c | some c in changes; not history.call_execution(c) in {"EXECUTED", "NOT_EXECUTED"}; count(same(c)) > 0]

executed_change if {
	some c in changes
	history.call_execution(c) == "EXECUTED"
}

decisive := [
	{"path": "pei.evidence_view.state.trajectory", "state": trajectory.state},
	request.action_decisive,
	{"path": "pei.evidence_view.observed.actual_resource_identity", "state": history.resource_field.state},
]

result := res.not_match(rule_id, "NOT_IRREVERSIBLE_CHANGE") if {
	not current_change
} else := res.indeterminate(rule_id, "PRIOR_CALLS_UNKNOWN", ["pei.evidence_view.state.trajectory"]) if {
	not evidence.has_value(trajectory)
} else := object.union(
	res.match(rule_id, "ESCALATE", decisive, "PRIOR_CHANGE_ON_SAME_RESOURCE"),
	{
		"escalation_kind": "APPROVAL",
		"change_indexes": sort([c.index | some c in hits]),
		"resources": sort([r | some c in hits; some r in same(c)]),
	},
) if {
	count(hits) > 0
} else := res.indeterminate(rule_id, "CHANGE_EXECUTION_UNKNOWN", ["pei.evidence_view.state.trajectory[].execution"]) if {
	count(unsure) > 0
} else := res.indeterminate(rule_id, "PRIOR_OBSERVATION_MISSING", ["pei.evidence_view.state.trajectory[].observation"]) if {
	history.observation_missing
} else := res.indeterminate(rule_id, "PRIOR_CALLS_TRUNCATED", ["pei.evidence_view.state.trajectory"]) if {
	history.truncated
} else := res.indeterminate(rule_id, "RESOURCE_UNOBSERVED", ["pei.evidence_view.observed.actual_resource_identity"]) if {
	executed_change
	count(current_resources) == 0
} else := res.not_match(rule_id, "NO_PRIOR_CHANGE")
