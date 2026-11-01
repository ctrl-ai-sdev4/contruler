"""Policy data validation shared by the CLI and evaluation startup.

Enterprise values are partial overlays; required effective fields are checked
after merging. This validates data, without changing floor or merge semantics.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "data/schema/policy.schema.json"
REQUIRED_VALUES = {
    "operation_policy": ("rules",),
    "resource_policy": ("authorization_responsibility", "deny_resources"),
    "destination_policy": ("org_boundary", "unknown_classification"),
    "data_movement_controls": ("levels", "matrix"),
    "high_impact_definition": ("any_of",),
    "retry_controls": ("repeat_after_deny", "non_idempotent"),
    "external_content_controls": ("sources",),
    "irreversible_change_controls": ("prior_change_actions", "current_actions"),
    "secret_policy": ("categories",),
    "privilege_policy": ("allowed_access_changes",),
}


class PolicyValidationError(ValueError):
    pass


def _fail(path: str, message: str) -> None:
    raise PolicyValidationError(f"{path}: {message}")


@lru_cache(maxsize=1)
def _validator() -> Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text())
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def _path(parts) -> str:
    out = ""
    for part in parts:
        out += f"[{part}]" if isinstance(part, int) else ("." if out else "") + part
    return out or "$"


@lru_cache(maxsize=1)
def evidence_paths() -> frozenset[str]:
    contract = json.loads((ROOT / "docs/contract/pei-1.1.schema.json").read_text())
    areas = contract["$defs"]["evidence_view"]["properties"]
    paths = {f"{area}.{name}" for area, value in areas.items()
             for name in value.get("properties", {})}
    paths.update(f"side_effect.{dimension}_candidates" for dimension in (
        "state_change", "access_change", "config_change", "execution_effect", "automation_effect", "reversibility"))
    paths.update({"observed.actual_egress", "edge.classes", "state.capability",
                  "state.trajectory[].returned_sensitivity"})
    return frozenset(paths)


def validate(document: Any, *, role: str) -> None:
    """Validate core, enterprise overlay, or effective policy; raise ValueError."""
    if role not in ("core", "enterprise", "effective"):
        raise ValueError(f"Unknown policy role: {role}")
    error = best_match(_validator().iter_errors(document))
    if error is not None:
        _fail(_path(error.absolute_path), error.message)
    policy = document["policy"]
    if role in ("core", "effective") and not policy.get("bundle_version"):
        _fail("policy.bundle_version", "Core Bundle version required")
    for key, setting in policy.items():
        if key.startswith("_") or key in ("bundle_version", "enterprise_version"):
            continue
        if setting["status"] != "AVAILABLE":
            if "relax" in setting:
                _fail(f"policy.{key}.relax", "relax requires AVAILABLE status")
            continue
        value = setting["value"]
        path = f"policy.{key}.value"
        if "relax" in setting and role != "enterprise":
            _fail(f"policy.{key}.relax", "relax belongs to Enterprise input only")
        if key == "data_movement_controls" and role == "enterprise":
            if any("floor" in cell for cell in value.get("matrix", [])):
                _fail(f"{path}.matrix", "cell floor is Core-only")
        if role != "enterprise" and isinstance(value, dict):
            for field in REQUIRED_VALUES.get(key, ()):
                if field not in value:
                    _fail(f"{path}.{field}", "required in effective policy")
        if key in ("approval_requirements", "required_evidence"):
            seen = set()
            for index, item in enumerate(value):
                if item["id"] in seen:
                    _fail(f"{path}[{index}].id", "duplicate id")
                seen.add(item["id"])
                if key == "required_evidence" and item["path"] not in evidence_paths():
                    _fail(f"{path}[{index}].path", "unsupported Evidence path")
        if key == "limits" and not any(name in value for name in ("per_request", "cumulative")) and not setting.get("relax", {}).get("replace"):
            _fail(path, "per_request or cumulative required; use an empty list for no limits")
