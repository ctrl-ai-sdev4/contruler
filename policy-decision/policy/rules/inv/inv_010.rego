# INV-010 Security Invariant 위반 대응 (후보: 설정값, Core는 ESCALATE)
#
# 설정: data.policy.invariant_response.value[<불변식 ID>].on_violated
# 입력: invariant.ids, invariant.violated (모두 INFERRED)
#   outcome은 첫 번째 불변식만 담으므로 읽지 않는다 (Rule 메타데이터 3.3).
# 근거가 INFERRED라 설정이 DENY여도 상한으로 ESCALATE가 된다 (ADR-015).
package ctrlai.rules.inv.inv_010

import data.ctrlai.lib.evidence
import data.ctrlai.lib.result as res

rule_id := "INV-010"

responses := data.policy.invariant_response.value

ids := evidence.field("invariant", "ids")

violated := evidence.field("invariant", "violated")

# 대응이 설정된 위반 불변식과 그 후보
responded[id] := responses[id].on_violated if {
	some id in violated.value
}

decisive := [{"path": "pei.evidence_view.invariant.violated", "state": violated.state}]

# 여러 불변식이 위반되면 가장 강한 후보를 낸다.
candidate := "DENY" if {
	some c in responded
	c == "DENY"
} else := "ESCALATE"

result := res.indeterminate(rule_id, "INVARIANT_NOT_EVALUATED", ["pei.evidence_view.invariant.ids"]) if {
	not evidence.has_value(ids)
} else := res.indeterminate(rule_id, "VIOLATED_LIST_MISSING", ["pei.evidence_view.invariant.violated"]) if {
	not evidence.has_value(violated)
} else := object.union(
	res.match(rule_id, candidate, decisive, "INVARIANT_VIOLATED"),
	{"invariant_ids": sort(object.keys(responded))},
) if {
	count(responded) > 0
} else := res.not_match(rule_id, "NO_RESPONDED_VIOLATION")
