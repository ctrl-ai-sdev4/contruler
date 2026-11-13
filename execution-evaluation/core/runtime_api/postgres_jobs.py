"""Recoverable DB job scan. In-memory executor is only a bounded accelerator."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import logging
import threading

from .postgres_store import owner_key
from .state_codec import SnapshotError
from .postgres_db import StateUnavailable

log = logging.getLogger('arsf.runtime_api')


class DurableSupplier:
    def __init__(self, db, supplier, store, engine):
        self.db, self.supplier, self.store, self.engine = db, supplier, store, engine
        self.on_profile_ready = engine.on_profile_ready
        self.supplier.synchronous = True
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._guard = threading.Lock()
        self._running = set()
        self._thread = None
        self._executor = None

    def __getattr__(self, name):
        return getattr(self.supplier, name)

    def dispatch(self, store, record):
        # The committed RECEIVED row is the queue. Never claim work here.
        self._wake.set()

    def start(self):
        if self._thread is not None:
            return
        self.supplier.on_profile_ready = self.on_profile_ready
        self._stop.clear()
        self._executor = ThreadPoolExecutor(max_workers=self.supplier.max_concurrent_jobs,
                                             thread_name_prefix='runtime-db-job')
        self._thread = threading.Thread(target=self._loop, name='runtime-db-recovery', daemon=True)
        self._thread.start()

    def close(self):
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None
        if self._executor is not None:
            self._executor.shutdown(wait=True, cancel_futures=True)
            self._executor = None

    def _loop(self):
        while not self._stop.is_set():
            try:
                with self.db.connection() as conn:
                    rows = conn.execute(f'SELECT evaluation_id FROM {self.db.table("runtime_evaluations")} '
                                        "WHERE status IN ('RECEIVED','RESOLVING_PROFILE','PROFILE_READY','EVALUATING') "
                                        'AND (supply_next_attempt_at IS NULL OR supply_next_attempt_at<=clock_timestamp()) '
                                        'ORDER BY updated_at LIMIT 128').fetchall()
                for (evaluation_id,) in rows:
                    with self._guard:
                        if len(self._running) >= self.supplier.max_concurrent_jobs:
                            break
                        if evaluation_id in self._running:
                            continue
                        self._running.add(evaluation_id)
                    self._executor.submit(self._job, evaluation_id)
            except Exception as exc:
                log.warning('Runtime job scan unavailable (%s)', type(exc).__name__)
            self._wake.wait(1)
            self._wake.clear()

    def _job(self, evaluation_id):
        try:
            record = self.store.get(evaluation_id)
            # Connection lock includes P1 HTTP, but no long SQL transaction.
            # Another process can retry after this connection dies; a stalled
            # waiter times out and leaves the same durable row for another scan.
            with self.db.session_lock(owner_key(record)) as conn:
                record = self.store.get(evaluation_id)
                if record.status not in ('RECEIVED', 'RESOLVING_PROFILE', 'PROFILE_READY', 'EVALUATING'):
                    return
                due = conn.execute(f'SELECT supply_next_attempt_at IS NULL '
                                   'OR supply_next_attempt_at<=clock_timestamp() '
                                   f'FROM {self.db.table("runtime_evaluations")} WHERE evaluation_id=%s',
                                   (evaluation_id,)).fetchone()[0]
                if not due:
                    return  # another Task deferred it after this scan selected it
                if record.status in ('PROFILE_READY', 'EVALUATING'):
                    if record.status == 'EVALUATING':
                        with conn.transaction():
                            self.store.write(replace(record, status='PROFILE_READY'), conn)
                    self.on_profile_ready(self.store, evaluation_id)
                    return
                problem = self.engine.continuity_problem(owner_key(record),
                    record.request['context'].get('continuity') or {})
                if problem:
                    self.store.fail_evaluation(evaluation_id, problem)
                    return
                if self.store.expire_metadata_wait(evaluation_id):
                    return
                if record.status == 'RESOLVING_PROFILE':
                    # Internal recovery only, under the authoritative lock.
                    # active_pin remains immutable across this reset.
                    with conn.transaction():
                        self.store.write(replace(record, status='RECEIVED'), conn)
                    record = self.store.get(evaluation_id)
                self.supplier.dispatch(self.store, record)
        except SnapshotError as exc:
            try:
                self.store.fail_evaluation(evaluation_id, getattr(exc, 'code', 'STATE_SNAPSHOT_UNSUPPORTED'))
            except Exception:
                pass
        except Exception as exc:
            # Storage errors leave work pending, never fabricate success or
            # overwrite an already committed terminal result.
            log.warning('Runtime job deferred (%s)', type(exc).__name__)
        finally:
            with self._guard:
                self._running.discard(evaluation_id)
