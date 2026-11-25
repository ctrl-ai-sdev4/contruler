"""Same-session concurrency on the PostgreSQL Runtime, with the order of events
CONTROLLED (events + pg_locks), not left to timing. Opt-in real PostgreSQL
(CTRLAI_TEST_DB_ENV_FILE), fixtures from test_postgres_runtime.

Contract under test (engine.on_profile_ready / postgres_engine.operation):
  * a session's evaluations are serialised by its advisory lock; the binding
    decision (SESSION_BUSY when the session has an unsettled call) is taken
    under that lock, so two evaluations never both reach PEI_READY;
  * a waiter is bounded by lock_timeout: past it the attempt fails as a
    retryable storage wait (StateUnavailable) and changes NOTHING -- the job
    path leaves the row for its next scan (postgres_jobs._job);
  * other sessions are never blocked by this lock; a lock owner that dies
    releases the lock and leaves no partial state.
"""
import copy
import gc
import hashlib
import threading
import time
import uuid

import pytest

from runtime_api.gc_pause import gc_paused
from runtime_api.postgres_db import StateUnavailable
from runtime_api.postgres_engine import PostgresEvaluationEngine
from runtime_api.postgres_store import PostgresEvaluationStore, owner_key
from runtime_api.state_codec import dump_evaluator, load_evaluator

from test_postgres_runtime import database, supplied, request, prepare, callback, OWNER  # noqa: F401 (fixtures)


def lock_parts(key):
    lock_id = int.from_bytes(hashlib.sha256(('ctrlai-runtime:' + key).encode()).digest()[:8], 'big', signed=True)
    unsigned = lock_id & 0xFFFFFFFFFFFFFFFF
    return unsigned >> 32, unsigned & 0xFFFFFFFF


def lock_rows(db, key):
    classid, objid = lock_parts(key)
    with db.connection() as conn:
        return conn.execute("SELECT pid, granted FROM pg_locks WHERE locktype='advisory' "
                            'AND classid=%s AND objid=%s AND objsubid=1', (classid, objid)).fetchall()


def wait_for(predicate, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return False


class Hold:
    """Stops one engine INSIDE its session lock (in on_profile_ready, before
    the session is evaluated) until released."""
    def __init__(self, engine):
        self.inside, self.release = threading.Event(), threading.Event()
        original = engine._get_or_create_session
        def held(*args, **kwargs):
            self.inside.set()
            assert self.release.wait(60)
            return original(*args, **kwargs)
        engine._get_or_create_session = held


def racing_pair(db, supplied):
    store, engine, first = prepare(db, supplied)
    engine.apply_result(store, first.evaluation_id, callback(first, 'NOT_EXECUTED'))
    epoch = engine.epoch_for(first)
    catalogue, accepted = supplied
    ids = []
    for call in ('racing-1', 'racing-2'):
        record, _ = store.receive(request(session=first.session_id, call=call, epoch=epoch))
        store.begin_profile_supply(record.evaluation_id)
        store.complete_profile_supply(record.evaluation_id, copy.deepcopy(catalogue),
            dict(catalogue_id=accepted.catalogue_id, snapshot_id=accepted.snapshot_id,
                 supply_mode='catalogue-1.1', profile_schema_version='1.1'),
            profile_refs=copy.deepcopy(accepted.refs))
        ids.append(record.evaluation_id)
    return store, owner_key(first), ids


def session_row(db, key):
    return db.row('runtime_sessions', key, key_column='session_key',
                  columns=('state_version', 'generation', 'lifecycle'))


def history_count(db, key):
    with db.connection() as conn:
        return conn.execute(f'SELECT count(*) FROM {db.table("runtime_call_history")} WHERE session_key=%s',
                            (key,)).fetchone()[0]


def run(fn, *args):
    box = {}
    def target():
        try:
            box['value'] = fn(*args)
        except BaseException as exc:  # noqa: BLE001 - recorded for the assertion
            box['error'] = exc
    thread = threading.Thread(target=target)
    thread.start()
    return thread, box


def test_second_evaluation_waits_for_the_lock_then_is_session_busy(database, supplied):
    store, key, (first, second) = racing_pair(database, supplied)
    before = session_row(database, key); history = history_count(database, key)
    a = PostgresEvaluationEngine(database); hold = Hold(a)
    ta, ra = run(a.on_profile_ready, store, first)
    assert hold.inside.wait(30)
    tb, rb = run(PostgresEvaluationEngine(database).on_profile_ready, store, second)
    # B is queued on the session lock (not granted), A owns it.
    assert wait_for(lambda: sorted(g for _, g in lock_rows(database, key)) == [False, True])
    assert store.get(second).status == 'PROFILE_READY'
    hold.release.set(); ta.join(30); tb.join(30)
    assert 'error' not in ra and 'error' not in rb, (ra, rb)
    assert store.get(first).status == 'PEI_READY'
    refused = store.get(second)
    assert refused.status == 'FAILED' and refused.failure == {'code': 'SESSION_BUSY', 'retryable': True}
    after = session_row(database, key)
    assert after['state_version'] == before['state_version'] + 1       # one snapshot write (A)
    assert after['generation'] == before['generation']
    assert history_count(database, key) == history                     # nothing settled
    payload = database.row('runtime_sessions', key, key_column='session_key')['payload']
    assert payload['pending_evaluation'] == first


def test_waiting_past_lock_timeout_is_a_retryable_wait_that_changes_nothing(database, supplied):
    store, key, (first, second) = racing_pair(database, supplied)
    before = session_row(database, key)
    a = PostgresEvaluationEngine(database); hold = Hold(a)
    ta, ra = run(a.on_profile_ready, store, first)
    assert hold.inside.wait(30)
    tb, rb = run(PostgresEvaluationEngine(database).on_profile_ready, store, second)
    tb.join(30)                                   # lock_timeout (5 s) ends B's wait
    assert isinstance(rb.get('error'), StateUnavailable)
    assert store.get(second).status == 'PROFILE_READY'                # untouched, retryable
    assert session_row(database, key) == before
    hold.release.set(); ta.join(30)
    assert 'error' not in ra and store.get(first).status == 'PEI_READY'
    # The job's next scan retries the same row: now it gets the binding answer.
    PostgresEvaluationEngine(database).on_profile_ready(store, second)
    assert store.get(second).failure == {'code': 'SESSION_BUSY', 'retryable': True}


def test_other_sessions_are_not_blocked_by_a_held_session_lock(database, supplied):
    store, key, (first, _) = racing_pair(database, supplied)
    a = PostgresEvaluationEngine(database); hold = Hold(a)
    ta, ra = run(a.on_profile_ready, store, first)
    assert hold.inside.wait(30)
    try:
        # Another session evaluates completely WHILE `key` stays locked (A is
        # held until release below), so it never queued behind that lock.
        other_store, _, other = prepare(database, supplied)
        assert other.status == 'PEI_READY' and owner_key(other) != key
        assert [g for _, g in lock_rows(database, key)] == [True] and ta.is_alive()
    finally:
        hold.release.set(); ta.join(30)
    assert 'error' not in ra


def test_a_dead_lock_owner_releases_the_lock_and_leaves_no_partial_state(database, supplied):
    store, key, (first, second) = racing_pair(database, supplied)
    before = session_row(database, key)
    a = PostgresEvaluationEngine(database); hold = Hold(a)
    ta, ra = run(a.on_profile_ready, store, first)
    assert hold.inside.wait(30)
    (owner_pid,) = [pid for pid, granted in lock_rows(database, key) if granted]
    with database.connection() as conn:                                # the owner's connection dies
        assert conn.execute('SELECT pg_terminate_backend(%s)', (owner_pid,)).fetchone()[0]
    assert wait_for(lambda: not lock_rows(database, key))
    hold.release.set(); ta.join(30)
    assert 'error' in ra                                               # A could not commit
    assert session_row(database, key) == before
    assert store.get(first).status == 'PROFILE_READY'                  # recoverable by the job scan
    # The lock is free and the state is the committed one: B evaluates normally.
    PostgresEvaluationEngine(database).on_profile_ready(store, second)
    assert store.get(second).status == 'PEI_READY'
    PostgresEvaluationEngine(database).on_profile_ready(store, first)
    assert store.get(first).failure == {'code': 'SESSION_BUSY', 'retryable': True}


def test_gc_pause_nests_across_threads_and_restores_the_collector():
    assert gc.isenabled()
    start, stop = threading.Barrier(3), threading.Event()
    def worker():
        with gc_paused():
            start.wait(10)
            assert not gc.isenabled()
            stop.wait(10)
    threads = [threading.Thread(target=worker) for _ in range(2)]
    [t.start() for t in threads]
    start.wait(10)
    with gc_paused():
        assert not gc.isenabled()
    assert not gc.isenabled()          # the two workers are still inside
    stop.set(); [t.join(10) for t in threads]
    assert gc.isenabled()
    gc.disable()
    try:
        with gc_paused():
            pass
        assert not gc.isenabled()      # never re-enabled behind a caller's back
    finally:
        gc.enable()
    with pytest.raises(RuntimeError):
        with gc_paused():
            raise RuntimeError('boom')
    assert gc.isenabled()


def test_snapshot_bytes_do_not_depend_on_the_collector(database, supplied):
    _, engine, record = prepare(database, supplied)
    payload = database.row('runtime_sessions', owner_key(record), key_column='session_key')['payload']
    restored = load_evaluator(payload['evaluator'])
    assert dump_evaluator(restored) == payload['evaluator']
    gc.disable()
    try:
        assert dump_evaluator(load_evaluator(payload['evaluator'])) == payload['evaluator']
    finally:
        gc.enable()
