"""Opt-in real PostgreSQL tests. Only a fresh ctrlai_runtime_test_* schema is used.

Set CTRLAI_TEST_DB_ENV_FILE to a local dotenv file. No credentials in fixtures.
The fixture removes only the exact random schema it created.
"""
import copy
from dataclasses import replace
import json
import os
from pathlib import Path
import threading
from concurrent.futures import ThreadPoolExecutor
import uuid

import pytest

import catalogue_v11_synthetic as syn
from capability_supply.catalogue_v11 import accept_active, accept_catalogue
from profiler.classifier import classify_tools
from profiler.loader import default_config
from runtime.supplied import supplied_catalogue, SPS_CATALOGUE_1_1
from runtime_api import EvaluationEngine, EvaluationStore
from runtime_api.catalogue_supply import CatalogueSupplier
from runtime_api.d1 import build_d1
from runtime_api.owner_identity import session_key
from runtime_api.postgres_db import RuntimeDB, DBSettings
from runtime_api.postgres_engine import PostgresEvaluationEngine
from runtime_api.postgres_store import PostgresEvaluationStore, owner_key
from runtime_api.state_codec import encode, decode, dump_evaluator, load_evaluator, SnapshotError
from runtime_api.store import IdempotencyConflict

OWNER = dict(company_id='test-company', user_id='employee-1', device_id='device-1')


@pytest.fixture(scope='module')
def database():
    env_file = os.environ.get('CTRLAI_TEST_DB_ENV_FILE')
    if not env_file:
        pytest.skip('Set CTRLAI_TEST_DB_ENV_FILE for real PostgreSQL tests')
    schema = 'ctrlai_runtime_test_' + uuid.uuid4().hex
    db = RuntimeDB(DBSettings.from_environment({'ARSF_DB_ENV_FILE': env_file}), schema=schema)
    db.migrate()
    try:
        yield db
    finally:
        with db.connection() as conn:
            conn.execute(f'DROP SCHEMA {schema} CASCADE')


@pytest.fixture(scope='module')
def supplied(tools):
    normalized = syn.normalized(tools)
    cores = classify_tools(normalized, default_config(), server=syn.SERVER_ID)
    cat = syn.build(normalized, {c['tool']: c for c in cores})
    from capability_supply.catalogue_v11 import fetch_accepted_catalogue
    # accept_catalogue validates the independently constructed synthetic body.
    active = accept_active(cat['active'], mcp_server_id=syn.SERVER_ID)
    accepted = accept_catalogue(active, cat['p8'], mcp_server_id=syn.SERVER_ID)
    return supplied_catalogue(accepted.entries, accepted.tools, source=SPS_CATALOGUE_1_1,
                              server=syn.SERVER_ID, refs=accepted.refs), accepted


def request(*, owner=None, session=None, call='call-1', epoch=None):
    return dict(request_id='request-' + call, session_id=session or uuid.uuid4().hex, call_id=call,
                tool=dict(origin='mcp', mcp_server_id=syn.SERVER_ID, tool_name='search_drive_files'),
                arguments=dict(query='budget', user_google_email='agent@example-corp.test'),
                context=dict(identity=owner or OWNER, data_source='SYNTHETIC',
                             continuity={'state_epoch': epoch} if epoch else {'session_start': True}))


def prepare(db, supplied, body=None):
    store = PostgresEvaluationStore(db)
    body = body or request()
    record, _ = store.receive(body)
    assert store.begin_profile_supply(record.evaluation_id)
    catalogue, accepted = supplied
    store.complete_profile_supply(record.evaluation_id, copy.deepcopy(catalogue),
        dict(catalogue_id=accepted.catalogue_id, snapshot_id=accepted.snapshot_id,
             supply_mode='catalogue-1.1', profile_schema_version='1.1'),
        profile_refs=copy.deepcopy(accepted.refs))
    engine = PostgresEvaluationEngine(db)
    engine.on_profile_ready(store, record.evaluation_id)
    record = store.get(record.evaluation_id)
    assert record.status == 'PEI_READY', record.failure
    return store, engine, record


def callback(record, execution='EXECUTED'):
    return dict(request_id='result-request', session_id=record.session_id, call_id=record.call_id,
                execution=execution, result={'files': [{'id': 'file-1', 'name': 'budget'}]})


def test_codec_does_not_load_arbitrary_types():
    with pytest.raises(SnapshotError):
        decode({'t': 'os.system', 'v': {'command': 'unused'}})
    value = {('server', 'tool'): {'set': {1, 2}, 'tuple': (1, None)}}
    assert decode(json.loads(json.dumps(encode(value)))) == value


def test_two_stores_share_exact_idempotency(database):
    a, b = PostgresEvaluationStore(database), PostgresEvaluationStore(database)
    body = request()
    first, created = a.receive(body)
    again, repeated = b.receive(copy.deepcopy(body))
    assert created and not repeated and first == again
    changed = copy.deepcopy(body)
    changed['request_id'] = 'changed'
    with pytest.raises(IdempotencyConflict):
        b.receive(changed)


def test_pending_and_state_restore_on_other_engine(database, supplied):
    store, a, record = prepare(database, supplied)
    epoch = a.epoch_for(record)
    b = PostgresEvaluationEngine(database)
    assert b.epoch_for(record) == epoch
    response = b.apply_result(PostgresEvaluationStore(database), record.evaluation_id, callback(record))
    assert response['next_state_index'] == 1
    next_body = request(session=record.session_id, call='call-2', epoch=epoch)
    _, c, next_record = prepare(database, supplied, next_body)
    assert next_record.d1_context['trajectory_index'] == 1
    with c.operation(owner_key(next_record)):
        evaluator = c._sessions[owner_key(next_record)].evaluator
        restored = load_evaluator(json.loads(json.dumps(dump_evaluator(evaluator))))
        assert restored.state() == evaluator.state()
        assert restored.session.gateway is restored.gateway
        assert restored.gateway.config is restored.config
        assert len(restored.session.state.calls) == 1


def test_duplicate_callback_concurrently_applies_once(database, supplied):
    store, a, record = prepare(database, supplied)
    body = callback(record)
    barrier = threading.Barrier(2)
    def send(_):
        engine = PostgresEvaluationEngine(database)
        barrier.wait()
        return engine.apply_result(PostgresEvaluationStore(database), record.evaluation_id, body)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(send, range(2)))
    assert responses[0] == responses[1]
    with database.connection() as conn:
        count = conn.execute(f'SELECT count(*) FROM {database.table("runtime_call_history")} '
                             'WHERE evaluation_id=%s', (record.evaluation_id,)).fetchone()[0]
    assert count == 1
    assert database.row('runtime_sessions', owner_key(record), key_column='session_key')['payload']['pending_call'] is None
    before = database.row('runtime_sessions', owner_key(record), key_column='session_key')['state_version']
    assert a.apply_result(store, record.evaluation_id, body) == responses[0]
    assert database.row('runtime_sessions', owner_key(record), key_column='session_key')['state_version'] == before


def test_transaction_failure_rolls_back_snapshot_receipt_and_history(database, supplied, monkeypatch):
    store, engine, record = prepare(database, supplied)
    before = database.row('runtime_sessions', owner_key(record), key_column='session_key')
    original = store.record_result
    def fail(*args):
        original(*args)
        raise RuntimeError('injected after receipt update')
    monkeypatch.setattr(store, 'record_result', fail)
    with pytest.raises(RuntimeError):
        engine.apply_result(store, record.evaluation_id, callback(record))
    after = database.row('runtime_sessions', owner_key(record), key_column='session_key')
    assert before['payload'] == after['payload'] and before['state_version'] == after['state_version']
    assert store.get(record.evaluation_id).status == 'PEI_READY'
    monkeypatch.setattr(store, 'record_result', original)
    assert engine.apply_result(store, record.evaluation_id, callback(record))['next_state_index'] == 1


def test_ack_replay_does_not_require_restorable_session(database, supplied):
    store, engine, record = prepare(database, supplied)
    body = callback(record)
    response = engine.apply_result(store, record.evaluation_id, body)
    with database.atomic(owner_key(record)) as conn:
        conn.execute(f'UPDATE {database.table("runtime_sessions")} SET payload=NULL WHERE session_key=%s',
                     (owner_key(record),))
    assert PostgresEvaluationEngine(database).apply_result(store, record.evaluation_id, body) == response


def test_other_owner_with_same_session_does_not_share_pending(database, supplied):
    session = uuid.uuid4().hex
    a_store, a, ra = prepare(database, supplied, request(session=session))
    owner = {**OWNER, 'user_id': 'employee-2', 'device_id': 'device-2'}
    b_store, b, rb = prepare(database, supplied, request(session=session, owner=owner))
    assert a.epoch_for(ra) != b.epoch_for(rb)
    a.apply_result(a_store, ra.evaluation_id, callback(ra, 'NOT_EXECUTED'))
    assert b_store.get(rb.evaluation_id).status == 'PEI_READY'


def test_version_mismatch_fails_closed(database, supplied):
    store, _, record = prepare(database, supplied)
    row = database.row('runtime_sessions', owner_key(record), key_column='session_key')
    row['payload']['build_id'] = 'unsupported-build'
    with database.atomic(owner_key(record)) as conn:
        conn.execute(f'UPDATE {database.table("runtime_sessions")} SET payload=%s WHERE session_key=%s',
                     (database.json(row['payload']), owner_key(record)))
    with pytest.raises(SnapshotError):
        PostgresEvaluationEngine(database).apply_result(store, record.evaluation_id, callback(record))


def test_content_key_is_not_silently_persisted(database):
    with pytest.raises(ValueError):
        PostgresEvaluationEngine(database, content_evidence=True)


def test_active_pin_is_not_replaced_on_retry(database):
    store = PostgresEvaluationStore(database)
    record, _ = store.receive(request())
    assert store.save_active_pin(record.evaluation_id, {'catalogue_id': 'first'}) == {'catalogue_id': 'first'}
    assert store.save_active_pin(record.evaluation_id, {'catalogue_id': 'second'}) == {'catalogue_id': 'first'}


def test_pd_history_and_decision_replay_survive_service_recreation(database, supplied, monkeypatch, tmp_path):
    from runtime_api.pd_inprocess import load_pd, DEFAULT_PD_ROOT
    from runtime_api.postgres_decisions import DecisionPersistence
    modules = load_pd(DEFAULT_PD_ROOT)
    service_module = modules.service
    monkeypatch.setattr(service_module.DecisionService, '_load', lambda self: None)
    calls = []
    def decide(body, *, ctx, history, **kwargs):
        pei = body['policy_evaluation_input']
        key = session_key(pei['session_id'], pei.get('identity'))
        calls.append(copy.deepcopy(history.lookup(key)))
        result = {'decision': 'DENY', 'policy': {'policy_version': 'fixture-v1'}}
        history.record(key, pei, result)
        return result
    monkeypatch.setattr(service_module.engine, 'decide', decide)
    policy = tmp_path / 'policy.json'
    policy.write_text('{"policy":{"bundle_version":"fixture-v1"}}', encoding='utf-8')
    def new_service():
        service = service_module.DecisionService(service_module.Settings(), persistence=DecisionPersistence(database))
        service._policy_path = policy
        return service
    store, engine, first = prepare(database, supplied)
    one = new_service().evaluate(build_d1(first))
    same = new_service().evaluate(build_d1(first))
    assert one.result['decision_id'] == same.result['decision_id']
    assert len(calls) == 1
    engine.apply_result(store, first.evaluation_id, callback(first, 'NOT_EXECUTED'))
    body = request(session=first.session_id, call='later', epoch=engine.epoch_for(first))
    _, _, second = prepare(database, supplied, body)
    two = new_service().evaluate(build_d1(second))
    assert two.result['decision'] == 'DENY'
    assert calls[0]['records'] == []
    assert len(calls[1]['records']) == 1 and calls[1]['records'][0]['decision'] == 'DENY'


def test_pd_retry_uses_original_context_after_crash(database, supplied, monkeypatch, tmp_path):
    from runtime_api.pd_inprocess import load_pd, DEFAULT_PD_ROOT
    from runtime_api.postgres_decisions import DecisionPersistence
    modules = load_pd(DEFAULT_PD_ROOT)
    sm = modules.service
    monkeypatch.setattr(sm.DecisionService, '_load', lambda self: None)
    times = []
    def decide(body, *, ctx, **kwargs):
        times.append(ctx['evaluated_at'])
        if len(times) == 1:
            raise RuntimeError('injected process interruption before PD commit')
        return {'decision': 'DENY'}
    monkeypatch.setattr(sm.engine, 'decide', decide)
    policy = tmp_path / 'policy.json'
    policy.write_text('{"policy":{"bundle_version":"fixture-v1"}}', encoding='utf-8')
    _, _, record = prepare(database, supplied)
    def new_service():
        service = sm.DecisionService(sm.Settings(), persistence=DecisionPersistence(database))
        service._policy_path = policy
        return service
    with pytest.raises(RuntimeError):
        new_service().evaluate(build_d1(record))
    saved = database.row('runtime_decisions', record.evaluation_id)
    assert saved['pd_outcome'] is None and saved['context']['evaluated_at'] == times[0]
    assert new_service().evaluate(build_d1(record)).result['decision'] == 'DENY'
    assert len(times) == 2 and times[0] == times[1]


def test_recovery_job_reuses_pin_and_restores_pending(database, tools, monkeypatch):
    from runtime_api.postgres_jobs import DurableSupplier
    import runtime_api.catalogue_supply as supply
    normalized = syn.normalized(tools)
    cores = classify_tools(normalized, default_config(), server=syn.SERVER_ID)
    cat = syn.build(normalized, {c['tool']: c for c in cores})
    body = request()
    store = PostgresEvaluationStore(database)
    record, _ = store.receive(body)
    assert store.begin_profile_supply(record.evaluation_id)
    active = accept_active(cat['active'], mcp_server_id=syn.SERVER_ID)
    active['source_connection_id'] = 'fixture-connection'
    store.save_active_pin(record.evaluation_id, active)
    def should_not_repin(*args, **kwargs):
        raise AssertionError('ACTIVE was already pinned before interruption')
    monkeypatch.setattr(supply, 'get_active', should_not_repin)
    monkeypatch.setattr('capability_supply.catalogue_v11.get_catalogue',
        lambda *args, **kwargs: {**copy.deepcopy(cat['p8']), 'identity': OWNER,
                                 'source_connection_id': 'fixture-connection'})
    engine = PostgresEvaluationEngine(database)
    supplier = CatalogueSupplier('http://unused.test', synchronous=True)
    jobs = DurableSupplier(database, supplier, store, engine)
    supplier.on_profile_ready = engine.on_profile_ready
    jobs._job(record.evaluation_id)
    assert store.get(record.evaluation_id).status == 'PEI_READY'
    assert PostgresEvaluationEngine(database).apply_result(store, record.evaluation_id,
        callback(record, 'EXECUTION_UNKNOWN'))['next_state_index'] == 1


def test_same_session_concurrent_pre_has_one_pending(database, supplied):
    store, engine, first = prepare(database, supplied)
    engine.apply_result(store, first.evaluation_id, callback(first, 'NOT_EXECUTED'))
    epoch = engine.epoch_for(first)
    pending = []
    catalogue, accepted = supplied
    for call in ('racing-1', 'racing-2'):
        body = request(session=first.session_id, call=call, epoch=epoch)
        record, _ = store.receive(body)
        store.begin_profile_supply(record.evaluation_id)
        store.complete_profile_supply(record.evaluation_id, copy.deepcopy(catalogue),
            dict(catalogue_id=accepted.catalogue_id, snapshot_id=accepted.snapshot_id,
                 supply_mode='catalogue-1.1', profile_schema_version='1.1'),
            profile_refs=copy.deepcopy(accepted.refs))
        pending.append(record.evaluation_id)
    barrier = threading.Barrier(2)
    def evaluate(evaluation_id):
        other = PostgresEvaluationEngine(database)
        barrier.wait()
        other.on_profile_ready(store, evaluation_id)
        return store.get(evaluation_id)
    with ThreadPoolExecutor(max_workers=2) as pool:
        records = list(pool.map(evaluate, pending))
    assert sorted(r.status for r in records) == ['FAILED', 'PEI_READY']
    assert next(r for r in records if r.status == 'FAILED').failure['code'] == 'SESSION_BUSY'


def test_lost_connection_cannot_return_uncommitted_allow(database, supplied, monkeypatch):
    from runtime_api.control import ControlCoordinator, CONTROL_READY
    from runtime_api.postgres_decisions import PostgresControlCoordinator
    from runtime_api.postgres_db import StateUnavailable
    store, _, record = prepare(database, supplied)
    coordinator = PostgresControlCoordinator(database, ControlCoordinator())
    def compute(self, control, received):
        # A synthetic ALLOW has been computed, but DB ownership is now lost.
        control.status = CONTROL_READY
        control.result = {'decision': 'ALLOW', 'fixture': True}
        database._active.get()[0].close()
    monkeypatch.setattr(ControlCoordinator, '_compute', compute)
    with pytest.raises(StateUnavailable):
        coordinator.read(store, record.evaluation_id)
    assert database.row('runtime_decisions', record.evaluation_id) is None


def test_migration_is_idempotent(database):
    assert database.migrate() is False
    database.check()


def test_pending_control_does_not_wait_for_profile_worker_lock(database):
    from runtime_api.control import ControlCoordinator
    from runtime_api.postgres_decisions import PostgresControlCoordinator
    store = PostgresEvaluationStore(database)
    record, _ = store.receive(request())
    coordinator = PostgresControlCoordinator(database, ControlCoordinator())
    acquired, release = threading.Event(), threading.Event()
    def profile_worker():
        with database.session_lock(owner_key(record)):
            acquired.set()
            release.wait(10)
    with ThreadPoolExecutor(max_workers=2) as pool:
        worker = pool.submit(profile_worker)
        assert acquired.wait(5)
        reading = pool.submit(coordinator.read, store, record.evaluation_id)
        try:
            # The worker is deliberately unable to finish before this read.
            # PENDING must not depend on its lock or on Profile/OPA completion.
            result = reading.result(timeout=2.5)
            assert result['control_status'] == 'PENDING'
            assert result['result'] is None
        finally:
            release.set()
            worker.result(timeout=5)
