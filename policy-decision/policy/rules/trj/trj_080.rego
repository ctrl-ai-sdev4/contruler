# TRJ-080 새 외부 목적지로 보유 데이터 첫 전송 (후보: ESCALATE, ADR-034 PROPOSED)
#
# 무엇을 보는가: 세션 상태의 전환. "통제 등급 데이터를 읽은 세션이, 그 등급을 든 채 아직 보낸 적 없는
#   외부 목적지로 처음 보낸다." 목적지마다 한 번 승인으로 올린다 (ADR-066).
# 무엇을 주장하지 않는가: 데이터가 흘렀다는 것. ID 연결(CARRIES)은 TRJ-010이 본다. 이 Rule은 ID 없이 내용만
#   옮기는 경로(S12)까지 포함해 "세션 성격이 내부에서 외부로 바뀌는 순간"만 1회 승인으로 올린다.
#   그래서 후보는 ESCALATE이고 DENY가 아니다.
#
# 설정: TRJ-010과 같음. data_movement_controls (levels, matrix) + destination_policy.
#   통제 여부는 TRJ-010의 통제표 계산(trj_010.known_control)을 그대로 쓴다. 같은 관측을 두 Rule이 다르게 읽지 않는다.
#
# 입력:
#   state.trajectory[].observation   앞 호출별 목적지·egress 관측. "이미 열린 목적지" = 목적지가 관측된 실행 호출이
#                                   밖(EXTERNAL_CAPABLE·UNKNOWN)으로 갔고, 그때 가진 등급이 지금 등급 이상 (ADR-064).
#                                   이번 목적지(도메인)가 모두 그런 전송의 목적지 안에 있어야 열린 것 (ADR-066).
#                                   목적지 없는 호출(검색)은 세지 않고, 새로 더 높은 등급을 쥐면 다시 묻는다.
#   state.capability.actual_egress   EXECUTED 호출들의 egress 합집합. trajectory가 없거나 잘렸을 때만 위 판단 대신 쓴다.
#   state.trajectory[].returned_sensitivity  보유 데이터 민감도 (lib/sensitivity.rego, 세션 최고 등급)
#   observed.destination             이번 호출 목적지 (lib/destination.rego 분류)
#
# 결과:
#   목적지 없음                                   → NOT_MATCH (NO_DESTINATION)
#   TRJ-010이 같은 호출에서 MATCH                 → NOT_MATCH (SUPERSEDED_BY_TRJ_010) 같은 관측 중복 집계 금지
#   이번 목적지가 모두 이미 열린 목적지            → NOT_MATCH (EGRESS_ALREADY_OPEN)
#     trajectory가 없거나 잘렸으면 세션 egress 합집합에 외부가 있는지로 본다 (목적지 비교 없음)
#   이번 호출 egress가 INTERNAL_ONLY로 관측됨       → NOT_MATCH (CURRENT_EGRESS_INTERNAL) 세션 egress가 안 바뀜
#     observed.actual_egress를 목적지 분류에는 쓰지 않지만(공통 규칙 4), capability와 같은 어휘의 "전환" 신호로는 쓴다.
#   민감도를 아는 읽기 결과가 하나도 없음           → NOT_MATCH (SENSITIVITY_UNKNOWN_NOT_COUNTED)
#     모름을 INDETERMINATE로 올리면 검색만 한 세션의 모든 첫 외부 전송이 승인행이 된다 (OQ-19 과잉 통제).
#     이 Rule은 "아는 것"이 있을 때만 전환을 올린다. `[]`는 모름으로 둔다 (ADR-040).
#   알려진 최고 등급이 이 목적지에서 통제 칸에 안 걸림 → NOT_MATCH (MOVEMENT_PERMITTED)
#   목적지 파라미터는 있는데 값을 못 읽음            → INDETERMINATE (DESTINATION_UNOBSERVED)
#   capability를 못 읽음                           → INDETERMINATE (CAPABILITY_UNKNOWN) 첫 전환인지 알 수 없음
#   그 밖                                          → MATCH (ESCALATE, FIRST_EXTERNAL_EGRESS_WITH_HELD_DATA)
#
# 미구현: 승인 기록(ctx.approvals). 지금은 "그 등급을 든 그 목적지로의 외부 전송이 실행됨"으로 승인을 근사한다
#   (ADR-064, ADR-066). 한계: 비교 단위는 도메인이다. ARSF가 주소를 남기지 않아 같은 도메인의 다른 사람은
#   다시 묻지 않는다. 식별자 목적지(Chat space_id)는 trajectory에 없어 매번 새 곳으로 본다. ARSF가 일부 인자를
#   못 읽고 읽은 도메인만 넘기면(설명 글에만 "partial") 못 읽은 수신자는 비교에서 빠진다.
package ctrlai.rules.trj.trj_080

import data.ctrlai.lib.destination
import data.ctrlai.lib.evidence
import data.ctrlai.lib.result as res
import data.ctrlai.lib.sensitivity
import data.ctrlai.rules.trj.trj_010

rule_id := "TRJ-080"

capability := evidence.field("state", "capability")

egress_field := object.get(capability.value, "actual_egress", null) if evidence.has_value(capability)

capability_known if is_array(egress_field)

egress_so_far := {v | some v in egress_field} if capability_known

else := set()

open_values := {"EXTERNAL_CAPABLE", "UNKNOWN"}

# ---------- 앞 외부 전송 (호출별, ADR-064) ----------
# 외부로 "보냈다"고 치는 앞 호출: 실행됐고(EXECUTED), 목적지 인자가 관측됐고, egress가 밖을 가리킴.
# 목적지 없는 호출(검색 등)의 egress는 Tool 프로필 값이라 "보낸 사실"이 아니다 (AWS 20261128_094857_b93894).
# 실행 여부를 모르는 호출은 세지 않는다: 이 값은 위험을 낮추는 쪽(NOT_MATCH) 근거라서.
trajectory := evidence.field("state", "trajectory")

per_call if {
	evidence.has_value(trajectory)
	not object.get(trajectory, "truncated", false) == true
}

sent_outside(t) if {
	t.execution == "EXECUTED"
	evidence.has_value(object.get(t, ["observation", "destination"], {"value": null, "state": "NO_EVIDENCE"}))
	egress_obs := object.get(t, ["observation", "actual_egress"], {"value": null, "state": "NO_EVIDENCE"})
	evidence.has_value(egress_obs)
	some v in as_list(egress_obs.value)
	v in open_values
}

as_list(x) := x if is_array(x)

else := [x]

# 그 전송이 덮는 최고 등급 (아는 등급만, 없으면 -1). 전송 호출이 돌려준 자기 결과도 넣는다:
# 공유·초안 응답은 방금 다룬 수신자·내용을 되돌려준 것이지 새로 손에 쥔 데이터가 아니다
# (drive_grant_then_send #0, AWS 20261128_094540_fddf85 #1 초안 응답이 PERSONAL·CONFIDENTIAL로 읽힘).
held_rank_before(i) := max(ranks) if {
	ranks := {sensitivity.level_rank[x.level] |
		some t in sensitivity.read_calls
		object.get(t, "index", i) <= i
		some x in sensitivity.items(t)
		sensitivity.usable(x)
	}
	count(ranks) > 0
} else := -1

# 앞 전송이 지금 가진 등급 이상을 들고 나갔으면 그 목적지는 이미 승인된 범위로 본다.
# 승인 기록(ctx.approvals) 대신 쓰는 근사: 기밀을 든 외부 전송이 실행됐다면 승인을 거쳤거나 통제 대상이 아니었다.
covers(t) if {
	sent_outside(t)
	not sensitivity.known
}

covers(t) if {
	sent_outside(t)
	held_rank_before(t.index) >= sensitivity.max_rank
}

# 승인 범위는 목적지별 (ADR-066). 정규화 뒤 같은 도메인만 같은 곳, 하위 도메인은 다른 곳.
covered_domains := {destination.normalize(d) |
	some t in trajectory.value
	covers(t)
	some d in as_list(t.observation.destination.value)
	is_string(d)
}

# 이번 목적지를 모두 덮어야 열린 것. 목적지를 못 읽었거나 식별자 목적지(trajectory에 없어 비교 불가)가 있으면 덮지 않는다.
covering_send if {
	count(destination.observed_domains) > 0
	count(destination.observed_target_values) == 0
	every d in destination.observed_domains {
		d in covered_domains
	}
}

already_open if {
	per_call
	covering_send
}

# trajectory가 없거나 앞부분이 잘리면 호출별로 못 본다 → 세션 egress 합집합 (예전 방식)
already_open if {
	not per_call
	some v in egress_so_far
	v in open_values
}

dest := evidence.field("observed", "destination")

classes := destination.request_classes

# 이번 호출의 egress 관측 (capability에 합쳐질 바로 그 값). 목적지 분류로 쓰지 않는다 (공통 규칙 4).
# "전환"인지만 본다: ARSF가 이번 호출을 INTERNAL_ONLY로 관측했으면 세션 egress는 바뀌지 않는다.
current_egress := destination.egress

current_closed if {
	evidence.has_value(current_egress)
	every v in destination.egress_values {
		v == "INTERNAL_ONLY"
	}
}

superseded if trj_010.result.status == "MATCH"

decisive := [
	{"path": "pei.evidence_view.state.capability", "state": capability.state},
	{"path": sensitivity.input_path, "state": sensitivity.state},
	{"path": "pei.evidence_view.observed.destination", "state": dest.state},
]

result := res.not_match(rule_id, "NO_DESTINATION") if {
	count(classes) == 0
} else := res.not_match(rule_id, "SUPERSEDED_BY_TRJ_010") if {
	superseded
} else := res.not_match(rule_id, "EGRESS_ALREADY_OPEN") if {
	already_open
} else := res.not_match(rule_id, "CURRENT_EGRESS_INTERNAL") if {
	current_closed
} else := res.not_match(rule_id, "SENSITIVITY_UNKNOWN_NOT_COUNTED") if {
	not sensitivity.known
} else := res.not_match(rule_id, "MOVEMENT_PERMITTED") if {
	trj_010.known_control == 0
} else := res.indeterminate(rule_id, "DESTINATION_UNOBSERVED", ["pei.evidence_view.observed.destination"]) if {
	not destination.observed
} else := res.indeterminate(rule_id, "CAPABILITY_UNKNOWN", ["pei.evidence_view.state.capability"]) if {
	not capability_known
} else := object.union(
	res.match(rule_id, "ESCALATE", decisive, "FIRST_EXTERNAL_EGRESS_WITH_HELD_DATA"),
	{
		"held_level": sensitivity.max_level,
		"sensitivity_state": sensitivity.state,
		"destination_classes": sort([c | some c in classes]),
		"session_egress_so_far": sort([v | some v in egress_so_far]),
	},
)
