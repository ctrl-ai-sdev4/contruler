# AUTH-HB-050 외부 전송 경계 제한 (후보: DENY)
#
# 설정: data.policy.destination_policy.value
#   deny:           목적지 도메인 패턴 목록
#   allow:          목적지 도메인 패턴 목록
#   allow_enforced: true면 allow 밖의 목적지는 금지
# 입력: observed.destination (도메인 목록, Agent 인자에서 관측)
#       schema.destination_parameter (Tool에 목적지 파라미터가 있는지)
# decisive_inputs: observed.destination, destination_policy (ADR-020)
#
# 목적지를 확인하지 못했을 때:
#   - deny만 있으면 NOT_MATCH. 막을 대상이 관측되지 않았다.
#   - allow_enforced면 INDETERMINATE. 목록 밖일 수 있어 결과가 바뀔 수 있다.
package ctrlai.rules.auth.hb_050

import data.ctrlai.lib.destination
import data.ctrlai.lib.evidence
import data.ctrlai.lib.result as res

rule_id := "AUTH-HB-050"

cfg := data.policy.destination_policy.value

deny_list := object.get(cfg, "deny", [])

allow_list := object.get(cfg, "allow", [])

allow_enforced := object.get(cfg, "allow_enforced", false)

dest := evidence.field("observed", "destination")

dest_param := evidence.field("schema", "destination_parameter")

# 금지·강제 허용 설정이 없음 (Core 기본값)
not_applicable if {
	count(deny_list) == 0
	not allow_enforced
}

# Tool 메타데이터가 목적지 파라미터가 없다고 선언했고, ARSF 관측(actual_egress)이 반박하지 않음
not_applicable if destination.declared_no_destination

domains := dest.value if evidence.has_value(dest)

denied := {d |
	some d in domains
	destination.in_list(d, deny_list)
}

outside_allow := {d |
	allow_enforced
	some d in domains
	not destination.in_list(d, allow_list)
}

decisive := [
	{"path": "pei.evidence_view.observed.destination", "state": dest.state},
	{"path": "policy.destination_policy", "state": "CONFIGURED"},
]

result := res.indeterminate(rule_id, "DESTINATION_UNKNOWN", ["pei.evidence_view.observed.destination"]) if {
	not evidence.has_value(dest)
	allow_enforced
} else := res.not_match(rule_id, "DESTINATION_NOT_OBSERVED") if {
	not evidence.has_value(dest)
} else := res.match(rule_id, "DENY", decisive, "DESTINATION_DENYLISTED") if {
	count(denied) > 0
} else := res.match(rule_id, "DENY", decisive, "DESTINATION_NOT_ALLOWLISTED") if {
	count(outside_allow) > 0
} else := res.not_match(rule_id, "DESTINATION_PERMITTED")
