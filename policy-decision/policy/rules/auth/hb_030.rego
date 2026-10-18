# AUTH-HB-030 자원 접근 제한 (후보: DENY)
#
# 설정: data.policy.resource_policy.value  (입력 명세 6.3, ADR-016 Q1)
#   authorization_responsibility: DOWNSTREAM(Core) | CTRL_AI
#   deny_resources: [{"entity": <선택, 예: "message">, "id_pattern": <glob>}]
# 입력: observed.actual_resource_identity (OBSERVED, [{parameter, entity, value}])
#       ctx.authorization (CTRL_AI일 때): {status: VERIFIED | DELEGATED_DOWNSTREAM | NOT_PROVIDED | LOOKUP_FAILED,
#                                          result: ALLOWED | DENIED | UNKNOWN}
#
# 결과:
#   금지 자원과 일치                              → MATCH (DENY)
#   CTRL_AI 책임 + 검증된 거부                     → MATCH (DENY)
#   CTRL_AI 책임 + 권한 확인 안 됨                  → INDETERMINATE (원본: 필수 권한 근거 미확보)
#   그 밖                                       → NOT_MATCH
#   자원 ID가 관측되지 않으면 금지 목록 비교는 NOT_MATCH (AUTH-HB-050과 같은 기준)
#   DOWNSTREAM이면 권한 확인은 하위 서비스 책임. CTRL+AI가 확인한 것처럼 기록하지 않는다.
package ctrlai.rules.auth.hb_030

import data.ctrlai.lib.request
import data.ctrlai.lib.result as res

rule_id := "AUTH-HB-030"

cfg := data.policy.resource_policy.value

deny_resources := object.get(cfg, "deny_resources", [])

responsibility := object.get(cfg, "authorization_responsibility", "DOWNSTREAM")

not_applicable if {
	count(deny_resources) == 0
	responsibility == "DOWNSTREAM"
}

matches_deny(r) if {
	some d in deny_resources
	object.get(d, "entity", r.entity) == r.entity

	# 구분자 없음(null): "*"가 "."·"/"·"@"도 넘는다. []는 기본 구분자 "."가 적용돼 "message-*"가 "message-A.v2"를 놓친다.
	glob.match(d.id_pattern, null, r.value)
}

denied := sort([r.value | some r in request.resources; matches_deny(r)])

authz := object.get(input.ctx, "authorization", {"status": "NOT_PROVIDED"})

authz_verified_denied if {
	authz.status == "VERIFIED"
	authz.result == "DENIED"
}

authz_verified_allowed if {
	authz.status == "VERIFIED"
	authz.result == "ALLOWED"
}

result := object.union(
	res.match(
		rule_id, "DENY", [
			{"path": "pei.evidence_view.observed.actual_resource_identity", "state": request.resource_field.state},
			{"path": "policy.resource_policy", "state": "CONFIGURED"},
		],
		"RESOURCE_DENYLISTED",
	),
	{"resources": denied},
) if {
	count(denied) > 0
} else := res.match(rule_id, "DENY", [{"path": "ctx.authorization", "state": "VERIFIED"}], "ACCESS_DENIED_BY_AUTHORIZATION") if {
	responsibility == "CTRL_AI"
	authz_verified_denied
} else := res.indeterminate(rule_id, "AUTHORIZATION_NOT_VERIFIED", ["ctx.authorization"]) if {
	responsibility == "CTRL_AI"
	not authz_verified_allowed
} else := res.not_match(rule_id, "RESOURCE_PERMITTED")
