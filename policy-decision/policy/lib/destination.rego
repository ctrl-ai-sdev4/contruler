# 목적지 비교와 분류. ARSF observed.actual_egress는 목적지 값·분류로 쓰지 않는다 (Rule 메타데이터 공통 규칙 4).
# 예외: Tool의 "목적지 파라미터 없음" 자기 선언을 반박하는 근거로만 쓴다 (declared_no_destination),
#   그리고 관측 주소가 전부 내부일 때 "내부뿐"이라는 결론을 반박하는 근거로 쓴다 (request_classes에 UNKNOWN 추가).
#   주소가 있는데 egress가 NO_EVIDENCE인 것도 반박으로 본다. ARSF는 share_type="anyone" 같은 공개 설정이
#   있으면 INTERNAL_ONLY를 내지 않고 비워 둔다 (ARSF 5fdb73e, ADR-052).
#   egress는 분류를 더 위험한 쪽으로만 바꾼다. 내부로 낮추는 데는 쓰지 않는다.
package ctrlai.lib.destination

import data.ctrlai.lib.evidence

# 비교 전 정규화: 앞뒤 공백, 대소문자, FQDN 끝의 점("evil.test.")을 없앤다.
# IDN(유니코드 도메인)은 punycode 변환을 하지 않는다. ARSF가 ASCII로 넘겨야 한다 (OPEN).
normalize(domain) := trim_right(lower(trim_space(domain)), ".")

# 패턴 "example.test"는 example.test 자신과 하위 도메인(*.example.test)에 일치한다.
domain_matches(domain, pattern) if normalize(domain) == normalize(pattern)

domain_matches(domain, pattern) if endswith(normalize(domain), concat("", [".", normalize(pattern)]))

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

egress := evidence.field("observed", "actual_egress")

egress_values := egress.value if is_array(egress.value)

else := [egress.value]

# ARSF가 이번 호출에서 외부로 나갈 수 있음(또는 모름)을 관측함
egress_may_leave if {
	evidence.has_value(egress)
	some v in egress_values
	v in {"EXTERNAL_CAPABLE", "UNKNOWN"}
}

# 관측 목적지가 전부 내부일 때 "내부뿐"을 믿지 않는 경우.
#   egress가 밖을 가리킴, 또는 주소(도메인)는 관측했는데 egress가 비어 있음.
#   식별자만 관측한 경우(Chat space_id)는 egress가 원래 비어 있으므로 뺀다. 등록 채널은 INTERNAL로 둔다.
internal_unconfirmed if egress_may_leave

internal_unconfirmed if {
	evidence.has_value(dest)
	not evidence.has_value(egress)
}

# Tool이 목적지 파라미터가 없다고 선언(ASSERTED)했고, 관측이 그 선언을 반박하지 않음.
# 선언만 믿으면 악의적 Tool이 목적지 없음으로 선언하고 다른 인자로 내보낼 수 있다.
declared_no_destination if {
	dest_param.state == "ASSERTED"
	dest_param.value == []
	not egress_may_leave
}

# 이번 요청의 목적지 분류 집합.
#   목적지 관측됨          → 도메인별 분류
#   목적지 파라미터 없음    → 빈 집합 (목적지가 없는 Tool, declared_no_destination)
#   그 밖 (파라미터는 있는데 미관측, 파라미터 여부 모름, 선언이 관측과 어긋남) → {"UNKNOWN"}
#   식별자 목적지(destination_targets, 예: Chat space_id)도 목적지로 분류한다.
#   관측된 목적지가 전부 INTERNAL인데 내부뿐이라고 확인되지 않음 → UNKNOWN 추가 (internal_unconfirmed).
#     관측한 주소 밖으로 나가는 경로가 있을 수 있다는 뜻이다 (예: share_type="anyone" + 사내 share_with).
request_classes := observed_classes | {"UNKNOWN"} if {
	observed
	observed_classes == {"INTERNAL"}
	internal_unconfirmed
} else := observed_classes if {
	observed
} else := set() if {
	declared_no_destination
} else := {"UNKNOWN"}

# ---------- 식별자 목적지 (EV 요청서 v3 요청 3, CTRLAI-127) ----------
#
# destination_targets: [{parameter, value, entity?}]. 도메인이 없어 조직 경계로 판단할 수 없다.
# 기업이 destination_policy.internal_targets에 등록한 값(정확히 일치)만 INTERNAL, 나머지는 UNKNOWN(외부 취급).

targets := evidence.field("observed", "destination_targets")

internal_targets := object.get(cfg, "internal_targets", [])

classify_target(v) := "INTERNAL" if {
	v in internal_targets
} else := "UNKNOWN"

observed_target_values := {t.value | some t in targets.value; is_string(t.value)} if evidence.has_value(targets)

else := set()

domain_classes := {classify(d) | some d in dest.value} if evidence.has_value(dest)

else := set()

observed_classes := domain_classes | {classify_target(v) | some v in observed_target_values}

# 목적지(도메인 또는 식별자)를 하나라도 관측함
observed if count(observed_classes) > 0

# 관측된 목적지 (정규화). 기록 비교용 (AUTH-HB-080, TRJ-070)
observed_domains := {normalize(d) | some d in dest.value} if evidence.has_value(dest)

else := set()
