"""PD checkpoint + prior Decision history; EN resumes from the saved PD outcome."""
from collections import OrderedDict
import copy
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace

from .control import ControlCoordinator, ControlRecord, CONTROL_PENDING
from .owner_identity import session_key
from .postgres_store import owner_key
from .state_codec import SnapshotError
from .store import UnknownEvaluation


class DecisionPersistence:
    def __init__(self, db):
        self.db = db
        # The original PD owns mutable caches/history. Its calculation is
        # serialized locally while the durable owner lock coordinates processes.
        self._local = threading.RLock()

    def evaluate(self, service, body, ids, pei_hash):
        from service import Outcome, APPROVALS_NOT_PROVIDED, AUTHORIZATION_NOT_PROVIDED
        from resolver import response
        key = session_key(ids['session_id'], body['policy_evaluation_input'].get('identity'))
        with self.db.session_lock(key) as conn, self._local:
            row = self.db.row('runtime_decisions', ids['evaluation_id'], conn=conn)
            if row is None:
                if service._policy_path is None:
                    return service._error('DECISION_SERVICE_UNAVAILABLE', 'Decision service is not ready', ids)
                from .postgres_policy import select_policy
                try:
                    policy, binding = select_policy(service,self.db,conn,body['policy_evaluation_input'].get('identity'))
                except ValueError:
                    return service._error('DECISION_SERVICE_UNAVAILABLE','Company policy could not be validated',ids)
                context = {'evaluated_at': response._now(),
                           'approvals': copy.deepcopy(APPROVALS_NOT_PROVIDED),
                           'authorization': copy.deepcopy(AUTHORIZATION_NOT_PROVIDED)}
                if binding is not None:
                    context['policy_binding'] = binding
                # Autocommit checkpoint BEFORE OPA, so a crash retries using
                # exactly this server context and immutable merged Policy.
                conn.execute(f'INSERT INTO {self.db.table("runtime_decisions")} '
                             '(evaluation_id,session_key,pei_hash,context,policy_data,build_id) '
                             'VALUES (%s,%s,%s,%s,%s,%s)',
                             (ids['evaluation_id'], key, pei_hash, self.db.json(context),
                              self.db.json(policy), self.db.build_id))
                row = self.db.row('runtime_decisions', ids['evaluation_id'], conn=conn)
            if row['session_key'] != key or row['pei_hash'] != pei_hash:
                return service._error('EVALUATION_DIGEST_MISMATCH', 'Stored evaluation input differs', ids)
            if row['pd_outcome'] is not None:
                outcome = copy.deepcopy(row['pd_outcome'])
                outcome['body']['request_id'] = ids['request_id']
                return Outcome(outcome['status'], outcome['body'], outcome['result'])
            if row['build_id'] != self.db.build_id:
                raise SnapshotError('Pending Decision code version differs')
            records = []
            for (history,) in conn.execute(f'SELECT history_records FROM {self.db.table("runtime_decisions")} '
                                            'WHERE session_key=%s AND pd_outcome IS NOT NULL '
                                            'ORDER BY created_at,evaluation_id', (key,)):
                records.extend(history)
            service.history._by_session = OrderedDict({key: copy.deepcopy(records)})
            service._evaluations.clear()
            service._results.clear()
            original_available = service.history.available
            service.history.available = True
            context_token = service._decision_context.set(row['context'])
            path = None
            path_token = None
            try:
                # Rebuildable working file, never a unique state source.
                with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', suffix='.json', delete=False) as handle:
                    json.dump(row['policy_data'], handle, ensure_ascii=False)
                    path = Path(handle.name)
                path_token = service._decision_policy_path.set(path)
                # OPA is bounded by the existing timeout. The advisory lock
                # stays held, but there is NO open SQL transaction during HTTP.
                outcome = service._evaluate_memory(body, ids, pei_hash)
                new_records = service.history._by_session.get(key, [])[len(records):]
                payload = {'status': outcome.status, 'body': outcome.body, 'result': outcome.result}
                with conn.transaction():
                    conn.execute(f'UPDATE {self.db.table("runtime_decisions")} '
                                 'SET pd_outcome=%s,history_records=%s,updated_at=clock_timestamp() '
                                 'WHERE evaluation_id=%s AND pd_outcome IS NULL',
                                 (self.db.json(payload), self.db.json(new_records), ids['evaluation_id']))
                return outcome
            finally:
                service._decision_context.reset(context_token)
                if path_token is not None:
                    service._decision_policy_path.reset(path_token)
                if path is not None:
                    path.unlink(missing_ok=True)
                service.history._by_session.clear()
                service.history.available = original_available
                service._evaluations.clear()
                service._results.clear()

    def result_for(self, session_id, call_id, *, identity=None):
        key = session_key(session_id, identity)
        with self.db.connection() as conn:
            row = conn.execute(f'SELECT d.pd_outcome FROM {self.db.table("runtime_decisions")} d '
                               f'JOIN {self.db.table("runtime_evaluations")} e USING (evaluation_id) '
                               'WHERE d.session_key=%s AND e.call_id=%s AND d.pd_outcome IS NOT NULL',
                               (key, call_id)).fetchone()
            return copy.deepcopy(row[0]['result']) if row else None


class PostgresControlCoordinator(ControlCoordinator):
    def __init__(self, db, original):
        super().__init__(original.source, enforced=original.enforced,
                         enforcement_path=original.enforcement_path,
                         decision_timeout=original.decision_timeout)
        self.db = db
        self._local = threading.RLock()
        service = getattr(self.source, 'service', None)
        if service is not None:
            service.persistence = DecisionPersistence(db)

    def get(self, evaluation_id):
        """Read a saved control without invoking PD/EN or a process-local cache."""
        from .postgres_store import record_load
        with self.db.connection() as conn:
            row = self.db.row('runtime_decisions', evaluation_id, conn=conn)
            if row is None or row['control_payload'] is None:
                return None
            evaluation = self.db.row('runtime_evaluations', evaluation_id, conn=conn)
            if evaluation is None:
                raise SnapshotError('Saved control has no evaluation')
            record = record_load(evaluation['payload'])
            if row['session_key'] != owner_key(record):
                raise SnapshotError('Saved control owner mismatch')
            control = ControlRecord(record)
            for name, value in row['control_payload'].items():
                if name not in ControlRecord.__slots__:
                    raise SnapshotError('Unsupported saved control field')
                setattr(control, name, copy.deepcopy(value))
            return control

    def read(self, store, evaluation_id):
        # 2026-11-22 (perf): a PENDING poll reads only the status column. The
        # record payload holds the whole SuppliedCatalogue while
        # PROFILE_READY/EVALUATING; decoding it every 0.25 s competed with the
        # evaluation itself. status and payload are always written together.
        head = self.db.row('runtime_evaluations', evaluation_id, columns=('status',))
        if head is None:
            raise UnknownEvaluation(evaluation_id)
        if head['status'] not in ('FAILED', 'PEI_READY', 'RESULT_RECORDED'):
            return ControlRecord(SimpleNamespace(evaluation_id=evaluation_id, request_id=None,
                                                 session_id=None, call_id=None)).view()
        record = store.get(evaluation_id)
        if record.status not in ('FAILED', 'PEI_READY', 'RESULT_RECORDED'):
            # P1 owns the session lock while fetching the Catalogue. A status
            # poll must not queue behind that HTTP work: the Adapter's socket
            # timeout is shorter than its overall polling deadline. No Decision
            # is possible yet, so return the same PENDING envelope immediately.
            return ControlRecord(record).view()
        key = owner_key(record)
        with self.db.session_lock(key) as conn, self._local:
            row = self.db.row('runtime_decisions', evaluation_id, conn=conn)
            if row and row['control_payload'] is not None:
                saved = row['control_payload']
                control = ControlRecord(record)
                for name, value in saved.items():
                    setattr(control, name, copy.deepcopy(value))
                return control.view()
            try:
                self._records.pop(evaluation_id, None)
                result = super().read(store, evaluation_id)
                control = self._records[evaluation_id]
                if control.status != CONTROL_PENDING:
                    payload = {name: getattr(control, name) for name in ControlRecord.__slots__}
                    with conn.transaction():
                        # Also persist failures raised before PD was reached.
                        conn.execute(f'INSERT INTO {self.db.table("runtime_decisions")} '
                                     '(evaluation_id,session_key,pei_hash,context,policy_data,build_id,control_payload) '
                                     'VALUES (%s,%s,%s,%s,%s,%s,%s) '
                                     'ON CONFLICT (evaluation_id) DO UPDATE SET '
                                     'control_payload=EXCLUDED.control_payload,updated_at=clock_timestamp()',
                                     (evaluation_id, key, record.body_hash, self.db.json({}), self.db.json({}),
                                      self.db.build_id, self.db.json(payload)))
                # Return only AFTER the final response commit succeeds.
                return result
            finally:
                self._records.pop(evaluation_id, None)
                self._locks.pop(evaluation_id, None)
