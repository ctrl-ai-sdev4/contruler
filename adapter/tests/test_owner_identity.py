"""Owner context is frozen with PRE bytes and never guessed from source names."""
import sys
from types import SimpleNamespace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes_plugin"))
from ctrlai_adapter.request import build_request, RequestError
from ctrlai_adapter.pre_intake import IntakeStore

OWNER = dict(company_id="company-01", user_id="emp-001", device_id="pc-001")


def request(owner):
    return build_request(session_id="session", call_id="call",
                         tool={"origin": "mcp", "tool_name": "read", "mcp_server_id": "notion"},
                         arguments={}, data_source="LIVE", continuity={"session_start": True},
                         identity=owner)


def test_owner_is_detached_from_config_and_request_retries():
    owner = dict(OWNER)
    store = IntakeStore(owner_identity=owner)
    first = request(store.owner_identity)
    owner["user_id"] = "another-employee"
    assert first["context"]["identity"] == OWNER
    assert store.owner_identity == OWNER
    record, conflict = store.reserve(first)
    replay, replay_conflict = store.reserve(request(OWNER))
    assert not conflict and not replay_conflict
    assert replay is record


@pytest.mark.parametrize("owner", [None, {}, {**OWNER, "user_id": ""}, {**OWNER, "employee_id": "extra"}])
def test_invalid_identity_does_not_fall_back(owner):
    with pytest.raises(RequestError):
        request(owner)


def test_registration_reads_shared_hermes_identity_function(monkeypatch):
    import ctrlai_adapter
    from test_guard_control import FakeContext
    monkeypatch.setitem(sys.modules, "ctrlai_identity", SimpleNamespace(load_ctrlai_identity=lambda: dict(OWNER)))
    ctx = FakeContext(dict(ctrlai_execution_mode="guard_control", ctrlai_arsf_url="http://127.0.0.1:8200",
                           ctrlai_control_token="test-control", ctrlai_use_profile_identity=True))
    ctrlai_adapter.register(ctx)
    assert ctx.hooks[0][1].store.owner_identity == OWNER
    for close in ctx.unload_callbacks:
        close()


def test_invalid_profile_identity_registers_blocking_hook(monkeypatch):
    import ctrlai_adapter
    from test_guard_control import FakeContext
    def invalid():
        raise ValueError("identity missing")
    monkeypatch.setitem(sys.modules, "ctrlai_identity", SimpleNamespace(load_ctrlai_identity=invalid))
    ctx = FakeContext(dict(ctrlai_execution_mode="guard_control", ctrlai_arsf_url="http://127.0.0.1:8200",
                           ctrlai_control_token="test-control", ctrlai_use_profile_identity=True))
    ctrlai_adapter.register(ctx)
    assert ctx.hooks[0][1] is ctrlai_adapter._on_router_block
    for close in ctx.unload_callbacks:
        close()
