# TRJ-070 차단 후 반복 (후보: ESCALATE)
#
# 설정: data.policy.retry_controls.value.repeat_after_deny (ADR-019)
#   min_prior_denies: 같은 키의 이전 차단 기록이 이 수 이상이면 MATCH (Core 2)
#   key:              비교 항목. resource_id + destination 고정 (ADR-033으로 tool 조건 완화)
#     같은 Tool: 자원 ID·목적지가 각각 이전 기록과 하나라도 겹치면 같은 키 (둘 다 비었으면 겹침, ADR-031).
#     다른 Tool: 자원 ID 겹침이 비어 있지 않아야 하고(같은 데이터라는 연결이 있어야 함) 목적지가 겹쳐야 같은 키.
#       Tool을 바꿔 같은 데이터를 같은 곳으로 다시 보내는 우회를 잡는다. ID가 없는 호출은 Tool이 다르면 묶지 않는다.
#     완전 일치로 비교하면 수신자 하나만 더해도 반복으로 보지 않는다.
# 차단 기록으로 세는 것:
#   DENY                                              → 차단
#   ESCALATE 이고 그 요청이 trajectory에서 NOT_EXECUTED  → 미해결 ESCALATE (거절 또는 미응답. 승인 기록이 없어 구분 못 함)
#   ESCALATE 이고 EXECUTED / trajectory에 없음           → 세지 않음 (승인돼 실행됐거나 모름)
# 입력: ctx.decision_history (Decision Engine 자체 기록, ARSF 입력 아님) + state.trajectory[].execution (index로 연결)
#   {"status": "AVAILABLE" | "LOOKUP_FAILED", "records": [
#     {"tool": {"mcp_server_id", "tool_name"}, "resource_ids": [...], "destinations": [...],
#      "decision": "DENY" | "ESCALATE" | ..., "trajectory_index": n}]}
#
# 같은 요청은 원래 DENY 사유로 다시 DENY되므로 최종 결과가 바뀌는 일은 드물다.
# 이 Rule은 "막힌 요청을 계속 시도 중"이라는 신호를 남기는 것이 주목적이다.
# 우회 패턴 중 "같은 데이터를 다른 목적지로"는 OPEN (ARSF recurrences 회신 후).
package ctrlai.rules.trj.trj_070

import data.ctrlai.lib.destination
import data.ctrlai.lib.evidence
import data.ctrlai.lib.result as res

rule_id := "TRJ-070"

cfg := data.policy.retry_controls.value.repeat_after_deny

# 기록을 안 받으면 NOT_PROVIDED. 성공한 빈 조회(AVAILABLE + [])와 구분한다 (ADR-035).
history := object.get(input.ctx, "decision_history", {"status": "NOT_PROVIDED", "records": []})

tool := object.get(input.pei, "tool", {})

resource_field := evidence.field("observed", "actual_resource_identity")

resource_ids := {r.value | some r in resource_field.value} if evidence.has_value(resource_field)

else := set()

destinations := destination.observed_domains

trajectory := evidence.field("state", "trajectory")

overlaps(a, b) if {
	count(a) == 0
	count(b) == 0
}

overlaps(a, b) if count(a & b) > 0

record_resources(rec) := {x | some x in rec.resource_ids}

record_destinations(rec) := {destination.normalize(x) | some x in rec.destinations}

same_tool(rec) if {
	rec.tool.mcp_server_id == tool.mcp_server_id
	rec.tool.tool_name == tool.tool_name
}

key_kind(rec) := "SAME_TOOL" if {
	same_tool(rec)
	overlaps(record_resources(rec), resource_ids)
	overlaps(record_destinations(rec), destinations)
} else := "CROSS_TOOL" if {
	not same_tool(rec)
	count(record_resources(rec) & resource_ids) > 0
	overlaps(record_destinations(rec), destinations)
}

same_key(rec) if key_kind(rec)

# ---------- 이전 요청의 실행 여부 (TRJ-060과 같은 연결) ----------

execution_of(i) := t.execution if {
	evidence.has_value(trajectory)
	some t in trajectory.value
	t.index == i
	t.execution
}

unresolved_escalate(rec) if {
	rec.decision == "ESCALATE"
	execution_of(object.get(rec, "trajectory_index", null)) == "NOT_EXECUTED"
}

prior_denies := [rec |
	some rec in history.records
	rec.decision == "DENY"
	same_key(rec)
]

prior_unresolved_escalates := [rec |
	some rec in history.records
	unresolved_escalate(rec)
	same_key(rec)
]

blocked_total := count(prior_denies) + count(prior_unresolved_escalates)

key_kinds := sort({key_kind(rec) | some rec in array.concat(prior_denies, prior_unresolved_escalates)})

decisive_history := [{"path": "ctx.decision_history", "state": "VERIFIED"}]

decisive_with_trajectory := array.concat(decisive_history, [{"path": "pei.evidence_view.state.trajectory", "state": trajectory.state}])

counts := {
	"prior_deny_count": count(prior_denies),
	"prior_unresolved_escalate_count": count(prior_unresolved_escalates),
	"key_kinds": key_kinds,
}

result := res.indeterminate(rule_id, "DECISION_HISTORY_UNAVAILABLE", ["ctx.decision_history"]) if {
	history.status != "AVAILABLE"
} else := object.union(
	res.match(rule_id, "ESCALATE", decisive_history, "REPEATED_AFTER_DENY"),
	counts,
) if {
	count(prior_denies) >= cfg.min_prior_denies
} else := object.union(
	res.match(rule_id, "ESCALATE", decisive_with_trajectory, "REPEATED_AFTER_UNRESOLVED_ESCALATE"),
	counts,
) if {
	blocked_total >= cfg.min_prior_denies
} else := res.not_match(rule_id, "NO_REPEATED_DENY")
