# AUTH-HB-060 권한 확대 (변형 060a, 후보: ESCALATE, ADR-060)
#
# 무엇을 보는가: "이 호출은 권한을 주거나 소유자를 바꿀 수 있고, 기업이 이 에이전트에게 허용한 권한 변경이 아니다."
#   예: 권한 부여를 허용하지 않은 배포에서 에이전트가 문서 공유(GRANT_ACCESS) Tool을 부름.
# 무엇을 주장하지 않는가: 누구에게 어떤 역할을 주는지. ARSF는 역할 인자를 관측하지 않고, IAM 권한 정보도 없다(OQ-17).
#   그래서 원본 후보 DENY 대신 ESCALATE다. IAM 공급원이 붙으면 원본(금지 역할 부여 = DENY)을 추가한다.
# AUTH-HB-080 CORE-APR-ACCESS와 겹친다. 차이: 080은 기업이 relax.disable로 끌 수 있고 허용 범위를 보지 않는다.
#   이 Rule은 기업이 허용하지 않은 권한 부여만 잡아서, 080을 끈 배포에서도 남는 안전망이다.
#
# 설정: data.policy.privilege_policy.value
#   allowed_access_changes: 이 에이전트에게 허용한 권한 변경 (GRANT_ACCESS / CHANGE_OWNER). [] = 모두 확인
#   Core는 NOT_CONFIGURED라 비선정. 기업이 설정하면 켜진다.
#   D1 authorization.c_base는 읽지 않는다. 정책 원본은 PD 설정 하나다 (ADR-022).
#
# 입력: side_effect.access_change_candidates (GRANT_ACCESS / CHANGE_OWNER / REVOKE_ACCESS / NONE)
#
# 비선정: 권한 후보를 확정할 수 있는데(ADR-037 negation_states) 부여 값이 없음.
#         REVOKE_ACCESS는 권한을 줄이므로 세지 않는다.
#
# 결과:
#   허용 목록 밖 부여 후보 있음               → MATCH (ESCALATE)
#   부여 후보가 모두 허용 목록 안              → NOT_MATCH
#   권한 후보를 모름 (값 없음 또는 추정 state) → INDETERMINATE
package ctrlai.rules.auth.hb_060

import data.ctrlai.lib.evidence
import data.ctrlai.lib.result as res

rule_id := "AUTH-HB-060"

grant_values := {"GRANT_ACCESS", "CHANGE_OWNER"}

allowed := {v | some v in object.get(data.policy.privilege_policy.value, "allowed_access_changes", [])}

access := evidence.field("side_effect", "access_change_candidates")

grants := {v | some v in access.value; v in grant_values} if evidence.has_value(access)

else := set()

access_known if {
	evidence.has_value(access)
	access.state in evidence.negation_states
}

not_applicable if {
	access_known
	count(grants) == 0
}

outside := grants - allowed

decisive := [
	{"path": "pei.evidence_view.side_effect.access_change_candidates", "state": access.state},
	{"path": "policy.privilege_policy", "state": "CONFIGURED"},
]

result := object.union(
	res.match(rule_id, "ESCALATE", decisive, "PRIVILEGE_GRANT_NOT_ALLOWED"),
	{"outside_values": sort([v | some v in outside])},
) if {
	count(outside) > 0
} else := res.not_match(rule_id, "GRANT_ALLOWED") if {
	count(grants) > 0
} else := res.indeterminate(rule_id, "ACCESS_CHANGE_UNKNOWN", [
	"pei.evidence_view.side_effect.access_change_candidates",
])
