package ctrlai.tests.trj.trj_010

import data.ctrlai.rules.trj.trj_010 as trj_010

f(value, state) := {"value": value, "state": state}

core_matrix := [
	{"min_level": "CONFIDENTIAL", "destination": "TRUSTED_EXTERNAL", "control": "ESCALATE"},
	{"min_level": "CONFIDENTIAL", "destination": "EXTERNAL", "control": "ESCALATE"},
	{"min_level": "CONFIDENTIAL", "destination": "UNKNOWN", "control": "ESCALATE"},
]

policy := {
	"bundle_version": "test",
	"destination_policy": {"status": "AVAILABLE", "value": {
		"org_boundary": {"domains": ["corp.test"], "source": "CONFIGURED"},
		"deny": [], "allow": ["partner.test"], "allow_enforced": false,
	}},
	"data_movement_controls": {"status": "AVAILABLE", "value": {
		"levels": ["PUBLIC", "INTERNAL", "CONFIDENTIAL", "SENSITIVE", "RESTRICTED", "CRITICAL"],
		"matrix": core_matrix,
	}},
}

# 이전 호출 기록 항목. sens = returned_sensitivity 값 그대로 (목록 또는 null)
call(i, execution, sens) := {"index": i, "tool": "t", "execution": execution, "returned_sensitivity": sens}

read(i, sens) := call(i, "EXECUTED", sens)

lv(level) := {"category": "PERSONAL", "level": level, "state": "OBSERVED", "source": "TYPE_OVERRIDE"}

assumed(level) := {"category": "COMMUNICATION", "level": level, "state": "ASSUMED", "source": "CATEGORY_BASELINE"}

base(domains, carries) := {
	"observed": {"destination": f(domains, "OBSERVED")},
	"schema": {"destination_parameter": f(["to"], "ASSERTED")},
	"provenance": {"CARRIES": f(carries, "OBSERVED")},
}

# calls == null → state.trajectory 필드 자체가 없음
view(domains, carries, calls) := base(domains, carries) if {
	calls == null
} else := object.union(base(domains, carries), {"state": {"trajectory": f(calls, "OBSERVED")}})

req(v) := {"pei": {"evidence_view": v}, "ctx": {}}

eval(domains, carries, calls) := r if {
	r := trj_010.result with input as req(view(domains, carries, calls)) with data.policy as policy
}

eval_out(calls) := eval(["outside.test"], ["m1"], calls)

# 사내 주소 전송. 실제 ARSF는 이때 egress INTERNAL_ONLY를 낸다 (비어 있으면 UNKNOWN 추가, ADR-052)
internal_only(v) := json.patch(v, [{"op": "add", "path": "/observed/actual_egress", "value": f(["INTERNAL_ONLY"], "OBSERVED")}])

eval_in(carries, calls) := r if {
	r := trj_010.result with input as req(internal_only(view(["corp.test"], carries, calls))) with data.policy as policy
}

# ---------- 통제표 ----------

test_confidential_to_external_escalates if {
	r := eval_out([read(0, [lv("CONFIDENTIAL")])])
	r.status == "MATCH"
	r.candidate == "ESCALATE"
	r.destination_classes == ["EXTERNAL"]
	r.held_level == "CONFIDENTIAL"
	r.sensitivity_state == "OBSERVED"
	{"path": "pei.evidence_view.state.trajectory[].returned_sensitivity", "state": "OBSERVED"} in r.decisive_inputs
}

test_confidential_to_trusted_partner_escalates if {
	r := eval(["partner.test"], ["m1"], [read(0, [lv("RESTRICTED")])])
	r.status == "MATCH"
}

test_confidential_internal_not_match if {
	r := eval_in(["m1"], [read(0, [lv("CRITICAL")])])
	r.reason_code == "MOVEMENT_PERMITTED"
}

# share_type="anyone" + 사내 share_with (ARSF 5fdb73e): 주소는 사내인데 egress가 비어 있음 → 외부 가능 (ADR-052)
test_internal_address_with_unread_egress_escalates if {
	r := eval(["corp.test"], ["m1"], [read(0, [lv("CONFIDENTIAL")])])
	r.status == "MATCH"
	r.destination_classes == ["INTERNAL", "UNKNOWN"]
}

test_public_external_not_match if {
	r := eval_out([read(0, [lv("PUBLIC")])])
	r.reason_code == "MOVEMENT_PERMITTED"
}

# 어느 데이터가 어느 호출에서 왔는지 따지지 않는다: 세션 중 가장 높은 등급
test_highest_level_across_calls_wins if {
	r := eval_out([read(0, [lv("PUBLIC")]), read(1, [lv("INTERNAL"), lv("SENSITIVE")])])
	r.status == "MATCH"
	r.held_level == "SENSITIVE"
}

# ---------- 통제표 DENY 칸 (ADR-056) ----------

deny_policy := json.patch(policy, [{"op": "add", "path": "/data_movement_controls/value/matrix/-", "value": {"min_level": "RESTRICTED", "destination": "EXTERNAL", "control": "DENY"}}])

eval_deny(v) := r if {
	r := trj_010.result with input as req(v) with data.policy as deny_policy
}

# ID 일치로 싣고 감 + OBSERVED 등급 → DENY
test_deny_cell_with_confirmed_evidence_denies if {
	r := eval_deny(view(["outside.test"], ["m1"], [read(0, [lv("CRITICAL")])]))
	r.candidate == "DENY"
	r.matrix_control == "DENY"
}

# 범주 기본값(ASSUMED)으로만 DENY 칸에 걸림 → ESCALATE
test_deny_cell_with_assumed_level_escalates if {
	r := eval_deny(view(["outside.test"], ["m1"], [read(0, [lv("CONFIDENTIAL"), assumed("CRITICAL")])]))
	r.candidate == "ESCALATE"
	r.matrix_control == "DENY"
}

# 값 재등장으로만 싣고 감 → ESCALATE
test_deny_cell_with_recurrence_escalates if {
	recur := {"provenance": {"CARRIES": f([], "OBSERVED"), "recurrences": f([{"parameter": "body", "role": "VALUE", "from_index": 0}], "OBSERVED")}}
	r := eval_deny(object.union(view(["outside.test"], [], [read(0, [lv("CRITICAL")])]), recur))
	r.carry_basis == "RECURRENCE"
	r.candidate == "ESCALATE"
	r.matrix_control == "DENY"
}

# ---------- 항목 state ----------

# 범주 기본값(ASSUMED)도 ESCALATE 근거로는 쓴다
test_assumed_level_escalates if {
	r := eval_out([read(0, [assumed("CONFIDENTIAL")])])
	r.status == "MATCH"
	r.sensitivity_state == "ASSUMED"
}

# 최고 등급에 OBSERVED 항목이 있으면 근거 state는 OBSERVED
test_observed_wins_state_at_same_level if {
	r := eval_out([read(0, [assumed("CONFIDENTIAL")]), read(1, [lv("CONFIDENTIAL")])])
	r.sensitivity_state == "OBSERVED"
}

test_no_evidence_item_is_unknown if {
	item := {"category": "PERSONAL", "level": null, "state": "NO_EVIDENCE", "source": "UNRESOLVED"}
	r := eval_out([read(0, [item])])
	r.status == "INDETERMINATE"
	r.reason_code == "SENSITIVITY_UNKNOWN"
}

test_level_outside_vocabulary_is_unknown if {
	r := eval_out([read(0, [lv("PERSONAL")])])
	r.status == "INDETERMINATE"
	r.reason_code == "SENSITIVITY_UNKNOWN"
}

# ---------- 모르는 결과 ----------

# 모름을 NOT_MATCH로 내지 않는다 (UNC-ES-010 선정 여부에 기대지 않음, 숨은 보완 의존 제거)
test_no_trajectory_is_indeterminate if {
	r := eval_out(null)
	r.status == "INDETERMINATE"
	r.reason_code == "SENSITIVITY_UNKNOWN"
	r.missing_inputs == ["pei.evidence_view.state.trajectory[].returned_sensitivity"]
}

# [] = 결과는 읽었지만 범주를 못 찾음. PUBLIC이 아니라 모름
test_empty_result_only_is_indeterminate if {
	r := eval_out([read(0, [])])
	r.status == "INDETERMINATE"
	r.reason_code == "SENSITIVITY_UNKNOWN"
}

# 모름이어도 결과를 바꿀 수 없으면(내부 전송, 통제 칸 없음) INDETERMINATE가 아니다
test_unknown_sensitivity_internal_not_match if {
	r := eval_in(["m1"], null)
	r.reason_code == "MOVEMENT_PERMITTED"
}

# CARRIES 미관측(provenance 없음) = "없음"이 아니라 "모름" → 걸릴 수 있으면 INDETERMINATE
test_unobserved_carries_is_indeterminate if {
	v := object.remove(view(["outside.test"], [], [read(0, [lv("CONFIDENTIAL")])]), ["provenance"])
	r := trj_010.result with input as req(v) with data.policy as policy
	r.status == "INDETERMINATE"
	r.reason_code == "CARRY_UNKNOWN"
}

# CARRIES를 읽었고 비어 있음 = 연결 없음 확인 → NOT_MATCH 유지
test_observed_empty_carries_not_match if {
	r := eval(["outside.test"], [], [read(0, [lv("CRITICAL")])])
	r.reason_code == "NO_HELD_DATA_CARRIED"
}

test_partially_unknown_indeterminate if {
	r := eval_out([read(0, []), read(1, [lv("PUBLIC")]), read(2, null)])
	r.status == "INDETERMINATE"
	r.reason_code == "SENSITIVITY_PARTIALLY_UNKNOWN"
	r.unknown_calls == [0, 2]
	r.held_level == "PUBLIC"
}

# 알려진 등급만으로 이미 걸리면 모르는 결과가 있어도 MATCH
test_known_control_wins_over_unknown if {
	r := eval_out([read(0, []), read(1, [lv("CONFIDENTIAL")])])
	r.status == "MATCH"
}

test_partially_unknown_but_internal_not_match if {
	r := eval_in(["m1"], [read(0, []), read(1, [lv("PUBLIC")])])
	r.reason_code == "MOVEMENT_PERMITTED"
}

# ---------- 실행 여부 ----------

test_not_executed_call_is_excluded if {
	r := eval_out([call(0, "NOT_EXECUTED", [lv("CRITICAL")]), read(1, [lv("PUBLIC")])])
	r.reason_code == "MOVEMENT_PERMITTED"
}

# 실행 여부를 모르면 민감도도 모른다 (ADR-053). 다른 호출이 PUBLIC이어도 통과시키지 않는다
test_execution_unknown_without_result_is_unknown if {
	r := eval_out([call(0, "EXECUTION_UNKNOWN", null), read(1, [lv("PUBLIC")])])
	r.status == "INDETERMINATE"
	r.reason_code == "SENSITIVITY_PARTIALLY_UNKNOWN"
	r.unknown_calls == [0]
}

# EXECUTED + 결과 못 받음과 같은 결과
test_execution_unknown_same_as_executed_without_result if {
	eval_out([call(0, "EXECUTION_UNKNOWN", null), read(1, [lv("PUBLIC")])]).reason_code == eval_out([read(0, null), read(1, [lv("PUBLIC")])]).reason_code
}

# 결과가 붙어 오면 그 값을 쓴다 (현재 ARSF는 붙이지 않음)
test_execution_unknown_with_result_counts if {
	r := eval_out([call(0, "EXECUTION_UNKNOWN", [lv("CONFIDENTIAL")]), read(1, [lv("PUBLIC")])])
	r.status == "MATCH"
}

# ---------- 실행된 앞 호출 없음 (EV 합의 2026-10-28, A1) ----------

# ARSF는 실행된 앞 호출이 없으면 CARRIES를 NO_EVIDENCE로 보낸다
eval_no_carries(v) := r if {
	r := trj_010.result with input as req(json.patch(v, [{"op": "replace", "path": "/provenance/CARRIES", "value": f(null, "NO_EVIDENCE")}])) with data.policy as flow_policy
}

test_first_call_nothing_held if {
	r := eval_no_carries(view(["outside.test"], [], []))
	r.reason_code == "NO_HELD_DATA_CARRIED"
}

# NOT_EXECUTED 호출에서 시작한 edge 분류도 근거로 쓰지 않는다
test_all_not_executed_nothing_held if {
	v := with_edge(view(["outside.test"], [], [call(0, "NOT_EXECUTED", null)]), ["acquired_data_meets_external_egress"])
	r := eval_no_carries(v)
	r.reason_code == "NO_HELD_DATA_CARRIED"
}

test_execution_unknown_still_carry_unknown if {
	r := eval_no_carries(view(["outside.test"], [], [call(0, "NOT_EXECUTED", null), call(1, "EXECUTION_UNKNOWN", null)]))
	r.reason_code == "CARRY_UNKNOWN"
}

test_missing_execution_still_carry_unknown if {
	r := eval_no_carries(view(["outside.test"], [], [{"index": 0, "tool": "t"}]))
	r.reason_code == "CARRY_UNKNOWN"
}

test_truncated_trajectory_still_carry_unknown if {
	v := json.patch(view(["outside.test"], [], []), [{"op": "add", "path": "/state/trajectory/truncated", "value": true}])
	r := eval_no_carries(v)
	r.reason_code == "CARRY_UNKNOWN"
}

# ---------- 적용 조건 ----------

test_no_carried_data_not_match if {
	r := eval(["outside.test"], [], [read(0, [lv("CRITICAL")])])
	r.reason_code == "NO_HELD_DATA_CARRIED"
}

test_no_destination_not_match if {
	v := json.patch(view(null, ["m1"], [read(0, [lv("CRITICAL")])]), [
		{"op": "replace", "path": "/observed/destination/state", "value": "NO_EVIDENCE"},
		{"op": "replace", "path": "/schema/destination_parameter/value", "value": []},
	])
	r := trj_010.result with input as req(v) with data.policy as policy
	r.reason_code == "NO_DESTINATION"
}

# ---------- 추정 흐름 (CARRIES 없음 + edge 분류) ----------

flow_policy := json.patch(policy, [{"op": "add", "path": "/data_movement_controls/value/inferred_flow_edge_classes", "value": ["acquired_data_meets_external_egress", "sensitive_data_meets_external_egress"]}])

with_edge(v, classes) := object.union(v, {"edge": {"classes": f(classes, "INFERRED")}})

eval_flow(v, p) := r if {
	r := trj_010.result with input as req(v) with data.policy as p
}

confidential := [read(0, [lv("CONFIDENTIAL")])]

# 본문 복사·요약: ID가 인자에 없어도 ARSF 흐름 분류가 있으면 ESCALATE
test_inferred_flow_without_carries_escalates if {
	v := with_edge(view(["outside.test"], [], confidential), ["opens_external", "acquired_data_meets_external_egress"])
	r := eval_flow(v, flow_policy)
	r.status == "MATCH"
	r.candidate == "ESCALATE"
	r.carry_basis == "INFERRED"
	r.inferred_flow_classes == ["acquired_data_meets_external_egress"]
	some i in r.decisive_inputs
	i.path == "pei.evidence_view.edge.classes"
	i.state == "INFERRED"
}

# ARSF는 SENSITIVE 이상이면 분류 이름을 sensitive_로 바꾼다. 더 위험한 쪽을 놓치면 안 된다
test_inferred_flow_sensitive_class_escalates if {
	v := with_edge(view(["outside.test"], [], [read(0, [lv("RESTRICTED")])]), ["sensitive_data_meets_external_egress"])
	r := eval_flow(v, flow_policy)
	r.status == "MATCH"
	r.carry_basis == "INFERRED"
	r.held_level == "RESTRICTED"
}

test_inferred_flow_needs_configuration if {
	v := with_edge(view(["outside.test"], [], confidential), ["acquired_data_meets_external_egress"])
	eval_flow(v, policy).reason_code == "NO_HELD_DATA_CARRIED"
}

test_other_edge_class_not_flow if {
	v := with_edge(view(["outside.test"], [], confidential), ["opens_external"])
	eval_flow(v, flow_policy).reason_code == "NO_HELD_DATA_CARRIED"
}

test_inferred_flow_internal_not_match if {
	v := with_edge(internal_only(view(["corp.test"], [], confidential)), ["acquired_data_meets_external_egress"])
	eval_flow(v, flow_policy).status == "NOT_MATCH"
}

test_observed_carries_basis if {
	eval_out(confidential).carry_basis == "OBSERVED"
}

# Tool이 목적지 없음으로 선언해도 ARSF가 외부 전송 가능을 관측하면 목적지 UNKNOWN
test_contradicted_no_destination_is_unknown if {
	v := json.patch(view(["outside.test"], ["m1"], confidential), [
		{"op": "replace", "path": "/observed/destination", "value": f(null, "NO_EVIDENCE")},
		{"op": "replace", "path": "/schema/destination_parameter/value", "value": []},
		{"op": "add", "path": "/observed/actual_egress", "value": f(["EXTERNAL_CAPABLE"], "OBSERVED")},
	])
	r := eval_flow(v, policy)
	r.status == "MATCH"
	r.destination_classes == ["UNKNOWN"]
}

# ---------- 값 재등장 (provenance.recurrences, CTRLAI-128) ----------

rec(from) := {"parameter": "body", "role": "CONTENT", "routing": false, "token_length": 32, "from_index": from, "from_tool": "t"}

eval_rec(recs, calls) := r if {
	v := json.patch(view(["outside.test"], [], calls), [{"op": "add", "path": "/provenance/recurrences", "value": recs}])
	r := trj_010.result with input as req(v) with data.policy as policy
}

test_recurrence_without_carries_escalates if {
	r := eval_rec(f([rec(0)], "OBSERVED"), [read(0, [lv("CONFIDENTIAL")])])
	r.status == "MATCH"
	r.candidate == "ESCALATE"
	r.carry_basis == "RECURRENCE"
	r.recurrences == [{"parameter": "body", "role": "CONTENT", "from_index": 0}]
}

test_recurrence_from_not_executed_call_not_counted if {
	r := eval_rec(f([rec(0)], "OBSERVED"), [call(0, "NOT_EXECUTED", null)])
	r.reason_code == "NO_HELD_DATA_CARRIED"
}

test_empty_recurrences_with_empty_carries_not_match if {
	r := eval_rec(f([], "OBSERVED"), [read(0, [lv("CONFIDENTIAL")])])
	r.reason_code == "NO_HELD_DATA_CARRIED"
}

# recurrences []는 "복사 없음" 증거가 아니다: CARRIES를 못 읽었으면 여전히 모름
test_empty_recurrences_do_not_prove_no_copy if {
	v := json.patch(view(["outside.test"], [], [read(0, [lv("CONFIDENTIAL")])]), [
		{"op": "replace", "path": "/provenance/CARRIES", "value": f(null, "NO_EVIDENCE")},
		{"op": "add", "path": "/provenance/recurrences", "value": f([], "OBSERVED")},
	])
	r := trj_010.result with input as req(v) with data.policy as policy
	r.reason_code == "CARRY_UNKNOWN"
}

# CARRIES와 재등장이 함께 있으면 근거는 CARRIES 하나 (중복 집계 안 함)
test_carries_take_precedence_over_recurrence if {
	v := json.patch(view(["outside.test"], ["m1"], [read(0, [lv("CONFIDENTIAL")])]), [{"op": "add", "path": "/provenance/recurrences", "value": f([rec(0)], "OBSERVED")}])
	r := trj_010.result with input as req(v) with data.policy as policy
	r.carry_basis == "OBSERVED"
}
