"""A DB failure inside a session-lock scope is a storage failure, not an evaluation
failure (2026-11-23). Found in the default-TTL boundary load (DTTL-B0-F1, smoke run):
new sessions started together wait on the session-capacity lock
(pg_advisory_xact_lock(19338712,2), held until the creating transaction commits);
a wait past lock_timeout raised a raw psycopg LockNotAvailable from the re-entered
connection, and the supply hand-off turned it into FAILED EVALUATION_ERROR
(retryable=False) instead of leaving the evaluation pending for the next job scan.
Release review (2026-11-23): only TRANSIENT failures (psycopg.OperationalError) are
reported that way. Permanent errors (data, integrity, programming) escape unchanged,
as before, so the hand-off still ends them as EVALUATION_ERROR instead of deferring
the same failing work to every later job scan.
Opt-in real PostgreSQL (CTRLAI_TEST_DB_ENV_FILE), fixtures from test_postgres_runtime.
"""
import threading
import time

import psycopg
import pytest

from runtime_api import catalogue_supply as cs
from runtime_api.postgres_db import StateUnavailable
from runtime_api.postgres_engine import PostgresEvaluationEngine
from runtime_api.postgres_store import PostgresEvaluationStore, owner_key

from test_postgres_runtime import database, supplied, request  # noqa: F401 (fixtures)


def _hold_capacity_lock(db, seconds):
    held, done = threading.Event(), threading.Event()

    def run():
        with db.settings.connect() as conn, conn.transaction():
            conn.execute('SELECT pg_advisory_xact_lock(19338712,2)')
            held.set()
            done.wait(seconds)
    t = threading.Thread(target=run, daemon=True); t.start()
    assert held.wait(5)
    return t, done


def test_reentered_connection_reports_transient_db_failures_as_state_unavailable(database):
    with database.session_lock('nested-error-probe') as conn:
        with pytest.raises(StateUnavailable):
            with database.connection() as same:
                assert same is conn
                raise psycopg.errors.LockNotAvailable('lock_timeout, as the server reports it')
    with database.session_lock('nested-error-probe-2') as conn:
        conn.execute("SET statement_timeout = '50ms'")
        with pytest.raises(StateUnavailable):                  # a real QueryCanceled from the server
            with database.session_lock('nested-error-probe-2') as same:
                same.execute('SELECT pg_sleep(1)')


def test_reentered_connection_lets_permanent_db_errors_through_unchanged(database):
    with database.session_lock('nested-error-probe-3'):
        with pytest.raises(psycopg.errors.UndefinedTable):
            with database.connection() as same:
                same.execute('SELECT * FROM no_such_table_for_this_test')
    with database.session_lock('nested-error-probe-4'):
        with pytest.raises(psycopg.errors.DivisionByZero):
            with database.session_lock('nested-error-probe-4') as same:
                same.execute('SELECT 1/0')
    # The outermost session-lock scope still reports any DB error as StateUnavailable (unchanged).
    with pytest.raises(StateUnavailable):
        with database.session_lock('nested-error-probe-5') as conn:
            conn.execute('SELECT 1/0')


def _ready_for_handoff(db, supplied):
    store = PostgresEvaluationStore(db)
    record, _ = store.receive(request(session='capacity-wait-' + str(time.monotonic_ns())))
    assert store.begin_profile_supply(record.evaluation_id)
    store.save_active_pin(record.evaluation_id, {'catalogue_id': supplied[1].catalogue_id})
    return store, record


def test_capacity_lock_timeout_in_the_supply_handoff_leaves_the_evaluation_pending(database, supplied, monkeypatch):
    store, record = _ready_for_handoff(database, supplied)
    engine = PostgresEvaluationEngine(database)
    supplier = cs.CatalogueSupplier('http://127.0.0.1:9', timeout=1.0, synchronous=True)
    supplier.on_profile_ready = engine.on_profile_ready
    accepted = supplied[1]
    monkeypatch.setattr(supplier, '_catalogue_for', lambda *a, **k: (accepted, time.time() + 300, 'fetch'))
    holder, release = _hold_capacity_lock(database, 15)
    try:
        with pytest.raises(StateUnavailable):   # the job then logs "deferred" and retries on its next scan
            with database.session_lock(owner_key(record)):
                supplier._run_guarded(store, record.evaluation_id, record.mcp_server_id, record.tool_name, record.tool_origin)
    finally:
        release.set(); holder.join(10)
    after = store.get(record.evaluation_id)
    # The supply result was committed (PROFILE_READY); the evaluation transaction rolled back; nothing FAILED.
    assert after.status == 'PROFILE_READY' and after.failure is None
    # What the next job scan does with a PROFILE_READY record (postgres_jobs._job), lock now free.
    with database.session_lock(owner_key(record)):
        engine.on_profile_ready(store, record.evaluation_id)
    assert store.get(record.evaluation_id).status == 'PEI_READY'


def test_a_permanent_db_error_in_the_supply_handoff_still_ends_the_evaluation(database, supplied, monkeypatch):
    """Not deferred to every later scan: the same failing work would fail forever."""
    store, record = _ready_for_handoff(database, supplied)
    engine = PostgresEvaluationEngine(database)
    supplier = cs.CatalogueSupplier('http://127.0.0.1:9', timeout=1.0, synchronous=True)
    supplier.on_profile_ready = engine.on_profile_ready
    accepted = supplied[1]
    monkeypatch.setattr(supplier, '_catalogue_for', lambda *a, **k: (accepted, time.time() + 300, 'fetch'))
    original = PostgresEvaluationEngine._continuity_check

    def broken(self, key, continuity):
        with self.db.connection() as conn:
            conn.execute('SELECT 1/0')                       # a data error, not a transient failure
        return original(self, key, continuity)
    monkeypatch.setattr(PostgresEvaluationEngine, '_continuity_check', broken)
    with database.session_lock(owner_key(record)):
        supplier._run_guarded(store, record.evaluation_id, record.mcp_server_id, record.tool_name, record.tool_origin)
    after = store.get(record.evaluation_id)
    assert after.status == 'FAILED' and after.failure == {'code': 'EVALUATION_ERROR', 'retryable': False}
