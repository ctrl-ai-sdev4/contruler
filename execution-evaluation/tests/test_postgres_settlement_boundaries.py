"""Result callback (settlement) boundaries on the PostgreSQL Runtime: exactly-once
under resends, conflicts, failures on either side of the commit, and concurrency.
Opt-in real PostgreSQL (CTRLAI_TEST_DB_ENV_FILE), fixtures from test_postgres_runtime.

The Adapter (guard_loop) re-sends the SAME callback bytes when an answer is lost
or times out, and the session's next PRE waits for that ACK. EV must answer every
resend with the stored ACK and advance the session once.
"""
import copy
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from runtime_api.engine import ResultRejected
from runtime_api.postgres_engine import PostgresEvaluationEngine
from runtime_api.postgres_store import PostgresEvaluationStore, owner_key

from test_postgres_runtime import database, supplied, request, prepare, callback, OWNER  # noqa: F401 (fixtures)


def history(db, key):
    with db.connection() as conn:
        return conn.execute(f'SELECT evaluation_id, call_index FROM {db.table("runtime_call_history")} '
                            'WHERE session_key=%s ORDER BY call_index', (key,)).fetchall()


def session(db, key):
    row = db.row('runtime_sessions', key, key_column='session_key')
    return row['state_version'], row['payload']['pending_call'], row['payload']['pending_evaluation']


def next_call(db, supplied, record, engine, call='call-2'):
    body = request(session=record.session_id, call=call, epoch=engine.epoch_for(record))
    return prepare(db, supplied, body)[2]


def test_sequential_resend_is_answered_from_the_receipt_and_applied_once(database, supplied):
    store, engine, record = prepare(database, supplied)
    key = owner_key(record); body = callback(record)
    first = engine.apply_result(store, record.evaluation_id, body)
    version = session(database, key)[0]
    for _ in range(3):   # lost ACK -> the Adapter re-sends the same bytes, possibly to another process
        assert PostgresEvaluationEngine(database).apply_result(PostgresEvaluationStore(database),
                                                               record.evaluation_id, copy.deepcopy(body)) == first
    assert session(database, key) == (version, None, None)
    assert history(database, key) == [(record.evaluation_id, 0)]
    assert first['next_state_index'] == 1
    # Settlement then the next PRE: the next D1 is built on S(1), once.
    following = next_call(database, supplied, record, engine)
    assert following.d1_context['trajectory_index'] == 1


def test_concurrent_resends_from_four_senders_apply_once(database, supplied):
    store, _, record = prepare(database, supplied)
    key = owner_key(record); body = callback(record)
    barrier = threading.Barrier(4)
    def send(_):
        engine = PostgresEvaluationEngine(database)
        barrier.wait()
        return engine.apply_result(PostgresEvaluationStore(database), record.evaluation_id, copy.deepcopy(body))
    with ThreadPoolExecutor(max_workers=4) as pool:
        answers = list(pool.map(send, range(4)))
    assert all(a == answers[0] for a in answers)
    assert history(database, key) == [(record.evaluation_id, 0)]
    assert session(database, key)[1:] == (None, None)


def test_a_different_result_for_a_settled_evaluation_is_refused_and_changes_nothing(database, supplied):
    store, engine, record = prepare(database, supplied)
    key = owner_key(record)
    engine.apply_result(store, record.evaluation_id, callback(record))
    before = session(database, key)
    other = callback(record, 'NOT_EXECUTED')
    with pytest.raises(ResultRejected) as refused:
        engine.apply_result(store, record.evaluation_id, other)
    assert (refused.value.http_status, refused.value.code) == (409, 'STATE_CONFLICT')
    assert session(database, key) == before
    assert history(database, key) == [(record.evaluation_id, 0)]


def test_failure_before_commit_leaves_no_partial_settlement_and_the_resend_applies(database, supplied, monkeypatch):
    store, engine, record = prepare(database, supplied)
    key = owner_key(record); before = session(database, key)
    import runtime_api.postgres_engine as pe
    original = pe.dump_evaluator
    def fail(*args):
        raise RuntimeError('injected: snapshot write fails before commit')
    monkeypatch.setattr(pe, 'dump_evaluator', fail)
    with pytest.raises(RuntimeError):
        engine.apply_result(store, record.evaluation_id, callback(record))
    assert session(database, key) == before
    assert store.get(record.evaluation_id).status == 'PEI_READY'
    assert history(database, key) == []
    monkeypatch.setattr(pe, 'dump_evaluator', original)
    assert engine.apply_result(store, record.evaluation_id, callback(record))['next_state_index'] == 1
    assert history(database, key) == [(record.evaluation_id, 0)]


def test_callback_before_the_pei_is_retryable_and_changes_nothing(database, supplied):
    store = PostgresEvaluationStore(database)
    record, _ = store.receive(request())
    with pytest.raises(ResultRejected) as early:
        PostgresEvaluationEngine(database).apply_result(store, record.evaluation_id, callback(record))
    assert (early.value.code, early.value.retryable) == ('PEI_NOT_READY', True)
    assert store.get(record.evaluation_id).status == 'RECEIVED'


def test_execution_unknown_is_recorded_as_unknown_not_as_executed_or_not(database, supplied):
    store, engine, record = prepare(database, supplied)
    body = dict(callback(record, 'EXECUTION_UNKNOWN'), result=None)
    answer = engine.apply_result(store, record.evaluation_id, body)
    assert answer['execution'] == 'EXECUTION_UNKNOWN'
    assert answer['result_summary']['state_advanced_as_executed_fact'] is False
    assert store.get(record.evaluation_id).result_response['execution'] == 'EXECUTION_UNKNOWN'


def test_two_sessions_settle_concurrently_without_interference(database, supplied):
    pairs = [prepare(database, supplied) for _ in range(2)]
    barrier = threading.Barrier(2)
    def settle(pair):
        store, _, record = pair
        engine = PostgresEvaluationEngine(database)
        barrier.wait()
        return engine.apply_result(store, record.evaluation_id, callback(record))
    with ThreadPoolExecutor(max_workers=2) as pool:
        answers = list(pool.map(settle, pairs))
    for (_, _, record), answer in zip(pairs, answers):
        assert answer['next_state_index'] == 1
        assert history(database, owner_key(record)) == [(record.evaluation_id, 0)]
        assert session(database, owner_key(record))[1:] == (None, None)
