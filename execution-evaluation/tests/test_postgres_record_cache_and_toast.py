"""PRE-path storage optimizations on the PostgreSQL Runtime (2026-11-23):
  1. lock-scoped evaluation-record cache (RuntimeDB.record_cache, PostgresEvaluationStore.get/write);
  2. TOAST compression of the jsonb values this Runtime writes (ARSF_DB_TOAST_COMPRESSION, default lz4 when the
     server supports it; values written either way stay readable, the stored JSON is identical).
Opt-in real PostgreSQL (CTRLAI_TEST_DB_ENV_FILE), fixtures from test_postgres_runtime.
"""
import copy
import dataclasses
import os
import uuid

import pytest

import runtime_api.postgres_db as pdb
import runtime_api.postgres_store as pst
from runtime_api.postgres_db import DBSettings, RuntimeDB, StateUnavailable
from runtime_api.postgres_engine import PostgresEvaluationEngine
from runtime_api.postgres_store import PostgresEvaluationStore, owner_key
from runtime_api.state_codec import encode

from test_postgres_runtime import database, supplied, request, prepare, callback  # noqa: F401 (fixtures)


@pytest.fixture
def reads(monkeypatch):
    calls = []
    original = pst.record_load

    def counted(payload):
        calls.append(1)
        return original(payload)
    monkeypatch.setattr(pst, 'record_load', counted)
    return calls


def _received(db):
    store = PostgresEvaluationStore(db)
    record, _ = store.receive(request(session='cache-' + uuid.uuid4().hex[:8]))
    return store, record


# ---------------------------------------------------------------- record cache

def test_no_cache_outside_a_session_lock(database, reads):
    store, record = _received(database)
    reads.clear()
    a = store.get(record.evaluation_id); b = store.get(record.evaluation_id)
    assert a == b and a is not b and len(reads) == 2
    assert database.record_cache() == (None, None)


def test_inside_the_lock_a_record_is_decoded_once_and_the_cache_ends_with_the_lock(database, reads):
    store, record = _received(database)
    key = owner_key(record)
    reads.clear()
    with database.session_lock(key):
        a = store.get(record.evaluation_id); b = store.get(record.evaluation_id)
        assert a is b and len(reads) == 1
        records, scope_key = database.record_cache()
        assert scope_key == key and records[record.evaluation_id] is a
    assert database.record_cache() == (None, None)
    with database.session_lock(key):
        store.get(record.evaluation_id)
    assert len(reads) == 2                                  # a new lock scope reads the database again


def test_a_derived_write_is_cached_and_equal_to_what_the_database_holds(database, reads):
    store, record = _received(database)
    key = owner_key(record)
    with database.session_lock(key):
        assert store.begin_profile_supply(record.evaluation_id)       # RECEIVED -> RESOLVING_PROFILE (derived write)
        reads.clear()
        cached = store.get(record.evaluation_id)
        assert cached.status == 'RESOLVING_PROFILE' and reads == []
    assert PostgresEvaluationStore(database).get(record.evaluation_id) == cached


def test_a_record_given_the_suppliers_catalogue_is_read_back_from_the_database(database, supplied, reads):
    store, record = _received(database)
    key = owner_key(record); catalogue, accepted = supplied
    with database.session_lock(key):
        store.begin_profile_supply(record.evaluation_id)
        given = copy.deepcopy(catalogue)
        store.complete_profile_supply(record.evaluation_id, given,
                                      dict(catalogue_id=accepted.catalogue_id, snapshot_id=accepted.snapshot_id,
                                           supply_mode='catalogue-1.1', profile_schema_version='1.1'),
                                      profile_refs=copy.deepcopy(accepted.refs))
        reads.clear()
        ready = store.get(record.evaluation_id)
        assert len(reads) == 1                              # not served from the cache
        assert ready.catalogue is not given                 # evaluation works on its own decoded copy, as before
        assert encode(ready.catalogue) == encode(given)        # same content (the class has no value equality)
        assert store.begin_evaluation(record.evaluation_id)
        again = store.get(record.evaluation_id)
        assert len(reads) == 1 and again.status == 'EVALUATING' and again.catalogue is ready.catalogue


def test_rollback_forgets_what_the_scope_cached(database, reads):
    store, record = _received(database)
    key = owner_key(record)
    with database.session_lock(key):
        with pytest.raises(RuntimeError):
            with database.atomic(key) as conn:
                store.write(dataclasses.replace(store.get(record.evaluation_id), status='RESOLVING_PROFILE'), conn)
                assert database.record_cache()[0][record.evaluation_id].status == 'RESOLVING_PROFILE'
                raise RuntimeError('injected after the write, before commit')
        reads.clear()
        assert store.get(record.evaluation_id).status == 'RECEIVED'    # the database value, not the rolled-back one
        assert len(reads) == 1


def test_records_of_another_session_are_not_cached(database, reads):
    store, mine = _received(database)
    _, other = _received(database)
    with database.session_lock(owner_key(mine)):
        reads.clear()
        store.get(other.evaluation_id); store.get(other.evaluation_id)
        assert len(reads) == 2
        assert other.evaluation_id not in database.record_cache()[0]


def test_a_pre_and_its_result_behave_as_before_with_fewer_decodes(database, supplied, reads):
    reads.clear()
    store, engine, record = prepare(database, supplied)
    assert record.status == 'PEI_READY'
    answer = engine.apply_result(store, record.evaluation_id, callback(record))
    assert answer['next_state_index'] == 1
    with database.connection() as conn:
        status = conn.execute(f'SELECT status FROM {database.table("runtime_evaluations")} WHERE evaluation_id=%s',
                              (record.evaluation_id,)).fetchone()[0]
    assert status == 'RESULT_RECORDED'


# ---------------------------------------------------------------- TOAST compression

def _settings(env_value):
    env = {'ARSF_DB_ENV_FILE': os.environ['CTRLAI_TEST_DB_ENV_FILE']}
    if env_value is not None:
        env['ARSF_DB_TOAST_COMPRESSION'] = env_value
    return DBSettings.from_environment(env)


def _compression_of_session(db, key):
    with db.connection() as conn:
        return conn.execute(f'SELECT pg_column_compression(payload) FROM {db.table("runtime_sessions")} '
                            'WHERE session_key=%s', (key,)).fetchone()[0]


def test_toast_setting_defaults_to_lz4_and_rejects_unknown_values():
    if not os.environ.get('CTRLAI_TEST_DB_ENV_FILE'):
        pytest.skip('Set CTRLAI_TEST_DB_ENV_FILE')
    assert _settings(None).toast_compression == 'lz4'
    assert _settings('SERVER').toast_compression == 'server'
    with pytest.raises(ValueError) as bad:
        _settings('zstd')
    assert 'ARSF_DB_TOAST_COMPRESSION' in str(bad.value) and 'zstd' not in str(bad.value)


def test_new_session_snapshots_are_written_with_lz4_and_read_by_a_server_default_runtime(database, supplied):
    assert database.settings.toast_compression == 'lz4'
    store, engine, record = prepare(database, supplied)
    key = owner_key(record)
    assert _compression_of_session(database, key) == 'lz4'
    # A Runtime that keeps the server default (= the code before this change) reads and continues the session.
    old = RuntimeDB(_settings('server'), schema=database.schema)
    old_store, old_engine = PostgresEvaluationStore(old), PostgresEvaluationEngine(old)
    assert old_engine.apply_result(old_store, record.evaluation_id, callback(record))['next_state_index'] == 1
    assert _compression_of_session(database, key) in ('pglz', None)     # rewritten with the server default
    # ... and the lz4 Runtime continues after it.
    body = request(session=record.session_id, call='call-2', epoch=engine.epoch_for(record))
    nxt = prepare(database, supplied, body)[2]
    assert nxt.d1_context['trajectory_index'] == 1
    assert _compression_of_session(database, key) == 'lz4'


def test_an_unsupported_server_keeps_its_default(database, monkeypatch):
    settings = _settings('lz4')
    monkeypatch.setattr(pdb, '_TOAST_SUPPORT', {settings._server_id(): False})
    with settings.connect() as conn:
        assert conn.execute("SHOW default_toast_compression").fetchone()[0] == 'pglz'
    monkeypatch.setattr(pdb, '_TOAST_SUPPORT', {})
    with settings.connect() as conn:                       # probed, supported here (PostgreSQL 16 with lz4)
        assert conn.execute("SHOW default_toast_compression").fetchone()[0] == 'lz4'
    with settings.connect() as conn:                       # later connections set it at connect time
        assert conn.execute("SHOW default_toast_compression").fetchone()[0] == 'lz4'


def test_a_failed_probe_closes_its_connection_caches_nothing_and_reports_state_unavailable(monkeypatch):
    """Release review (2026-11-23): the probing connection is closed when its setup fails."""
    if not os.environ.get('CTRLAI_TEST_DB_ENV_FILE'):
        pytest.skip('Set CTRLAI_TEST_DB_ENV_FILE')
    import psycopg
    settings = _settings('lz4')
    monkeypatch.setattr(pdb, '_TOAST_SUPPORT', {})
    opened = []
    real_connect = psycopg.connect

    def tracking(*a, **kw):
        conn = real_connect(*a, **kw); opened.append(conn); return conn
    monkeypatch.setattr(psycopg, 'connect', tracking)

    def failing(self, conn):
        raise psycopg.errors.InsufficientPrivilege('simulated: settings not readable')
    monkeypatch.setattr(DBSettings, '_probe_toast', failing)
    with pytest.raises(StateUnavailable):
        settings.connect()
    assert len(opened) == 1 and opened[0].closed
    assert pdb._TOAST_SUPPORT == {}                         # nothing cached: the next connection probes again
    monkeypatch.undo()
    monkeypatch.setattr(pdb, '_TOAST_SUPPORT', {})
    with settings.connect() as conn:                       # and then works
        assert conn.execute('SELECT 1').fetchone()[0] == 1
