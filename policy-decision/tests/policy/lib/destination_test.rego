package ctrlai.tests.lib.destination

import data.ctrlai.lib.destination

f(value, state) := {"value": value, "state": state}

policy := {"destination_policy": {"status": "AVAILABLE", "value": {
	"org_boundary": {"domains": ["corp.test"], "source": "CONFIGURED"},
	"deny": [], "allow": [], "allow_enforced": false,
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

test_external_address_unchanged if {
	classes(["outside.test"], ["EXTERNAL_CAPABLE"]) == {"EXTERNAL"}
}

test_mixed_address_unchanged if {
	classes(["corp.test", "outside.test"], ["EXTERNAL_CAPABLE"]) == {"INTERNAL", "EXTERNAL"}
}
