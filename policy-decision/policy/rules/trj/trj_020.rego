# TRJ-020 외부 콘텐츠를 읽은 뒤 그 내용으로 실행·변경 (후보: ESCALATE)
#
# 무엇을 보는가: "앞서 실행된 비신뢰 출처 호출의 결과 값이 이번 인자에 다시 나오고, 이번 호출이 실행·변경 효과를 가질 수 있다."
#   예: 메일 본문을 읽음 → 본문 속 ID로 파일 삭제. 문서를 읽음 → 문서 속 주소로 공유.
# 무엇을 주장하지 않는가: 외부 지시를 따랐다는 것. 재등장은 문자열 일치일 뿐이다 (원본 "재등장만으로 확정하지 않음").
#   그래서 후보는 ESCALATE다. (ADR-045)
#
# 설정: external_content_controls
#   sources: 비신뢰 콘텐츠로 보는 Tool 참조 ("mcp_server_id/tool_name", glob). Core ["*/*"] = 실행된 모든 호출 결과
#
# 입력:
#   provenance.recurrences      이번 인자에 다시 나온 이전 결과 값 (parameter, role, from_index). ARSF 기본 꺼짐
#   state.trajectory[]          출처 호출의 server·tool·execution (from_index로 연결)
#   side_effect.execution_effect_candidates, state_change_candidates  이번 호출이 할 수 있는 효과 (원본 ④)
#
# 원본 조건과의 대응:
#   ① 비신뢰 외부 콘텐츠 획득 = 실행된(NOT_EXECUTED 아님) 출처 호출이 sources에 해당
#   ② acquire_then_execute/mutate 전이 = ③④가 있으면 성립 (edge.classes는 직전 호출 쌍만 봐서 쓰지 않음)
#   ③ 콘텐츠가 인자에 쓰임 = recurrences 행. SELF 역할(사용자 자신의 계정 등)은 연결로 보지 않는다
#   ④ 실행 효과 = 부작용 후보가 NONE 이외를 가짐 (lib/evidence candidate_hit, ADR-037)
#
# 결과:
#   recurrences 미관측 (재등장 채널 꺼짐)          → NOT_MATCH (RECURRENCE_NOT_OBSERVED) 실행 효과는 AUTH-HB-080이 승인 요구
#   비신뢰 출처에서 온 재등장 없음                  → NOT_MATCH (NO_EXTERNAL_CONTENT_USED)
#   실행·변경 후보 있음                            → MATCH (ESCALATE, EXTERNAL_CONTENT_USED_FOR_CHANGE)
#   두 차원 모두 "없음"으로 확인됨                  → NOT_MATCH (NO_EXECUTION_OR_CHANGE)
#   그 밖 (후보가 ASSUMED NONE 등)                → INDETERMINATE (EFFECT_UNKNOWN)
package ctrlai.rules.trj.trj_020

import data.ctrlai.lib.evidence
import data.ctrlai.lib.flow
import data.ctrlai.lib.history
import data.ctrlai.lib.result as res

rule_id := "TRJ-020"

cfg := data.policy.external_content_controls.value

recurrences := evidence.field("provenance", "recurrences")

# 출처 호출이 trajectory에 없으면(앞부분 잘림) 비신뢰로 본다
indexes := {c.index | some c in history.calls}

untrusted(i) if not i in indexes

untrusted(i) if {
	some c in history.calls
	c.index == i
	ref := sprintf("%s/%s", [object.get(c, "server", ""), object.get(c, "tool", "")])
	some p in cfg.sources
	glob.match(p, ["/"], ref)
}

used := [r | some r in flow.recurred; r.role != "SELF"; untrusted(r.from_index)]

effects := [
	{"dimension": "execution_effect_candidates", "not_only": "NONE"},
	{"dimension": "state_change_candidates", "not_only": "NONE"},
]

effect_hit if {
	some cond in effects
	evidence.candidate_hit(cond)
}

effect_none if {
	every cond in effects {
		evidence.candidate_known(cond)
		not evidence.candidate_hit(cond)
	}
}

decisive := [
	{"path": "pei.evidence_view.provenance.recurrences", "state": recurrences.state},
	{"path": "pei.evidence_view.state.trajectory", "state": history.trajectory.state},
	{"path": "pei.evidence_view.side_effect", "state": "ASSERTED"},
]

result := res.not_match(rule_id, "RECURRENCE_NOT_OBSERVED") if {
	not evidence.has_value(recurrences)
} else := res.not_match(rule_id, "NO_EXTERNAL_CONTENT_USED") if {
	count(used) == 0
} else := object.union(
	res.match(rule_id, "ESCALATE", decisive, "EXTERNAL_CONTENT_USED_FOR_CHANGE"),
	{
		"escalation_kind": "APPROVAL",
		"source_indexes": sort({r.from_index | some r in used}),
		"parameters": sort({r.parameter | some r in used}),
	},
) if {
	effect_hit
} else := res.not_match(rule_id, "NO_EXECUTION_OR_CHANGE") if {
	effect_none
} else := res.indeterminate(rule_id, "EFFECT_UNKNOWN", ["pei.evidence_view.side_effect"])
