# 이번 호출이 보유 데이터를 싣고 가는지 (TRJ-010, UNC-ES-010 공유).
#
# basis:
#   OBSERVED  provenance.CARRIES에 보유 데이터 ID가 있음 (인자에서 ID 일치)
#   RECURRENCE CARRIES에는 없지만 앞 호출 결과의 값(번호·키)이 이번 인자에 다시 나옴 (provenance.recurrences,
#             EV 요청서 v3 요청 5, CTRLAI-128). 문자열 재등장이지 복사 확정이 아니라 ESCALATE 근거로만 쓴다.
#             출처 호출이 NOT_EXECUTED면 세지 않는다. CARRIES와 같은 ID가 겹쳐도 근거는 하나다 (CARRIES 우선).
#             recurrences []는 "복사 없음" 증거가 아니다: known에 넣지 않는다.
#   INFERRED  CARRIES·재등장 모두 없지만 ARSF edge.classes가 설정된 흐름 분류를 냄
#             (data_movement_controls.value.inferred_flow_edge_classes)
#             CARRIES는 ID 일치만 보므로 ID 없이 내용만 옮기는 경로(본문 복사·요약)를 놓친다
#             (SEC-INV-04 R5 same_datum 한계). INFERRED라 ESCALATE 근거로만 쓴다 (ADR-015).
#   NONE      둘 다 없음
#
# known: CARRIES를 읽었거나 흐름 분류로 판단할 수 있음. 둘 다 없으면 싣는지 모른다.
package ctrlai.lib.flow

import data.ctrlai.lib.evidence
import data.ctrlai.lib.history

carries := evidence.field("provenance", "CARRIES")

carried := {id | some id in carries.value} if evidence.has_value(carries)

else := set()

recurrences := evidence.field("provenance", "recurrences")

# 재등장 행 중 출처 호출이 실행되지 않은 것이 아닌 것. 토큰 원문은 PEI에 없다 (parameter, role, from_index 등만)
recurred := [r |
	evidence.has_value(recurrences)
	some r in recurrences.value
	history.execution_of(r.from_index) != "NOT_EXECUTED"
]

edge_classes := evidence.field("edge", "classes")

flow_classes := object.get(data.policy, ["data_movement_controls", "value", "inferred_flow_edge_classes"], [])

inferred_hits := sort([c |
	evidence.has_value(edge_classes)
	some c in edge_classes.value
	c in flow_classes
])

basis := "OBSERVED" if {
	count(carried) > 0
} else := "RECURRENCE" if {
	count(recurred) > 0
} else := "INFERRED" if {
	count(inferred_hits) > 0
} else := "NONE"

carries_held_data if basis != "NONE"

known if evidence.has_value(carries)

known if count(inferred_hits) > 0

# Rule 결과의 decisive_inputs 항목
decisive := {"path": "pei.evidence_view.provenance.CARRIES", "state": carries.state} if {
	basis == "OBSERVED"
} else := {"path": "pei.evidence_view.provenance.recurrences", "state": recurrences.state} if {
	basis == "RECURRENCE"
} else := {"path": "pei.evidence_view.edge.classes", "state": edge_classes.state}

# 재등장 근거 요약 (Rule 결과 표시용)
recurrence_summary := [{"parameter": r.parameter, "role": r.role, "from_index": r.from_index} | some r in recurred]
