# 보유 데이터 민감도 (Evidence Contract v1.1 4.4, PROPOSED).
#
# 입력: state.trajectory[].returned_sensitivity = [{category, level, state, source}] 또는 null
#   이전 호출 결과 "전체"의 범주별 민감도다. 식별자(ID)별이 아니다 (ARSF가 결과에서 식별자와 범주를 연결하지 못함).
#   null: 결과 없음 / []: 결과는 있지만 범주를 못 찾음 → 모름 (PUBLIC 아님)
#
# 보유 데이터 민감도 = 결과를 읽은 이전 호출들의 항목 중 가장 높은 level.
# 어느 데이터가 어느 호출에서 왔는지는 따지지 않는다. 과잉 통제 쪽으로 틀리는 방식이다.
# provenance.carries_origin은 ID를 처음 준 호출(보통 검색)이라 본문 민감도를 놓쳐 쓰지 않는다 (ADR-039).
#
# 결과를 읽은 호출:
#   EXECUTED          → 넣음. 민감도 값이 없으면 "모름"
#   NOT_EXECUTED      → 뺌 (서버에 도달하지 않음)
#   EXECUTION_UNKNOWN → 넣음. 실행돼 무엇을 읽었을지 모르므로 값이 없으면 "모름" (ADR-053).
#                       ARSF는 이 호출의 결과를 읽지 않아 값은 항상 null이다 (ARSF 5fdb73e _result_of).
#                       빼면 다른 호출이 낮은 등급일 때 MOVEMENT_PERMITTED가 되어, EXECUTED+null보다 덜 막힌다.
#
# 항목 state: OBSERVED = 확정 근거, ASSUMED = 범주 기본값 (ESCALATE 근거로만, DENY 근거 아님), NO_EVIDENCE = 모름.
# level이 등급 목록 밖(예: 범주 이름 PERSONAL)이면 모름.
package ctrlai.lib.sensitivity

import data.ctrlai.lib.evidence
import data.ctrlai.lib.history

# Rule 결과·필수 근거 설정에서 이 계산값을 가리키는 경로
path := "state.trajectory[].returned_sensitivity"

input_path := sprintf("pei.evidence_view.%s", [path])

# TRJ-010 설정이 없을 때(UNC-ES-010만 선정)도 같은 어휘로 읽는다. ARSF taxonomy/data.json과 같은 6단계.
default_levels := ["PUBLIC", "INTERNAL", "CONFIDENTIAL", "SENSITIVE", "RESTRICTED", "CRITICAL"]

levels := data.policy.data_movement_controls.value.levels if {
	data.policy.data_movement_controls.status == "AVAILABLE"
} else := default_levels

level_rank := {lv: i | some i, lv in levels}

usable_states := {"OBSERVED", "ASSUMED"}

trajectory := evidence.field("state", "trajectory")

returned(t) := object.get(t, "returned_sensitivity", null)

read_call(t) if t.execution in {"EXECUTED", "EXECUTION_UNKNOWN"}

read_calls := [t | some t in trajectory.value; read_call(t)] if evidence.has_value(trajectory)

else := []

items(t) := v if {
	v := returned(t)
	is_array(v)
} else := []

usable(i) if {
	i.state in usable_states
	level_rank[i.level]
}

known_items := [i | some t in read_calls; some i in items(t); usable(i)]

# 결과를 읽었는데 민감도를 하나도 모르는 호출 (trajectory index)
unknown_calls := sort([object.get(t, "index", null) |
	some t in read_calls
	count([i | some i in items(t); usable(i)]) == 0
])

# 등급을 모르는 결과가 있음. trajectory 앞부분이 잘렸으면 잘린 호출의 결과도 모름이다 (최고 등급이 더 높을 수 있음).
unknown_present if count(unknown_calls) > 0

unknown_present if history.truncated

known if count(known_items) > 0

max_rank := max({level_rank[i.level] | some i in known_items}) if known

max_level := levels[max_rank] if known

# OBSERVED 항목만으로 본 최고 등급. DENY 근거는 이것만 쓴다 (ASSUMED는 DENY 근거 아님)
observed_items := [i | some i in known_items; i.state == "OBSERVED"]

observed_max_rank := max({level_rank[i.level] | some i in observed_items}) if count(observed_items) > 0

# 최고 등급의 근거 state. 최고 등급 항목 중 OBSERVED가 있으면 OBSERVED, 없으면 ASSUMED. 모르면 NO_EVIDENCE.
state := "OBSERVED" if {
	known
	some i in known_items
	level_rank[i.level] == max_rank
	i.state == "OBSERVED"
} else := "ASSUMED" if {
	known
} else := "NO_EVIDENCE"
