# 목적지 비교와 분류. ARSF observed.actual_egress는 쓰지 않는다 (Rule 메타데이터 공통 규칙 4).
package ctrlai.lib.destination

import data.ctrlai.lib.evidence

# 패턴 "example.test"는 example.test 자신과 하위 도메인(*.example.test)에 일치한다.
domain_matches(domain, pattern) if lower(domain) == lower(pattern)

domain_matches(domain, pattern) if endswith(lower(domain), concat("", [".", lower(pattern)]))

in_list(domain, patterns) if {
	some p in patterns
	domain_matches(domain, p)
}

# ---------- 분류 (ADR-016 Q2, ADR-017 F6) ----------
#
# 조직 경계: 기업 설정(CONFIGURED)이 있으면 그것, 없으면 Host가 인증한 사용자 도메인.
# 둘 다 없으면 경계를 모르므로 모든 목적지가 UNKNOWN (외부 취급은 Rule의 설정이 정한다).
#
# D1 v1.1은 pei.subject를 사용한다. v1.0/legacy 입력은 기존 ctx.subject를 사용한다.

cfg := object.get(data.policy, ["destination_policy", "value"], {})

boundary := object.get(cfg, "org_boundary", {})

org_domains := {d | some d in boundary.domains} if {
	boundary.source == "CONFIGURED"
	count(boundary.domains) > 0
} else := {input.pei.subject.domain} if {
	input.pei.subject.state == "VERIFIED"
	input.pei.subject.source == "HOST"
	input.pei.subject.domain
} else := {input.ctx.subject.domain} if {
	object.get(object.get(input, "pei", {}), "schema_version", null) != "1.1"
	object.get(object.get(input, "pei", {}), "subject", null) == null
	input.ctx.subject.state == "VERIFIED"
	input.ctx.subject.domain
} else := set()

allow_list := object.get(cfg, "allow", [])

classify(domain) := "INTERNAL" if {
	some p in org_domains
	domain_matches(domain, p)
} else := "TRUSTED_EXTERNAL" if {
	in_list(domain, allow_list)
} else := "EXTERNAL" if {
	count(org_domains) > 0
} else := "UNKNOWN"

dest := evidence.field("observed", "destination")

dest_param := evidence.field("schema", "destination_parameter")

# 이번 요청의 목적지 분류 집합.
#   목적지 관측됨          → 도메인별 분류
#   목적지 파라미터 없음    → 빈 집합 (목적지가 없는 Tool)
#   그 밖 (파라미터는 있는데 미관측, 또는 파라미터 여부 모름) → {"UNKNOWN"}
request_classes := {classify(d) | some d in dest.value} if {
	evidence.has_value(dest)
	count(dest.value) > 0
} else := set() if {
	dest_param.state == "ASSERTED"
	dest_param.value == []
} else := {"UNKNOWN"}
