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

# 앞 호출의 사전 관측 (ARSF state.trajectory[].observation)
obs(domains, egress) := {
	"destination": f(domains, "OBSERVED"),
	"actual_egress": f(egress, "OBSERVED"),
}

# 목적지가 관측된 실행 호출 (보내기·초안)
sent(i, domains, egress) := {"index": i, "tool": "send", "execution": "EXECUTED", "returned_sensitivity": null, "observation": obs(domains, egress)}

# 목적지 인자가 없는 실행 호출. egress는 프로필에서 온 값 (ARSF가 SYNTHETIC으로 채움)
searched(i, egress) := {"index": i, "tool": "search", "execution": "EXECUTED", "returned_sensitivity": [], "observation": {
	"destination": f(null, "NO_EVIDENCE"),
	"actual_egress": f(egress, "OBSERVED"),
}}

cap(egress) :=f({"actual_action": [], "actual_resource": [], "actual_data": [], "actual_scope": [], "actual_egress": egress}, "OBSERVED")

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
	# 기밀을 든 채 외부로 보낸 호출이 이미 실행됨 → 같은 등급은 다시 묻지 않는다
	calls := array.concat(confidential, [sent(1, ["outside.test"], ["EXTERNAL_CAPABLE"])])
	r := eval(view(["outside.test"], [], calls, ["INTERNAL_ONLY", "EXTERNAL_CAPABLE"]))
	r.status == "NOT_MATCH"
	r.reason_code == "EGRESS_ALREADY_OPEN"
}

test_unknown_egress_in_session_counts_as_open if {
	calls := array.concat(confidential, [sent(1, ["outside.test"], ["UNKNOWN"])])
	r := eval(view(["outside.test"], [], calls, ["UNKNOWN"]))
	r.reason_code == "EGRESS_ALREADY_OPEN"
}

# ---------- 앞 외부 전송은 "목적지가 관측된 실행 호출"만, 그때 가진 등급까지만 덮는다 ----------

# 목적지 인자 없는 호출(검색 등)은 egress가 EXTERNAL_CAPABLE이어도 세션을 열지 않는다.
# 실측: notion-search가 프로필 값 EXTERNAL_CAPABLE로 세션을 열어 기밀 외부 초안이 허용됨 (AWS 20261128_094857_b93894)
test_destinationless_external_capable_call_does_not_open if {
	calls := [searched(0, ["EXTERNAL_CAPABLE"]), read(1, [lv("CONFIDENTIAL")])]
	r := eval(view(["outside.test"], [], calls, ["EXTERNAL_CAPABLE"]))
	r.status == "MATCH"
	r.reason_code == "FIRST_EXTERNAL_EGRESS_WITH_HELD_DATA"
}

# 아무것도 없이 보낸 뒤 기밀을 새로 쥐면 다시 묻는다
test_send_before_holding_does_not_cover_new_level if {
	calls := [sent(0, ["outside.test"], ["EXTERNAL_CAPABLE"]), read(1, [lv("CONFIDENTIAL")])]
	r := eval(view(["outside.test"], [], calls, ["EXTERNAL_CAPABLE"]))
	r.status == "MATCH"
	r.held_level == "CONFIDENTIAL"
}

# 전송 호출이 돌려준 자기 결과(공유·초안 응답)는 새로 쥔 데이터로 치지 않는다
test_send_own_result_is_covered_by_that_send if {
	s := object.union(sent(0, ["outside.test"], ["EXTERNAL_CAPABLE"]), {"returned_sensitivity": [lv("CONFIDENTIAL")]})
	r := eval(view(["outside.test"], [], [s], ["EXTERNAL_CAPABLE"]))
	r.reason_code == "EGRESS_ALREADY_OPEN"
}

# 기밀을 든 채 보낸 뒤 더 높은 등급을 쥐면 다시 묻는다
test_higher_level_after_send_asks_again if {
	calls := [read(0, [lv("CONFIDENTIAL")]), sent(1, ["outside.test"], ["EXTERNAL_CAPABLE"]), read(2, [lv("RESTRICTED")])]
	r := eval(view(["outside.test"], [], calls, ["EXTERNAL_CAPABLE"]))
	r.status == "MATCH"
	r.held_level == "RESTRICTED"
}

# 사내로만 보낸 호출은 세션을 열지 않는다
test_internal_send_does_not_open if {
	calls := array.concat(confidential, [sent(1, ["corp.test"], ["INTERNAL_ONLY"])])
	r := eval(view(["outside.test"], [], calls, ["INTERNAL_ONLY"]))
	r.status == "MATCH"
}

# 실행 여부를 모르는 전송은 연 것으로 치지 않는다 (위험을 낮추는 쪽 근거라서)
test_execution_unknown_send_does_not_open if {
	s := object.union(sent(1, ["outside.test"], ["EXTERNAL_CAPABLE"]), {"execution": "EXECUTION_UNKNOWN"})
	r := eval(view(["outside.test"], [], array.concat(confidential, [s]), ["EXTERNAL_CAPABLE"]))
	r.status == "MATCH"
}

# ---------- 목적지별 승인 범위 (ADR-066): 앞 전송이 이번 목적지를 모두 덮어야 열린 것 ----------

# 기밀을 든 채 A로 보낸 뒤 처음 보는 B로 보냄 → 다시 묻는다 (AWS 20261129_103829_fe0aa9 모양)
test_new_destination_after_send_asks_again if {
	calls := array.concat(confidential, [sent(1, ["outside.test"], ["EXTERNAL_CAPABLE"])])
	r := eval(view(["other.test"], [], calls, ["EXTERNAL_CAPABLE"]))
	r.status == "MATCH"
	r.reason_code == "FIRST_EXTERNAL_EGRESS_WITH_HELD_DATA"
}

# 목적지 여러 개 중 하나라도 새 곳이면 다시 묻는다
test_one_new_among_several_destinations_asks_again if {
	calls := array.concat(confidential, [sent(1, ["outside.test"], ["EXTERNAL_CAPABLE"])])
	r := eval(view(["outside.test", "other.test"], [], calls, ["EXTERNAL_CAPABLE"]))
	r.status == "MATCH"
}

# 비교는 정규화 뒤 같은 값 (대소문자·끝 점)
test_same_destination_after_normalization_is_covered if {
	calls := array.concat(confidential, [sent(1, ["Outside.Test."], ["EXTERNAL_CAPABLE"])])
	r := eval(view(["outside.test"], [], calls, ["EXTERNAL_CAPABLE"]))
	r.reason_code == "EGRESS_ALREADY_OPEN"
}

# 하위 도메인은 다른 곳이다
test_subdomain_is_a_new_destination if {
	calls := array.concat(confidential, [sent(1, ["outside.test"], ["EXTERNAL_CAPABLE"])])
	r := eval(view(["mail.outside.test"], [], calls, ["EXTERNAL_CAPABLE"]))
	r.status == "MATCH"
}

# 앞 전송 여럿이 합쳐서 덮으면 열린 것
test_several_prior_sends_together_cover if {
	calls := array.concat(confidential, [
		sent(1, ["outside.test"], ["EXTERNAL_CAPABLE"]),
		sent(2, ["other.test"], ["EXTERNAL_CAPABLE"]),
	])
	r := eval(view(["outside.test", "other.test"], [], calls, ["EXTERNAL_CAPABLE"]))
	r.reason_code == "EGRESS_ALREADY_OPEN"
}

# 목적지마다 그때 든 등급까지만 덮는다: A는 기밀일 때, B는 제한일 때 보냄 → 제한을 든 채 A로 보내면 다시 묻는다
test_coverage_level_is_per_destination if {
	calls := [
		read(0, [lv("CONFIDENTIAL")]),
		sent(1, ["outside.test"], ["EXTERNAL_CAPABLE"]),
		read(2, [lv("RESTRICTED")]),
		sent(3, ["other.test"], ["EXTERNAL_CAPABLE"]),
	]
	r := eval(view(["outside.test"], [], calls, ["EXTERNAL_CAPABLE"]))
	r.status == "MATCH"
	r.held_level == "RESTRICTED"
	r2 := eval(view(["other.test"], [], calls, ["EXTERNAL_CAPABLE"]))
	r2.reason_code == "EGRESS_ALREADY_OPEN"
}

# 이번 목적지를 못 읽으면 덮는지 알 수 없다 → 앞 전송이 있어도 묻는다 (앞 전송이 없을 때와 같은 결과)
test_unobserved_destination_after_send_is_indeterminate if {
	calls := array.concat(confidential, [sent(1, ["outside.test"], ["EXTERNAL_CAPABLE"])])
	v := json.patch(view(["x"], [], calls, ["EXTERNAL_CAPABLE"]), [{"op": "replace", "path": "/observed/destination", "value": f(null, "NO_EVIDENCE")}])
	r := eval(v)
	r.status == "INDETERMINATE"
	r.reason_code == "DESTINATION_UNOBSERVED"
}

# 식별자 목적지(Chat space_id 등)는 trajectory에 없어 앞 전송과 비교할 수 없다 → 덮인 것으로 보지 않는다
test_identifier_destination_is_not_covered if {
	calls := array.concat(confidential, [sent(1, ["outside.test"], ["EXTERNAL_CAPABLE"])])
	v := json.patch(view(["x"], [], calls, ["EXTERNAL_CAPABLE"]), [
		{"op": "replace", "path": "/observed/destination", "value": f(null, "NO_EVIDENCE")},
		{"op": "add", "path": "/observed/destination_targets", "value": f([{"parameter": "space", "value": "spaces/X"}], "OBSERVED")},
	])
	r := eval(v)
	r.status == "MATCH"
	r.destination_classes == ["UNKNOWN"]
}

# 앞부분이 잘린 trajectory는 호출별로 못 보므로 세션 egress 합집합으로 판단한다 (예전 방식)
test_truncated_trajectory_falls_back_to_session_egress if {
	v := json.patch(view(["outside.test"], [], confidential, ["EXTERNAL_CAPABLE"]), [{"op": "add", "path": "/state/trajectory/truncated", "value": true}])
	r := eval(v)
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
