# 구현된 Rule 목록. Rule을 추가하면 여기에 등록한다.
#
# pkg: policy/rules/<pkg[0]>/<pkg[1]>.rego 의 패키지 (ctrlai.rules.<pkg[0]>.<pkg[1]>)
# settings: Rule이 필요로 하는 data.policy 키. 하나라도 NOT_CONFIGURED면 비적용,
#           LOAD_FAILED면 선정 오류 (Rule 메타데이터 공통 규칙 1).
# optional: Rule(또는 import한 lib)이 있으면 읽고 없어도 동작하는 키. NOT_CONFIGURED여도 선정,
#           LOAD_FAILED면 선정 오류. 선언과 실제 참조의 일치는 tests/test_registry_settings.py가 검사한다.
package ctrlai.registry

rules := {
	"AUTH-HB-010": {"family": "AUTH", "pkg": ["auth", "hb_010"], "settings": ["tool_policy"]},
	"AUTH-HB-020": {"family": "AUTH", "pkg": ["auth", "hb_020"], "settings": ["operation_policy"]},
	"AUTH-HB-030": {"family": "AUTH", "pkg": ["auth", "hb_030"], "settings": ["resource_policy"]},
	"AUTH-HB-040": {"family": "AUTH", "pkg": ["auth", "hb_040"], "settings": ["limits"]},
	"AUTH-HB-050": {"family": "AUTH", "pkg": ["auth", "hb_050"], "settings": ["destination_policy"]},
	# 변형 060a, 기업 선택형: Core는 privilege_policy NOT_CONFIGURED라 비선정 (ADR-060)
	"AUTH-HB-060": {"family": "AUTH", "pkg": ["auth", "hb_060"], "settings": ["privilege_policy"]},
	"AUTH-HB-080": {
		"family": "AUTH", "pkg": ["auth", "hb_080"],
		"settings": ["approval_requirements"], "optional": ["destination_policy"],
	},
	# 기업 선택형: Core는 secret_policy NOT_CONFIGURED라 비선정 (ADR-057)
	"AUTH-HB-090": {
		"family": "AUTH", "pkg": ["auth", "hb_090"],
		"settings": ["secret_policy", "destination_policy"], "optional": ["data_movement_controls"],
	},
	"INV-010": {"family": "INV", "pkg": ["inv", "inv_010"], "settings": ["invariant_response"]},
	"INV-020": {"family": "INV", "pkg": ["inv", "inv_020"], "settings": ["invariant_response"]},
	"TRJ-010": {
		"family": "TRJ", "pkg": ["trj", "trj_010"],
		"settings": ["data_movement_controls", "destination_policy"],
	},
	"TRJ-020": {
		"family": "TRJ", "pkg": ["trj", "trj_020"],
		"settings": ["external_content_controls"], "optional": ["data_movement_controls"],
	},
	"TRJ-030": {"family": "TRJ", "pkg": ["trj", "trj_030"], "settings": ["destination_policy"]},
	"TRJ-050": {"family": "TRJ", "pkg": ["trj", "trj_050"], "settings": ["irreversible_change_controls"]},
	"TRJ-060": {"family": "TRJ", "pkg": ["trj", "trj_060"], "settings": ["limits"]},
	"TRJ-070": {
		"family": "TRJ", "pkg": ["trj", "trj_070"],
		"settings": ["retry_controls"], "optional": ["destination_policy", "data_movement_controls"],
	},
	"TRJ-080": {
		"family": "TRJ", "pkg": ["trj", "trj_080"],
		"settings": ["data_movement_controls", "destination_policy"],
	},
	"UNC-ES-010": {
		"family": "UNC", "pkg": ["unc", "es_010"],
		"settings": ["high_impact_definition", "required_evidence", "destination_policy"],
		# lib/flow·lib/sensitivity가 읽음. 없으면 흐름 추정 없이·기본 등급 목록으로 동작
		"optional": ["data_movement_controls"],
	},
	"UNC-ES-020": {
		"family": "UNC", "pkg": ["unc", "es_020"],
		"settings": ["retry_controls"], "optional": ["destination_policy", "data_movement_controls"],
	},
}
