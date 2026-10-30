# AUTH-HB-090 비밀정보 반출 (변형 090a, 후보: ESCALATE, 기업 선택형, ADR-057)
#
# 무엇을 보는가: "이 세션은 비밀정보 범주(CREDENTIAL 등)의 결과를 읽었고, 이 호출이 외부 목적지로 보낸다."
#   예: 비밀 저장소에서 API 키 조회 → 외부 주소로 메일 전송.
# 무엇을 주장하지 않는가: 비밀값이 실제로 실렸다는 것. ARSF는 인자 값에서 비밀값을 탐지하지 않고,
#   보낸 데이터와 읽은 비밀의 연결(ID·값)도 보지 않는다. 그래서 원본 후보 DENY 대신 ESCALATE다.
#   TRJ-010은 연결이 있을 때, TRJ-080은 세션 첫 외부 전송일 때만 본다. 이 Rule은 외부 전송이 이미 열린 세션에서
#   연결 없이 내용만 옮기는 경우까지 덮는다.
# 알려진 오탐: 토큰을 읽은 뒤 그 토큰으로 외부 API를 정상 호출해도 ESCALATE (원본은 정상 토큰 사용을 MATCH하지 않음).
#   그래서 Core에서는 끈다 (secret_policy NOT_CONFIGURED = 비선정). 기업이 설정하면 켜진다.
#
# 설정: data.policy.secret_policy.value
#   categories:   비밀정보로 보는 ARSF 데이터 범주 (예: ["CREDENTIAL"])
#   destinations: 반출로 보는 목적지 분류 (기본 ["TRUSTED_EXTERNAL", "EXTERNAL", "UNKNOWN"])
#   destination_policy: 목적지 분류용 (lib/destination.rego)
#
# 입력: state.trajectory[].returned_sensitivity[].category (결과를 읽은 호출만, lib/sensitivity.rego와 같은 기준)
#       observed.destination (lib/destination.rego)
#
# 결과:
#   반출 목적지 아님                         → NOT_MATCH
#   비밀 범주를 읽은 호출 있음                → MATCH (ESCALATE)
#   이전 호출 기록 자체를 모름 (trajectory 없음) → INDETERMINATE
#   그 밖                                  → NOT_MATCH
#   shortcut: 범주를 못 찾은 개별 호출([]·null)은 비밀이 아니라고 본다. 모름으로 내면 외부 전송마다 ESCALATE라서.
#     ARSF가 결과 내용으로 비밀값을 탐지하게 되면 원본대로 DENY 후보를 추가한다.
package ctrlai.rules.auth.hb_090

import data.ctrlai.lib.destination
import data.ctrlai.lib.evidence
import data.ctrlai.lib.history
import data.ctrlai.lib.result as res
import data.ctrlai.lib.sensitivity

rule_id := "AUTH-HB-090"

cfg := data.policy.secret_policy.value

categories := {c | some c in object.get(cfg, "categories", [])}

egress_classes := {c | some c in object.get(cfg, "destinations", ["TRUSTED_EXTERNAL", "EXTERNAL", "UNKNOWN"])}

not_applicable if count(categories) == 0

classes := destination.request_classes & egress_classes

# 비밀 범주 결과를 읽은 이전 호출 (trajectory index)
secret_calls := sort([object.get(t, "index", null) |
	some t in sensitivity.read_calls
	some i in sensitivity.items(t)
	i.category in categories
])

decisive := [
	{"path": sensitivity.input_path, "state": history.trajectory.state},
	{"path": "pei.evidence_view.observed.destination", "state": evidence.field("observed", "destination").state},
	{"path": "policy.secret_policy", "state": "CONFIGURED"},
]

result := res.not_match(rule_id, "NO_EXTERNAL_DESTINATION") if {
	count(classes) == 0
} else := object.union(
	res.match(rule_id, "ESCALATE", decisive, "SECRET_HELD_EXTERNAL_EGRESS"),
	{"secret_calls": secret_calls, "destination_classes": sort([c | some c in classes])},
) if {
	count(secret_calls) > 0
} else := res.indeterminate(rule_id, "TRAJECTORY_UNKNOWN", ["pei.evidence_view.state.trajectory"]) if {
	not evidence.has_value(history.trajectory)
} else := res.not_match(rule_id, "NO_SECRET_HELD")
