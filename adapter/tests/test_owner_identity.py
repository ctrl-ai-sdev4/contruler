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


def test_builtin_and_mcp_share_frozen_owner_and_session_binding(monkeypatch):
    import json
    from ctrlai_adapter import pre_intake as intake, hermes_registry as registry
    owner = dict(OWNER)
    store = intake.IntakeStore(owner_identity=owner)
    endpoint = intake.ArsfEndpoint("http://127.0.0.1:8200")
    builtin = registry.BuiltinIdentityObservation(True, "matched_at_lookup", "read_file", "file", "scope")
    monkeypatch.setattr(registry, "observe_builtin_identity", lambda name: builtin)
    # Sender sets a realistic successful receipt; there is no network or database here.
    def accepted(endpoint, record):
        record.receipt_epoch = "a" * 32
        record.status = "RECEIVED"
        return intake.OUTCOME_ACCEPTED
    monkeypatch.setattr(intake, "send_pre_request", accepted)
    _, first = intake.intake_builtin_call(tool_name="read_file", agent_id="hermes-local-agent",
        session_id="session", tool_call_id="builtin-call", args={}, endpoint=endpoint, store=store)
    owner["user_id"] = "different-user"
    assert json.loads(first.payload)["context"]["identity"] == OWNER
    assert json.loads(first.payload)["tool"]["agent_id"] == "hermes-local-agent"
    # Both origins use the shared builder, frozen owner and the bound generation.
    _, second = intake._send_intake(tool={"origin": "mcp", "tool_name": "read", "mcp_server_id": "notion"},
        session_id="session", tool_call_id="mcp-call", args={}, endpoint=endpoint, store=store)
    assert json.loads(second.payload)["context"]["identity"] == OWNER
    assert json.loads(second.payload)["context"]["continuity"] == {"state_epoch": "a" * 32}


@pytest.mark.parametrize("code", ["SESSION_STATE_MISSING", "SESSION_STATE_INCONSISTENT", "SESSION_CLOSED"])
def test_db_continuity_failure_never_starts_another_builtin_state(monkeypatch, code):
    from ctrlai_adapter import pre_intake as intake
    store = intake.IntakeStore(owner_identity=OWNER)
    endpoint = intake.ArsfEndpoint("http://127.0.0.1:8200")
    def refused(endpoint, record):
        record.status = "FAILED"
        record.failure_code = code
        return intake.OUTCOME_EVALUATION_FAILED
    monkeypatch.setattr(intake, "send_pre_request", refused)
    params = dict(tool={"origin": "built_in", "tool_name": "read_file", "agent_id": "hermes-local-agent"},
                  session_id="session", args={}, endpoint=endpoint, store=store)
    outcome, _ = intake._send_intake(tool_call_id="first", **params)
    assert outcome == intake.OUTCOME_CONTINUITY_LOST
    outcome, record = intake._send_intake(tool_call_id="second", **params)
    assert outcome == intake.OUTCOME_CONTINUITY_LOST
    assert record is None
