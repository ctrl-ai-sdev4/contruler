"""2026-11-22 perf change: metadata-only reads and the light continuity check.

Opt-in real PostgreSQL (CTRLAI_TEST_DB_ENV_FILE), same fixtures as
test_postgres_runtime. Contract under test: the light paths return exactly
what the previous full-restore paths returned, without loading the session
snapshot, and nothing else about locking, ids or state changes.
"""
import copy
from types import SimpleNamespace
import uuid

import pytest

from runtime_api import postgres_engine
from runtime_api.control import ControlRecord
from runtime_api.engine import EvaluationEngine, _ContinuityRefused
from runtime_api.postgres_decisions import PostgresControlCoordinator
from runtime_api.postgres_engine import PostgresEvaluationEngine
from runtime_api.postgres_store import PostgresEvaluationStore, owner_key
from runtime_api.session_lifecycle import SessionStateError
from runtime_api.state_codec import SnapshotError, encode
from runtime_api.store import UnknownEvaluation

from test_postgres_runtime import database, supplied, request, prepare, callback, OWNER  # noqa: F401 (fixtures)


def full_continuity(engine, key, continuity):
    """The pre-2026-11-22 implementation, kept here as the oracle."""
    try:
        with engine.operation(key):
            return EvaluationEngine.continuity_problem(engine, key, continuity)
    except SessionStateError as exc:
        return exc.code
    except SnapshotError:
        return 'STATE_SNAPSHOT_UNSUPPORTED'


CONTINUITIES = lambda epoch: [{'session_start': True}, {'state_epoch': epoch}, {'state_epoch': 'other-epoch'}, {}]


def assert_same(db, key, epoch):
    engine = PostgresEvaluationEngine(db)
    for continuity in CONTINUITIES(epoch):
        assert engine.continuity_problem(key, continuity) == full_continuity(engine, key, continuity), continuity


def set_payload(db, key, mutate):
    row = db.row('runtime_sessions', key, key_column='session_key')
    payload = copy.deepcopy(row['payload'])
    mutate(payload)
    with db.atomic(key) as conn:
        conn.execute(f'UPDATE {db.table("runtime_sessions")} SET payload=%s WHERE session_key=%s',
                     (db.json(payload), key))


def active_session(db, supplied):
    store, engine, record = prepare(db, supplied)
    engine.apply_result(store, record.evaluation_id, callback(record))
    return store, engine, record, owner_key(record), engine.epoch_for(record)


def test_row_columns_are_validated_and_narrow(database, supplied):
    _, _, record = prepare(database, supplied)
    key = owner_key(record)
    row = database.row('runtime_sessions', key, key_column='session_key', columns=('generation', 'lifecycle'))
    assert set(row) == {'generation', 'lifecycle'}
    full = database.row('runtime_sessions', key, key_column='session_key')
    assert row['generation'] == full['generation'] and row['lifecycle'] == full['lifecycle']
    for bad in (('payload; DROP TABLE x',), ('Generation',), (), ['generation'], ('generation', 1), ('*',)):
        with pytest.raises(ValueError):
            database.row('runtime_sessions', key, key_column='session_key', columns=bad)
    assert database.row('runtime_sessions', 'owner:missing', key_column='session_key', columns=('generation',)) is None


def test_light_continuity_matches_full_restore_for_lifecycles(database, supplied):
    # Missing row.
    assert_same(database, 'owner:["c","u","d","never-received"]', 'x')
    # Pristine INITIALIZING reservation (received, never evaluated).
    store = PostgresEvaluationStore(database)
    record, _ = store.receive(request())
    key = owner_key(record)
    assert database.row('runtime_sessions', key, key_column='session_key', columns=('lifecycle',))['lifecycle'] == 'INITIALIZING'
    assert_same(database, key, PostgresEvaluationEngine(database).epoch_for(record))
    # ACTIVE with a settled call, and ACTIVE with an unsettled call.
    _, _, _, key, epoch = active_session(database, supplied)
    assert_same(database, key, epoch)
    _, engine, pending = prepare(database, supplied)
    assert_same(database, owner_key(pending), engine.epoch_for(pending))
    # CLOSED.
    _, _, _, key, epoch = active_session(database, supplied)
    PostgresEvaluationEngine(database).close_session(key)
    assert_same(database, key, epoch)


def test_light_continuity_matches_full_restore_for_damaged_snapshots(database, supplied):
    from runtime_api.state_codec import decode
    damage = {
        'build_id': lambda p: p.__setitem__('build_id', 'other-build'),
        'cbase': lambda p: p.__setitem__('cbase_configured', not p['cbase_configured']),
        'multi_source': lambda p: p.__setitem__('multi_source', not p['multi_source']),
        'missing_key': lambda p: p.pop('claimed_source'),
        'extra_key': lambda p: p.__setitem__('unexpected', 1),
        'evaluator_version': lambda p: p['evaluator'].__setitem__('version', 999),
        'gateway_field': lambda p: p['evaluator']['gateway'].pop('servers'),
        'session_field': lambda p: p['evaluator']['session'].__setitem__('extra', None),
        'pins_other_key': lambda p: p.__setitem__('pins', encode({'other': decode(p['catalogue_key'])})),
        'pins_value': lambda p: p.__setitem__('pins', encode({p['server']: ('x', 'y', 'z', 'w')})),
        'servers_extra': lambda p: p['evaluator']['gateway'].__setitem__(
            'servers', encode(list(decode(p['evaluator']['gateway']['servers'])) + ['second'])),
    }
    for name, mutate in damage.items():
        _, _, _, key, epoch = active_session(database, supplied)
        set_payload(database, key, mutate)
        engine = PostgresEvaluationEngine(database)
        for continuity in CONTINUITIES(epoch):
            light = engine.continuity_problem(key, continuity)
            assert light == full_continuity(engine, key, continuity), (name, continuity)
            assert light == 'STATE_SNAPSHOT_UNSUPPORTED', (name, continuity)
    # snapshot_version column
    _, _, _, key, epoch = active_session(database, supplied)
    with database.atomic(key) as conn:
        conn.execute(f'UPDATE {database.table("runtime_sessions")} SET snapshot_version=99 WHERE session_key=%s', (key,))
    assert_same(database, key, epoch)


def test_light_continuity_inconsistent_initializing(database, supplied):
    # INITIALIZING contradicted by history -> SESSION_STATE_INCONSISTENT in both forms.
    _, _, _, key, epoch = active_session(database, supplied)
    with database.atomic(key) as conn:
        conn.execute(f"UPDATE {database.table('runtime_sessions')} SET lifecycle='INITIALIZING',payload=NULL,"
                     "state_version=0,initialized_at=NULL WHERE session_key=%s", (key,))
    engine = PostgresEvaluationEngine(database)
    for continuity in CONTINUITIES(epoch):
        assert engine.continuity_problem(key, continuity) == 'SESSION_STATE_INCONSISTENT'
        assert full_continuity(engine, key, continuity) == 'SESSION_STATE_INCONSISTENT'


def test_light_continuity_never_restores_the_evaluator(database, supplied, monkeypatch):
    _, _, _, key, epoch = active_session(database, supplied)
    def forbidden(*_a, **_k):
        raise AssertionError('continuity_problem must not restore the evaluator snapshot')
    monkeypatch.setattr(postgres_engine, 'load_evaluator', forbidden)
    engine = PostgresEvaluationEngine(database)
    assert engine.continuity_problem(key, {'state_epoch': epoch}) is None
    assert engine.continuity_problem(key, {'session_start': True}) == 'SESSION_CONTINUITY_REQUIRED'


def test_undecodable_snapshot_value_still_fails_closed_in_on_profile_ready(database, supplied):
    """The one check the light path leaves to operation(): field VALUES."""
    store, engine, record, key, epoch = active_session(database, supplied)
    set_payload(database, key, lambda p: p['evaluator']['session'].__setitem__('state', {'t': 'os.system', 'v': {}}))
    assert engine.continuity_problem(key, {'state_epoch': epoch}) is None
    assert full_continuity(engine, key, {'state_epoch': epoch}) == 'STATE_SNAPSHOT_UNSUPPORTED'
    body = request(session=record.session_id, call='call-2', epoch=epoch)
    nxt, _ = store.receive(body)
    assert store.begin_profile_supply(nxt.evaluation_id)
    catalogue, accepted = supplied
    store.complete_profile_supply(nxt.evaluation_id, copy.deepcopy(catalogue),
        dict(catalogue_id=accepted.catalogue_id, snapshot_id=accepted.snapshot_id,
             supply_mode='catalogue-1.1', profile_schema_version='1.1'),
        profile_refs=copy.deepcopy(accepted.refs))
    with pytest.raises(SnapshotError):
        PostgresEvaluationEngine(database).on_profile_ready(store, nxt.evaluation_id)
    assert store.get(nxt.evaluation_id).status == 'PROFILE_READY'   # nothing evaluated, no PEI


def test_owner_key_column_guard_in_transition(database, supplied):
    store = PostgresEvaluationStore(database)
    record, _ = store.receive(request())
    assert store._owner_key_of(record.evaluation_id) == owner_key(record)
    with pytest.raises(UnknownEvaluation):
        store._owner_key_of('eval-missing')
    # The FK allows only an existing session row: point the evaluation at another owner's session.
    other, _ = store.receive(request(owner={**OWNER, 'user_id': 'employee-9'}, call='other-owner-call'))
    with database.connection() as conn:
        conn.execute(f'UPDATE {database.table("runtime_evaluations")} SET session_key=%s WHERE evaluation_id=%s',
                     (owner_key(other), record.evaluation_id))
    with pytest.raises(SnapshotError):
        store.begin_profile_supply(record.evaluation_id)
    assert store.get(record.evaluation_id).status == 'RECEIVED'


def test_pending_control_poll_reads_no_record(database, supplied, monkeypatch):
    store = PostgresEvaluationStore(database)
    record, _ = store.receive(request())
    coordinator = PostgresControlCoordinator.__new__(PostgresControlCoordinator)
    coordinator.db = database
    expected = ControlRecord(record).view()
    def forbidden(*_a, **_k):
        raise AssertionError('a PENDING poll must not load the record')
    monkeypatch.setattr(store, 'get', forbidden)
    assert coordinator.read(store, record.evaluation_id) == expected
    assert coordinator.read(store, record.evaluation_id)['control_status'] == 'PENDING'
    with pytest.raises(UnknownEvaluation):
        coordinator.read(store, 'eval-' + uuid.uuid4().hex)


def test_concurrent_sessions_keep_separate_probes(database, supplied):
    _, _, ra, ka, ea = active_session(database, supplied)
    _, _, rb, kb, eb = active_session(database, supplied)
    engine = PostgresEvaluationEngine(database)
    assert ka != kb and ea != eb
    assert engine.continuity_problem(ka, {'state_epoch': ea}) is None
    assert engine.continuity_problem(ka, {'state_epoch': eb}) == 'SESSION_CONTINUITY_LOST'
    assert engine.continuity_problem(kb, {'state_epoch': eb}) is None


def test_receipt_time_check_does_not_wait_for_the_session_lock(database, supplied):
    """A running job owns the session lock for its whole supply + evaluation.
    The receipt-time check must answer from committed state instead of
    queueing behind it (previously: lock_timeout -> STATE_STORE_UNAVAILABLE)."""
    import threading, time
    _, _, _, key, epoch = active_session(database, supplied)
    held, release = threading.Event(), threading.Event()
    def job_like_owner():
        with database.session_lock(key):
            held.set()
            release.wait(30)
    owner = threading.Thread(target=job_like_owner)
    owner.start()
    try:
        assert held.wait(10)
        engine = PostgresEvaluationEngine(database)
        started = time.monotonic()
        assert engine.continuity_problem(key, {'state_epoch': epoch}) is None
        assert engine.continuity_problem(key, {'session_start': True}) == 'SESSION_CONTINUITY_REQUIRED'
        assert engine.continuity_problem(key, {'state_epoch': 'other'}) == 'SESSION_CONTINUITY_LOST'
        assert time.monotonic() - started < 3.0
    finally:
        release.set()
        owner.join()


def test_job_path_check_runs_on_the_lock_owner_connection(database, supplied):
    """Inside the job (lock owner) the check reuses the owning connection: no
    second lock request, same answers as the full restore."""
    _, _, _, key, epoch = active_session(database, supplied)
    engine = PostgresEvaluationEngine(database)
    with database.session_lock(key) as conn:
        pid = conn.info.backend_pid
        for continuity in CONTINUITIES(epoch):
            assert engine.continuity_problem(key, continuity) == full_continuity(engine, key, continuity)
        assert conn.info.backend_pid == pid
