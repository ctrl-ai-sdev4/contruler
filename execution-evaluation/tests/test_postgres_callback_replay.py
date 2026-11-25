"""Duplicate result callbacks on the PostgreSQL Runtime (2026-11-23): a resend that
reaches the session lock after the first application COMMITTED is answered from the
receipt without restoring the session snapshot; everything else is unchanged.
Opt-in real PostgreSQL (CTRLAI_TEST_DB_ENV_FILE), fixtures from test_postgres_runtime.

"Restore" is counted through runtime_api.postgres_engine.load_evaluator (the only
place the session snapshot is turned back into an Evaluator).
"""
import copy
import dataclasses
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import runtime_api.postgres_engine as pe
from runtime_api.engine import ResultRejected
from runtime_api.postgres_db import StateUnavailable
from runtime_api.postgres_engine import PostgresEvaluationEngine
from runtime_api.postgres_store import PostgresEvaluationStore, owner_key
from runtime_api.store import UnknownEvaluation

from test_postgres_runtime import database, supplied, request, prepare, callback, OWNER  # noqa: F401 (fixtures)


def history(db, key):
    with db.connection() as conn:
        return conn.execute(f'SELECT evaluation_id, call_index FROM {db.table("runtime_call_history")} '
                            'WHERE session_key=%s ORDER BY call_index', (key,)).fetchall()


def session_row(db, key):
    row = db.row('runtime_sessions', key, key_column='session_key')
    return row['state_version'], row['payload']['pending_call'], row['payload']['pending_evaluation']


@pytest.fixture
def restores(monkeypatch):
    calls = []
    original = pe.load_evaluator

    def counted(*args, **kwargs):
        calls.append(threading.current_thread().name)
        return original(*args, **kwargs)
    monkeypatch.setattr(pe, 'load_evaluator', counted)
    return calls


class StaleFirstRead(PostgresEvaluationStore):
    """The first get() returns the record as it was before settlement: what a
    resend reads when it arrives just before the first application commits."""
    def __init__(self, db, stale):
        super().__init__(db)
        self._stale = stale

    def get(self, evaluation_id):
        if self._stale is not None:
            stale, self._stale = self._stale, None
            return stale
        return super().get(evaluation_id)


def test_resend_that_reaches_the_lock_after_commit_is_replayed_without_restore(database, supplied, restores):
    store, engine, record = prepare(database, supplied)
    key = owner_key(record); body = callback(record)
    first = engine.apply_result(store, record.evaluation_id, body)
    version = session_row(database, key)[0]
    restores.clear()
    stale = StaleFirstRead(database, record)          # record is the PEI_READY version
    again = PostgresEvaluationEngine(database).apply_result(stale, record.evaluation_id, copy.deepcopy(body))
    assert again == first
    assert restores == []                               # answered before the session was restored
    assert session_row(database, key)[0] == version
    assert history(database, key) == [(record.evaluation_id, 0)]


def test_in_lock_replay_keeps_the_conflict_and_identity_answers(database, supplied, restores):
    store, engine, record = prepare(database, supplied)
    key = owner_key(record)
    engine.apply_result(store, record.evaluation_id, callback(record))
    before = session_row(database, key)
    restores.clear()
    with pytest.raises(ResultRejected) as conflict:
        PostgresEvaluationEngine(database).apply_result(StaleFirstRead(database, record), record.evaluation_id,
                                                        callback(record, 'NOT_EXECUTED'))
    assert (conflict.value.http_status, conflict.value.code) == (409, 'STATE_CONFLICT')
    wrong = dict(callback(record), call_id='call-other')
    with pytest.raises(ResultRejected) as mismatch:
        PostgresEvaluationEngine(database).apply_result(StaleFirstRead(database, record), record.evaluation_id, wrong)
    assert (mismatch.value.http_status, mismatch.value.code) == (409, 'IDENTITY_MISMATCH')
    # Same answers as the pre-lock replay of a settled evaluation.
    for body, code in ((callback(record, 'NOT_EXECUTED'), 'STATE_CONFLICT'), (wrong, 'IDENTITY_MISMATCH')):
        with pytest.raises(ResultRejected) as direct:
            engine.apply_result(store, record.evaluation_id, body)
        assert direct.value.code == code and str(direct.value) == str(
            conflict.value if code == 'STATE_CONFLICT' else mismatch.value)
    assert restores == []
    assert session_row(database, key) == before
    assert history(database, key) == [(record.evaluation_id, 0)]


def test_concurrent_identical_callbacks_apply_once_and_restore_once(database, supplied, restores):
    store, _, record = prepare(database, supplied)
    key = owner_key(record); body = callback(record)
    version = session_row(database, key)[0]
    restores.clear()
    barrier = threading.Barrier(4)

    def send(_):
        engine = PostgresEvaluationEngine(database)
        barrier.wait()
        return engine.apply_result(PostgresEvaluationStore(database), record.evaluation_id, copy.deepcopy(body))
    with ThreadPoolExecutor(max_workers=4) as pool:
        answers = list(pool.map(send, range(4)))
    assert all(a == answers[0] for a in answers) and answers[0]['next_state_index'] == 1
    assert len(restores) == 1                           # only the applying callback restored the session
    assert history(database, key) == [(record.evaluation_id, 0)]
    assert session_row(database, key) == (version + 1, None, None)


def _hold_first_application(monkeypatch, entered, release):
    original = pe.dump_evaluator

    def slow(*args, **kwargs):
        if threading.current_thread().name == 'first':
            entered.set()
            assert release.wait(10)
        return original(*args, **kwargs)
    monkeypatch.setattr(pe, 'dump_evaluator', slow)


def test_resend_during_the_first_application_waits_then_replays(database, supplied, restores, monkeypatch):
    store, engine, record = prepare(database, supplied)
    key = owner_key(record); body = callback(record)
    entered, release = threading.Event(), threading.Event()
    _hold_first_application(monkeypatch, entered, release)
    restores.clear()
    out = {}
    first = threading.Thread(name='first', target=lambda: out.__setitem__(
        'first', engine.apply_result(store, record.evaluation_id, copy.deepcopy(body))))
    first.start()
    assert entered.wait(10)                             # first holds the lock, inside its application
    resend = threading.Thread(name='resend', target=lambda: out.__setitem__(
        'resend', PostgresEvaluationEngine(database).apply_result(PostgresEvaluationStore(database),
                                                                  record.evaluation_id, copy.deepcopy(body))))
    resend.start()
    time.sleep(0.5)
    assert resend.is_alive()                            # waiting for the session lock, not answered early
    release.set(); first.join(10); resend.join(10)
    assert out['resend'] == out['first']
    assert restores == ['first']
    assert history(database, key) == [(record.evaluation_id, 0)]


def test_conflicting_body_during_the_first_application_is_refused_and_not_applied(database, supplied, restores, monkeypatch):
    store, engine, record = prepare(database, supplied)
    key = owner_key(record)
    entered, release = threading.Event(), threading.Event()
    _hold_first_application(monkeypatch, entered, release)
    restores.clear()
    out = {}
    first = threading.Thread(name='first', target=lambda: out.__setitem__(
        'first', engine.apply_result(store, record.evaluation_id, callback(record))))
    first.start()
    assert entered.wait(10)

    def conflicting():
        try:
            PostgresEvaluationEngine(database).apply_result(PostgresEvaluationStore(database), record.evaluation_id,
                                                            callback(record, 'NOT_EXECUTED'))
        except ResultRejected as exc:
            out['conflict'] = exc
    other = threading.Thread(name='other', target=conflicting)
    other.start(); time.sleep(0.5); release.set(); first.join(10); other.join(10)
    assert (out['conflict'].http_status, out['conflict'].code) == (409, 'STATE_CONFLICT')
    assert restores == ['first']
    assert store.get(record.evaluation_id).result_response['execution'] == 'EXECUTED'   # not overwritten
    assert history(database, key) == [(record.evaluation_id, 0)]


def test_unsettled_wrong_identity_and_unknown_evaluation_are_unchanged(database, supplied):
    store, engine, record = prepare(database, supplied)
    key = owner_key(record); before = session_row(database, key)
    with pytest.raises(ResultRejected) as mismatch:
        engine.apply_result(store, record.evaluation_id, dict(callback(record), session_id='other-session'))
    assert (mismatch.value.http_status, mismatch.value.code) == (409, 'IDENTITY_MISMATCH')
    assert session_row(database, key) == before and store.get(record.evaluation_id).status == 'PEI_READY'
    with pytest.raises(UnknownEvaluation):
        engine.apply_result(store, 'eval-00000000-0000-0000-0000-000000000000', callback(record))


def test_status_read_failure_under_the_lock_changes_nothing_and_the_retry_applies(database, supplied, monkeypatch):
    store, engine, record = prepare(database, supplied)
    key = owner_key(record); before = session_row(database, key)
    original = database.row
    def broken(table, k, **kwargs):
        if kwargs.get('columns') == ('status',):
            raise StateUnavailable()
        return original(table, k, **kwargs)
    monkeypatch.setattr(database, 'row', broken)
    with pytest.raises(StateUnavailable):
        engine.apply_result(store, record.evaluation_id, callback(record))
    monkeypatch.setattr(database, 'row', original)
    assert session_row(database, key) == before and history(database, key) == []
    assert engine.apply_result(store, record.evaluation_id, callback(record))['next_state_index'] == 1


def test_callback_waiting_on_a_held_session_lock_times_out_without_change(database, supplied):
    store, engine, record = prepare(database, supplied)
    key = owner_key(record); before = session_row(database, key)
    held, release = threading.Event(), threading.Event()

    def holder():
        with database.session_lock(key):
            held.set(); release.wait(15)
    t = threading.Thread(target=holder); t.start(); assert held.wait(5)
    try:
        with pytest.raises(StateUnavailable):        # lock_timeout (5 s) -> 503 STATE_STORE_UNAVAILABLE
            engine.apply_result(store, record.evaluation_id, callback(record))
    finally:
        release.set(); t.join(10)
    assert session_row(database, key) == before and history(database, key) == []
    assert engine.apply_result(store, record.evaluation_id, callback(record))['next_state_index'] == 1


def test_lost_answer_after_commit_is_replayed_by_another_process(database, supplied, restores):
    store, engine, record = prepare(database, supplied)
    first = engine.apply_result(store, record.evaluation_id, callback(record))
    restores.clear()
    # The sender never saw `first` (answer lost) and re-sends the same bytes to another process.
    again = PostgresEvaluationEngine(database).apply_result(PostgresEvaluationStore(database), record.evaluation_id,
                                                            callback(record))
    assert again == first and restores == []
