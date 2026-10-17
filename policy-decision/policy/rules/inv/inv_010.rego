# INV-010 Security Invariant 위반 대응 (후보: 설정값, Core는 ESCALATE)
#
# 설정: data.policy.invariant_response.value[<불변식 ID>].on_violated
#       value["*"].on_violated: 대응이 설정되지 않은 불변식의 기본 대응 (없으면 ESCALATE)
# 입력: invariant.ids, invariant.violated (모두 INFERRED)
#   outcome은 첫 번째 불변식만 담으므로 읽지 않는다 (Rule 메타데이터 3.3).
# 근거가 INFERRED라 설정이 DENY여도 상한으로 ESCALATE가 된다 (ADR-015).
# 설정에 없는 불변식 위반도 통과시키지 않는다. ARSF에 불변식이 추가될 때 fail-open을 막는다.
package ctrlai.rules.inv.inv_010

import data.ctrlai.lib.evidence
import data.ctrlai.lib.result as res

rule_id := "INV-010"

responses := data.policy.invariant_response.value

default_response := object.get(responses, ["*", "on_violated"], "ESCALATE")

ids := evidence.field("invariant", "ids")

violated := evidence.field("invariant", "violated")

# 위반 불변식과 그 후보. 설정이 없으면 기본 대응
responded[id] := object.get(responses, [id, "on_violated"], default_response) if {
	some id in violated.value
}

unconfigured := sort([id | some id in violated.value; not responses[id]])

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
	{"invariant_ids": sort(object.keys(responded)), "unconfigured_invariant_ids": unconfigured},
) if {
	count(responded) > 0
} else := res.not_match(rule_id, "NO_RESPONDED_VIOLATION")
