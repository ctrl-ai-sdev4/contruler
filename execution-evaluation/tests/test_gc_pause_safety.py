"""Safety of runtime_api.gc_pause.gc_paused (2026-11-22, soak/TS-022 verification).

The pause is process-wide and depth-counted. These tests pin the properties the
runtime relies on: the collector is restored on every exit path, overlapping
sections in different threads keep it paused until the LAST one ends, a
collector that was already disabled is never switched on, gc.enable() does not
itself collect what was deferred, and a failure inside the session-locked
section leaves the collector, the advisory lock and the committed session state
as they were. Every test restores the global GC state it touches.

The DB tests need a real PostgreSQL (CTRLAI_TEST_DB_ENV_FILE), fixtures from
test_postgres_runtime.
"""
import gc
import threading
import weakref

import pytest

from runtime_api import gc_pause
from runtime_api.gc_pause import gc_paused
from runtime_api.postgres_db import StateUnavailable
from runtime_api.postgres_engine import PostgresEvaluationEngine, SessionStateError
from runtime_api.postgres_store import owner_key

from test_postgres_runtime import database, supplied, request, prepare, callback, OWNER  # noqa: F401 (fixtures)
from test_postgres_session_concurrency import lock_rows, racing_pair, session_row, history_count


@pytest.fixture(autouse=True)
def collector_state():
    """Every test starts and ends with the collector enabled, depth 0 and the
    original thresholds -- even if an assertion fails half-way."""
    enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.enable()
    assert gc_pause._depth == 0
    try:
        yield
    finally:
        gc.set_threshold(*threshold)
        (gc.enable if enabled else gc.disable)()
    assert gc_pause._depth == 0, 'a test left a gc_paused section open'


class Cycle:
    def __init__(self):
        self.me = self


def test_normal_and_exception_exit_restore_the_collector():
    with gc_paused():
        assert not gc.isenabled()
    assert gc.isenabled()
    with pytest.raises(ValueError):
        with gc_paused():
            assert not gc.isenabled()
            raise ValueError('inside')
    assert gc.isenabled() and gc_pause._depth == 0
    with pytest.raises(KeyboardInterrupt):        # BaseException paths too
        with gc_paused():
            raise KeyboardInterrupt
    assert gc.isenabled() and gc_pause._depth == 0


def test_same_thread_nesting_restores_only_at_the_outermost_exit():
    with gc_paused():
        with gc_paused():
            with gc_paused():
                assert gc_pause._depth == 3
            assert not gc.isenabled()
        assert not gc.isenabled()
    assert gc.isenabled()


def test_overlapping_chain_keeps_the_collector_paused_until_the_last_exit():
    """A enters, B enters, A leaves, C enters, B leaves, C leaves: the collector
    must stay off through every hand-over and come back exactly once."""
    n = 6
    entered = [threading.Event() for _ in range(n)]
    leave = [threading.Event() for _ in range(n)]
    seen = []
    def worker(i):
        with gc_paused():
            entered[i].set()
            assert leave[i].wait(10)
            seen.append((i, gc.isenabled()))
    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    threads[0].start(); assert entered[0].wait(10)
    for i in range(1, n):
        threads[i].start(); assert entered[i].wait(10)
        leave[i - 1].set(); threads[i - 1].join(10)
        assert not gc.isenabled(), f'collector re-enabled during hand-over {i - 1}->{i}'
        assert gc_pause._depth == 1
    leave[n - 1].set(); threads[n - 1].join(10)
    assert gc.isenabled() and gc_pause._depth == 0
    assert all(not enabled for _, enabled in seen)


def test_many_threads_racing_enter_and_exit_leave_a_consistent_state():
    barrier = threading.Barrier(16)
    errors = []
    def worker():
        try:
            barrier.wait(10)
            for _ in range(500):
                with gc_paused():
                    if gc.isenabled():
                        errors.append('enabled inside a paused section')
        except BaseException as exc:  # noqa: BLE001 - reported below
            errors.append(repr(exc))
    threads = [threading.Thread(target=worker) for _ in range(16)]
    [t.start() for t in threads]; [t.join(60) for t in threads]
    assert not errors
    assert gc.isenabled() and gc_pause._depth == 0


def test_a_collector_disabled_beforehand_is_never_switched_on():
    gc.disable()
    started, release = threading.Event(), threading.Event()
    def worker():
        with gc_paused():
            started.set(); release.wait(10)
    t = threading.Thread(target=worker); t.start(); assert started.wait(10)
    with gc_paused():
        assert not gc.isenabled()
    assert not gc.isenabled()
    release.set(); t.join(10)
    assert not gc.isenabled()                     # left as the caller set it
    with pytest.raises(RuntimeError):
        with gc_paused():
            raise RuntimeError
    assert not gc.isenabled() and gc_pause._depth == 0


def test_enable_does_not_itself_collect_the_deferred_cycles():
    """gc.enable() only re-arms the threshold trigger: cycles created while
    paused stay alive until the next (automatic or explicit) collection."""
    gc.set_threshold(10 ** 9, 10 ** 9, 10 ** 9)     # no automatic collection in between
    gc.collect()
    with gc_paused():
        ref = weakref.ref(Cycle())
        assert ref() is not None                  # unreachable, but a cycle
    assert gc.isenabled()
    assert ref() is not None, 'gc.enable() collected; the pause semantics changed'
    gc.collect()
    assert ref() is None


def test_paused_section_does_not_change_acyclic_freeing():
    """Reference counting still frees acyclic objects inside the pause."""
    class Leaf:
        pass
    with gc_paused():
        ref = weakref.ref(Leaf())
        assert ref() is None


# --- failure paths inside the real session-locked section --------------------

def test_missing_session_inside_the_lock_restores_gc_and_releases_the_lock(database):
    engine = PostgresEvaluationEngine(database)
    key = 'no-such-session-key'
    with pytest.raises(SessionStateError):
        with engine.operation(key):
            pass
    assert gc.isenabled() and gc_pause._depth == 0
    assert lock_rows(database, key) == []


def test_exception_in_the_locked_body_rolls_back_restores_gc_and_frees_the_lock(database, supplied):
    store, engine, record = prepare(database, supplied)
    key = owner_key(record)
    before, history = session_row(database, key), history_count(database, key)
    with pytest.raises(RuntimeError):
        with engine.operation(key, save=True) as conn:
            assert not gc.isenabled()
            assert [g for _, g in lock_rows(database, key)] == [True]
            conn.execute(f'UPDATE {database.table("runtime_sessions")} SET lifecycle=lifecycle WHERE session_key=%s',
                         (key,))
            raise RuntimeError('evaluation failed inside the lock')
    assert gc.isenabled() and gc_pause._depth == 0
    assert lock_rows(database, key) == []
    assert session_row(database, key) == before and history_count(database, key) == history
    # The same session is usable at once: the result is applied normally.
    engine.apply_result(store, record.evaluation_id, callback(record, 'NOT_EXECUTED'))
    assert store.get(record.evaluation_id).status != 'PEI_READY'
    assert gc.isenabled() and gc_pause._depth == 0


def test_a_database_error_inside_the_lock_restores_gc_and_frees_the_lock(database, supplied):
    store, engine, record = prepare(database, supplied)
    key = owner_key(record)
    before = session_row(database, key)
    # psycopg errors inside the lock surface as StateUnavailable (retryable, nothing changed)
    with pytest.raises(StateUnavailable):
        with engine.operation(key, save=True) as conn:
            conn.execute('SELECT * FROM no_such_table_for_gc_pause_test')
    assert gc.isenabled() and gc_pause._depth == 0
    assert lock_rows(database, key) == []
    assert session_row(database, key) == before


def test_a_killed_lock_connection_mid_section_restores_gc(database, supplied):
    store, engine, record = prepare(database, supplied)
    key = owner_key(record)
    before = session_row(database, key)
    with pytest.raises(StateUnavailable):
        with engine.operation(key, save=True) as conn:
            pid = conn.execute('SELECT pg_backend_pid()').fetchone()[0]
            with database.connection() as other:
                assert other.execute('SELECT pg_terminate_backend(%s)', (pid,)).fetchone()[0]
            conn.execute('SELECT 1')
    assert gc.isenabled() and gc_pause._depth == 0
    assert lock_rows(database, key) == []
    assert session_row(database, key) == before


def test_busy_and_failed_evaluations_on_one_session_leave_gc_enabled(database, supplied):
    """Two same-session evaluations race (one wins, one is SESSION_BUSY);
    whatever the order, no paused section is left behind."""
    store, key, (first, second) = racing_pair(database, supplied)
    engines = [PostgresEvaluationEngine(database) for _ in range(2)]
    errors = []
    def go(engine, evaluation_id):
        try:
            engine.on_profile_ready(store, evaluation_id)
        except BaseException as exc:  # noqa: BLE001 - reported below
            errors.append(repr(exc))
    threads = [threading.Thread(target=go, args=(e, i)) for e, i in zip(engines, (first, second))]
    [t.start() for t in threads]; [t.join(60) for t in threads]
    assert not errors
    statuses = sorted(store.get(i).status for i in (first, second))
    assert 'PEI_READY' in statuses
    assert gc.isenabled() and gc_pause._depth == 0
    assert lock_rows(database, key) == []


class _RecordingGC:
    """Stands in for the `gc` module inside gc_pause only: real behaviour, plus a
    hook that runs at the moment the collector is switched back on."""
    def __init__(self, on_enable):
        self._on_enable = on_enable

    def isenabled(self):
        return gc.isenabled()

    def disable(self):
        gc.disable()

    def enable(self):
        self._on_enable()
        gc.enable()


def test_restored_session_is_released_before_the_collector_is_re_enabled(database, supplied, monkeypatch):
    """2026-11-23: operation() drops the restored session and the fetched row
    inside the paused section, so re-enabling the collector does not make the
    next young collection traverse them inside the session lock."""
    store, engine, record = prepare(database, supplied)
    key = owner_key(record)
    refs, seen = {}, []
    monkeypatch.setattr(gc_pause, 'gc', _RecordingGC(
        lambda: seen.append({name: ref() is None for name, ref in refs.items()})))
    with engine.operation(key, save=True):
        state = engine._sessions[key]
        refs['evaluator'] = weakref.ref(state.evaluator)
        refs['session'] = weakref.ref(state.evaluator.session)
        del state
    assert seen and seen[-1] == {'evaluator': True, 'session': True}
    assert gc.isenabled() and gc_pause._depth == 0
    # The session is unchanged in meaning: the result still applies on top of it.
    engine.apply_result(store, record.evaluation_id, callback(record, 'NOT_EXECUTED'))
    assert store.get(record.evaluation_id).status == 'RESULT_RECORDED'
