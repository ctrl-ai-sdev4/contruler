# INV-020 Invariant 판단 불가 대응 (후보: 설정값, Core는 ESCALATE)
#
# 설정: data.policy.invariant_response.value[<불변식 ID>].on_indeterminate
#   required_met:    met에 모두 있어야 하는 Requirement
#   allowed_unknown: unknown에 허용되는 Requirement (이 밖의 unknown이 있으면 NOT_MATCH)
#   candidate:       MATCH 시 후보
# 입력: invariant.ids, outcome, requirements_met, requirements_unknown (모두 INFERRED)
#
# outcome·requirements_*는 첫 번째 불변식만 담는다. 그래서 ids가 2개 이상이고
# outcome이 INDETERMINATE면 어느 불변식의 결과인지 몰라 INDETERMINATE.
# (메타데이터 v0는 "ids 2개 이상이면 INDETERMINATE". outcome 조건을 더해 좁힘)
package ctrlai.rules.inv.inv_020

import data.ctrlai.lib.evidence
import data.ctrlai.lib.result as res

rule_id := "INV-020"

responses := data.policy.invariant_response.value

ids := evidence.field("invariant", "ids")

outcome := evidence.field("invariant", "outcome")

met := evidence.field("invariant", "requirements_met")

unknown := evidence.field("invariant", "requirements_unknown")

indeterminate_outcome if outcome.value == "INDETERMINATE"

the_id := ids.value[0] if count(ids.value) == 1

cfg := responses[the_id].on_indeterminate

requirements_readable if {
	evidence.has_value(met)
	evidence.has_value(unknown)
}

condition_met if {
	every r in cfg.required_met {
		r in met.value
	}
	count(unknown.value) > 0
	every u in unknown.value {
		u in cfg.allowed_unknown
	}
}

decisive := [
	{"path": "pei.evidence_view.invariant.outcome", "state": outcome.state},
	{"path": "pei.evidence_view.invariant.requirements_met", "state": met.state},
	{"path": "pei.evidence_view.invariant.requirements_unknown", "state": unknown.state},
]

result := res.indeterminate(rule_id, "INVARIANT_NOT_EVALUATED", ["pei.evidence_view.invariant.ids"]) if {
	not evidence.has_value(ids)
} else := res.not_match(rule_id, "OUTCOME_NOT_INDETERMINATE") if {
	not indeterminate_outcome
} else := res.indeterminate(rule_id, "AMBIGUOUS_INVARIANT", ["pei.evidence_view.invariant.ids"]) if {
	count(ids.value) > 1
} else := res.not_match(rule_id, "NO_INDETERMINATE_RESPONSE") if {
	not cfg
} else := res.indeterminate(
	rule_id, "REQUIREMENTS_MISSING",
	["pei.evidence_view.invariant.requirements_met", "pei.evidence_view.invariant.requirements_unknown"],
) if {
	not requirements_readable
} else := object.union(
	res.match(rule_id, cfg.candidate, decisive, "INVARIANT_INDETERMINATE_ALLOWED_UNKNOWN"),
	{"invariant_ids": [the_id]},
) if {
	condition_met
} else := res.not_match(rule_id, "CONDITION_NOT_MET")
