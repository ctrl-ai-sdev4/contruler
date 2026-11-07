"""Policy preflight (등록·배포 시점, merge(schema=True)·validate_policy.py) rejects data errors.

PD 실행은 가벼운 검사만 한다 (adapter/config.py). 실행 시 거부는 test_startup_* 참고.
"""

import copy
import json
import subprocess
import sys

import pytest

import engine
from adapter import config
from service import DecisionService, Settings

CORE = config.load(engine.CORE_BUNDLE)
ROOT = engine.ROOT


def enterprise(key, value):
    return {"policy": {key: {"status": "AVAILABLE", "value": value}}}


BAD_VALUES = [
    ("data_movement_controls", {"levels": ["CRITICAL", "PUBLIC"]}),
    ("data_movement_controls", {"matrix": [{"min_level": "PERSONAL", "destination": "EXTERNAL", "control": "DENY"}]}),
    ("data_movement_controls", {"matrix": [{"min_level": "PUBLIC", "destination": "EXTERNAL", "control": "DENYY"}]}),
    ("destination_policy", {"unknown_classification": "INTERNAL"}),
    ("destination_policy", {"allow_enforced": "false"}),
    ("destination_policy", {"org_boundary": {"domains": [], "source": "AGENT"}}),
    ("tool_policy", {"denny": ["shell/*"]}),
    ("resource_policy", {"authorization_responsibility": "AGENT"}),
    ("operation_policy", {"rules": [{"tools": ["x/*"], "deny": ["DELET"]}]}),
    ("invariant_response", {"SEC-INV-04": {"on_violated": "NONE"}}),
    ("approval_requirements", [{"id": "a", "side_effect": [{"dimension": "execution_effect_candidates", "includes": "TYPO"}]}]),
    ("approval_requirements", [{"id": "a", "side_effect": [{"dimension": "execution_effect_candidates", "includes": "NONE", "not_only": "NONE"}]}]),
    ("approval_requirements", [{"id": "a", "side_effect": [{"dimension": "typo", "includes": "NONE"}]}]),
    ("privilege_policy", {"allowed_access_changes": ["TYPO"]}),
    ("required_evidence", [{"id": "a", "when": {"high_impact": False, "destination": ["EXTERNAL"], "carries_held_data": True}, "path": "state.trajectory", "min_state": "OBSERVED"}]),
]
for number in (-1, True, 1.5):
    BAD_VALUES.append(("limits", {"per_request": [{"actions": ["*"], "max_targets": number, "kind": "ABSOLUTE", "on_unknown_count": "INDETERMINATE"}]}))
BAD_VALUES.append(("limits", {"cumulative": [{"actions": ["READ"], "max_items": 10, "window": "DAY", "on_unknown_count": "INDETERMINATE"}]}))


@pytest.mark.parametrize("key,value", BAD_VALUES)
def test_invalid_policy_value_has_path(key, value):
    with pytest.raises(ValueError, match=f"policy.{key}.value"):
        config.merge(CORE, enterprise(key, value), schema=True)


@pytest.mark.parametrize("value", [42, [], {}, {"policy": []}, {"policy": {"typo": {"status": "AVAILABLE", "value": {}}}}])
def test_invalid_document_shape(value):
    with pytest.raises(ValueError):
        config.merge(CORE, value, schema=True)


def test_partial_overlay_validated_after_merge():
    merged = config.merge(CORE, enterprise("data_movement_controls", {"matrix": []}), schema=True)
    assert merged["policy"]["data_movement_controls"]["value"]["levels"] == list(CORE["policy"]["data_movement_controls"]["value"]["levels"])
    report = config.inspect_policy(CORE, enterprise("data_movement_controls", {"matrix": []}))
    assert report["effective_policy"]["policy"]["data_movement_controls"]["value"]["matrix"] == CORE["policy"]["data_movement_controls"]["value"]["matrix"]


def test_core_available_value_requires_effective_fields():
    core = copy.deepcopy(CORE)
    del core["policy"]["data_movement_controls"]["value"]["levels"]
    with pytest.raises(ValueError, match="levels"):
        config.merge(core, None, schema=True)


@pytest.mark.parametrize("key", ["approval_requirements", "required_evidence"])
def test_duplicate_ids_rejected_even_with_different_conditions(key):
    items = copy.deepcopy(CORE["policy"][key]["value"][:1])
    items.append({**items[0], "floor": True})
    with pytest.raises(ValueError, match="duplicate id"):
        config.merge(CORE, enterprise(key, items), schema=True)


def test_unknown_evidence_path_rejected():
    item = copy.deepcopy(CORE["policy"]["required_evidence"]["value"][0])
    item.update(id="ENT-REQ", path="state.trajectroy")
    with pytest.raises(ValueError, match="unsupported Evidence path"):
        config.merge(CORE, enterprise("required_evidence", [item]), schema=True)


def test_empty_core_id_list_still_uses_id_merge():
    core = copy.deepcopy(CORE)
    core["policy"]["approval_requirements"]["value"] = []
    item = copy.deepcopy(CORE["policy"]["approval_requirements"]["value"][0])
    assert config.merge(core, enterprise("approval_requirements", [item]), schema=True)["policy"]["approval_requirements"]["value"] == [item]
    ent = enterprise("approval_requirements", [item])
    ent["policy"]["approval_requirements"]["relax"] = {"disable": ["unknown"], "reason": "r"}
    with pytest.raises(ValueError):
        config.merge(core, ent, schema=True)


def test_bundled_configs_remain_valid():
    for path in [*ROOT.glob("data/enterprise.*.json"), *ROOT.glob("tests/fixtures/profiles/*.json")]:
        config.inspect_policy(CORE, config.load(path))


def test_schema_covers_core_settings_and_contract_sensitivity_order():
    schema = json.loads((ROOT / "data/schema/policy.schema.json").read_text())
    keys = set(schema["properties"]["policy"]["properties"]) - set(config.META_KEYS)
    assert keys == set(CORE["policy"]) - set(config.META_KEYS)
    contract = json.loads((ROOT / "docs/contract/pei-1.1.schema.json").read_text())
    levels = schema["$defs"]["data_movement_controls_value"]["properties"]["levels"]["const"]
    # PEI additionally allows null to represent unknown sensitivity; it is not a rank.
    assert levels == [value for value in contract["$defs"]["sensitivity"]["enum"] if value is not None]


def test_hash_is_stable_for_json_key_order_and_changes_with_control():
    original = config.inspect_policy(CORE, None)
    reordered = json.loads(json.dumps(CORE, sort_keys=True))
    assert config.inspect_policy(reordered, None)["policy_data_hash"] == original["policy_data_hash"]
    updated = config.inspect_policy(CORE, enterprise("tool_policy", {"deny": ["shell/*"]}))
    assert updated["policy_data_hash"] != original["policy_data_hash"]
    assert updated["changes"][0]["path"] == "policy.tool_policy"
    assert CORE["policy"]["tool_policy"]["status"] == "NOT_CONFIGURED"


def cli(*args):
    return subprocess.run([sys.executable, str(ROOT / "tools/validate_policy.py"), *map(str, args)],
                          capture_output=True, text=True)


def test_cli_valid_and_effective_output():
    result = cli("--enterprise", ROOT / "data/enterprise.demo-1.json")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["valid"] is True
    assert "effective_policy" not in json.loads(result.stdout)
    detailed = cli("--show-effective")
    assert detailed.returncode == 0, detailed.stderr
    assert json.loads(detailed.stdout)["effective_policy"] == config.merge(CORE, None, schema=True)


@pytest.mark.parametrize("text,expected", [
    ('{"policy":{"tool_policy":{"status":"AVAILABLE","value":{"allow_enforced":"false"}}}}', 1),
    ('{"policy":', 1),
    ('{"policy":{},"policy":{}}', 1),
    ('{"policy":{"_number":NaN}}', 1),
    ('{"policy":{"_number":1e999}}', 1),
    ('{"policy":{"tool_policy":{"status":"LOAD_FAILED"}}}', 1),
])
def test_cli_invalid_config_exit_code(tmp_path, text, expected):
    path = tmp_path / "enterprise.json"
    path.write_text(text)
    result = cli("--enterprise", path)
    assert result.returncode == expected
    assert json.loads(result.stderr)["valid"] is False
    assert not result.stdout


def test_cli_missing_file_exit_code(tmp_path):
    assert cli("--enterprise", tmp_path / "missing.json").returncode == 2


@pytest.mark.opa
@pytest.mark.parametrize("bad_core", [False, True])
def test_startup_rejects_config_before_evaluation(tmp_path, monkeypatch, bad_core):
    path = tmp_path / "bad.json"
    # 실행 시에는 가벼운 검사만 한다 (값 단위 검사는 등록·배포 시점). 그래도 Core 버전 없음과
    # Enterprise 키 오타는 평가 전에 막는다
    document = copy.deepcopy(CORE) if bad_core else enterprise("tool_polcy", {"allow_enforced": False})
    if bad_core:
        del document["policy"]["bundle_version"]
    path.write_text(json.dumps(document))
    svc = DecisionService(Settings(**{"core_path" if bad_core else "enterprise_path": path}))
    ready, _ = svc.readiness()
    assert not ready
    assert svc.checks["core_bundle" if bad_core else "enterprise_config"] == "LOAD_FAILED"

    def unexpected(*args, **kwargs):
        pytest.fail("invalid configuration reached evaluation")

    monkeypatch.setattr(engine, "run_opa", unexpected)
    from pei_util import step
    result = svc.decide_for_enforcement(step("gmail_normal", 0))
    assert result["decision"] is None
    assert result["error"]["code"] == "DECISION_SERVICE_UNAVAILABLE"
