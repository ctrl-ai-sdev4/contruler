"""Durable receipt/idempotency store implementing EvaluationStore's contract."""
from dataclasses import fields, replace
from datetime import datetime, timezone
import uuid

from .owner_identity import FIELDS, session_key, validate_identity
from .gc_pause import gc_paused
from .state_codec import encode, decode, VERSION, SnapshotError
from .store import (EvaluationStore, EvaluationRecord, IdempotencyConflict, StoreFull,
                    UnknownEvaluation, IllegalTransition, LEGAL_TRANSITIONS, canonical_body_hash, canonical_body)


def record_dump(record):
    # A PROFILE_READY/EVALUATING record holds the whole SuppliedCatalogue: see gc_pause.
    with gc_paused():
        return encode({f.name: getattr(record, f.name) for f in fields(record)})


def record_load(payload):
    with gc_paused():
        return EvaluationRecord(**decode(payload))


def owner_key(record):
    return session_key(record.session_id, record.request.get('context', {}).get('identity'))


class PostgresEvaluationStore(EvaluationStore):
    def __init__(self, db, *, metadata_wait_seconds=15.0, metadata_retry_seconds=1.0,
                 metadata_max_attempts=16, **kwargs):
        super().__init__(**kwargs)
        self.db = db
        import math
        if (not math.isfinite(metadata_wait_seconds) or not 0.1 <= metadata_wait_seconds <= 20
                or not math.isfinite(metadata_retry_seconds) or not 0.1 <= metadata_retry_seconds <= 5
                or type(metadata_max_attempts) is not int or not 1 <= metadata_max_attempts <= 100):
            raise ValueError('Invalid Runtime Metadata wait settings')
        self.metadata_wait_seconds = float(metadata_wait_seconds)
        self.metadata_retry_seconds = float(metadata_retry_seconds)
        self.metadata_max_attempts = metadata_max_attempts

    def receive(self, request):
        try:
            identity = validate_identity(request.get('context', {}).get('identity'))
        except ValueError:
            raise IdempotencyConflict('PostgreSQL Runtime requires validated owner identity') from None
        key = session_key(request['session_id'], identity)
        fingerprint = canonical_body_hash(request)
        with self.db.atomic(key) as conn:
            # A short global admission lock bounds total stored receipts, not work.
            conn.execute('SELECT pg_advisory_xact_lock(19338712,1)')
            row = conn.execute(f'SELECT payload,body_hash FROM {self.db.table("runtime_evaluations")} '
                               'WHERE session_key=%s AND call_id=%s', (key, request['call_id'])).fetchone()
            if row:
                if row[1] != fingerprint:
                    raise IdempotencyConflict('The same session/call has a different request body')
                return record_load(row[0]), False
            count, used = conn.execute(f'SELECT count(*),coalesce(sum(request_bytes),0) '
                                       f'FROM {self.db.table("runtime_evaluations")}').fetchone()
            request_bytes = len(canonical_body(request))
            if count >= self.max_evaluations or used + request_bytes > self.max_request_bytes:
                raise StoreFull('Runtime receipt capacity reached; no record is evicted')
            # Existence only: never transfer the session snapshot payload here.
            session = self.db.row('runtime_sessions', key, key_column='session_key', conn=conn,
                                  columns=('session_key',))
            missing_continuation = (session is None and request.get('context', {}).get('continuity', {}).get('session_start') is not True)
            lifecycle = 'CLOSED' if missing_continuation else 'INITIALIZING'
            conn.execute(f'INSERT INTO {self.db.table("runtime_sessions")} '
                         '(session_key,company_id,user_id,device_id,session_id,generation,lifecycle,snapshot_version,closed_at) '
                         'VALUES (%s,%s,%s,%s,%s,%s,%s,%s,CASE WHEN %s THEN clock_timestamp() ELSE NULL END) '
                         'ON CONFLICT (session_key) DO NOTHING',
                         (key, *(identity[k] for k in FIELDS), request['session_id'], uuid.uuid4().hex,
                          lifecycle, VERSION, missing_continuation))
            tool = request['tool']
            record = EvaluationRecord(
                evaluation_id='eval-' + str(uuid.uuid4()), request_id=request['request_id'],
                session_id=request['session_id'], call_id=request['call_id'], tool_origin=tool['origin'],
                tool_name=tool['tool_name'], mcp_server_id=tool.get('mcp_server_id'), status='RECEIVED',
                body_hash=fingerprint, received_at=datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'),
                request=request)
            if missing_continuation:
                # Keep a refusal receipt + closed tombstone; never initialize an
                # unknown continuation as a new S(0), nor rebind its old epoch.
                record = replace(record, status='FAILED',
                                 failure={'code': 'SESSION_STATE_MISSING', 'retryable': False})
            conn.execute(f'INSERT INTO {self.db.table("runtime_evaluations")} '
                         '(evaluation_id,session_key,call_id,body_hash,request_bytes,status,payload,supply_deadline_at) '
                         "VALUES (%s,%s,%s,%s,%s,%s,%s,clock_timestamp() + %s * interval '1 second')",
                         (record.evaluation_id, key, record.call_id, fingerprint, request_bytes, record.status,
                          self.db.json(record_dump(record)), self.metadata_wait_seconds))
            return record, True

    def get(self, evaluation_id):
        # Inside a session-lock scope, a record of THAT session already read or
        # written by this scope is returned as is (RuntimeDB.record_cache).
        records, key = self.db.record_cache()
        if records is not None:
            cached = records.get(evaluation_id)
            if cached is not None:
                return cached
        row = self.db.row('runtime_evaluations', evaluation_id)
        if row is None:
            raise UnknownEvaluation(evaluation_id)
        record = record_load(row['payload'])
        if records is not None and owner_key(record) == key:
            records[evaluation_id] = record
        return record

    def _owner_key_of(self, evaluation_id):
        """The owner (session lock) key of an evaluation, read from its
        `session_key` column (written by receive() from the same validated
        identity as owner_key(record)). Avoids loading and decoding the record
        payload -- which carries the whole SuppliedCatalogue while
        PROFILE_READY/EVALUATING -- only to learn which lock to take."""
        row = self.db.row('runtime_evaluations', evaluation_id, columns=('session_key',))
        if row is None:
            raise UnknownEvaluation(evaluation_id)
        return row['session_key']

    def _locked_get(self, evaluation_id, key):
        record = self.get(evaluation_id)
        if owner_key(record) != key:
            raise SnapshotError('Evaluation owner key differs from its record')
        return record

    def _transition(self, evaluation_id, new_status, **changes):
        key = self._owner_key_of(evaluation_id)
        with self.db.atomic(key) as conn:
            record = self._locked_get(evaluation_id, key)
            if new_status not in LEGAL_TRANSITIONS[record.status]:
                raise IllegalTransition(f'{record.status} -> {new_status}')
            updated = replace(record, status=new_status, **changes)
            self.write(updated, conn)
            return updated

    def write(self, record, conn):
        records, key = self.db.record_cache()
        if records is not None:
            # Popped first: if the UPDATE fails, nothing stale stays behind.
            previous = records.pop(record.evaluation_id, None)
        conn.execute(f'UPDATE {self.db.table("runtime_evaluations")} '
                     'SET status=%s,payload=%s,updated_at=clock_timestamp() WHERE evaluation_id=%s',
                     (record.status, self.db.json(record_dump(record)), record.evaluation_id))
        # Kept only when the new version was derived from the cached one and
        # holds no catalogue object of its own: a record that receives the
        # supplier's (process-wide, shared) catalogue is read back from the
        # database, so evaluation keeps working on its own decoded copy as
        # before.
        if (records is not None and previous is not None and owner_key(record) == key
                and (record.catalogue is None or record.catalogue is previous.catalogue)):
            records[record.evaluation_id] = record

    def load_active_pin(self, evaluation_id):
        row = self.db.row('runtime_evaluations', evaluation_id)
        if row is None:
            raise UnknownEvaluation(evaluation_id)
        return row['active_pin']

    def save_active_pin(self, evaluation_id, active):
        record = self.get(evaluation_id)
        with self.db.atomic(owner_key(record)) as conn:
            conn.execute(f'UPDATE {self.db.table("runtime_evaluations")} SET active_pin=%s '
                         'WHERE evaluation_id=%s AND active_pin IS NULL',
                         (self.db.json(active), evaluation_id))
            return self.load_active_pin(evaluation_id)

    def expire_metadata_wait(self, evaluation_id):
        record = self.get(evaluation_id)
        with self.db.atomic(owner_key(record)) as conn:
            # Older in-flight Migration-001 rows get one persisted, bounded window.
            conn.execute(f'UPDATE {self.db.table("runtime_evaluations")} '
                         "SET supply_deadline_at=clock_timestamp()+%s * interval '1 second' "
                         'WHERE evaluation_id=%s AND supply_deadline_at IS NULL',
                         (self.metadata_wait_seconds, evaluation_id))
            row = self.db.row('runtime_evaluations', evaluation_id, conn=conn)
            expired = conn.execute(f'SELECT supply_deadline_at<=clock_timestamp() OR supply_wait_attempts>=%s '
                                   f'FROM {self.db.table("runtime_evaluations")} WHERE evaluation_id=%s',
                                   (self.metadata_max_attempts, evaluation_id)).fetchone()[0]
            if row['active_pin'] is None and expired:
                self.fail_evaluation(evaluation_id, 'METADATA_WAIT_TIMEOUT', retryable=True)
                return True
            return False

    def defer_metadata(self, evaluation_id):
        record = self.get(evaluation_id)
        with self.db.atomic(owner_key(record)) as conn:
            conn.execute(f'UPDATE {self.db.table("runtime_evaluations")} '
                         "SET supply_wait_attempts=supply_wait_attempts+1, "
                         "supply_next_attempt_at=clock_timestamp()+%s * interval '1 second', "
                         'updated_at=clock_timestamp() WHERE evaluation_id=%s AND status=%s',
                         (self.metadata_retry_seconds, evaluation_id, 'RESOLVING_PROFILE'))
            self.expire_metadata_wait(evaluation_id)

    def accepting_new(self):
        from .postgres_db import StateUnavailable
        try:
            with self.db.connection() as conn:
                count, used = conn.execute(f'SELECT count(*),coalesce(sum(request_bytes),0) '
                                           f'FROM {self.db.table("runtime_evaluations")}').fetchone()
                return count < self.max_evaluations and used < self.max_request_bytes
        except StateUnavailable:
            return False

    def __len__(self):
        with self.db.connection() as conn:
            return conn.execute(f'SELECT count(*) FROM {self.db.table("runtime_evaluations")}').fetchone()[0]
