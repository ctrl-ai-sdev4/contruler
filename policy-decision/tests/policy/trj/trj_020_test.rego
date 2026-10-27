package ctrlai.tests.trj.trj_020

import data.ctrlai.rules.trj.trj_020

f(value, state) := {"value": value, "state": state}

policy(sources) := {"bundle_version": "test", "external_content_controls": {"status": "AVAILABLE", "value": {"sources": sources}}}

all_sources := policy(["*/*"])

call(i, tool, execution) := {"index": i, "server": "mail", "tool": tool, "execution": execution}

row(i, role) := {"parameter": "file_id", "role": role, "from_index": i, "from_tool": "read"}

effects(exec, change) := {
	"execution_effect_candidates": f(exec, "ASSERTED"),
	"state_change_candidates": f(change, "ASSERTED"),
}

view(rows, calls, side_effect) := {
	"provenance": {"recurrences": f(rows, "OBSERVED")},
	"state": {"trajectory": f(calls, "OBSERVED")},
	"side_effect": side_effect,
}

read_then := [call(0, "read", "EXECUTED")]

eval(v, p) := r if {
	r := trj_020.result with input as {"pei": {"evidence_view": v}} with data.policy as p
}

test_content_from_read_used_for_delete_escalates if {
	r := eval(view([row(0, "CONTENT")], read_then, effects(["NONE"], ["DELETE_STATE"])), all_sources)
	r.status == "MATCH"
	r.candidate == "ESCALATE"
	r.reason_code == "EXTERNAL_CONTENT_USED_FOR_CHANGE"
	r.source_indexes == [0]
	r.parameters == ["file_id"]
}

test_execution_effect_escalates if {
	r := eval(view([row(0, "CONTENT")], read_then, effects(["RUN_CODE"], ["NONE"])), all_sources)
	r.status == "MATCH"
}

test_recurrence_channel_off_not_match if {
	v := json.patch(view([], read_then, effects(["NONE"], ["DELETE_STATE"])), [{"op": "replace", "path": "/provenance/recurrences", "value": f(null, "NO_EVIDENCE")}])
	r := eval(v, all_sources)
	r.status == "NOT_MATCH"
	r.reason_code == "RECURRENCE_NOT_OBSERVED"
}

test_no_recurrence_not_match if {
	r := eval(view([], read_then, effects(["NONE"], ["DELETE_STATE"])), all_sources)
	r.reason_code == "NO_EXTERNAL_CONTENT_USED"
}

# 사용자 자신의 계정 같은 SELF 인자는 외부 콘텐츠 사용으로 보지 않는다
test_self_role_ignored if {
	r := eval(view([row(0, "SELF")], read_then, effects(["NONE"], ["DELETE_STATE"])), all_sources)
	r.reason_code == "NO_EXTERNAL_CONTENT_USED"
}

test_trusted_source_not_counted if {
	r := eval(view([row(0, "CONTENT")], read_then, effects(["NONE"], ["DELETE_STATE"])), policy(["web/*"]))
	r.reason_code == "NO_EXTERNAL_CONTENT_USED"
}

test_source_pattern_matches_server_and_tool if {
	r := eval(view([row(0, "CONTENT")], read_then, effects(["NONE"], ["DELETE_STATE"])), policy(["mail/read"]))
	r.status == "MATCH"
}

test_not_executed_source_not_counted if {
	r := eval(view([row(0, "CONTENT")], [call(0, "read", "NOT_EXECUTED")], effects(["NONE"], ["DELETE_STATE"])), all_sources)
	r.reason_code == "NO_EXTERNAL_CONTENT_USED"
}

# 출처 호출이 잘려 trajectory에 없으면 비신뢰로 본다
test_source_missing_from_trajectory_counts_as_untrusted if {
	r := eval(view([row(7, "CONTENT")], read_then, effects(["NONE"], ["DELETE_STATE"])), policy(["web/*"]))
	r.status == "MATCH"
}

test_no_effect_not_match if {
	r := eval(view([row(0, "CONTENT")], read_then, effects(["NONE"], ["NONE"])), all_sources)
	r.status == "NOT_MATCH"
	r.reason_code == "NO_EXECUTION_OR_CHANGE"
}

# ASSUMED NONE은 "효과 없음"의 근거가 아니다 (ADR-037)
test_assumed_none_effect_indeterminate if {
	se := {
		"execution_effect_candidates": f(["NONE"], "ASSUMED"),
		"state_change_candidates": f(["NONE"], "ASSERTED"),
	}
	r := eval(view([row(0, "CONTENT")], read_then, se), all_sources)
	r.status == "INDETERMINATE"
	r.reason_code == "EFFECT_UNKNOWN"
}
