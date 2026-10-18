# TRJ-070 차단 후 반복 (후보: ESCALATE)
#
# 설정: data.policy.retry_controls.value.repeat_after_deny (ADR-019)
#   min_prior_denies: 같은 키의 이전 DENY가 이 수 이상이면 MATCH (Core 2)
#   key:              비교 항목. 현재 tool + resource_id + destination 고정
#     같은 Tool이고, 자원 ID·목적지가 각각 이전 기록과 하나라도 겹치면 같은 키로 본다 (둘 다 비었으면 겹침).
#     완전 일치로 비교하면 수신자 하나만 더해도 반복으로 보지 않는다.
# 입력: ctx.decision_history (Decision Engine 자체 기록, ARSF 입력 아님)
#   {"status": "AVAILABLE" | "LOOKUP_FAILED", "records": [
#     {"tool": {"mcp_server_id", "tool_name"}, "resource_ids": [...], "destinations": [...], "decision": "DENY"}]}
#
# 같은 요청은 원래 DENY 사유로 다시 DENY되므로 최종 결과가 바뀌는 일은 드물다.
# 이 Rule은 "막힌 요청을 계속 시도 중"이라는 신호를 남기는 것이 주목적이다.
# 우회 패턴(같은 데이터를 다른 목적지로)은 OPEN (ARSF recurrences 회신 후).
package ctrlai.rules.trj.trj_070

import data.ctrlai.lib.destination
import data.ctrlai.lib.evidence
import data.ctrlai.lib.result as res

rule_id := "TRJ-070"

cfg := data.policy.retry_controls.value.repeat_after_deny

history := object.get(input.ctx, "decision_history", {"status": "AVAILABLE", "records": []})

tool := object.get(input.pei, "tool", {})

resource_field := evidence.field("observed", "actual_resource_identity")

resource_ids := {r.value | some r in resource_field.value} if evidence.has_value(resource_field)

else := set()

destinations := destination.observed_domains

overlaps(a, b) if {
	count(a) == 0
	count(b) == 0
}

overlaps(a, b) if count(a & b) > 0

same_key(rec) if {
	rec.tool.mcp_server_id == tool.mcp_server_id
	rec.tool.tool_name == tool.tool_name
	overlaps({x | some x in rec.resource_ids}, resource_ids)
	overlaps({destination.normalize(x) | some x in rec.destinations}, destinations)
}

prior_denies := [rec |
	some rec in history.records
	rec.decision == "DENY"
	same_key(rec)
]

decisive := [{"path": "ctx.decision_history", "state": "VERIFIED"}]

result := res.indeterminate(rule_id, "DECISION_HISTORY_UNAVAILABLE", ["ctx.decision_history"]) if {
	history.status != "AVAILABLE"
} else := object.union(
	res.match(rule_id, "ESCALATE", decisive, "REPEATED_AFTER_DENY"),
	{"prior_deny_count": count(prior_denies)},
) if {
	count(prior_denies) >= cfg.min_prior_denies
} else := res.not_match(rule_id, "NO_REPEATED_DENY")
