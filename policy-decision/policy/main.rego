# 진입점. 선정 결과와 선정된 Rule의 평가 결과를 함께 돌려준다.
# 최종 Decision은 여기서 내리지 않는다 (resolver/resolve.py).
package ctrlai.main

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
}

# object.get(data, ...)는 data 전체(이 패키지 포함)를 참조해 재귀가 되므로 data.policy만 읽는다.
policy_meta(key) := v if {
	v := data.policy[key]
} else := null
