# Rule 결과 공통 형식. 모든 Rule은 이 함수로만 결과를 만든다.
#
# status: MATCH | NOT_MATCH | INDETERMINATE | ERROR (원본 공통 3절)
# candidate: MATCH일 때만. 근거 등급 상한 적용 후 값
package ctrlai.lib.result

import data.ctrlai.lib.evidence

match(rule_id, candidate, decisive, reason_code) := {
	"rule_id": rule_id,
	"status": "MATCH",
	"candidate": final,
	"original_candidate": candidate,
	"capped": final != candidate,
	"decisive_inputs": decisive,
	"reason_code": reason_code,
} if {
	final := evidence.capped(candidate, decisive)
}

not_match(rule_id, reason_code) := {
	"rule_id": rule_id,
	"status": "NOT_MATCH",
	"candidate": null,
	"reason_code": reason_code,
}

# missing: 결과를 바꿀 수 있는데 확인하지 못한 입력 경로 목록
indeterminate(rule_id, reason_code, missing) := {
	"rule_id": rule_id,
	"status": "INDETERMINATE",
	"candidate": null,
	"reason_code": reason_code,
	"missing_inputs": missing,
}
