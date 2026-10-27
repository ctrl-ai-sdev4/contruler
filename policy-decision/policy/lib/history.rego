# 세션 기록(ctx.decision_history)과 trajectory 실행 상태 읽기. 세션 기록은 TRJ-070만 읽는다 (TRJ-060·UNC-ES-020은 trajectory, ADR-044·047).
#
# records: {"status": "AVAILABLE" | "LOOKUP_FAILED" | "NOT_PROVIDED", "records": [...]}
#   안 받으면 NOT_PROVIDED. 성공한 빈 조회(AVAILABLE + [])와 구분한다 (ADR-035).
#   기록 형식은 audit/history.py가 만든다: tool, trajectory_index, resource_ids, destinations, carried_ids,
#   recurrence_sources, decision.
# execution_of(i): 기록의 trajectory_index를 state.trajectory[].execution에 연결한다.
#   trajectory에 없거나 execution이 비어 있으면 UNLINKED (가장 보수적인 값).
package ctrlai.lib.history

import data.ctrlai.lib.evidence

records := object.get(input.ctx, "decision_history", {"status": "NOT_PROVIDED", "records": []})

trajectory := evidence.field("state", "trajectory")

# ---------- 이전 호출 (state.trajectory[]) ----------
# TRJ-030·050이 공유한다. observation은 그 호출의 observed.* (EV 요청서 v3 요청 1).

calls := trajectory.value if evidence.has_value(trajectory)

else := []

# ARSF가 앞부분을 잘라 보냄 (EV 요청서 v3 요청 1). 잘린 호출은 모름으로 본다.
truncated := object.get(trajectory, "truncated", false) == true

no_evidence := {"value": null, "state": "NO_EVIDENCE"}

observation(c, name) := object.get(object.get(c, "observation", {}), name, no_evidence)

call_execution(c) := object.get(c, "execution", "NOT_PROVIDED")

# 실행됐을 수 있는 이전 호출에 observation이 없음 (요청 1 이전 ARSF)
observation_missing if {
	some c in calls
	call_execution(c) != "NOT_EXECUTED"
	not is_object(object.get(c, "observation", null))
}

execution_of(i) := t.execution if {
	evidence.has_value(trajectory)
	some t in trajectory.value
	t.index == i
	t.execution
} else := "UNLINKED"

tool := object.get(input.pei, "tool", {})

tool_is(server, name) if {
	server == tool.mcp_server_id
	name == tool.tool_name
}

same_tool(rec) if tool_is(rec.tool.mcp_server_id, rec.tool.tool_name)

record_resources(rec) := {x | some x in object.get(rec, "resource_ids", []); x != null}

resource_field := evidence.field("observed", "actual_resource_identity")

current_resources := {r.value | some r in resource_field.value; r.value != null} if evidence.has_value(resource_field)

else := set()
