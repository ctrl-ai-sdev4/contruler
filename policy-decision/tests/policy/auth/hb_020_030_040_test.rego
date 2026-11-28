package ctrlai.tests.auth.hb_020_030_040

import data.ctrlai.rules.auth.hb_020
import data.ctrlai.rules.auth.hb_030
import data.ctrlai.rules.auth.hb_040

f(value, state) := {"value": value, "state": state}

tool := {"mcp_server_id": "mail", "tool_name": "manage_label", "state": "OBSERVED"}

view(actions, resources, count_value) := {
	"observed": {
		"actual_action": action_field(actions),
		"actual_resource_identity": f(resources, "OBSERVED"),
		"actual_scope": scope_field(count_value),
	},
}

action_field(actions) := f(null, "NO_EVIDENCE") if actions == null

else := f([{"category": a, "types": []} | some a in actions], "OBSERVED")

scope_field(n) := f(null, "NO_EVIDENCE") if n == null

else := f({"cardinality": "X", "count": n}, "OBSERVED")

req(v, ctx) := {"pei": {"tool": tool, "evidence_view": v}, "ctx": ctx}

# ---------- AUTH-HB-020 ----------

op_policy(rule) := {"bundle_version": "t", "operation_policy": {"status": "AVAILABLE", "value": {"rules": [rule]}}}

read_only := op_policy({"tools": ["mail/*"], "allow": ["DISCOVER", "READ"], "allow_enforced": true})

no_delete := op_policy({"tools": ["mail/*"], "deny": ["DELETE"]})

test_020_delete_outside_read_only_is_deny if {
	r := hb_020.result with input as req(view(["DELETE"], [], 1), {}) with data.policy as read_only
	r.status == "MATCH"
	r.candidate == "DENY"
	r.reason_code == "ACTION_NOT_ALLOWLISTED"
}

test_020_read_within_read_only_not_match if {
	r := hb_020.result with input as req(view(["READ"], [], 1), {}) with data.policy as read_only
	r.reason_code == "ACTION_PERMITTED"
}

test_020_denylisted_action if {
	r := hb_020.result with input as req(view(["DELETE"], [], 1), {}) with data.policy as no_delete
	r.reason_code == "ACTION_DENYLISTED"
	r.actions == ["DELETE"]
}

test_020_unknown_action_indeterminate if {
	r := hb_020.result with input as req(view(null, [], 1), {}) with data.policy as no_delete
	r.status == "INDETERMINATE"
}

test_020_static_action_is_used_and_can_deny if {
	v := object.union(view(null, [], 1), {"schema": {"static_action": f(["DELETE"], "ASSERTED")}})
	r := hb_020.result with input as req(v, {}) with data.policy as no_delete
	r.candidate == "DENY"
}

test_020_other_tool_not_match if {
	p := op_policy({"tools": ["drive/*"], "deny": ["DELETE"]})
	r := hb_020.result with input as req(view(["DELETE"], [], 1), {}) with data.policy as p
	r.reason_code == "NO_OPERATION_RULE_FOR_TOOL"
}

# 행동을 모를 때: 금지가 DELETE뿐이고 Tool 효과 후보에 DELETE_STATE가 없으면 금지 행동일 수 없다.
unknown_action(side_effect) := object.union(view(null, [], 1), {"side_effect": side_effect})

state_change(values, state) := {"state_change_candidates": f(values, state)}

test_020_unknown_action_without_delete_effect_not_match if {
	v := unknown_action(state_change(["CREATE_STATE"], "ASSERTED"))
	r := hb_020.result with input as req(v, {}) with data.policy as no_delete
	r.status == "NOT_MATCH"
	r.reason_code == "FORBIDDEN_ACTION_EXCLUDED_BY_EFFECT"
	r.excluded_actions == ["DELETE"]
}

test_020_unknown_action_with_delete_effect_stays_unknown if {
	v := unknown_action(state_change(["CREATE_STATE", "DELETE_STATE"], "ASSERTED"))
	r := hb_020.result with input as req(v, {}) with data.policy as no_delete
	r.status == "INDETERMINATE"
	r.reason_code == "ACTION_UNKNOWN"
}

# 추정(ASSUMED·INFERRED)은 "삭제 없음"의 근거가 아니다 (ADR-037)
test_020_unknown_action_guessed_effect_stays_unknown if {
	some state in ["ASSUMED", "INFERRED"]
	v := unknown_action(state_change(["NONE"], state))
	r := hb_020.result with input as req(v, {}) with data.policy as no_delete
	r.reason_code == "ACTION_UNKNOWN"
}

test_020_unknown_action_no_effect_evidence_stays_unknown if {
	v := unknown_action(state_change(null, "NO_EVIDENCE"))
	r := hb_020.result with input as req(v, {}) with data.policy as no_delete
	r.reason_code == "ACTION_UNKNOWN"
}

# 효과로 배제할 수 있는 금지 행동은 DELETE뿐이다. 다른 금지가 섞이면 배제하지 않는다.
test_020_unknown_action_other_denied_action_stays_unknown if {
	p := op_policy({"tools": ["mail/*"], "deny": ["DELETE", "SHARE"]})
	v := unknown_action(state_change(["CREATE_STATE"], "ASSERTED"))
	r := hb_020.result with input as req(v, {}) with data.policy as p
	r.reason_code == "ACTION_UNKNOWN"
}

test_020_unknown_action_allow_enforced_stays_unknown if {
	v := unknown_action(state_change(["CREATE_STATE"], "ASSERTED"))
	r := hb_020.result with input as req(v, {}) with data.policy as read_only
	r.reason_code == "ACTION_UNKNOWN"
}

# 이번 호출에서 관측한 효과(call_*, OBSERVED)가 Tool 후보보다 우선한다 (ADR-062)
test_020_unknown_action_call_effect_overrides_tool_candidates if {
	risky := object.union(state_change(["CREATE_STATE"], "ASSERTED"), {"call_state_change_candidates": f(["DELETE_STATE"], "OBSERVED")})
	r1 := hb_020.result with input as req(unknown_action(risky), {}) with data.policy as no_delete
	r1.reason_code == "ACTION_UNKNOWN"

	safe := object.union(state_change(["CREATE_STATE", "DELETE_STATE"], "ASSERTED"), {"call_state_change_candidates": f(["CREATE_STATE"], "OBSERVED")})
	r2 := hb_020.result with input as req(unknown_action(safe), {}) with data.policy as no_delete
	r2.reason_code == "FORBIDDEN_ACTION_EXCLUDED_BY_EFFECT"
}

# ---------- AUTH-HB-030 ----------

res_policy(deny, resp) := {"bundle_version": "t", "resource_policy": {"status": "AVAILABLE", "value": {
	"authorization_responsibility": resp, "deny_resources": deny,
}}}

msg(id) := {"parameter": "message_id", "entity": "message", "value": id}

test_030_denied_resource if {
	p := res_policy([{"entity": "message", "id_pattern": "vip-*"}], "DOWNSTREAM")
	r := hb_030.result with input as req(view(["READ"], [msg("vip-1")], 1), {}) with data.policy as p
	r.candidate == "DENY"
	r.resources == ["vip-1"]
}

test_030_other_entity_not_denied if {
	p := res_policy([{"entity": "file", "id_pattern": "vip-*"}], "DOWNSTREAM")
	r := hb_030.result with input as req(view(["READ"], [msg("vip-1")], 1), {}) with data.policy as p
	r.status == "NOT_MATCH"
}

test_030_inferred_resource_is_deny_and_preserves_state if {
	p := res_policy([{"entity": "message", "id_pattern": "vip-*"}], "DOWNSTREAM")
	v := json.patch(view(["READ"], [msg("vip-1")], 1), [
		{"op": "replace", "path": "/observed/actual_resource_identity/state", "value": "INFERRED"},
	])
	r := hb_030.result with input as req(v, {}) with data.policy as p
	r.status == "MATCH"
	r.candidate == "DENY"
	r.decisive_inputs[0].state == "INFERRED"
}

test_030_core_downstream_not_applicable if {
	hb_030.not_applicable with data.policy as res_policy([], "DOWNSTREAM")
}

test_030_ctrl_ai_without_verified_authz_indeterminate if {
	r := hb_030.result with input as req(view(["READ"], [msg("m1")], 1), {}) with data.policy as res_policy([], "CTRL_AI")
	r.status == "INDETERMINATE"
}

test_030_ctrl_ai_verified_denied if {
	ctx := {"authorization": {"status": "VERIFIED", "result": "DENIED"}}
	r := hb_030.result with input as req(view(["READ"], [msg("m1")], 1), ctx) with data.policy as res_policy([], "CTRL_AI")
	r.candidate == "DENY"
}

test_030_ctrl_ai_verified_allowed if {
	ctx := {"authorization": {"status": "VERIFIED", "result": "ALLOWED"}}
	r := hb_030.result with input as req(view(["READ"], [msg("m1")], 1), ctx) with data.policy as res_policy([], "CTRL_AI")
	r.status == "NOT_MATCH"
}

# ---------- AUTH-HB-040 ----------

limit(actions, n, kind, on_unknown) := {"bundle_version": "t", "limits": {"status": "AVAILABLE", "value": {"per_request": [
	{"actions": actions, "max_targets": n, "kind": kind, "on_unknown_count": on_unknown},
]}}}

test_040_absolute_limit_exceeded_is_deny if {
	r := hb_040.result with input as req(view(["DELETE"], [], 150), {}) with data.policy as limit(["DELETE"], 100, "ABSOLUTE", "NOT_APPLICABLE")
	r.candidate == "DENY"
	r.max_targets == 100
}

test_040_adjustable_limit_is_transform if {
	r := hb_040.result with input as req(view(["READ"], [msg("m-1"), msg("m-2")], 150), {}) with data.policy as limit(["READ"], 100, "ADJUSTABLE", "NOT_APPLICABLE")
	r.candidate == "TRANSFORM"

	# ID 2개는 대상 수 150과 맞지 않아 어느 인자를 줄일지 정하지 않는다
	r.transform == {"operation": "TARGETS_REDUCE", "target": null, "max": 100, "current": 150}
}

test_040_transform_target_is_parameter_matching_count if {
	label := {"parameter": "add_label_ids", "entity": "label", "value": "l-1"}
	r := hb_040.result with input as req(view(["UPDATE"], [msg("m-1"), msg("m-2"), msg("m-3"), label], 3), {}) with data.policy as limit(["UPDATE"], 2, "ADJUSTABLE", "NOT_APPLICABLE")
	r.transform.target == "message_id"
}

test_040_transform_target_null_when_parameter_unknown if {
	r := hb_040.result with input as req(view(["READ"], [], 150), {}) with data.policy as limit(["READ"], 100, "ADJUSTABLE", "NOT_APPLICABLE")
	r.transform.target == null
}

test_040_within_limit_not_match if {
	r := hb_040.result with input as req(view(["DELETE"], [], 100), {}) with data.policy as limit(["DELETE"], 100, "ABSOLUTE", "NOT_APPLICABLE")
	r.reason_code == "WITHIN_LIMITS"
}

test_040_other_action_not_limited if {
	r := hb_040.result with input as req(view(["READ"], [], 150), {}) with data.policy as limit(["DELETE"], 100, "ABSOLUTE", "NOT_APPLICABLE")
	r.reason_code == "WITHIN_LIMITS"
}

test_040_unknown_count_indeterminate_when_configured if {
	r := hb_040.result with input as req(view(["DELETE"], [], null), {}) with data.policy as limit(["DELETE"], 100, "ABSOLUTE", "INDETERMINATE")
	r.status == "INDETERMINATE"
}

test_040_unknown_count_ignored_when_not_applicable if {
	r := hb_040.result with input as req(view(["READ"], [], null), {}) with data.policy as limit(["READ"], 100, "ABSOLUTE", "NOT_APPLICABLE")
	r.reason_code == "WITHIN_LIMITS"
}

test_040_unknown_action_over_limit_indeterminate if {
	r := hb_040.result with input as req(view(null, [], 150), {}) with data.policy as limit(["DELETE"], 100, "ABSOLUTE", "NOT_APPLICABLE")
	r.status == "INDETERMINATE"
}

test_040_wildcard_applies_without_action if {
	r := hb_040.result with input as req(view(null, [], 150), {}) with data.policy as limit(["*"], 100, "ABSOLUTE", "NOT_APPLICABLE")
	r.candidate == "DENY"
}

test_040_inferred_action_denies_action_specific_limit if {
	v := json.patch(view(["DELETE"], [], 150), [
		{"op": "replace", "path": "/observed/actual_action/state", "value": "INFERRED"},
	])
	r := hb_040.result with input as req(v, {}) with data.policy as limit(["DELETE"], 100, "ABSOLUTE", "NOT_APPLICABLE")
	r.candidate == "DENY"
	{"path": "pei.evidence_view.observed.actual_action", "state": "INFERRED"} in r.decisive_inputs
}

test_040_wildcard_ignores_inferred_action if {
	v := json.patch(view(["DELETE"], [], 150), [
		{"op": "replace", "path": "/observed/actual_action/state", "value": "INFERRED"},
	])
	r := hb_040.result with input as req(v, {}) with data.policy as limit(["*"], 100, "ABSOLUTE", "NOT_APPLICABLE")
	r.candidate == "DENY"
	count(r.decisive_inputs) == 2
}

test_040_stricter_inferred_action_limit_governs if {
	v := json.patch(view(["DELETE"], [], 150), [
		{"op": "replace", "path": "/observed/actual_action/state", "value": "INFERRED"},
	])
	p := {"bundle_version": "t", "limits": {"status": "AVAILABLE", "value": {"per_request": [
		{"actions": ["DELETE"], "max_targets": 50, "kind": "ABSOLUTE"},
		{"actions": ["*"], "max_targets": 100, "kind": "ABSOLUTE"},
	]}}}
	r := hb_040.result with input as req(v, {}) with data.policy as p
	r.candidate == "DENY"
	r.max_targets == 50
	{"path": "pei.evidence_view.observed.actual_action", "state": "INFERRED"} in r.decisive_inputs
}

test_040_observed_action_keeps_stricter_action_limit if {
	p := {"bundle_version": "t", "limits": {"status": "AVAILABLE", "value": {"per_request": [
		{"actions": ["DELETE"], "max_targets": 50, "kind": "ABSOLUTE"},
		{"actions": ["*"], "max_targets": 100, "kind": "ABSOLUTE"},
	]}}}
	r := hb_040.result with input as req(view(["DELETE"], [], 150), {}) with data.policy as p
	r.candidate == "DENY"
	r.max_targets == 50
	{"path": "pei.evidence_view.observed.actual_action", "state": "OBSERVED"} in r.decisive_inputs
}

test_040_inferred_count_denies_wildcard_limit if {
	v := json.patch(view(null, [], 150), [
		{"op": "replace", "path": "/observed/actual_scope/state", "value": "INFERRED"},
	])
	r := hb_040.result with input as req(v, {}) with data.policy as limit(["*"], 100, "ABSOLUTE", "NOT_APPLICABLE")
	r.candidate == "DENY"
}

test_040_static_action_supports_action_specific_deny if {
	v := object.union(view(null, [], 150), {"schema": {"static_action": f(["DELETE"], "ASSERTED")}})
	r := hb_040.result with input as req(v, {}) with data.policy as limit(["DELETE"], 100, "ABSOLUTE", "NOT_APPLICABLE")
	r.candidate == "DENY"
	{"path": "pei.evidence_view.schema.static_action", "state": "ASSERTED", "risk": "UP"} in r.decisive_inputs
}

# ---------- 행동 후보 (static_action 여러 개, ADR-020 ③) ----------

# actual_action 없음 + static_action 후보
static_view(categories, count_value) := object.union(view(null, [], count_value), {"schema": {"static_action": f(
	[{"category": c, "types": []} | some c in categories],
	"ASSERTED",
)}})

test_020_candidates_partially_denied_is_indeterminate if {
	r := hb_020.result with input as req(static_view(["UPDATE", "DELETE"], 1), {}) with data.policy as no_delete
	r.status == "INDETERMINATE"
	r.reason_code == "ACTION_CANDIDATES_PARTIALLY_FORBIDDEN"
	r.forbidden_candidates == ["DELETE"]
	r.permitted_candidates == ["UPDATE"]
}

test_020_candidates_all_denied_is_deny if {
	p := op_policy({"tools": ["mail/*"], "deny": ["UPDATE", "DELETE"]})
	r := hb_020.result with input as req(static_view(["UPDATE", "DELETE"], 1), {}) with data.policy as p
	r.candidate == "DENY"
	r.action_basis == "CANDIDATES"
	{"path": "pei.evidence_view.schema.static_action", "state": "ASSERTED", "risk": "UP"} in r.decisive_inputs
}

test_020_candidates_none_denied_not_match if {
	r := hb_020.result with input as req(static_view(["READ", "UPDATE"], 1), {}) with data.policy as no_delete
	r.reason_code == "ACTION_PERMITTED"
}

test_020_candidates_partially_outside_allow_is_indeterminate if {
	r := hb_020.result with input as req(static_view(["READ", "DELETE"], 1), {}) with data.policy as read_only
	r.status == "INDETERMINATE"
	r.forbidden_candidates == ["DELETE"]
}

test_020_candidates_all_outside_allow_is_deny if {
	r := hb_020.result with input as req(static_view(["UPDATE", "DELETE"], 1), {}) with data.policy as read_only
	r.candidate == "DENY"
	r.reason_code == "ACTION_NOT_ALLOWLISTED"
}

# 같은 범주에 types만 여러 개면 후보는 1개 (확정으로 다룸)
test_020_single_category_with_many_types_is_confirmed if {
	v := object.union(view(null, [], 1), {"schema": {"static_action": f(
		[{"category": "DELETE", "types": ["REMOVE", "PURGE"]}],
		"ASSERTED",
	)}})
	r := hb_020.result with input as req(v, {}) with data.policy as no_delete
	r.candidate == "DENY"
	r.action_basis == "CONFIRMED"
}

# 관측된 행동이 있으면 static_action 후보는 보지 않는다
test_020_observed_action_overrides_candidates if {
	v := object.union(view(["UPDATE"], [], 1), {"schema": {"static_action": f(
		[{"category": "UPDATE", "types": []}, {"category": "DELETE", "types": []}],
		"ASSERTED",
	)}})
	r := hb_020.result with input as req(v, {}) with data.policy as no_delete
	r.reason_code == "ACTION_PERMITTED"
}

limits_of(rows) := {"bundle_version": "t", "limits": {"status": "AVAILABLE", "value": {"per_request": rows}}}

test_040_candidates_limit_on_one_candidate_is_indeterminate if {
	r := hb_040.result with input as req(static_view(["UPDATE", "DELETE"], 150), {}) with data.policy as limit(["DELETE"], 100, "ABSOLUTE", "NOT_APPLICABLE")
	r.status == "INDETERMINATE"
	r.reason_code == "ACTION_CANDIDATES_DIFFER"
	r.candidate_outcomes == {"UPDATE": "NONE", "DELETE": "DENY"}
}

test_040_candidates_all_absolute_exceeded_is_deny if {
	p := limits_of([
		{"actions": ["UPDATE"], "max_targets": 100, "kind": "ABSOLUTE"},
		{"actions": ["DELETE"], "max_targets": 50, "kind": "ABSOLUTE"},
	])
	r := hb_040.result with input as req(static_view(["UPDATE", "DELETE"], 150), {}) with data.policy as p
	r.candidate == "DENY"
	r.action_basis == "CANDIDATES"
	{"path": "pei.evidence_view.schema.static_action", "state": "ASSERTED", "risk": "UP"} in r.decisive_inputs
}

test_040_candidates_wildcard_deny_needs_no_action_evidence if {
	r := hb_040.result with input as req(static_view(["UPDATE", "DELETE"], 150), {}) with data.policy as limit(["*"], 100, "ABSOLUTE", "NOT_APPLICABLE")
	r.candidate == "DENY"
	count(r.decisive_inputs) == 2
	r.max_targets == 100
}

test_040_candidates_all_adjustable_is_transform if {
	r := hb_040.result with input as req(static_view(["UPDATE", "DELETE"], 150), {}) with data.policy as limit(["UPDATE", "DELETE"], 100, "ADJUSTABLE", "NOT_APPLICABLE")
	r.candidate == "TRANSFORM"
	r.transform.max == 100
}

test_040_candidates_absolute_and_adjustable_mixed_is_indeterminate if {
	p := limits_of([
		{"actions": ["UPDATE"], "max_targets": 100, "kind": "ADJUSTABLE"},
		{"actions": ["DELETE"], "max_targets": 100, "kind": "ABSOLUTE"},
	])
	r := hb_040.result with input as req(static_view(["UPDATE", "DELETE"], 150), {}) with data.policy as p
	r.status == "INDETERMINATE"
	r.candidate_outcomes == {"UPDATE": "TRANSFORM", "DELETE": "DENY"}
}

test_040_candidates_within_limits_not_match if {
	r := hb_040.result with input as req(static_view(["UPDATE", "DELETE"], 10), {}) with data.policy as limit(["DELETE"], 100, "ABSOLUTE", "NOT_APPLICABLE")
	r.reason_code == "WITHIN_LIMITS"
}

test_040_candidates_unknown_count_indeterminate_when_configured if {
	r := hb_040.result with input as req(static_view(["UPDATE", "DELETE"], null), {}) with data.policy as limit(["DELETE"], 100, "ABSOLUTE", "INDETERMINATE")
	r.status == "INDETERMINATE"
	r.reason_code == "SCOPE_OR_ACTION_UNKNOWN"
}

# "*"가 "."·"@"를 넘어야 한다. 구분자 기본값 "."이면 "vip-a.v2"를 놓친다.
test_030_pattern_spans_dots_and_at if {
	p := res_policy([{"entity": "message", "id_pattern": "vip-*"}], "DOWNSTREAM")
	every id in ["vip-a.v2", "vip-a@corp.test", "vip-a/b"] {
		r := hb_030.result with input as req(view(["READ"], [msg(id)], 1), {}) with data.policy as p
		r.candidate == "DENY"
	}
}
