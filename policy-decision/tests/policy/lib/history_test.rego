package ctrlai.tests.lib.history

import data.ctrlai.lib.history

f(value, state) := {"value": value, "state": state}

tool := {"mcp_server_id": "pay", "tool_name": "refund", "state": "OBSERVED"}

traj := f([{"index": 0, "server": "pay", "tool": "refund", "execution": "EXECUTED"}, {"index": 1, "server": "pay", "tool": "refund"}], "OBSERVED")

base := {"pei": {"tool": tool, "evidence_view": {"state": {"trajectory": traj}}}, "ctx": {}}

test_missing_history_is_not_provided if {
	h := history.records with input as base
	h.status == "NOT_PROVIDED"
	h.records == []
}

test_execution_of_links_by_index if {
	history.execution_of(0) == "EXECUTED" with input as base
}

# index가 없거나 execution이 비어 있으면 UNLINKED. 세 Rule(TRJ-060·070, UNC-ES-020)이 같은 값을 쓴다.
test_execution_of_unlinked if {
	history.execution_of(1) == "UNLINKED" with input as base
	history.execution_of(9) == "UNLINKED" with input as base
}

test_execution_of_unlinked_without_trajectory if {
	history.execution_of(0) == "UNLINKED" with input as {"pei": {"tool": tool, "evidence_view": {}}, "ctx": {}}
}

test_same_tool if {
	history.same_tool({"tool": {"mcp_server_id": "pay", "tool_name": "refund"}}) with input as base
	not history.same_tool({"tool": {"mcp_server_id": "pay", "tool_name": "charge"}}) with input as base
}

test_record_resources_drops_null if {
	history.record_resources({"resource_ids": ["a", null, "b"]}) == {"a", "b"}
	history.record_resources({}) == set()
}

test_current_resources_drops_null if {
	v := {"observed": {"actual_resource_identity": f([{"value": "r1"}, {"value": null}], "OBSERVED")}}
	history.current_resources == {"r1"} with input as {"pei": {"tool": tool, "evidence_view": v}, "ctx": {}}
	history.current_resources == set() with input as base
}
