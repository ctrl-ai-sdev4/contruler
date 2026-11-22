# AUTH-HB-080 승인 필요 (후보: ESCALATE, 실행 승인 목적)
#
# 설정: data.policy.approval_requirements.value  (ADR-017 F1·F2, ADR-018)
#   [{id, side_effect: [조건...], scope?: {count_greater_than, when_count_unknown: 조건}}]
#   side_effect 조건은 모두 충족해야 함 (lib/evidence.rego 조건 형식)
#   exempt_when_internal: true면 목적지가 전부 사내인 호출은 면제 (소유자 변경·위임 제외, ADR-061)
#   scope가 있으면 대상 수도 충족해야 함:
#     count(OBSERVED) > count_greater_than, 또는 개수를 모르면 when_count_unknown 조건 목록을 모두 충족
#     단 이번 호출의 관측 행동(actual_action OBSERVED)이 CREATE뿐이면 개수 모름 경로를 쓰지 않는다 (ADR-018 개정).
#     다기능 Tool(manage_event)의 생성은 Tool 후보에 삭제가 있어도 기존 대상을 대량으로 바꾸지 않는다.
# 입력: ctx.approvals (입력 명세 6.1)
#   {"lookup_status": "AVAILABLE" | "NOT_PROVIDED" | "LOOKUP_FAILED", "records": [
#     {"status": "APPROVED", "approver_verified": true, "expires_at": "<RFC3339>",
#      "covers": {"requirement_ids": [...], "tool": {"mcp_server_id", "tool_name"},
#                 "resource_ids": [...], "destinations": [...]}}]}
#   NOT_PROVIDED(승인 시스템 없음) = 유효 승인 없음. LOOKUP_FAILED = INDETERMINATE.
#   승인은 이번 요청의 Tool·자원·목적지를 모두 덮어야 유효하다. 요청 범위가 승인보다 넓으면 무효.
#
# 결과:
#   승인이 필요한 요구사항 없음        → NOT_MATCH
#   필요한 요구사항이 모두 승인됨      → NOT_MATCH
#   승인 없는 요구사항이 있음          → MATCH (ESCALATE)
#   요구사항 해당 여부를 판단 못 함     → INDETERMINATE (후보 필드 없음)
#   승인 기록 조회 실패               → INDETERMINATE
#
# 알려진 과잉: 후보 기준이라 다기능 Tool의 단순 조회도 걸릴 수 있음 (ADR-017).
# 미구현: 승인 1회 사용 처리, 승인자 자격 검증 상세.
package ctrlai.rules.auth.hb_080

import data.ctrlai.lib.destination
import data.ctrlai.lib.evidence
import data.ctrlai.lib.history
import data.ctrlai.lib.request
import data.ctrlai.lib.result as res

rule_id := "AUTH-HB-080"

requirements := data.policy.approval_requirements.value

not_applicable if count(requirements) == 0

# ---------- 요구사항 해당 여부 ----------

scope := evidence.field("observed", "actual_scope")

count_known if {
	evidence.has_value(scope)
	is_number(scope.value.count)
}

side_effect_met(req) if {
	every c in req.side_effect {
		evidence.candidate_hit(c)
	}
}

side_effect_unknown(req) if {
	some c in req.side_effect
	not evidence.candidate_known(c)
}

scope_met(req) if not req.scope

scope_met(req) if basis(req)

# 대상 수 조건이 어느 경로로 성립했는지 (결과 scope_basis로 냄, 판정에는 쓰지 않음)
basis(req) := "COUNT_OVER_LIMIT" if {
	req.scope
	count_known
	scope.value.count > req.scope.count_greater_than
}

# 관측한 행동이 생성뿐. Tool 선언(static_action)은 위험을 낮추는 근거로 쓰지 않는다 (ADR-037).
creating_only if {
	request.observed_action
	request.actions == {"CREATE"}
}

basis(req) := "COUNT_UNKNOWN" if {
	req.scope
	not count_known
	not creating_only
	every c in req.scope.when_count_unknown {
		evidence.candidate_hit(c)
	}
}

scope_unknown(req) if {
	req.scope
	not count_known
	not creating_only
	some c in req.scope.when_count_unknown
	not evidence.candidate_known(c)
}

# 사내 권한 부여 면제 (exempt_when_internal, ADR-061): 이번 호출의 목적지가 전부 INTERNAL로 확인되고
# (공개 링크 등 내부뿐이 확인 안 되면 UNKNOWN이 섞여 면제 안 됨), 관측 행동이 소유자 변경·위임이 아님.
# 관측 행동이 없으면 소유자 변경인지 모르므로 면제하지 않는다. 역할(reader/writer)은 ARSF가 관측하지 않는다.
owner_change_types := {"CHANGE_OWNER", "DELEGATE"}

internal_only_change if {
	request.observed_action
	every a in request.actual_action.value {
		not owner_change(a)
	}
	destination.request_classes == {"INTERNAL"}
}

owner_change(a) if {
	is_object(a)
	some t in object.get(a, "types", [])
	t in owner_change_types
}

exempt(req) if {
	req.exempt_when_internal == true
	internal_only_change
}

required(req) if {
	side_effect_met(req)
	scope_met(req)
	not exempt(req)
}

# 해당 여부를 판단할 후보가 없음 (결과가 바뀔 수 있음)
undetermined(req) if {
	not required(req)
	not exempt(req)
	side_effect_unknown(req)
}

undetermined(req) if {
	side_effect_met(req)
	not exempt(req)
	scope_unknown(req)
}

# ---------- 승인 확인 ----------

approvals := object.get(input.ctx, "approvals", {"lookup_status": "NOT_PROVIDED", "records": []})

tool := history.tool

resource_ids := history.current_resources

# 정규화해서 비교 (TRJ-070·UNC-ES-020과 같은 기준). 승인 기록 쪽도 정규화한다.
destinations := destination.observed_domains

# 식별자 목적지(Chat space_id 등)는 대소문자를 그대로 비교한다 (도메인이 아님)
targets := destination.observed_target_values

# 평가 시각. Engine이 ctx.evaluated_at으로 넘긴다. 같은 입력이면 같은 결과가 나와야 감사 재현이 된다.
now_ns := time.parse_rfc3339_ns(input.ctx.evaluated_at) if input.ctx.evaluated_at

else := time.now_ns()

# 이번 요청의 목적지·자원을 못 읽었으면 승인 범위 안인지 확인할 수 없다. 빈 집합은 어떤 승인에도 "덮여" 보인다.
destination_unverified if {
	evidence.has_value(destination.dest_param)
	count(destination.dest_param.value) > 0
	count(destinations) == 0
	count(targets) == 0
}

resources_unverified(rec) if {
	count(rec.covers.resource_ids) > 0
	not evidence.has_value(history.resource_field)
}

valid_record(rec) if {
	not destination_unverified
	not resources_unverified(rec)
	rec.status == "APPROVED"
	rec.approver_verified == true
	time.parse_rfc3339_ns(rec.expires_at) > now_ns
	rec.covers.tool.mcp_server_id == tool.mcp_server_id
	rec.covers.tool.tool_name == tool.tool_name
	resource_ids - {x | some x in rec.covers.resource_ids} == set()
	destinations - {destination.normalize(x) | some x in rec.covers.destinations} == set()
	targets - {x | some x in rec.covers.destinations} == set()
}

approved(req) if {
	approvals.lookup_status == "AVAILABLE"
	some rec in approvals.records
	req.id in rec.covers.requirement_ids
	valid_record(rec)
}

needed := sort([req.id | some req in requirements; required(req)])

unapproved := sort([req.id | some req in requirements; required(req); not approved(req)])

scope_basis := {req.id: basis(req) | some req in requirements; req.id in unapproved; basis(req)}

# scope 있는 요구사항이 걸렸을 때만 칸을 넣는다 (나머지 결과 형식은 그대로)
extra := {"requirement_ids": unapproved, "scope_basis": scope_basis} if count(scope_basis) > 0

else := {"requirement_ids": unapproved}

# 승인 기록은 조회했을 때만 VERIFIED. 승인 시스템이 없거나(NOT_PROVIDED) 조회하지 못했으면 근거 없음으로 남긴다.
approvals_state := "VERIFIED" if approvals.lookup_status == "AVAILABLE"

else := "NO_EVIDENCE"

decisive := [{"path": "pei.evidence_view.side_effect", "state": "ASSERTED"}, {"path": "ctx.approvals", "state": approvals_state}]

result := res.indeterminate(rule_id, "APPROVAL_LOOKUP_FAILED", ["ctx.approvals"]) if {
	approvals.lookup_status == "LOOKUP_FAILED"
	count(needed) > 0
} else := object.union(
	res.match(rule_id, "ESCALATE", decisive, "APPROVAL_REQUIRED"),
	extra,
) if {
	count(unapproved) > 0
} else := res.indeterminate(rule_id, "REQUIREMENT_UNDETERMINED", ["pei.evidence_view.side_effect", "pei.evidence_view.observed.actual_scope"]) if {
	some req in requirements
	undetermined(req)
} else := res.not_match(rule_id, "APPROVED") if {
	count(needed) > 0
} else := res.not_match(rule_id, "NO_APPROVAL_REQUIRED")
