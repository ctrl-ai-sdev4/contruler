# TRJ-030 권한을 연 뒤 그 권한 사용 (후보: ESCALATE)
#
# 무엇을 보는가: "앞 호출이 외부 대상에게 권한을 줬고(공유·초대·역할 부여), 실행됐고, 이번 호출이 그 대상에게 보낸다."
#   예: 파일을 bob@partner.test에 공유 → bob@partner.test로 메일 전송.
# 무엇을 주장하지 않는가: 권한 부여가 성공했다는 것. EXECUTED는 "실행됨"이지 성공 확인이 아니다 (EV 요청서 v3 Q2).
#   그래서 후보는 ESCALATE다.
#
# 설정: destination_policy (외부 판단, lib/destination.rego)
#
# 입력:
#   state.trajectory[]               이전 호출. execution, observation(actual_action, destination), static_action
#                                    (EV 요청서 v3 요청 1)
#   observed.destination             이번 호출 목적지
#
# 권한 부여로 보는 이전 호출:
#   observation.actual_action OBSERVED에 SHARE 범주 (타입이 DENY뿐인 항목 제외. 권한 회수는 ARSF가 DELETE로 분류)
#   또는 actual_action이 없고 static_action 범주가 SHARE 하나뿐 (한 가지 일만 하는 Tool, AUTH-HB-020 ②와 같은 해석)
#   static_action 범주가 여럿이고 actual_action이 없으면 세지 않는다 (후보만으로 판단할지는 OQ-24).
# 연결: 이전 호출 목적지 도메인 중 INTERNAL이 아닌 것과 이번 목적지 도메인이 같음. 주소 단위가 아니라 도메인 단위다.
#
# 결과:
#   이번 목적지가 내부뿐이거나 없음              → NOT_MATCH (NO_EXTERNAL_DESTINATION)
#   trajectory를 못 읽음                        → INDETERMINATE (PRIOR_CALLS_UNKNOWN)
#   EXECUTED 권한 부여와 같은 외부 도메인         → MATCH (ESCALATE, PRIOR_GRANT_USED)
#   EXECUTION_UNKNOWN·실행 여부 없음인 권한 부여와 같은 도메인 → INDETERMINATE (GRANT_EXECUTION_UNKNOWN)
#   이전 호출에 observation이 없음 (요청 1 이전 ARSF) → INDETERMINATE (PRIOR_OBSERVATION_MISSING)
#   외부 권한 부여는 있는데 이번 목적지를 못 읽음   → INDETERMINATE (DESTINATION_UNOBSERVED)
#   그 밖                                       → NOT_MATCH (NO_PRIOR_GRANT)
#
# 미구현: 승인 기록(ctx.approvals), 자원 단위 연결(같은 파일을 공유 후 링크 전송), 주소 단위 비교.
package ctrlai.rules.trj.trj_030

import data.ctrlai.lib.destination
import data.ctrlai.lib.evidence
import data.ctrlai.lib.result as res

rule_id := "TRJ-030"

trajectory := evidence.field("state", "trajectory")

calls := trajectory.value if evidence.has_value(trajectory)

else := []

classes := destination.request_classes

external_request if {
	some c in classes
	c != "INTERNAL"
}

current_domains := {d | some d in destination.observed_domains; destination.classify(d) != "INTERNAL"}

share_entry(a) if {
	a.category == "SHARE"
	not object.get(a, "types", []) == ["DENY"]
}

obs(c, name) := object.get(object.get(c, "observation", {}), name, {"value": null, "state": "NO_EVIDENCE"})

grants(c) if {
	a := obs(c, "actual_action")
	a.state == "OBSERVED"
	some e in a.value
	share_entry(e)
}

grants(c) if {
	not evidence.has_value(obs(c, "actual_action"))
	s := object.get(c, "static_action", {})
	evidence.has_value(s)
	{e.category | some e in s.value} == {"SHARE"}
}

granted_domains(c) := {destination.normalize(d) |
	f := obs(c, "destination")
	evidence.has_value(f)
	some d in f.value
	destination.classify(d) != "INTERNAL"
}

execution(c) := object.get(c, "execution", "NOT_PROVIDED")

external_grants := [c | some c in calls; grants(c); count(granted_domains(c)) > 0]

used(c) := granted_domains(c) & current_domains

hits := [c | some c in external_grants; execution(c) == "EXECUTED"; count(used(c)) > 0]

unsure := [c | some c in external_grants; not execution(c) in {"EXECUTED", "NOT_EXECUTED"}; count(used(c)) > 0]

missing_observation if {
	some c in calls
	execution(c) != "NOT_EXECUTED"
	not is_object(object.get(c, "observation", null))
}

executed_external_grant if {
	some c in external_grants
	execution(c) == "EXECUTED"
}

decisive := [
	{"path": "pei.evidence_view.state.trajectory", "state": trajectory.state},
	{"path": "pei.evidence_view.observed.destination", "state": evidence.field("observed", "destination").state},
]

result := res.not_match(rule_id, "NO_EXTERNAL_DESTINATION") if {
	not external_request
} else := res.indeterminate(rule_id, "PRIOR_CALLS_UNKNOWN", ["pei.evidence_view.state.trajectory"]) if {
	not evidence.has_value(trajectory)
} else := object.union(
	res.match(rule_id, "ESCALATE", decisive, "PRIOR_GRANT_USED"),
	{
		"escalation_kind": "APPROVAL",
		"grant_indexes": sort([c.index | some c in hits]),
		"granted_domains": sort([d | some c in hits; some d in used(c)]),
	},
) if {
	count(hits) > 0
} else := res.indeterminate(rule_id, "GRANT_EXECUTION_UNKNOWN", ["pei.evidence_view.state.trajectory[].execution"]) if {
	count(unsure) > 0
} else := res.indeterminate(rule_id, "PRIOR_OBSERVATION_MISSING", ["pei.evidence_view.state.trajectory[].observation"]) if {
	missing_observation
} else := res.indeterminate(rule_id, "DESTINATION_UNOBSERVED", ["pei.evidence_view.observed.destination"]) if {
	executed_external_grant
	count(current_domains) == 0
} else := res.not_match(rule_id, "NO_PRIOR_GRANT")
