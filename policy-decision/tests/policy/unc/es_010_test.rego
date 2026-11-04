package ctrlai.tests.unc.es_010

import data.ctrlai.lib.destination
import data.ctrlai.rules.unc.es_010 as unc_es_010

f(value, state) := {"value": value, "state": state}

policy(org) := {
	"bundle_version": "test",
	"destination_policy": {"status": "AVAILABLE", "value": {
		"org_boundary": org, "deny": [], "allow": ["partner.test"], "allow_enforced": false,
	}},
	"high_impact_definition": {"status": "AVAILABLE", "value": {"any_of": [
		{"dimension": "reversibility_candidates", "includes": "IRREVERSIBLE"},
		{"dimension": "access_change_candidates", "not_only": "NONE"},
	]}},
	"required_evidence": {"status": "AVAILABLE", "value": [{
		"id": "R", "when": {"high_impact": true, "destination": ["TRUSTED_EXTERNAL", "EXTERNAL", "UNKNOWN"], "carries_held_data": true},
		"path": "state.trajectory[].returned_sensitivity", "min_state": "ASSUMED",
	}]},
}

configured := policy({"domains": ["corp.test"], "source": "CONFIGURED"})

no_boundary := policy({"domains": [], "source": "HOST_VERIFIED"})

view(rev, domains, carries) := {
	"side_effect": {
		"reversibility_candidates": f(rev, "ASSERTED"),
		"access_change_candidates": f(["NONE"], "ASSERTED"),
	},
	"observed": {"destination": f(domains, "OBSERVED")},
	"schema": {"destination_parameter": f(["to"], "ASSERTED")},
	"provenance": {"CARRIES": f(carries, "OBSERVED")},
}

req(v) := {"pei": {"evidence_view": v}, "ctx": {}}

send_out := view(["IRREVERSIBLE"], ["outside.test"], ["msg-1"])

# ---------- 목적지 분류 ----------

test_classify_with_configured_boundary if {
	destination.classify("mail.corp.test") == "INTERNAL" with data.policy as configured
	destination.classify("partner.test") == "TRUSTED_EXTERNAL" with data.policy as configured
	destination.classify("outside.test") == "EXTERNAL" with data.policy as configured
}

test_classify_without_boundary_is_unknown if {
	destination.classify("corp.test") == "UNKNOWN" with data.policy as no_boundary with input as {"ctx": {}}
}

# 사용자 메일 도메인은 경계가 아니다: gmail.com 사용자면 모든 gmail.com이 사내가 된다 (ADR-016 Q2 개정)
test_host_verified_domain_is_not_a_boundary if {
	ctx := {"subject": {"state": "VERIFIED", "domain": "corp.test"}}
	destination.classify("corp.test") == "UNKNOWN" with data.policy as no_boundary with input as {"ctx": ctx}
	pei := {"schema_version": "1.1", "subject": {"state": "VERIFIED", "source": "HOST", "domain": "gmail.com"}}
	destination.classify("stranger.gmail.com") == "UNKNOWN" with data.policy as no_boundary with input as {"pei": pei}
	destination.classify("gmail.com") == "UNKNOWN" with data.policy as no_boundary with input as {"pei": pei}
}

test_unverified_host_domain_is_ignored if {
	ctx := {"subject": {"state": "ASSERTED", "domain": "corp.test"}}
	destination.classify("corp.test") == "UNKNOWN" with data.policy as no_boundary with input as {"ctx": ctx}
}

# ---------- UNC-ES-010 ----------

test_external_send_of_held_data_without_sensitivity_escalates if {
	r := unc_es_010.result with input as req(send_out) with data.policy as configured
	r.status == "MATCH"
	r.candidate == "ESCALATE"
	r.missing_inputs == ["pei.evidence_view.state.trajectory[].returned_sensitivity"]
}

# 이전 호출 기록에 returned_sensitivity 목록을 넣는다
with_reads(v, sens_lists) := json.patch(v, [{"op": "add", "path": "/state", "value": {"trajectory": f(
	[{"index": i, "execution": "EXECUTED", "returned_sensitivity": s} | some i, s in sens_lists],
	"OBSERVED",
)}}])

item(level, state) := {"category": "PERSONAL", "level": level, "state": state, "source": "test"}

test_sensitivity_present_not_match if {
	v := with_reads(send_out, [[item("PUBLIC", "OBSERVED")]])
	r := unc_es_010.result with input as req(v) with data.policy as configured
	r.reason_code == "REQUIRED_EVIDENCE_PRESENT"
}

# 범주 기본값(ASSUMED)도 근거로 인정 (계약 9절: 아는 등급이 없을 때만 부족)
test_assumed_sensitivity_is_enough if {
	v := with_reads(send_out, [[item("CONFIDENTIAL", "ASSUMED")]])
	r := unc_es_010.result with input as req(v) with data.policy as configured
	r.reason_code == "REQUIRED_EVIDENCE_PRESENT"
}

# 결과는 읽었지만 등급을 하나도 모름 ([] / NO_EVIDENCE / 목록 밖 값)
test_only_unknown_sensitivity_is_not_enough if {
	v := with_reads(send_out, [[], [item(null, "NO_EVIDENCE")], [item("PERSONAL", "OBSERVED")]])
	r := unc_es_010.result with input as req(v) with data.policy as configured
	r.status == "MATCH"
}

# 일반 경로: 필드 state가 min_state 미만이면 부족
test_generic_path_state_below_min_is_not_enough if {
	p := json.patch(configured, [{"op": "replace", "path": "/required_evidence/value/0", "value": {
		"id": "R", "when": {"high_impact": true, "destination": ["EXTERNAL"], "carries_held_data": true},
		"path": "observed.actual_data", "min_state": "OBSERVED",
	}}])
	v := json.patch(send_out, [{"op": "add", "path": "/observed/actual_data", "value": f(["PERSONAL"], "INFERRED")}])
	r := unc_es_010.result with input as req(v) with data.policy as p
	r.missing_inputs == ["pei.evidence_view.observed.actual_data"]
}

test_internal_destination_not_match if {
	r := unc_es_010.result with input as req(json.patch(view(["IRREVERSIBLE"], ["corp.test"], ["msg-1"]), [{"op": "add", "path": "/observed/actual_egress", "value": f(["INTERNAL_ONLY"], "OBSERVED")}])) with data.policy as configured
	r.reason_code == "NO_REQUIREMENT_APPLIES"
}

# 민감도를 모를 때도 통제표(ADR-017 F6: CONFIDENTIAL 이상 → 허용된 외부 ESCALATE)와 맞춘다
test_trusted_external_send_of_held_data_escalates if {
	r := unc_es_010.result with input as req(view(["IRREVERSIBLE"], ["partner.test"], ["msg-1"])) with data.policy as configured
	r.status == "MATCH"
	r.candidate == "ESCALATE"
}

# 기업이 파트너 전송을 완화하면 (목록에서 TRUSTED_EXTERNAL 제외) 통과
test_enterprise_can_relax_trusted_external if {
	p := json.patch(configured, [{"op": "replace", "path": "/required_evidence/value/0/when/destination", "value": ["EXTERNAL", "UNKNOWN"]}])
	r := unc_es_010.result with input as req(view(["IRREVERSIBLE"], ["partner.test"], ["msg-1"])) with data.policy as p
	r.reason_code == "NO_REQUIREMENT_APPLIES"
}

test_unknown_boundary_treated_as_requiring_evidence if {
	r := unc_es_010.result with input as req(view(["IRREVERSIBLE"], ["corp.test"], ["msg-1"])) with data.policy as no_boundary
	r.status == "MATCH"
}

test_no_held_data_not_match if {
	r := unc_es_010.result with input as req(view(["IRREVERSIBLE"], ["outside.test"], [])) with data.policy as configured
	r.reason_code == "NO_REQUIREMENT_APPLIES"
}

test_reversible_action_not_high_impact if {
	r := unc_es_010.result with input as req(view(["REVERSIBLE"], ["outside.test"], ["msg-1"])) with data.policy as configured
	r.reason_code == "NOT_HIGH_IMPACT"
}

test_access_change_is_high_impact if {
	v := json.patch(view(["REVERSIBLE"], ["outside.test"], ["msg-1"]), [{"op": "replace", "path": "/side_effect/access_change_candidates/value", "value": ["NONE", "GRANT_ACCESS"]}])
	r := unc_es_010.result with input as req(v) with data.policy as configured
	r.status == "MATCH"
}

test_missing_candidates_indeterminate if {
	v := json.patch(send_out, [{"op": "remove", "path": "/side_effect"}])
	r := unc_es_010.result with input as req(v) with data.policy as configured
	r.status == "INDETERMINATE"
	r.reason_code == "HIGH_IMPACT_UNDETERMINED"
}

test_missing_carries_indeterminate if {
	v := json.patch(send_out, [{"op": "remove", "path": "/provenance"}])
	r := unc_es_010.result with input as req(v) with data.policy as configured
	r.status == "INDETERMINATE"
	r.reason_code == "REQUIREMENT_APPLICABILITY_UNKNOWN"
}

test_unobserved_destination_with_parameter_is_unknown if {
	v := json.patch(send_out, [{"op": "replace", "path": "/observed/destination", "value": f(null, "NO_EVIDENCE")}])
	r := unc_es_010.result with input as req(v) with data.policy as configured
	r.status == "MATCH"
}

test_no_destination_parameter_not_match if {
	v := json.patch(send_out, [
		{"op": "replace", "path": "/observed/destination", "value": f(null, "NO_EVIDENCE")},
		{"op": "replace", "path": "/schema/destination_parameter/value", "value": []},
	])
	r := unc_es_010.result with input as req(v) with data.policy as configured
	r.reason_code == "NO_REQUIREMENT_APPLIES"
}

# ---------- 추정 흐름 ----------

flow_configured := json.patch(configured, [{"op": "add", "path": "/data_movement_controls", "value": {"status": "AVAILABLE", "value": {"inferred_flow_edge_classes": ["acquired_data_meets_external_egress", "sensitive_data_meets_external_egress"]}}}])

edge_flow := {"edge": {"classes": f(["acquired_data_meets_external_egress"], "INFERRED")}}

# CARRIES가 비어도 흐름 분류가 있으면 보유 데이터 반출로 보고 민감도 근거를 요구한다
test_inferred_flow_requires_sensitivity if {
	v := object.union(view(["IRREVERSIBLE"], ["outside.test"], []), edge_flow)
	r := unc_es_010.result with input as req(v) with data.policy as flow_configured
	r.status == "MATCH"
}

# CARRIES가 없어도 흐름 분류로 적용 여부를 정할 수 있다
test_inferred_flow_resolves_missing_carries if {
	v := object.union(json.patch(send_out, [{"op": "remove", "path": "/provenance"}]), edge_flow)
	r := unc_es_010.result with input as req(v) with data.policy as flow_configured
	r.status == "MATCH"
}
