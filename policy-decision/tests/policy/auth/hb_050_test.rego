package ctrlai.tests.auth.hb_050

import data.ctrlai.rules.auth.hb_050 as auth_hb_050
import data.ctrlai.tests.fixtures as fx

# ---------- AUTH-HB-050 ----------

test_050_denied_domain_and_subdomain if {
	r := auth_hb_050.result with input as fx.pei(fx.mail_tool, fx.send_view(["mx.evil.test"], "OBSERVED")) with data.policy as fx.base_policy
	r.status == "MATCH"
	r.candidate == "DENY"
	not r.capped
}

test_050_lookalike_domain_not_denied if {
	r := auth_hb_050.result with input as fx.pei(fx.mail_tool, fx.send_view(["notevil.test"], "OBSERVED")) with data.policy as fx.base_policy
	r.status == "NOT_MATCH"
}

test_050_inferred_destination_is_capped if {
	r := auth_hb_050.result with input as fx.pei(fx.mail_tool, fx.send_view(["evil.test"], "INFERRED")) with data.policy as fx.base_policy
	r.status == "MATCH"
	r.candidate == "ESCALATE"
	r.original_candidate == "DENY"
	r.capped
}

test_050_unknown_destination_deny_only_not_match if {
	r := auth_hb_050.result with input as fx.pei(fx.mail_tool, fx.send_view(null, "NO_EVIDENCE")) with data.policy as fx.base_policy
	r.status == "NOT_MATCH"
}

test_050_unknown_destination_enforced_allow_indeterminate if {
	p := json.patch(fx.base_policy, [{"op": "replace", "path": "/destination_policy/value", "value": {"deny": [], "allow": ["example-corp.test"], "allow_enforced": true}}])
	r := auth_hb_050.result with input as fx.pei(fx.mail_tool, fx.send_view(null, "NO_EVIDENCE")) with data.policy as p
	r.status == "INDETERMINATE"
}

test_050_outside_enforced_allow_is_deny if {
	p := json.patch(fx.base_policy, [{"op": "replace", "path": "/destination_policy/value", "value": {"deny": [], "allow": ["example-corp.test"], "allow_enforced": true}}])
	r := auth_hb_050.result with input as fx.pei(fx.mail_tool, fx.send_view(["example-corp.test", "partner.test"], "OBSERVED")) with data.policy as p
	r.reason_code == "DESTINATION_NOT_ALLOWLISTED"
}

test_050_not_applicable_without_destination_parameter if {
	view := {"schema": {"destination_parameter": fx.f([], "ASSERTED")}}
	auth_hb_050.not_applicable with input as fx.pei(fx.mail_tool, view) with data.policy as fx.base_policy
}

# ---------- 도메인 정규화 ----------

test_050_trailing_dot_and_case_are_denied if {
	every d in ["evil.test.", "EVIL.test", " mx.Evil.Test. "] {
		r := auth_hb_050.result with input as fx.pei(fx.mail_tool, fx.send_view([d], "OBSERVED")) with data.policy as fx.base_policy
		r.candidate == "DENY"
	}
}

# ---------- 목적지 없음 자기 선언 ----------

no_dest_param_view(egress) := v if {
	base := json.patch(fx.send_view(null, "NO_EVIDENCE"), [{"op": "replace", "path": "/schema/destination_parameter/value", "value": []}])
	v := json.patch(base, [{"op": "add", "path": "/observed/actual_egress", "value": egress}])
}

test_050_declared_no_destination_not_applicable if {
	auth_hb_050.not_applicable with input as fx.pei(fx.mail_tool, no_dest_param_view(fx.f(["INTERNAL_ONLY"], "OBSERVED"))) with data.policy as fx.base_policy
}

# ARSF가 외부 전송 가능을 관측하면 Tool의 선언을 믿지 않는다
test_050_declaration_contradicted_by_egress_is_applicable if {
	every e in ["EXTERNAL_CAPABLE", "UNKNOWN"] {
		not auth_hb_050.not_applicable with input as fx.pei(fx.mail_tool, no_dest_param_view(fx.f([e], "OBSERVED"))) with data.policy as fx.base_policy
	}
}

test_050_contradicted_declaration_with_enforced_allow_indeterminate if {
	p := json.patch(fx.base_policy, [{"op": "replace", "path": "/destination_policy/value/allow_enforced", "value": true}])
	r := auth_hb_050.result with input as fx.pei(fx.mail_tool, no_dest_param_view(fx.f(["EXTERNAL_CAPABLE"], "OBSERVED"))) with data.policy as p
	r.status == "INDETERMINATE"
}

# ---------- 식별자 목적지 (CTRLAI-127) ----------

chat_view(space) := json.patch(fx.send_view(null, "NO_EVIDENCE"), [
	{"op": "replace", "path": "/schema/destination_parameter/value", "value": ["space_id"]},
	{"op": "add", "path": "/observed/destination_targets", "value": {"value": [{"parameter": "space_id", "value": space}], "state": "OBSERVED"}},
])

enforced_with_channels := json.patch(fx.base_policy, [{"op": "replace", "path": "/destination_policy/value", "value": {
	"deny": [], "allow": ["example-corp.test"], "allow_enforced": true, "internal_targets": ["spaces/TEAM"],
}}])

test_050_unregistered_channel_outside_enforced_allow_is_deny if {
	r := auth_hb_050.result with input as fx.pei(fx.mail_tool, chat_view("spaces/OTHER")) with data.policy as enforced_with_channels
	r.reason_code == "DESTINATION_NOT_ALLOWLISTED"
	r.candidate == "DENY"
	not r.capped
}

test_050_registered_channel_permitted if {
	r := auth_hb_050.result with input as fx.pei(fx.mail_tool, chat_view("spaces/TEAM")) with data.policy as enforced_with_channels
	r.reason_code == "DESTINATION_PERMITTED"
}

test_050_channel_with_deny_list_only_not_match if {
	r := auth_hb_050.result with input as fx.pei(fx.mail_tool, chat_view("spaces/OTHER")) with data.policy as fx.base_policy
	r.status == "NOT_MATCH"
}
