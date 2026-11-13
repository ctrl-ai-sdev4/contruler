"""Load/compute/commit one session atomically; no authoritative process cache."""
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import threading

from .engine import (EvaluationEngine, _SessionState, ResultRejected, SessionRegistry,
                     _SessionCapacity, _ContinuityRefused)
from .session_lifecycle import SessionStateError, validate_initializing
from .owner_identity import session_key
from .postgres_store import owner_key
from .state_codec import dump_evaluator, load_evaluator, encode, decode, SnapshotError, VERSION
from .store import canonical_body


class DBSessionRegistry(SessionRegistry):
    state = 'POSTGRESQL'
    enabled = True

    def __init__(self):
        # No local append file; durable session rows replace it.
        pass

    def known(self, key):
        return False

    def register(self, key, epoch):
        pass


class PostgresEvaluationEngine(EvaluationEngine):
    @property
    def state_epoch(self):
        return self._epoch.get()

    @state_epoch.setter
    def state_epoch(self, value):
        if not hasattr(self, '_epoch'):
            self._epoch = ContextVar('runtime_generation_' + str(id(self)), default=value)
        else:
            self._epoch.set(value)

    @property
    def _sessions(self):
        return self._working.get()

    @_sessions.setter
    def _sessions(self, value):
        if not hasattr(self, '_working'):
            self._working = ContextVar('runtime_working_' + str(id(self)), default={})
        self._working.set(value)

    def __init__(self, db, **kwargs):
        kwargs['session_registry'] = DBSessionRegistry()
        if kwargs.get('content_evidence'):
            raise ValueError('PostgreSQL Runtime currently requires ARSF_CONTENT_EVIDENCE=off')
        super().__init__(**kwargs)
        self.db = db

    def _continuity_check(self, key, continuity):
        row = self.db.row('runtime_sessions', key, key_column='session_key')
        if row and row['lifecycle'] == 'INITIALIZING':
            # Reservation epoch was issued at receipt time, before S(0) existed.
            # Only this pristine, explicitly INITIALIZING row may begin later.
            if continuity.get('session_start') is True or continuity.get('state_epoch') == row['generation']:
                return None
            raise _ContinuityRefused('SESSION_CONTINUITY_LOST')
        return super()._continuity_check(key, continuity)

    def epoch_for(self, record):
        row = self.db.row('runtime_sessions', owner_key(record), key_column='session_key')
        if row is None:
            raise SnapshotError('Missing durable session')
        return row['generation']

    @contextmanager
    def operation(self, key, *, save=False):
        with self.db.atomic(key) as conn:
            row = self.db.row('runtime_sessions', key, key_column='session_key', conn=conn)
            working = {}
            if row is None:
                raise SessionStateError('SESSION_STATE_MISSING')
            if row['lifecycle'] == 'CLOSED':
                raise SessionStateError('SESSION_CLOSED')
            if row['lifecycle'] == 'INITIALIZING':
                validate_initializing(self.db, row, conn)
            elif row['lifecycle'] != 'ACTIVE':
                raise SessionStateError('SESSION_STATE_INCONSISTENT')
            elif row['payload'] is None:
                raise SessionStateError('SESSION_STATE_MISSING')
            if row['snapshot_version'] != VERSION:
                raise SnapshotError('Unsupported persisted session snapshot version')
            if row and row['payload'] is not None:
                payload = row['payload']
                expected = {'build_id', 'cbase_configured', 'evaluator', 'server', 'catalogue_key',
                            'claimed_source', 'pending_call', 'pending_evaluation', 'multi_source', 'pins'}
                if not isinstance(payload, dict) or set(payload) != expected:
                    raise SnapshotError('Incomplete durable session snapshot')
                if payload.get('build_id') != self.db.build_id:
                    raise SnapshotError('Runtime code version differs from the session snapshot')
                if payload.get('cbase_configured') != self.cbase_configured:
                    raise SnapshotError('Session authorization configuration differs')
                state = _SessionState(load_evaluator(payload['evaluator']),
                                      server=payload['server'], catalogue_key=decode(payload['catalogue_key']),
                                      claimed_source=payload['claimed_source'])
                if payload.get('multi_source') != self.multi_source:
                    raise SnapshotError('Session multi-source configuration differs')
                pins = decode(payload['pins'])
                if (not isinstance(pins, dict) or state.server not in pins
                        or pins[state.server] != state.catalogue_key
                        or set(pins) != set(state.evaluator.gateway.servers)):
                    raise SnapshotError('Session source pins are inconsistent')
                state.pins = pins
                state.pending_call = payload['pending_call']
                state.pending_evaluation = payload['pending_evaluation']
                working[key] = state
            token = self._working.set(working)
            epoch_token = self._epoch.set(row['generation'] if row else 'missing')
            try:
                yield conn
                state = working.get(key)
                if save and state is not None:
                    payload = {'build_id': self.db.build_id, 'cbase_configured': self.cbase_configured,
                               'evaluator': dump_evaluator(state.evaluator),
                               'multi_source': self.multi_source, 'pins': encode(state.pins),
                               'server': state.server, 'catalogue_key': encode(state.catalogue_key),
                               'claimed_source': state.claimed_source, 'pending_call': state.pending_call,
                               'pending_evaluation': state.pending_evaluation}
                    if payload == row['payload']:
                        return
                    result = conn.execute(f'UPDATE {self.db.table("runtime_sessions")} '
                                          "SET payload=%s,lifecycle='ACTIVE',initialized_at=coalesce(initialized_at,clock_timestamp()), "
                                          'state_version=state_version+1,updated_at=clock_timestamp() '
                                          'WHERE session_key=%s AND state_version=%s',
                                          (self.db.json(payload), key, row['state_version']))
                    if result.rowcount != 1:
                        raise SnapshotError('Concurrent session version change')
            finally:
                self._working.reset(token)
                self._epoch.reset(epoch_token)

    def continuity_problem(self, key, continuity):
        try:
            with self.operation(key):
                return super().continuity_problem(key, continuity)
        except SessionStateError as exc:
            return exc.code
        except SnapshotError:
            return 'STATE_SNAPSHOT_UNSUPPORTED'

    def close_session(self, key):
        with self.db.atomic(key) as conn:
            row = self.db.row('runtime_sessions', key, key_column='session_key', conn=conn)
            if row is None:
                raise SessionStateError('SESSION_STATE_MISSING')
            if (row['payload'] or {}).get('pending_call') is not None:
                raise ResultRejected(409, 'SESSION_BUSY', 'Pending call must be resolved before closing')
            conn.execute(f'UPDATE {self.db.table("runtime_sessions")} '
                         "SET lifecycle='CLOSED',closed_at=coalesce(closed_at,clock_timestamp()) "
                         'WHERE session_key=%s', (key,))

    def on_profile_ready(self, store, evaluation_id, tools=None):
        record = store.get(evaluation_id)
        with self.operation(owner_key(record), save=True):
            return super().on_profile_ready(store, evaluation_id, tools)

    def _get_or_create_session(self, session_id, *args, **kwargs):
        if session_id not in self._sessions:
            with self.db.connection() as conn:
                conn.execute('SELECT pg_advisory_xact_lock(19338712,2)')
                count = conn.execute(f'SELECT count(*) FROM {self.db.table("runtime_sessions")} '
                                     'WHERE payload IS NOT NULL').fetchone()[0]
                if count >= self.max_sessions:
                    raise _SessionCapacity()
        return super()._get_or_create_session(session_id, *args, **kwargs)

    def apply_result(self, store, evaluation_id, callback):
        record = store.get(evaluation_id)
        fingerprint = hashlib.sha256(canonical_body(callback)).hexdigest()
        # Replay receipts remain valid even if a snapshot is no longer restorable.
        if record.status == 'RESULT_RECORDED':
            if (callback['session_id'], callback['call_id']) != (record.session_id, record.call_id):
                raise ResultRejected(409, 'IDENTITY_MISMATCH', 'Result identity mismatch')
            if record.result_fingerprint != fingerprint:
                raise ResultRejected(409, 'STATE_CONFLICT', 'Different result already recorded')
            return dict(record.result_response)
        key = owner_key(record)
        with self.operation(key, save=True) as conn:
            # Parent rechecks status under session lock. Its mutation, ACK and
            # history insert share this transaction with the snapshot update.
            response = super().apply_result(store, evaluation_id, callback)
            state = self._sessions[key]
            call = state.evaluator.session.state.calls[-1]
            conn.execute(f'INSERT INTO {self.db.table("runtime_call_history")} '
                         '(evaluation_id,session_key,call_index,payload) VALUES (%s,%s,%s,%s) '
                         'ON CONFLICT (evaluation_id) DO NOTHING',
                         (evaluation_id, key, response['call_index'], self.db.json(encode(call))))
            return response

    def session_count(self):
        with self.db.connection() as conn:
            return conn.execute(f'SELECT count(*) FROM {self.db.table("runtime_sessions")} '
                                'WHERE payload IS NOT NULL').fetchone()[0]
