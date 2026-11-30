"""Load/compute/commit one session atomically; no authoritative process cache."""
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import threading

from .engine import (EvaluationEngine, _SessionState, ResultRejected, SessionRegistry,
                     _SessionCapacity, _ContinuityRefused,
                     SESSION_CONTINUITY_LOST, SESSION_CONTINUITY_REQUIRED)
from .session_lifecycle import SessionStateError, validate_initializing
from .owner_identity import session_key
from .postgres_store import owner_key
from .gc_pause import gc_paused
from .state_codec import dump_evaluator, load_evaluator, encode, decode, SnapshotError, VERSION
from .content_key import ContentKeyError, ContentKeyRing
from .store import canonical_body, UnknownEvaluation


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

    def __init__(self, db, *, content_keys=None, **kwargs):
        kwargs['session_registry'] = DBSessionRegistry()
        # 2026-11-30: content evidence on PostgreSQL needs a key every worker can
        # derive again (content_key.py). Without a key ring the engine is not
        # built: a worker with a private random key would restore sessions whose
        # digests it can never match, and report "nothing recurred".
        if kwargs.get('content_evidence'):
            if not isinstance(content_keys, ContentKeyRing):
                raise ValueError('PostgreSQL Runtime with ARSF_CONTENT_EVIDENCE=on requires a content key '
                                 '(ARSF_CONTENT_KEY_FILE or ARSF_CONTENT_KEY_SECRET)')
        else:
            content_keys = None
        super().__init__(**kwargs)
        self.db = db
        self.content_keys = content_keys

    # ---- content evidence (2026-11-30) -----------------------------------
    #
    # The session row stores a DESCRIPTOR under payload.content_evidence
    # (None when the session runs with the channel off) and never the key.
    # A session is run only when its descriptor and this server agree; every
    # other combination is a SnapshotError (STATE_SNAPSHOT_UNSUPPORTED), the
    # same answer a changed multi-source or authorization setting gets. There
    # is no path on which a session with stored digests is evaluated without
    # its key, and none on which it silently starts again empty.

    def _content_descriptor_problem(self, descriptor):
        """Why a stored descriptor cannot be served by this server, or None."""
        if descriptor is None:
            return ('Session content evidence configuration differs' if self.content_evidence else None)
        if not self.content_evidence:
            return 'Session content evidence configuration differs'
        if (not isinstance(descriptor, dict) or set(descriptor) != {'scheme', 'key_id', 'rule'}
                or not all(isinstance(v, str) and v for v in descriptor.values())):
            return 'Malformed session content evidence descriptor'
        if not self.content_keys.knows(descriptor['key_id']):
            return 'Session content key is not available on this server'
        return None

    def _attach_content_key(self, state, key, generation):
        """Hand the restored (or new) session's RuntimeState its derived key."""
        runtime_state = state.evaluator.session.state
        enabled = bool(runtime_state._content_enabled)
        if enabled != (state.content is not None) or enabled != bool(state.evaluator.gateway.content_evidence):
            raise SnapshotError('Session content evidence state is inconsistent')
        if not enabled:
            return
        from .content_key import rule_version
        if state.content['rule'] != rule_version(state.evaluator.config.taxonomy):
            raise SnapshotError('Session content evidence rule version differs')
        try:
            runtime_state.adopt_content_key(self.content_keys.session_key(state.content, key, generation))
        except (ContentKeyError, ValueError):
            raise SnapshotError('Session content key is not available on this server') from None

    def _continuity_check(self, key, continuity):
        row = self.db.row('runtime_sessions', key, key_column='session_key',
                          columns=('lifecycle', 'generation'))
        if row and row['lifecycle'] == 'INITIALIZING':
            # Reservation epoch was issued at receipt time, before S(0) existed.
            # Only this pristine, explicitly INITIALIZING row may begin later.
            if continuity.get('session_start') is True or continuity.get('state_epoch') == row['generation']:
                return None
            raise _ContinuityRefused('SESSION_CONTINUITY_LOST')
        return super()._continuity_check(key, continuity)

    def epoch_for(self, record):
        row = self.db.row('runtime_sessions', owner_key(record), key_column='session_key',
                          columns=('generation',))
        if row is None:
            raise SnapshotError('Missing durable session')
        return row['generation']

    @contextmanager
    def operation(self, key, *, save=False):
        # gc_paused (2026-11-22) from just after the session lock is taken to
        # just after the snapshot UPDATE; COMMIT and the lock release follow
        # the pause (the `with` exits in reverse order). The restored session,
        # the fetched row and the encoded snapshot (several MB of objects) are
        # all dropped INSIDE the pause (finally below, 2026-11-23): they are
        # freed by reference counting while the collector is off, so re-enabling
        # it does not make the next young-generation collection traverse them.
        # Before that, the collection right after the pause traversed the whole
        # restored session inside the session lock (0.25-0.36 s per operation).
        with self.db.atomic(key) as conn, gc_paused():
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
                expected = self._SNAPSHOT_KEYS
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
                problem = self._content_descriptor_problem(payload['content_evidence'])
                if problem:
                    raise SnapshotError(problem)
                state.content = payload['content_evidence']
                self._attach_content_key(state, key, row['generation'])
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
                    # The key leaves the state before the snapshot is taken: the
                    # codec refuses to write one, and this is the only place that
                    # may hold it. The working copy is dropped below either way.
                    state.evaluator.session.state.detach_content_key()
                    payload = {'build_id': self.db.build_id, 'cbase_configured': self.cbase_configured,
                               'content_evidence': state.content,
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
                # Release while the collector is still paused (see above).
                working.clear()
                row = state = payload = None  # noqa: F841

    # Snapshot fields operation() requires; see the checks there.
    _SNAPSHOT_KEYS = frozenset({'build_id', 'cbase_configured', 'evaluator', 'server', 'catalogue_key',
                                'claimed_source', 'pending_call', 'pending_evaluation', 'multi_source', 'pins',
                                'content_evidence'})

    def _session_probe(self, key, conn):
        """The session row WITHOUT its evaluator snapshot (2026-11-22, perf).

        Returns the lifecycle columns plus a small server-built JSON `probe`:
        the payload minus 'evaluator' (all other snapshot fields), the
        evaluator snapshot's version and per-object field names, and the
        gateway's server list (`payload || '{}'` detoasts the stored value
        once for all of these). Everything operation() validates before and
        after load_evaluator() is derivable from it except decoding each
        evaluator field value, which operation() still does authoritatively
        in on_profile_ready/apply_result."""
        from psycopg.rows import dict_row
        sub = lambda path: (f"(SELECT jsonb_agg(k) FROM jsonb_object_keys(CASE WHEN jsonb_typeof(p #> '{path}')"
                            f"='object' THEN p #> '{path}' ELSE '{{}}'::jsonb END) k)")
        sql = (f"SELECT session_key,lifecycle,generation,state_version,snapshot_version,initialized_at,"
               f"payload IS NULL AS payload_missing,"
               f"(SELECT CASE WHEN jsonb_typeof(p)<>'object' THEN jsonb_build_object('type',jsonb_typeof(p)) "
               f"ELSE jsonb_build_object('type','object','head',p - 'evaluator','has_evaluator',p ? 'evaluator',"
               f"'evaluator_type',jsonb_typeof(p -> 'evaluator'),'version',p #> '{{evaluator,version}}',"
               f"'parts',{sub('{evaluator}')},'evaluator_fields',{sub('{evaluator,evaluator}')},"
               f"'gateway_fields',{sub('{evaluator,gateway}')},'session_fields',{sub('{evaluator,session}')},"
               f"'servers',p #> '{{evaluator,gateway,servers}}') END "
               f"FROM (SELECT CASE WHEN jsonb_typeof(s.payload)='object' THEN s.payload || '{{}}'::jsonb "
               f"ELSE s.payload END AS p OFFSET 0) q WHERE p IS NOT NULL) AS probe "
               f"FROM {self.db.table('runtime_sessions')} s WHERE session_key=%s")
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(sql, (key,))
            return cursor.fetchone()

    def _check_probe(self, row, conn):
        """operation()'s checks on a _session_probe() row, in the same order
        and with the same exceptions. Returns True when operation() would
        hold a restored session (ACTIVE with a snapshot)."""
        from .state_codec import EVALUATOR_FIELDS, GATEWAY_FIELDS, SESSION_FIELDS
        if row is None:
            raise SessionStateError('SESSION_STATE_MISSING')
        checked = dict(row, payload=None if row['payload_missing'] else True)
        if row['lifecycle'] == 'CLOSED':
            raise SessionStateError('SESSION_CLOSED')
        if row['lifecycle'] == 'INITIALIZING':
            validate_initializing(self.db, checked, conn)
        elif row['lifecycle'] != 'ACTIVE':
            raise SessionStateError('SESSION_STATE_INCONSISTENT')
        elif row['payload_missing']:
            raise SessionStateError('SESSION_STATE_MISSING')
        if row['snapshot_version'] != VERSION:
            raise SnapshotError('Unsupported persisted session snapshot version')
        if row['payload_missing']:
            return False
        probe = row['probe'] or {}
        if probe.get('type') != 'object' or not probe.get('has_evaluator'):
            raise SnapshotError('Incomplete durable session snapshot')
        head = probe['head']
        if set(head) | {'evaluator'} != self._SNAPSHOT_KEYS:
            raise SnapshotError('Incomplete durable session snapshot')
        if head.get('build_id') != self.db.build_id:
            raise SnapshotError('Runtime code version differs from the session snapshot')
        if head.get('cbase_configured') != self.cbase_configured:
            raise SnapshotError('Session authorization configuration differs')
        # load_evaluator(): version and the exact field set of each object.
        if probe.get('evaluator_type') != 'object' or probe.get('version') != VERSION:
            raise SnapshotError('Unsupported state snapshot version')
        for part, names in (('evaluator_fields', EVALUATOR_FIELDS), ('gateway_fields', GATEWAY_FIELDS),
                            ('session_fields', SESSION_FIELDS)):
            if not {'evaluator', 'gateway', 'session'} <= set(probe.get('parts') or ()):
                raise SnapshotError('Incomplete state snapshot')
            if set(probe.get(part) or ()) != set(names):
                raise SnapshotError('Incomplete state snapshot')
        if head.get('multi_source') != self.multi_source:
            raise SnapshotError('Session multi-source configuration differs')
        problem = self._content_descriptor_problem(head['content_evidence'])
        if problem:
            raise SnapshotError(problem)
        pins = decode(head['pins'])
        servers = decode(probe['servers'])
        catalogue_key = decode(head['catalogue_key'])
        if (not isinstance(pins, dict) or head['server'] not in pins
                or pins[head['server']] != catalogue_key
                or set(pins) != set(servers)):
            raise SnapshotError('Session source pins are inconsistent')
        return True

    def continuity_problem(self, key, continuity):
        """Receipt-time / pre-supply check: the FAILED code the evaluation
        would get, or None. Read-only and advisory (engine.py: the binding
        decision is taken again, atomically, in on_profile_ready).

        2026-11-22 (perf): same row checks and same codes as the previous
        `with self.operation(key)` form, but without transferring and
        restoring the multi-MB evaluator snapshot. A snapshot whose field
        VALUES cannot be decoded is still refused with
        STATE_SNAPSHOT_UNSUPPORTED, by operation() in on_profile_ready.

        Lock: inside a Runtime job the caller already owns this session's
        advisory lock and the check runs on that connection, as before. At
        receipt time (app.receive) it reads committed state WITHOUT taking the
        session lock: that lock is held by the session's job for the whole
        supply + evaluation, and waiting for it made the PRE fail with
        STATE_STORE_UNAVAILABLE once lock_timeout (5 s) passed. Nothing is
        written here; on_profile_ready decides again under the lock."""
        try:
            with self.db.connection() as conn, conn.transaction():
                row = self._session_probe(key, conn)
                held = self._check_probe(row, conn)
        except SessionStateError as exc:
            return exc.code
        except SnapshotError:
            return 'STATE_SNAPSHOT_UNSUPPORTED'
        if row['lifecycle'] == 'INITIALIZING':
            # Same rule as _continuity_check() for the pristine reservation.
            if continuity.get('session_start') is True or continuity.get('state_epoch') == row['generation']:
                return None
            return SESSION_CONTINUITY_LOST
        # engine._continuity_check() with the held session restored and
        # state_epoch == this row's generation.
        if continuity.get('session_start') is True:
            return SESSION_CONTINUITY_REQUIRED if held else None
        if not held or continuity.get('state_epoch') != row['generation']:
            return SESSION_CONTINUITY_LOST
        return None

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

    def _owner_key_of(self, evaluation_id):
        """Owner key from runtime_evaluations.session_key (written by receive()
        from the same validated identity as owner_key(record)); the record
        payload, which holds the whole SuppliedCatalogue while PROFILE_READY,
        is not loaded just to choose the session. 2026-11-22 (perf)."""
        row = self.db.row('runtime_evaluations', evaluation_id, columns=('session_key',))
        if row is None:
            raise UnknownEvaluation(evaluation_id)
        return row['session_key']

    def on_profile_ready(self, store, evaluation_id, tools=None):
        with self.operation(self._owner_key_of(evaluation_id), save=True):
            return super().on_profile_ready(store, evaluation_id, tools)

    def _get_or_create_session(self, session_id, *args, **kwargs):
        if session_id not in self._sessions:
            with self.db.connection() as conn:
                conn.execute('SELECT pg_advisory_xact_lock(19338712,2)')
                count = conn.execute(f'SELECT count(*) FROM {self.db.table("runtime_sessions")} '
                                     'WHERE payload IS NOT NULL').fetchone()[0]
                if count >= self.max_sessions:
                    raise _SessionCapacity()
        state, created = super()._get_or_create_session(session_id, *args, **kwargs)
        if created and self.content_evidence:
            # A NEW session: nothing was digested under the random key its
            # RuntimeState drew, so it is replaced by the derivable one before
            # the first evaluation. `state_epoch` is this session row's generation.
            state.content = self.content_keys.descriptor(state.evaluator.config.taxonomy)
            self._attach_content_key(state, session_id, self.state_epoch)
        return state, created

    @staticmethod
    def _replay(record, callback, fingerprint):
        """The stored answer for a callback to an evaluation whose settlement
        is COMMITTED (RESULT_RECORDED): same identity checks, same codes and
        messages as before, and nothing is changed."""
        if (callback['session_id'], callback['call_id']) != (record.session_id, record.call_id):
            raise ResultRejected(409, 'IDENTITY_MISMATCH', 'Result identity mismatch')
        if record.result_fingerprint != fingerprint:
            raise ResultRejected(409, 'STATE_CONFLICT', 'Different result already recorded')
        return dict(record.result_response)

    def apply_result(self, store, evaluation_id, callback):
        record = store.get(evaluation_id)
        fingerprint = hashlib.sha256(canonical_body(callback)).hexdigest()
        # Replay receipts remain valid even if a snapshot is no longer restorable.
        if record.status == 'RESULT_RECORDED':
            return self._replay(record, callback, fingerprint)
        key = owner_key(record)
        # 2026-11-23 (perf, duplicate callbacks): take the session lock FIRST
        # and look at the evaluation's status before restoring the session.
        # A resend that waited for the lock while the first application was
        # being committed finds RESULT_RECORDED here -- committed, because the
        # settling transaction holds this same lock until its COMMIT -- and is
        # answered from the receipt exactly as the check above would have
        # answered it, without restoring/serializing the multi-MB session
        # snapshot inside the lock. Every other status goes on exactly as
        # before: operation() below re-enters this lock and transaction
        # (savepoint), and the parent rechecks everything under the lock.
        with self.db.atomic(key) as conn:
            status = self.db.row('runtime_evaluations', evaluation_id, conn=conn, columns=('status',))
            if status is not None and status['status'] == 'RESULT_RECORDED':
                return self._replay(store.get(evaluation_id), callback, fingerprint)
            with self.operation(key, save=True) as conn:
                # Parent rechecks status under session lock. Its mutation, ACK and
                # history insert share this transaction with the snapshot update.
                response = super().apply_result(store, evaluation_id, callback)
                call = self._sessions[key].evaluator.session.state.calls[-1]
                conn.execute(f'INSERT INTO {self.db.table("runtime_call_history")} '
                             '(evaluation_id,session_key,call_index,payload) VALUES (%s,%s,%s,%s) '
                             'ON CONFLICT (evaluation_id) DO NOTHING',
                             (evaluation_id, key, response['call_index'], self.db.json(encode(call))))
                return response

    def session_count(self):
        with self.db.connection() as conn:
            return conn.execute(f'SELECT count(*) FROM {self.db.table("runtime_sessions")} '
                                'WHERE payload IS NOT NULL').fetchone()[0]
