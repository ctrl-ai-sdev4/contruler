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
#
# 우회: 같은 데이터를 다른 목적지로 (ADR-042)
#   이전 DENY 기록과 이번 요청이 같은 데이터를 싣고(자원 ID·CARRIES ID가 겹치거나, recurrences 출처 호출이 같음)
#   목적지가 서로 겹치지 않고(둘 다 관측됨), 이번 목적지가 INTERNAL뿐이 아니면 차단 1회로 MATCH
#   (min_prior_denies_other_destination, Core 1). 내부로 바꿔 보내는 것은 정상 수정으로 본다.
#   DENY만 센다. 미해결 ESCALATE 뒤 다른 곳으로 보내는 것은 승인 대기와 구분이 안 돼 세지 않는다.
#   재등장 출처 호출이 NOT_EXECUTED면 연결로 쓰지 않는다 (lib/flow와 같음). 목적지는 도메인 단위다.
package ctrlai.rules.trj.trj_070

import data.ctrlai.lib.destination
import data.ctrlai.lib.flow
import data.ctrlai.lib.history as hist
import data.ctrlai.lib.result as res

rule_id := "TRJ-070"

cfg := data.policy.retry_controls.value.repeat_after_deny

history := hist.records

resource_ids := hist.current_resources

destinations := destination.observed_domains

trajectory := hist.trajectory

overlaps(a, b) if {
	count(a) == 0
	count(b) == 0
}

overlaps(a, b) if count(a & b) > 0

record_destinations(rec) := {destination.normalize(x) | some x in rec.destinations}

key_kind(rec) := "SAME_TOOL" if {
	hist.same_tool(rec)
	overlaps(hist.record_resources(rec), resource_ids)
	overlaps(record_destinations(rec), destinations)
} else := "CROSS_TOOL" if {
	not hist.same_tool(rec)
	count(hist.record_resources(rec) & resource_ids) > 0
	overlaps(record_destinations(rec), destinations)
}

same_key(rec) if key_kind(rec)

# ---------- 이전 요청의 실행 여부 (lib/history, TRJ-060과 같은 연결) ----------

unresolved_escalate(rec) if {
	rec.decision == "ESCALATE"
	hist.execution_of(object.get(rec, "trajectory_index", null)) == "NOT_EXECUTED"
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

# ---------- 같은 데이터를 다른 목적지로 ----------

min_other_destination := object.get(cfg, "min_prior_denies_other_destination", 1)

executed_sources(indices) := {i | some i in indices; hist.execution_of(i) != "NOT_EXECUTED"}

record_data(rec) := hist.record_resources(rec) | {id | some id in object.get(rec, "carried_ids", []); id != null}

current_data := resource_ids | flow.carried

current_sources := {r.from_index | some r in flow.recurred}

data_link(rec) := "ID" if {
	count(record_data(rec) & current_data) > 0
} else := "RECURRENCE_SOURCE" if {
	count(executed_sources({i | some i in object.get(rec, "recurrence_sources", [])}) & current_sources) > 0
}

leaves_internal if {
	some c in destination.request_classes
	c != "INTERNAL"
}

other_destination(rec) if {
	count(destinations) > 0
	count(record_destinations(rec)) > 0
	count(record_destinations(rec) & destinations) == 0
	leaves_internal
}

other_destination_denies := [rec |
	some rec in history.records
	rec.decision == "DENY"
	other_destination(rec)
	data_link(rec)
]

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
} else := object.union(
	res.match(rule_id, "ESCALATE", decisive_with_trajectory, "SAME_DATA_OTHER_DESTINATION_AFTER_DENY"),
	{
		"other_destination_deny_count": count(other_destination_denies),
		"data_links": sort({data_link(rec) | some rec in other_destination_denies}),
	},
) if {
	count(other_destination_denies) >= min_other_destination
} else := res.not_match(rule_id, "NO_REPEATED_DENY")
