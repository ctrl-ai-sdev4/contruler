"""Core controls survive additive overlays; weakening must be explicit."""

import copy
import json

import pytest

import engine
from adapter import config
from audit.history import DecisionHistory
from pei_util import extra, step
from service import DecisionService, Settings

CORE = config.load(engine.CORE_BUNDLE)


def ent(key, value, relax=None):
    setting = {"status": "AVAILABLE", "value": value}
    if relax is not None:
        setting["relax"] = relax
    return {"policy": {key: setting}}


def cell(level="CONFIDENTIAL", destination="EXTERNAL", control="ESCALATE", **extra):
    return {"min_level": level, "destination": destination, "control": control, **extra}


def merged(core, key, value, relax=None):
    return config.merge(core, ent(key, value, relax))["policy"][key]["value"]


def test_matrix_addition_keeps_every_core_cell():
    value = merged(CORE, "data_movement_controls", {"matrix": [cell("INTERNAL", control="DENY")]})
    for row in CORE["policy"]["data_movement_controls"]["value"]["matrix"]:
        assert row in value["matrix"]
    assert cell("INTERNAL", control="DENY") in value["matrix"]


def test_empty_or_weaker_matrix_cannot_disable_core():
    for matrix in ([], [cell(control="NONE")]):
        value = merged(CORE, "data_movement_controls", {"matrix": matrix})
        assert cell() in value["matrix"]


def test_floor_allows_enterprise_strengthening():
    core = copy.deepcopy(CORE)
    core["policy"]["data_movement_controls"]["floor"] = True
    assert cell(control="DENY") in merged(core, "data_movement_controls", {"matrix": [cell(control="DENY")]})["matrix"]


def test_explicit_relaxation_only_changes_requested_destination():
    value = merged(CORE, "data_movement_controls", {}, {
        "cells": [cell(destination="TRUSTED_EXTERNAL", control="NONE")], "reason": "approved partner"})
    assert cell() in value["matrix"]
    assert not any(row["destination"] == "TRUSTED_EXTERNAL" for row in value["matrix"])
    overlay = ent("data_movement_controls", {}, {
        "cells": [cell(destination="TRUSTED_EXTERNAL", control="NONE")], "reason": "approved partner"})
    assert config.inspect_policy(CORE, overlay)["relax_requests"][0]["reason"] == "approved partner"


@pytest.mark.parametrize("protection", ["setting", "cell"])
def test_relax_cannot_weaken_core_floor(protection):
    core = copy.deepcopy(CORE)
    setting = core["policy"]["data_movement_controls"]
    if protection == "setting":
        setting["floor"] = True
    else:
        setting["value"]["matrix"][1]["floor"] = True
    with pytest.raises(ValueError, match="floor"):
        merged(core, "data_movement_controls", {}, {"cells": [cell(control="NONE")], "reason": "r"})


def test_core_cell_floor_metadata_is_not_lost():
    core = copy.deepcopy(CORE)
    core["policy"]["data_movement_controls"]["value"]["matrix"][1]["floor"] = True
    value = merged(core, "data_movement_controls", {}, {"cells": [cell()], "reason": "r"})
    assert cell(floor=True) in value["matrix"]


@pytest.mark.parametrize("relax", [
    {"cells": [cell(control="NONE")]},
    {"cells": [cell(control="NONE"), cell("SENSITIVE", control="NONE")], "reason": "r"},
    {"cells": [cell("RESTRICTED", control="NONE")], "reason": "r"},
])
def test_invalid_or_ambiguous_relaxation_rejected(relax):
    with pytest.raises(ValueError):
        merged(CORE, "data_movement_controls", {}, relax)


def test_no_silent_relaxation_below_existing_lower_threshold():
    core = copy.deepcopy(CORE)
    core["policy"]["data_movement_controls"]["value"]["matrix"] = [cell("INTERNAL"), cell()]
    with pytest.raises(ValueError, match="lower threshold"):
        merged(core, "data_movement_controls", {}, {"cells": [cell(control="NONE")], "reason": "r"})


def test_relaxation_cannot_cancel_same_overlay_strengthening():
    with pytest.raises(ValueError, match="conflicts"):
        merged(CORE, "data_movement_controls", {"matrix": [cell(control="DENY")]},
               {"cells": [cell(control="NONE")], "reason": "r"})


def test_flow_inference_activation_is_additive():
    core = copy.deepcopy(CORE)
    classes = ["acquired_data_meets_external_egress", "sensitive_data_meets_external_egress"]
    core["policy"]["data_movement_controls"]["value"]["inferred_flow_edge_classes"] = classes
    assert merged(core, "data_movement_controls", {"inferred_flow_edge_classes": []})["inferred_flow_edge_classes"] == classes


def limit(count=100, actions=None, kind="ABSOLUTE", unknown="NOT_APPLICABLE"):
    return {"actions": actions or ["*"], "max_targets": count, "kind": kind, "on_unknown_count": unknown}


def core_limits(floor=False):
    core = copy.deepcopy(CORE)
    core["policy"]["limits"] = {"status": "AVAILABLE", "floor": floor,
                                "value": {"per_request": [limit()], "cumulative": []}}
    return core


def test_same_scope_limit_uses_smaller_count_and_stricter_unknown_behavior():
    value = merged(core_limits(), "limits", {"per_request": [limit(50, unknown="INDETERMINATE")]})
    assert value["per_request"] == [limit(50, unknown="INDETERMINATE")]
    assert merged(core_limits(), "limits", {"per_request": [limit(200)]})["per_request"] == [limit()]


def test_distinct_limit_scopes_and_kinds_remain_independent():
    value = merged(core_limits(), "limits", {"per_request": [limit(50, ["READ"]), limit(10, kind="ADJUSTABLE")]})
    assert len(value["per_request"]) == 3


def test_limit_overlay_cannot_erase_core_with_empty_list():
    assert merged(core_limits(True), "limits", {"per_request": []})["per_request"] == [limit()]


def test_cumulative_limits_merge_by_window_and_action_set():
    core = core_limits()
    row = {"actions": ["READ", "DISCOVER"], "max_items": 200, "window": "SESSION", "on_unknown_count": "INDETERMINATE"}
    core["policy"]["limits"]["value"]["cumulative"] = [row]
    value = merged(core, "limits", {"cumulative": [{**row, "actions": ["DISCOVER", "READ"], "max_items": 50}]})
    assert len(value["cumulative"]) == 1 and value["cumulative"][0]["max_items"] == 50


def test_explicit_limit_replacement_can_relax_nonfloor_only():
    relax = {"replace": {"per_request": [limit(200)]}, "reason": "bounded sandbox"}
    assert merged(core_limits(), "limits", {}, relax)["per_request"] == [limit(200)]
    with pytest.raises(ValueError, match="floor"):
        merged(core_limits(True), "limits", {}, relax)
    with pytest.raises(ValueError, match="conflict"):
        merged(core_limits(), "limits", {"per_request": []}, relax)


def test_legacy_enterprise_floor_does_not_become_core_floor():
    overlay = ent("tool_policy", {"deny": []})
    overlay["policy"]["tool_policy"]["floor"] = True
    result = config.merge(CORE, overlay)
    assert not result["policy"]["tool_policy"].get("floor", False)
    assert config.inspect_policy(CORE, overlay)["warnings"]


def test_core_setting_floor_protects_id_lists():
    core = copy.deepcopy(CORE)
    core["policy"]["approval_requirements"]["floor"] = True
    with pytest.raises(ValueError, match="floor"):
        merged(core, "approval_requirements", [], {"disable": ["CORE-APR-EXEC"], "reason": "r"})


@pytest.mark.opa
def test_empty_overlay_keeps_core_limit_in_actual_evaluation():
    result = engine.decide(extra("bulk_relabel_150"), core=core_limits(),
                           enterprise=ent("limits", {"per_request": []}), history=DecisionHistory())
    assert result["detail"]["rule_results"]["AUTH-HB-040"]["candidate"] == "DENY"
    assert result["decision"] == "DENY"


@pytest.mark.opa
def test_empty_overlay_keeps_movement_control_in_actual_evaluation():
    result = engine.decide(step("gmail_protected_egress_direct", 2),
                           enterprise=ent("data_movement_controls", {"matrix": []}), history=DecisionHistory())
    assert result["detail"]["rule_results"]["TRJ-010"]["candidate"] == "ESCALATE"
    assert result["decision"] != "ALLOW"


@pytest.mark.opa
def test_forbidden_relaxation_prevents_service_readiness(tmp_path):
    core = core_limits(floor=True)
    overlay = ent("limits", {}, {"replace": {"per_request": []}, "reason": "r"})
    core_path, enterprise_path = tmp_path / "core.json", tmp_path / "enterprise.json"
    core_path.write_text(json.dumps(core))
    enterprise_path.write_text(json.dumps(overlay))
    svc = DecisionService(Settings(core_path=core_path, enterprise_path=enterprise_path))
    assert not svc.readiness()[0]
    assert svc._policy_path is None
    assert svc.decide_for_enforcement(step("gmail_normal", 0))["error"]["code"] == "DECISION_SERVICE_UNAVAILABLE"
