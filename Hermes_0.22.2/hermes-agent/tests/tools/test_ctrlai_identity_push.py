"""Config reads use the active real profile context; no production files."""
import copy

import pytest

from ctrlai_identity import load_ctrlai_identity
from hermes_cli.config import atomic_config_write
from hermes_constants import reset_hermes_home_override, set_hermes_home_override
from tools import metadata_push as push

OWNER = dict(company_id="company", user_id="employee", device_id="installation")


def document(owner, module_dir):
    return {"ctrlai": {"identity": owner}, "metadata_push": {
        "enabled": True, "mode": "json", "module_dir": str(module_dir),
        "publisher_id": "pub", "publisher_epoch": "epoch", "agent_id": "hermes", "agent_version": "0.22.2"
    }}


def test_active_profile_identity_is_copied_and_does_not_generate_ids(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path/"launch"))
    for name in ("a", "b"):
        home = tmp_path/name
        home.mkdir()
        owner = dict(OWNER, device_id=name)
        atomic_config_write(home/"config.yaml", {"ctrlai": {"identity": owner}})
        token = set_hermes_home_override(home)
        try:
            first = load_ctrlai_identity()
            assert first == owner
            first["user_id"] = "mutated"
            assert load_ctrlai_identity() == owner
        finally:
            reset_hermes_home_override(token)


def test_missing_or_partial_identity_is_configuration_error():
    for config in ({}, {"ctrlai": {"identity": {"company_id": "company"}}}, {"ctrlai": {"identity": dict(OWNER, user_id=" ")}}):
        with pytest.raises(ValueError):
            load_ctrlai_identity(config)


def test_metadata_runtime_carries_owner_and_refuses_live_owner_change(tmp_path, monkeypatch):
    from pathlib import Path
    module_dir = Path(__file__).resolve().parents[3].parent / "Metadata Module for Hermes"
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    config = document(OWNER, module_dir)
    atomic_config_write(tmp_path/"config.yaml", config)
    monkeypatch.setattr(push, "_builtin", {"tools": [{"schema": {"name": "read", "parameters": {"type": "object"}}}]})
    try:
        push.start()
        runtime = push._runtimes[str(tmp_path.resolve())]
        event = runtime.bridge.inspect()["events"][0]["request"]
        assert event["identity"] == OWNER
        assert event["delivery_schema_version"] == "1.1"
        changed = copy.deepcopy(config)
        changed["ctrlai"]["identity"]["user_id"] = "other-employee"
        atomic_config_write(tmp_path/"config.yaml", changed)
        with pytest.raises(ValueError):
            push._runtime()
        assert runtime.bridge.inspect()["events"][0]["request"] == event
    finally:
        push.stop_all()
        push._errors.clear()
