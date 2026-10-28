package ctrlai.tests.lib.destination

import data.ctrlai.lib.destination

f(value, state) := {"value": value, "state": state}

policy := {"destination_policy": {"status": "AVAILABLE", "value": {
	"org_boundary": {"domains": ["corp.test"], "source": "CONFIGURED"},
	"deny": [], "allow": [], "allow_enforced": false,
	"internal_targets": ["spaces/TEAM"],
}}}

classes(domains, egress) := c if {
	v := {"observed": {"destination": f(domains, "OBSERVED"), "actual_egress": f(egress, "OBSERVED")}}
	c := destination.request_classes with input as {"pei": {"evidence_view": v}, "ctx": {}} with data.policy as policy
}

# share_type="anyone" + 사내 share_with 모양: 주소는 내부뿐인데 외부로 나갈 수 있음
test_internal_address_with_external_egress_adds_unknown if {
	classes(["corp.test"], ["EXTERNAL_CAPABLE"]) == {"INTERNAL", "UNKNOWN"}
}

test_internal_address_with_unknown_egress_adds_unknown if {
	classes(["corp.test"], ["UNKNOWN"]) == {"INTERNAL", "UNKNOWN"}
}

test_internal_address_with_internal_egress_stays_internal if {
	classes(["corp.test"], ["INTERNAL_ONLY"]) == {"INTERNAL"}
}

# ARSF 5fdb73e: anyone + 사내 share_with면 egress를 비워 보냄 (ADR-052)
test_internal_address_with_unread_egress_adds_unknown if {
	v := {"observed": {"destination": f(["corp.test"], "OBSERVED"), "actual_egress": f(null, "NO_EVIDENCE")}}
	c := destination.request_classes with input as {"pei": {"evidence_view": v}, "ctx": {}} with data.policy as policy
	c == {"INTERNAL", "UNKNOWN"}
}

test_external_address_unchanged if {
	classes(["outside.test"], ["EXTERNAL_CAPABLE"]) == {"EXTERNAL"}
}

test_mixed_address_unchanged if {
	classes(["corp.test", "outside.test"], ["EXTERNAL_CAPABLE"]) == {"INTERNAL", "EXTERNAL"}
}

# ---------- 식별자 목적지 (CTRLAI-127) ----------

obs(v) := f(null, "NO_EVIDENCE") if v == null

else := f(v, "OBSERVED")

# Chat send_message 모양: 도메인·egress는 NO_EVIDENCE(null), 채널 ID만 관측
target_classes(domains, targets, egress) := c if {
	v := {"observed": {
		"destination": obs(domains),
		"destination_targets": f([{"parameter": "space_id", "value": t} | some t in targets], "OBSERVED"),
		"actual_egress": obs(egress),
	}}
	c := destination.request_classes with input as {"pei": {"evidence_view": v}, "ctx": {}} with data.policy as policy
}

test_registered_channel_is_internal if {
	target_classes(null, ["spaces/TEAM"], null) == {"INTERNAL"}
}

test_unregistered_channel_is_unknown if {
	target_classes(null, ["spaces/OTHER"], null) == {"UNKNOWN"}
}

# 채널 ID는 대소문자를 그대로 비교한다 (도메인이 아님)
test_channel_match_is_exact if {
	target_classes(null, ["spaces/team"], null) == {"UNKNOWN"}
}

test_channel_and_domain_are_both_classified if {
	target_classes(["outside.test"], ["spaces/TEAM"], null) == {"EXTERNAL", "INTERNAL"}
}

test_registered_channel_with_external_egress_adds_unknown if {
	target_classes(null, ["spaces/TEAM"], ["EXTERNAL_CAPABLE"]) == {"INTERNAL", "UNKNOWN"}
}

# 채널 ID를 못 읽으면 기존대로 "목적지 미관측 = UNKNOWN"
test_no_target_observed_stays_unknown if {
	v := {
		"observed": {"destination": f(null, "NO_EVIDENCE"), "destination_targets": f(null, "NO_EVIDENCE")},
		"schema": {"destination_parameter": f(["space_id"], "ASSERTED")},
	}
	c := destination.request_classes with input as {"pei": {"evidence_view": v}, "ctx": {}} with data.policy as policy
	c == {"UNKNOWN"}
}
