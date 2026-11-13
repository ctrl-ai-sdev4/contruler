"""Durable multi-source sessions and read-only receipts, using disposable PostgreSQL only."""
import copy
import json
import uuid
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from test_postgres_runtime import database, OWNER, callback
from tests.test_multi_source_sessions import classified, tools, supplied, A, B, SEARCH, READ, SEARCH_RESULT
from test_builtin_supply_overlay import builtin_catalogue, AGENT
from capability_supply.catalogue_v11 import accept_active, accept_catalogue, TOOL_ORIGIN_BUILTIN
from runtime.supplied import supplied_catalogue, SPS_CATALOGUE_1_1
from runtime_api import create_app
from runtime_api.control import ControlCoordinator, SyntheticDecisionSource
from runtime_api.catalogue_supply import CatalogueSupplier
from runtime_api.postgres_store import PostgresEvaluationStore, owner_key
from runtime_api.postgres_engine import PostgresEvaluationEngine
from runtime_api.postgres_decisions import PostgresControlCoordinator
from runtime_api.receipt import build_receipt
from runtime_api.state_codec import SnapshotError, decode, VERSION


def pre(db, classified, session, source, call, *, epoch=None, tool=SEARCH, cat_id=None, owner=OWNER):
    store = PostgresEvaluationStore(db)
    request = dict(request_id="request-" + call, session_id=session, call_id=call,
        tool=dict(origin="mcp", mcp_server_id=source, tool_name=tool["tool"]),
        arguments=tool["arguments"], context=dict(identity=owner, data_source="SYNTHETIC",
        continuity={"state_epoch": epoch} if epoch else {"session_start": True}))
    record, _ = store.receive(request)
    assert store.begin_profile_supply(record.evaluation_id)
    cat, summary, refs = supplied(classified, source, cat_id or "cat-" + source)
    store.complete_profile_supply(record.evaluation_id, cat, summary, profile_refs=refs)
    engine = PostgresEvaluationEngine(db, multi_source=True)
    engine.on_profile_ready(store, record.evaluation_id)
    return store, engine, store.get(record.evaluation_id)


def test_sources_and_pending_restore_without_losing_state(database, classified):
    session = uuid.uuid4().hex
    store, engine, first = pre(database, classified, session, A, "one")
    assert first.status == "PEI_READY", first.failure
    epoch = engine.epoch_for(first)
    body = dict(callback(first), result=SEARCH_RESULT)
    assert PostgresEvaluationEngine(database, multi_source=True).apply_result(store, first.evaluation_id, body)["next_state_index"] == 1
    store, engine, second = pre(database, classified, session, B, "two", epoch=epoch, tool=READ)
    assert second.status == "PEI_READY", second.failure
    fields = {f["field"]: f for f in second.pei["fields"]}
    assert "message-A" in fields["state.held_identities"]["value"]
    assert fields["state.trajectory"]["value"][0]["server"] == A
    row = database.row("runtime_sessions", owner_key(second), key_column="session_key")
    assert row["snapshot_version"] == VERSION
    assert set(decode(row["payload"]["pins"])) == {A, B}
    fresh = PostgresEvaluationEngine(database, multi_source=True)
    ack = fresh.apply_result(store, second.evaluation_id, callback(second, "NOT_EXECUTED"))
    assert ack["next_state_index"] == 2
    assert fresh.apply_result(store, second.evaluation_id, callback(second, "NOT_EXECUTED")) == ack
    with pytest.raises(SnapshotError):
        with PostgresEvaluationEngine(database, multi_source=False).operation(owner_key(second)):
            pass
    _, _, changed = pre(database, classified, session, B, "three", epoch=epoch, tool=READ, cat_id="replacement")
    assert changed.failure["code"] == "SESSION_CATALOGUE_CHANGED"


def test_builtin_source_and_mcp_state_survive_restart(database, classified):
    session = uuid.uuid4().hex
    store, engine, first = pre(database, classified, session, A, "mcp")
    epoch = engine.epoch_for(first)
    engine.apply_result(store, first.evaluation_id, dict(callback(first), result=SEARCH_RESULT))
    request = dict(request_id="builtin-request", session_id=session, call_id="builtin",
        tool=dict(origin="built_in", agent_id=AGENT, tool_name="read_file"), arguments={"path":"example.txt"},
        context=dict(identity=OWNER, data_source="SYNTHETIC", continuity={"state_epoch":epoch}))
    record, _ = store.receive(request)
    assert store.begin_profile_supply(record.evaluation_id)
    raw = builtin_catalogue()
    active = accept_active(raw["active"], mcp_server_id=AGENT, tool_origin=TOOL_ORIGIN_BUILTIN)
    accepted = accept_catalogue(active, raw["p8"], mcp_server_id=AGENT, tool_origin=TOOL_ORIGIN_BUILTIN)
    cat = supplied_catalogue(accepted.entries, accepted.tools, source=SPS_CATALOGUE_1_1, server=AGENT, refs=accepted.refs)
    store.complete_profile_supply(record.evaluation_id, cat, dict(catalogue_id=accepted.catalogue_id,metadata_hash=accepted.metadata_hash), profile_refs=accepted.refs)
    PostgresEvaluationEngine(database, multi_source=True).on_profile_ready(store, record.evaluation_id)
    record = store.get(record.evaluation_id)
    assert record.status == "PEI_READY", record.failure
    fields = {f["field"]:f for f in record.pei["fields"]}
    assert "message-A" in fields["state.held_identities"]["value"]
    ack = PostgresEvaluationEngine(database, multi_source=True).apply_result(store, record.evaluation_id, callback(record,"NOT_EXECUTED"))
    assert ack["next_state_index"] == 2


def test_receipt_reads_persisted_control_after_restart_without_deciding(database, classified):
    store, engine, record = pre(database, classified, uuid.uuid4().hex, A, "receipt")
    original_source = SyntheticDecisionSource(lambda d1: "ALLOW")
    coordinator = PostgresControlCoordinator(database, ControlCoordinator(original_source))
    coordinator.read(store, record.evaluation_id)
    assert original_source.calls == 1
    engine.apply_result(store, record.evaluation_id, callback(record, "NOT_EXECUTED"))
    fresh_source = SyntheticDecisionSource(lambda d1: "DENY")
    fresh = PostgresControlCoordinator(database, ControlCoordinator(fresh_source))
    app = create_app(store=PostgresEvaluationStore(database), engine=PostgresEvaluationEngine(database, multi_source=True),
        supplier=CatalogueSupplier(), control=fresh, control_auth_token="test-control",
        state_environ={"ARSF_STATE_BACKEND":"memory"})
    client = TestClient(app)
    url = "/v1/runtime/evaluations/" + record.evaluation_id + "/receipt"
    assert client.get(url).status_code == 401
    response = client.get(url, headers={"Authorization":"Bearer test-control"})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["identity"] == OWNER
    assert data["decision"]["pd"]["decision"] == "ALLOW"
    assert data["settlement"]["execution"] == "NOT_EXECUTED"
    assert fresh_source.calls == 0
    assert fresh._records == {}
    assert "arguments" not in data and "result" not in data


def test_version_one_is_refused_without_reinitializing(database, classified):
    store, engine, record = pre(database, classified, uuid.uuid4().hex, A, "legacy")
    key = owner_key(record)
    before = database.row("runtime_sessions", key, key_column="session_key")
    with database.atomic(key) as conn:
        conn.execute(f"UPDATE {database.table('runtime_sessions')} SET snapshot_version=1 WHERE session_key=%s",(key,))
    with pytest.raises(SnapshotError):
        with PostgresEvaluationEngine(database, multi_source=True).operation(key, save=True):
            pass
    after = database.row("runtime_sessions", key, key_column="session_key")
    assert after["payload"] == before["payload"]
    assert after["state_version"] == before["state_version"]


def test_owner_with_same_session_has_independent_pins_and_trajectory(database, classified):
    session = uuid.uuid4().hex
    store, engine, first = pre(database, classified, session, A, "same-call")
    engine.apply_result(store, first.evaluation_id, dict(callback(first), result=SEARCH_RESULT))
    other_owner = {**OWNER, "user_id":"employee-2", "device_id":"device-2"}
    _, _, other = pre(database, classified, session, B, "same-call", owner=other_owner)
    assert other.evaluation_id != first.evaluation_id
    fields = {f["field"]:f for f in other.pei["fields"]}
    assert fields["state.trajectory"]["value"] == []
    pins = decode(database.row("runtime_sessions", owner_key(other), key_column="session_key")["payload"]["pins"])
    assert set(pins) == {B}


def test_corrupt_source_pins_fail_closed(database, classified):
    _, _, record = pre(database, classified, uuid.uuid4().hex, A, "corrupt")
    key = owner_key(record)
    before = database.row("runtime_sessions", key, key_column="session_key")
    payload = copy.deepcopy(before["payload"])
    payload.pop("pins")
    with database.atomic(key) as conn:
        conn.execute(f"UPDATE {database.table('runtime_sessions')} SET payload=%s WHERE session_key=%s",(database.json(payload),key))
    with pytest.raises(SnapshotError):
        with PostgresEvaluationEngine(database, multi_source=True).operation(key):
            pass


def test_backend_configuration_keeps_multi_source_enabled(database):
    from psycopg.conninfo import make_conninfo
    from runtime_api import EvaluationEngine, EvaluationStore
    from runtime_api.postgres_backend import configure
    env = {"ARSF_STATE_BACKEND":"postgres", "ARSF_DB_SCHEMA":database.schema,
           "ARSF_DATABASE_URL":make_conninfo(**database.settings.parameters)}
    _, engine, _, _, _ = configure(env, EvaluationStore(), EvaluationEngine(multi_source=True),
                                  CatalogueSupplier(), ControlCoordinator(SyntheticDecisionSource(lambda d1:"ALLOW")))
    assert isinstance(engine, PostgresEvaluationEngine)
    assert engine.multi_source is True
