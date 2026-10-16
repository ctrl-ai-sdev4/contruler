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
		"path": "state.held_data_sensitivity", "min_state": "OBSERVED",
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

test_classify_uses_host_verified_domain if {
	ctx := {"subject": {"state": "VERIFIED", "domain": "corp.test"}}
	destination.classify("corp.test") == "INTERNAL" with data.policy as no_boundary with input as {"ctx": ctx}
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
	r.escalation_kind == "EVIDENCE"
	r.missing_inputs == ["pei.evidence_view.state.held_data_sensitivity"]
}

test_sensitivity_present_not_match if {
	v := json.patch(send_out, [{"op": "add", "path": "/state", "value": {"held_data_sensitivity": f([{"id": "msg-1", "level": "PUBLIC"}], "OBSERVED")}}])
	r := unc_es_010.result with input as req(v) with data.policy as configured
	r.reason_code == "REQUIRED_EVIDENCE_PRESENT"
}

test_inferred_sensitivity_is_not_enough if {
	v := json.patch(send_out, [{"op": "add", "path": "/state", "value": {"held_data_sensitivity": f([], "INFERRED")}}])
	r := unc_es_010.result with input as req(v) with data.policy as configured
	r.status == "MATCH"
}

test_internal_destination_not_match if {
	r := unc_es_010.result with input as req(view(["IRREVERSIBLE"], ["corp.test"], ["msg-1"])) with data.policy as configured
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
