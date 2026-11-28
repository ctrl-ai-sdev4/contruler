# 근거 읽기. 근거 등급 상한(ADR-015)은 없앴다: DENY 후보는 그대로 DENY다 (ADR-054).
package ctrlai.lib.evidence

# PEI evidence_view에서 값을 읽는다. 없는 필드는 NO_EVIDENCE로 본다.
field(area, name) := object.get(
	input.pei,
	["evidence_view", area, name],
	{"value": null, "state": "NO_EVIDENCE"},
)

# 결론을 낼 수 없는 state. 이 state의 값은 MATCH 근거로 쓰지 않는다.
no_conclusion_states := {"NO_EVIDENCE", "BELOW_THRESHOLD", "DEFERRED"}

has_value(f) if {
	not f.state in no_conclusion_states
	f.value != null
}

# ---------- side_effect 후보 조건 ----------
#
# 조건 형식: {"dimension": "<side_effect 필드>", 다음 중 하나}
#   includes: <값>        후보에 이 값이 있으면 충족
#   includes_any: [<값>]  후보에 이 값 중 하나라도 있으면 충족
#   not_only: <값>        후보에 이 값 이외가 있으면 충족
# 후보는 Tool이 "할 수 있는" 효과다 (ASSERTED). 이번 호출의 사실이 아니므로 DENY 근거로 쓰지 않는다.
#
# 위험 상승(candidate_hit)은 값이 있으면 state와 무관하게 쓴다 (ASSUMED DELETE_STATE도 승인 요구 근거).
# "해당 없음"(candidate_known으로 hit 없음을 확정)은 negation_states일 때만 낸다 (ADR-037).
# ASSUMED·INFERRED는 추정이라 "부작용 없음"의 근거가 아니다 → 확인 못 한 차원으로 남아 INDETERMINATE.

# "없음/안전"의 근거로 쓸 수 있는 state (ADR-037). ASSERTED는 부작용 후보(Tool 자기 선언)에서만 인정하는 예외.
negation_states := {"OBSERVED", "VERIFIED", "CONFIGURED", "ASSERTED"}

# 부수효과 차원 읽기 (ADR-062). EV가 이번 호출의 인자와 검증된 call contract로 좁힌 값
# (side_effect.call_<차원>, OBSERVED)이 있으면 그것을, 없으면 Tool 전체 후보(side_effect.<차원>)를 쓴다.
# OBSERVED가 아닌 호출 값은 읽지 않는다. 호출 값이 Tool 후보 밖이어도 호출 값을 쓴다 (인자 관측이 Tool 선언보다 구체적).
side_effect_field(dimension) := call if {
	call := field("side_effect", concat("", ["call_", dimension]))
	call.state == "OBSERVED"
	call.value != null
} else := field("side_effect", dimension)

# 위 값을 읽은 필드의 경로 (Rule 결과 decisive_inputs·missing 표시용)
side_effect_path(dimension) := sprintf("pei.evidence_view.side_effect.call_%s", [dimension]) if {
	call := field("side_effect", concat("", ["call_", dimension]))
	call.state == "OBSERVED"
	call.value != null
} else := sprintf("pei.evidence_view.side_effect.%s", [dimension])

candidate_known(cond) if {
	f := side_effect_field(cond.dimension)
	has_value(f)
	f.state in negation_states
}

candidate_hit(cond) if {
	f := side_effect_field(cond.dimension)
	has_value(f)
	cond.includes in f.value
}

candidate_hit(cond) if {
	f := side_effect_field(cond.dimension)
	has_value(f)
	some v in cond.includes_any
	v in f.value
}

candidate_hit(cond) if {
	f := side_effect_field(cond.dimension)
	has_value(f)
	some v in f.value
	v != cond.not_only
}
