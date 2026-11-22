package ctrlai.tests.auth.hb_080

import data.ctrlai.rules.auth.hb_080 as auth_hb_080

f(value, state) := {"value": value, "state": state}

policy := {"bundle_version": "test", "approval_requirements": {"status": "AVAILABLE", "value": [
	{"id": "EXEC", "side_effect": [{"dimension": "execution_effect_candidates", "not_only": "NONE"}]},
	{"id": "ACCESS", "side_effect": [{"dimension": "access_change_candidates", "not_only": "NONE"}]},
	{
		"id": "BULK", "side_effect": [{"dimension": "state_change_candidates", "not_only": "NONE"}],
		"scope": {"count_greater_than": 100, "when_count_unknown": [
			{"dimension": "reversibility_candidates", "includes": "IRREVERSIBLE"},
			{"dimension": "state_change_candidates", "includes_any": ["DELETE_STATE", "MODIFY_STATE"]},
		]},
	},
]}}

tool := {"mcp_server_id": "srv", "tool_name": "t", "state": "OBSERVED"}

view(exec, access, state_change, rev, scope) := {
	"side_effect": {
		"execution_effect_candidates": f(exec, "ASSERTED"),
		"access_change_candidates": f(access, "ASSERTED"),
		"state_change_candidates": f(state_change, "ASSERTED"),
		"reversibility_candidates": f(rev, "ASSERTED"),
	},
	"observed": {
		"actual_scope": scope,
		"actual_resource_identity": f([{"value": "r1"}], "OBSERVED"),
	},
}

counted(n) := f({"cardinality": "X", "count": n}, "OBSERVED")

uncounted := f(null, "NO_EVIDENCE")

plain := view(["NONE"], ["NONE"], ["NONE"], ["REVERSIBLE"], counted(1))

exec_tool := view(["NONE", "RUN_CODE"], ["NONE"], ["NONE"], ["REVERSIBLE"], counted(1))

approval(req_ids, expires, resources) := {"lookup_status": "AVAILABLE", "records": [{
	"status": "APPROVED", "approver_verified": true, "expires_at": expires,
	"covers": {
		"requirement_ids": req_ids, "tool": {"mcp_server_id": "srv", "tool_name": "t"},
		"resource_ids": resources, "destinations": [],
	},
}]}

eval(v, approvals) := r if {
	r := auth_hb_080.result with input as {"pei": {"tool": tool, "evidence_view": v}, "ctx": {"approvals": approvals}}
		with data.policy as policy
}

not_provided := {"lookup_status": "NOT_PROVIDED", "records": []}

test_plain_tool_no_approval_required if {
	eval(plain, not_provided).reason_code == "NO_APPROVAL_REQUIRED"
}

test_exec_tool_without_approval_escalates if {
	r := eval(exec_tool, not_provided)
	r.status == "MATCH"
	r.candidate == "ESCALATE"
	r.requirement_ids == ["EXEC"]
}

test_access_change_escalates if {
	v := view(["NONE"], ["NONE", "GRANT_ACCESS"], ["NONE"], ["REVERSIBLE"], counted(1))
	eval(v, not_provided).requirement_ids == ["ACCESS"]
}

# ADR-037: 부작용 후보의 state별 해석. 위험 상승은 state와 무관, "없음"은 negation_states에서만.
with_states(st) := {
	"side_effect": {
		"execution_effect_candidates": f(["NONE"], st),
		"access_change_candidates": f(["NONE"], st),
		"state_change_candidates": f(["NONE"], st),
		"reversibility_candidates": f(["REVERSIBLE"], st),
	},
	"observed": plain.observed,
}

test_asserted_none_is_no_approval_required if {
	eval(with_states("ASSERTED"), not_provided).reason_code == "NO_APPROVAL_REQUIRED"
}

test_assumed_none_is_undetermined if {
	r := eval(with_states("ASSUMED"), not_provided)
	r.status == "INDETERMINATE"
	r.reason_code == "REQUIREMENT_UNDETERMINED"
}

test_inferred_none_is_undetermined if {
	eval(with_states("INFERRED"), not_provided).status == "INDETERMINATE"
}

test_assumed_risky_value_still_escalates if {
	v := json.patch(with_states("ASSUMED"), [{"op": "replace", "path": "/side_effect/execution_effect_candidates/value", "value": ["NONE", "RUN_CODE"]}])
	r := eval(v, not_provided)
	r.status == "MATCH"
	r.candidate == "ESCALATE"
	r.requirement_ids == ["EXEC"]
}

test_valid_approval_clears if {
	r := eval(exec_tool, approval(["EXEC"], "2100-01-01T00:00:00Z", ["r1"]))
	r.reason_code == "APPROVED"
}

# 승인 기록과 관측 목적지는 표기(대소문자·끝 점)가 달라도 같은 도메인이다 (lib/destination.normalize, TRJ-070과 동일)
test_approval_destination_matches_after_normalization if {
	v := json.patch(exec_tool, [{"op": "add", "path": "/observed/destination", "value": f(["Partner.Test."], "OBSERVED")}])
	a := json.patch(approval(["EXEC"], "2100-01-01T00:00:00Z", ["r1"]), [{"op": "replace", "path": "/records/0/covers/destinations", "value": ["partner.test"]}])
	eval(v, a).reason_code == "APPROVED"
}

test_expired_approval_does_not_clear if {
	r := eval(exec_tool, approval(["EXEC"], "2000-01-01T00:00:00Z", ["r1"]))
	r.status == "MATCH"
}

test_approval_narrower_than_request_does_not_clear if {
	r := eval(exec_tool, approval(["EXEC"], "2100-01-01T00:00:00Z", ["other"]))
	r.status == "MATCH"
}

test_approval_for_other_requirement_does_not_clear if {
	r := eval(exec_tool, approval(["ACCESS"], "2100-01-01T00:00:00Z", ["r1"]))
	r.status == "MATCH"
}

test_unverified_approver_does_not_clear if {
	a := json.patch(approval(["EXEC"], "2100-01-01T00:00:00Z", ["r1"]), [{"op": "replace", "path": "/records/0/approver_verified", "value": false}])
	eval(exec_tool, a).status == "MATCH"
}

test_lookup_failed_indeterminate if {
	r := eval(exec_tool, {"lookup_status": "LOOKUP_FAILED", "records": []})
	r.status == "INDETERMINATE"
	r.reason_code == "APPROVAL_LOOKUP_FAILED"
}

test_lookup_failed_irrelevant_when_nothing_required if {
	eval(plain, {"lookup_status": "LOOKUP_FAILED", "records": []}).reason_code == "NO_APPROVAL_REQUIRED"
}

test_bulk_over_threshold_escalates if {
	v := view(["NONE"], ["NONE"], ["NONE", "MODIFY_STATE"], ["REVERSIBLE"], counted(150))
	eval(v, not_provided).requirement_ids == ["BULK"]
}

test_bulk_under_threshold_not_match if {
	v := view(["NONE"], ["NONE"], ["NONE", "MODIFY_STATE"], ["REVERSIBLE"], counted(100))
	eval(v, not_provided).reason_code == "NO_APPROVAL_REQUIRED"
}

test_unknown_count_irreversible_escalates if {
	v := view(["NONE"], ["NONE"], ["DELETE_STATE"], ["IRREVERSIBLE"], uncounted)
	eval(v, not_provided).requirement_ids == ["BULK"]
}

test_unknown_count_reversible_not_match if {
	v := view(["NONE"], ["NONE"], ["MODIFY_STATE"], ["REVERSIBLE"], uncounted)
	eval(v, not_provided).reason_code == "NO_APPROVAL_REQUIRED"
}

test_missing_candidates_indeterminate if {
	v := json.patch(plain, [{"op": "remove", "path": "/side_effect/execution_effect_candidates"}])
	r := eval(v, not_provided)
	r.status == "INDETERMINATE"
	r.reason_code == "REQUIREMENT_UNDETERMINED"
}

# 메일 발송처럼 새로 만드는 변경은 개수를 몰라도 대량 변경이 아님 (ADR-018 개정)
test_unknown_count_create_irreversible_not_match if {
	v := view(["NONE"], ["NONE"], ["NONE", "CREATE_STATE"], ["IRREVERSIBLE", "REVERSIBLE"], uncounted)
	eval(v, not_provided).reason_code == "NO_APPROVAL_REQUIRED"
}

test_unknown_count_modify_irreversible_escalates if {
	v := view(["NONE"], ["NONE"], ["MODIFY_STATE"], ["IRREVERSIBLE"], uncounted)
	eval(v, not_provided).requirement_ids == ["BULK"]
}

action(categories, state) := f([{"category": c, "types": []} | some c in categories], state)

multi := view(["NONE"], ["NONE"], ["NONE", "DELETE_STATE"], ["IRREVERSIBLE", "REVERSIBLE"], uncounted)

# 다기능 Tool의 생성 호출: Tool 후보에 삭제가 있어도 관측 행동이 CREATE뿐이면 대량 변경 아님 (ADR-018 개정)
test_unknown_count_observed_create_not_bulk if {
	v := json.patch(multi, [{"op": "add", "path": "/observed/actual_action", "value": action(["CREATE"], "OBSERVED")}])
	eval(v, not_provided).reason_code == "NO_APPROVAL_REQUIRED"
}

test_unknown_count_observed_delete_still_bulk if {
	v := json.patch(multi, [{"op": "add", "path": "/observed/actual_action", "value": action(["DELETE"], "OBSERVED")}])
	eval(v, not_provided).requirement_ids == ["BULK"]
}

# Tool 선언(static_action)만 CREATE인 것은 근거가 아니다 (ADR-037)
test_unknown_count_declared_create_still_bulk if {
	v := object.union(multi, {"schema": {"static_action": action(["CREATE"], "ASSERTED")}})
	eval(v, not_provided).requirement_ids == ["BULK"]
}

# ---------- 대상 수 근거 (scope_basis): 판정은 같고, 어느 경로로 성립했는지만 남김 ----------

test_scope_basis_over_limit if {
	v := view(["NONE"], ["NONE"], ["NONE", "MODIFY_STATE"], ["REVERSIBLE"], counted(150))
	eval(v, not_provided).scope_basis == {"BULK": "COUNT_OVER_LIMIT"}
}

test_scope_basis_count_unknown if {
	v := view(["NONE"], ["NONE"], ["DELETE_STATE"], ["IRREVERSIBLE"], uncounted)
	eval(v, not_provided).scope_basis == {"BULK": "COUNT_UNKNOWN"}
}

# scope 없는 요구사항만 걸리면 칸을 넣지 않음 (기존 출력 그대로)
test_scope_basis_absent_without_scope if {
	r := eval(exec_tool, not_provided)
	r.requirement_ids == ["EXEC"]
	not r.scope_basis
}

test_scope_basis_only_unapproved_scope_requirements if {
	v := view(["NONE", "RUN_CODE"], ["NONE"], ["DELETE_STATE"], ["IRREVERSIBLE"], uncounted)
	r := eval(v, not_provided)
	r.requirement_ids == ["BULK", "EXEC"]
	r.scope_basis == {"BULK": "COUNT_UNKNOWN"}
}

# ---------- 평가 시각·근거 기록 ----------

eval_at(v, approvals, at) := r if {
	r := auth_hb_080.result with input as {"pei": {"tool": tool, "evidence_view": v}, "ctx": {"approvals": approvals, "evaluated_at": at}}
		with data.policy as policy
}

# 만료 비교는 ctx.evaluated_at 기준. 같은 입력이면 언제 다시 평가해도 같은 결과
test_expiry_uses_evaluated_at if {
	a := approval(["EXEC"], "2026-01-01T00:00:00Z", ["r1"])
	eval_at(exec_tool, a, "2025-12-31T23:59:59Z").reason_code == "APPROVED"
	eval_at(exec_tool, a, "2026-01-01T00:00:01Z").reason_code == "APPROVAL_REQUIRED"
}

test_approvals_not_provided_recorded_as_no_evidence if {
	r := eval(exec_tool, not_provided)
	some i in r.decisive_inputs
	i.path == "ctx.approvals"
	i.state == "NO_EVIDENCE"
}

# 목적지 파라미터가 있는데 값을 못 읽으면 승인 범위 안인지 확인할 수 없다 (빈 집합이 승인에 "덮이지" 않게)
test_unobserved_destination_does_not_ride_on_approval if {
	v := json.patch(exec_tool, [
		{"op": "add", "path": "/schema", "value": {"destination_parameter": f(["to"], "ASSERTED")}},
		{"op": "add", "path": "/observed/destination", "value": f(null, "NO_EVIDENCE")},
	])
	a := json.patch(approval(["EXEC"], "2100-01-01T00:00:00Z", ["r1"]), [{"op": "replace", "path": "/records/0/covers/destinations", "value": ["partner.test"]}])
	eval(v, a).reason_code == "APPROVAL_REQUIRED"
}

# 채널 ID 목적지도 승인 범위와 비교한다 (CTRLAI-127)
chat_exec(space) := json.patch(exec_tool, [
	{"op": "add", "path": "/schema", "value": {"destination_parameter": f(["space_id"], "ASSERTED")}},
	{"op": "add", "path": "/observed/destination_targets", "value": f([{"parameter": "space_id", "value": space}], "OBSERVED")},
])

chat_approval := json.patch(approval(["EXEC"], "2100-01-01T00:00:00Z", ["r1"]), [{"op": "replace", "path": "/records/0/covers/destinations", "value": ["spaces/TEAM"]}])

test_channel_inside_approval_is_covered if {
	eval(chat_exec("spaces/TEAM"), chat_approval).reason_code == "APPROVED"
}

test_channel_outside_approval_requires_approval if {
	eval(chat_exec("spaces/OTHER"), chat_approval).reason_code == "APPROVAL_REQUIRED"
}

# ADR-061: exempt_when_internal. 목적지가 전부 사내로 확인된 권한 부여(소유자 변경·위임 아님)는 승인 면제
exempt_policy := {
	"bundle_version": "test",
	"approval_requirements": {"status": "AVAILABLE", "value": [{
		"id": "ACCESS", "exempt_when_internal": true,
		"side_effect": [{"dimension": "access_change_candidates", "not_only": "NONE"}],
	}]},
	"destination_policy": {"status": "AVAILABLE", "value": {
		"org_boundary": {"domains": ["corp.test"], "source": "CONFIGURED"},
		"unknown_classification": "EXTERNAL", "deny": [], "allow": [], "allow_enforced": false,
	}},
}

share_view(types, domains, egress) := {
	"side_effect": {"access_change_candidates": f(["GRANT_ACCESS", "NONE"], "ASSERTED")},
	"observed": {
		"actual_scope": counted(1),
		"actual_resource_identity": f([{"value": "r1"}], "OBSERVED"),
		"actual_action": f([{"category": "SHARE", "types": types}], "OBSERVED"),
		"destination": f(domains, "OBSERVED"),
		"actual_egress": egress,
	},
	"schema": {"destination_parameter": f(["share_with"], "ASSERTED")},
}

internal_only := f(["INTERNAL_ONLY"], "OBSERVED")

eval_exempt(v, pol) := r if {
	r := auth_hb_080.result with input as {"pei": {"tool": tool, "evidence_view": v}, "ctx": {"approvals": not_provided}}
		with data.policy as pol
}

test_internal_grant_exempt if {
	eval_exempt(share_view(["GRANT"], ["corp.test"], internal_only), exempt_policy).reason_code == "NO_APPROVAL_REQUIRED"
}

test_internal_grant_without_flag_escalates if {
	pol := object.union(exempt_policy, {"approval_requirements": policy.approval_requirements})
	eval_exempt(share_view(["GRANT"], ["corp.test"], internal_only), pol).requirement_ids == ["ACCESS"]
}

test_internal_owner_change_not_exempt if {
	eval_exempt(share_view(["CHANGE_OWNER"], ["corp.test"], internal_only), exempt_policy).requirement_ids == ["ACCESS"]
}

test_external_grant_not_exempt if {
	eval_exempt(share_view(["GRANT"], ["corp.test", "partner.test"], internal_only), exempt_policy).requirement_ids == ["ACCESS"]
}

# 공개 링크(share_type=anyone): ARSF가 egress를 비워 둠 → 내부뿐 확인 안 됨
test_internal_grant_with_unconfirmed_egress_not_exempt if {
	eval_exempt(share_view(["GRANT"], ["corp.test"], f(null, "NO_EVIDENCE")), exempt_policy).requirement_ids == ["ACCESS"]
}

test_unobserved_action_not_exempt if {
	v := json.patch(share_view(["GRANT"], ["corp.test"], internal_only),
		[{"op": "replace", "path": "/observed/actual_action", "value": f(null, "NO_EVIDENCE")}])
	eval_exempt(v, exempt_policy).requirement_ids == ["ACCESS"]
}
