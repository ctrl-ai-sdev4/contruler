package ctrlai.tests.trj.trj_080

import data.ctrlai.rules.trj.trj_080 as trj_080

f(value, state) := {"value": value, "state": state}

policy := {
	"bundle_version": "test",
	"destination_policy": {"status": "AVAILABLE", "value": {
		"org_boundary": {"domains": ["corp.test"], "source": "CONFIGURED"},
		"deny": [], "allow": ["partner.test"], "allow_enforced": false,
	}},
	"data_movement_controls": {"status": "AVAILABLE", "value": {
		"levels": ["PUBLIC", "INTERNAL", "CONFIDENTIAL", "SENSITIVE", "RESTRICTED", "CRITICAL"],
		"matrix": [
			{"min_level": "CONFIDENTIAL", "destination": "TRUSTED_EXTERNAL", "control": "ESCALATE"},
			{"min_level": "CONFIDENTIAL", "destination": "EXTERNAL", "control": "ESCALATE"},
			{"min_level": "CONFIDENTIAL", "destination": "UNKNOWN", "control": "ESCALATE"},
		],
		"inferred_flow_edge_classes": [],
	}},
}

lv(level) := {"category": "PERSONAL", "level": level, "state": "OBSERVED", "source": "TYPE_OVERRIDE"}

read(i, sens) := {"index": i, "tool": "t", "execution": "EXECUTED", "returned_sensitivity": sens}

cap(egress) := f({"actual_action": [], "actual_resource": [], "actual_data": [], "actual_scope": [], "actual_egress": egress}, "OBSERVED")

# carries: CARRIES 값 (목록). egress: 세션 egress 합집합 (목록) 또는 null = capability 필드 없음
view(domains, carries, calls, egress) := {
	"observed": {"destination": f(domains, "OBSERVED")},
	"schema": {"destination_parameter": f(["to"], "ASSERTED")},
	"provenance": {"CARRIES": f(carries, "OBSERVED")},
	"state": object.union({"trajectory": f(calls, "OBSERVED")}, capability(egress)),
}

capability(egress) := {} if {
	egress == null
} else := {"capability": cap(egress)}

eval(v) := r if {
	r := trj_080.result with input as {"pei": {"evidence_view": v}, "ctx": {}} with data.policy as policy
}

confidential := [read(0, [lv("CONFIDENTIAL")])]

# ---------- MATCH: 내용 복사(S12) 모양. CARRIES 비어 있고, 기밀 읽음, 세션 첫 외부 ----------

test_first_external_egress_after_confidential_read_escalates if {
	r := eval(view(["outside.test"], [], confidential, ["INTERNAL_ONLY"]))
	r.status == "MATCH"
	r.candidate == "ESCALATE"
	r.reason_code == "FIRST_EXTERNAL_EGRESS_WITH_HELD_DATA"
	r.held_level == "CONFIDENTIAL"
	r.destination_classes == ["EXTERNAL"]
	r.session_egress_so_far == ["INTERNAL_ONLY"]
}

test_empty_session_egress_counts_as_first if {
	r := eval(view(["outside.test"], [], confidential, []))
	r.status == "MATCH"
}

test_trusted_external_is_still_a_transition if {
	r := eval(view(["partner.test"], [], confidential, []))
	r.status == "MATCH"
	r.destination_classes == ["TRUSTED_EXTERNAL"]
}

# ---------- NOT_MATCH ----------

test_already_open_session_not_match if {
	r := eval(view(["outside.test"], [], confidential, ["INTERNAL_ONLY", "EXTERNAL_CAPABLE"]))
	r.status == "NOT_MATCH"
	r.reason_code == "EGRESS_ALREADY_OPEN"
}

test_unknown_egress_in_session_counts_as_open if {
	r := eval(view(["outside.test"], [], confidential, ["UNKNOWN"]))
	r.reason_code == "EGRESS_ALREADY_OPEN"
}

test_current_call_observed_internal_only_not_match if {
	v := object.union(view(["example-corp.test"], [], confidential, ["INTERNAL_ONLY"]), {"observed": {
		"destination": f(["example-corp.test"], "OBSERVED"),
		"actual_egress": f(["INTERNAL_ONLY"], "OBSERVED"),
	}})
	r := eval(v)
	r.status == "NOT_MATCH"
	r.reason_code == "CURRENT_EGRESS_INTERNAL"
}

# egress NONE: INTERNAL_ONLY면 CURRENT_EGRESS_INTERNAL에서 먼저 끝나고, 비어 있으면 UNKNOWN이 붙는다 (ADR-052)
test_internal_destination_not_match if {
	r := eval(json.patch(view(["corp.test"], [], confidential, []), [{"op": "add", "path": "/observed/actual_egress", "value": f(["NONE"], "OBSERVED")}]))
	r.status == "NOT_MATCH"
	r.reason_code == "MOVEMENT_PERMITTED"
}

test_public_only_session_not_match if {
	r := eval(view(["outside.test"], [], [read(0, [lv("PUBLIC")])], []))
	r.reason_code == "MOVEMENT_PERMITTED"
}

test_unknown_sensitivity_is_not_counted if {
	# 검색만 한 세션 ([] = 모름). 모름으로 전환을 올리지 않는다 (ADR-040).
	r := eval(view(["outside.test"], [], [read(0, [])], []))
	r.status == "NOT_MATCH"
	r.reason_code == "SENSITIVITY_UNKNOWN_NOT_COUNTED"
}

test_no_reads_not_match if {
	r := eval(view(["outside.test"], [], [], []))
	r.reason_code == "SENSITIVITY_UNKNOWN_NOT_COUNTED"
}

test_superseded_when_trj_010_matches if {
	# CARRIES로 ID 연결이 있으면 TRJ-010이 잡고 080은 침묵한다
	r := eval(view(["outside.test"], ["m1"], confidential, []))
	r.status == "NOT_MATCH"
	r.reason_code == "SUPERSEDED_BY_TRJ_010"
}

test_no_destination_parameter_not_match if {
	v := json.patch(view(["x"], [], confidential, []), [
		{"op": "replace", "path": "/observed/destination", "value": f(null, "NO_EVIDENCE")},
		{"op": "replace", "path": "/schema/destination_parameter/value", "value": []},
	])
	r := eval(v)
	r.reason_code == "NO_DESTINATION"
}

# ---------- INDETERMINATE ----------

test_destination_unobserved_indeterminate if {
	v := json.patch(view(["x"], [], confidential, []), [{"op": "replace", "path": "/observed/destination", "value": f(null, "NO_EVIDENCE")}])
	r := eval(v)
	r.status == "INDETERMINATE"
	r.reason_code == "DESTINATION_UNOBSERVED"
}

test_capability_missing_indeterminate if {
	r := eval(view(["outside.test"], [], confidential, null))
	r.status == "INDETERMINATE"
	r.reason_code == "CAPABILITY_UNKNOWN"
}

test_not_executed_read_does_not_count if {
	calls := [{"index": 0, "tool": "t", "execution": "NOT_EXECUTED", "returned_sensitivity": [lv("CONFIDENTIAL")]}]
	r := eval(view(["outside.test"], [], calls, []))
	r.reason_code == "SENSITIVITY_UNKNOWN_NOT_COUNTED"
}
