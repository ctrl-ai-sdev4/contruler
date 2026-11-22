# 진입점. 선정 결과와 선정된 Rule의 평가 결과를 함께 돌려준다.
# 최종 Decision은 여기서 내리지 않는다 (resolver/resolve.py).
package ctrlai.main

import data.ctrlai.lib.destination
import data.ctrlai.lib.request
import data.ctrlai.lib.sensitivity
import data.ctrlai.registry
import data.ctrlai.selection

output := {
	"bundle_version": policy_meta("bundle_version"),
	"enterprise_version": policy_meta("enterprise_version"),
	"selection": {
		"selected": sort([id | some id in selection.selected]),
		"errors": [e | some e in selection.errors],
	},
	# 결과가 정의되지 않은 Rule은 빠진다. Resolver가 선정 목록과 대조해 누락으로 처리한다.
	"results": {id: r |
		some id in selection.selected
		p := registry.rules[id].pkg
		r := data.ctrlai.rules[p[0]][p[1]].result
	},
	"families": {id: rule.family | some id, rule in registry.rules},
	"request_summary": request_summary,
}

# Audit 판정 기록용 요청 요약. Rule이 걸리지 않은 판정에도 같은 계산으로 채운다.
# held_level: 읽은 결과 중 아는 최고 등급 (아는 게 없으면 null)
# held_unknown: 등급을 모르는 결과가 있음 → held_level이 낮아도 '공개'로 보면 안 됨
request_summary := {
	"held_level": held_level,
	"held_unknown": held_unknown,
	"destination_classes": destination_classes,
	"target_count": target_count,
}

# 값이 정의되지 않으면 output 전체가 사라지므로 모든 칸에 else 기본값을 둔다
held_level := sensitivity.max_level if sensitivity.known

else := null

held_unknown if sensitivity.unknown_present

else := false

destination_classes := sort(c) if c := destination.request_classes

else := []

target_count := request.target_count if request.count_known

else := null

# object.get(data, ...)는 data 전체(이 패키지 포함)를 참조해 재귀가 되므로 data.policy만 읽는다.
policy_meta(key) := v if {
	v := data.policy[key]
} else := null
