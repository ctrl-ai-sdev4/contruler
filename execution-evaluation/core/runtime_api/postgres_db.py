"""PostgreSQL Runtime repository. Explicit activation, redacted diagnostics.

Session advisory locks are connection-owned: a dead process/connection loses
ownership automatically. A worker can commit only on the connection holding
that lock. No expiring in-memory lock or independent 'fencing check' race.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
import re
import threading

from .gc_pause import gc_paused


class StateUnavailable(RuntimeError):
    def __init__(self):
        super().__init__('Runtime PostgreSQL state store is unavailable')


#: Compression of the large jsonb values (session snapshots, evaluation records)
#: this Runtime writes (2026-11-23, perf). PostgreSQL TOAST compression is a
#: per-value storage detail: every value stays readable whichever method wrote
#: it, the stored JSON is identical, and nothing in the schema changes. lz4
#: halves the stored size of a session snapshot and its write time against the
#: server default pglz (measured: EV_OPT PERFORMANCE_BREAKDOWN.md). "server"
#: keeps the server's own default (the previous behaviour).
ENV_TOAST_COMPRESSION = 'ARSF_DB_TOAST_COMPRESSION'
TOAST_COMPRESSION_CHOICES = ('lz4', 'pglz', 'server')
_TOAST_SUPPORT = {}
_TOAST_LOCK = threading.Lock()


@dataclass(frozen=True)
class DBSettings:
    parameters: dict = field(repr=False)
    toast_compression: str = 'server'

    @classmethod
    def from_environment(cls, environ=None):
        env = os.environ if environ is None else environ
        values = {}
        path = env.get('ARSF_DB_ENV_FILE')
        if path:
            from dotenv import dotenv_values
            if not Path(path).is_file():
                raise ValueError('ARSF_DB_ENV_FILE not found')
            values = dict(dotenv_values(path, encoding='utf-8-sig', interpolate=False))
        merged = {**values, **env}
        if merged.get('ARSF_DATABASE_URL'):
            from psycopg.conninfo import conninfo_to_dict
            try:
                params = conninfo_to_dict(merged['ARSF_DATABASE_URL'])
            except Exception:
                raise ValueError('Invalid ARSF_DATABASE_URL') from None
        else:
            names = {'host': 'HOST', 'port': 'PORT', 'dbname': 'NAME', 'user': 'USER',
                     'password': 'PASSWORD', 'sslmode': 'SSLMODE', 'sslrootcert': 'SSLROOTCERT'}
            params = {k: merged.get('ARSF_DB_' + v) or merged.get('CAPABILITY_DB_' + v)
                      for k, v in names.items()}
            params = {k: v for k, v in params.items() if v}
        if any(not params.get(k) for k in ('host', 'dbname', 'user', 'password')):
            raise ValueError('Missing Runtime DB host/name/user/password configuration')
        params.setdefault('port', '5432')
        params.setdefault('sslmode', 'require')
        if params['sslmode'] not in ('require', 'verify-ca', 'verify-full'):
            raise ValueError('Runtime DB requires encrypted TLS')
        params.update(connect_timeout=10, application_name='ctrlai-runtime',
                      options='-c statement_timeout=15000 -c lock_timeout=5000 -c timezone=UTC')
        toast = (merged.get(ENV_TOAST_COMPRESSION) or 'lz4').strip().lower()
        if toast not in TOAST_COMPRESSION_CHOICES:
            raise ValueError(f'{ENV_TOAST_COMPRESSION} must be one of: ' + ', '.join(TOAST_COMPRESSION_CHOICES))
        return cls(params, toast_compression=toast)

    def connect(self):
        import psycopg
        try:
            if self.toast_compression == 'server':
                return psycopg.connect(**self.parameters, autocommit=True)
            supported = _TOAST_SUPPORT.get(self._server_id())
            if supported:
                params = dict(self.parameters)
                params['options'] = params['options'] + ' -c default_toast_compression=' + self.toast_compression
                return psycopg.connect(**params, autocommit=True)
            conn = psycopg.connect(**self.parameters, autocommit=True)
            try:
                if supported is None:
                    supported = self._probe_toast(conn)
                if supported:
                    conn.execute('SELECT set_config(%s, %s, false)',
                                 ('default_toast_compression', self.toast_compression))
            except BaseException:
                # Never hand out, nor leak, a connection whose setup failed
                # (2026-11-23 release review). Nothing is cached on failure:
                # the next connection probes again.
                conn.close()
                raise
            return conn
        except psycopg.Error:
            raise StateUnavailable() from None

    def _server_id(self):
        p = self.parameters
        return (p.get('host'), str(p.get('port')), p.get('dbname'), self.toast_compression)

    def _probe_toast(self, conn):
        """Once per server/database (2026-11-23, perf): may this session choose
        the TOAST compression of the jsonb values it writes? Needs PostgreSQL 14+
        (default_toast_compression) and, for lz4, a server built with lz4. If
        not, nothing is set and the server default applies -- same as before."""
        row = conn.execute("SELECT current_setting('server_version_num')::int >= 140000 AND "
                           "%s = ANY(coalesce((SELECT enumvals FROM pg_settings "
                           "WHERE name = 'default_toast_compression'), '{}'::text[]))",
                           (self.toast_compression,)).fetchone()
        supported = bool(row and row[0])
        with _TOAST_LOCK:
            _TOAST_SUPPORT[self._server_id()] = supported
        if not supported:
            import logging
            logging.getLogger('arsf.runtime_api').info(
                'Runtime DB: %s TOAST compression not available on this server; server default kept',
                self.toast_compression)
        return supported


def code_build_id():
    root = Path(__file__).resolve().parents[3]
    paths = list((root / 'execution-evaluation' / 'core').rglob('*.py'))
    paths += list((root / 'policy-decision').glob('*.py'))
    for directory in ('adapter', 'audit', 'resolver', 'policy'):
        paths += list((root / 'policy-decision' / directory).rglob('*.py'))
        paths += list((root / 'policy-decision' / directory).rglob('*.rego'))
    paths += [root / 'enforcement' / 'ctrlai_enforcement.py']
    digest = hashlib.sha256()
    for path in sorted(set(paths)):
        digest.update(str(path.relative_to(root)).replace('\\', '/').encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


class RuntimeDB:
    MIGRATIONS = ((1, '001_runtime_state.sql'), (2, '002_session_lifecycle.sql'))
    TABLES = {'schema_migrations', 'runtime_sessions', 'runtime_evaluations',
              'runtime_call_history', 'runtime_decisions'}

    def __init__(self, settings, *, schema='ctrlai_runtime'):
        if not re.fullmatch(r'ctrlai_runtime(?:_test_[a-f0-9]+)?', schema):
            raise ValueError('Invalid Runtime schema')
        self.settings, self.schema = settings, schema
        self.build_id = code_build_id()
        self._active = ContextVar('runtime_db_connection_' + str(id(self)), default=None)
        # Evaluation records read or written inside the current session-lock
        # scope (see record_cache). None outside a session lock.
        self._records = ContextVar('runtime_db_records_' + str(id(self)), default=None)

    def table(self, name):
        if name not in self.TABLES:
            raise ValueError('Invalid Runtime table')
        return self.schema + '.' + name

    @staticmethod
    def json(value):
        from psycopg.types.json import Jsonb
        return Jsonb(value)

    @contextmanager
    def connection(self):
        import psycopg
        current = self._active.get()
        if current:
            # Re-entered inside a session-lock scope (2026-11-23): a TRANSIENT
            # DB failure (psycopg.OperationalError: lock_timeout,
            # statement_timeout, lost connection, deadlock/serialization,
            # server shutdown or resource limits) is a storage failure
            # (StateUnavailable) that leaves the work pending for the next
            # job scan. Before, the raw error escaped and the supply hand-off
            # read e.g. a lock_timeout on the session-capacity lock as an
            # evaluation failure (EVALUATION_ERROR, not retryable). Permanent
            # errors (data, integrity, programming) still escape unchanged, as
            # before: re-running the same work would fail the same way forever
            # (2026-11-23 release review).
            try:
                yield current[0]
            except psycopg.OperationalError:
                raise StateUnavailable() from None
            return
        try:
            with self.settings.connect() as conn:
                yield conn
        except psycopg.Error:
            raise StateUnavailable() from None

    @contextmanager
    def session_lock(self, key):
        import psycopg
        current = self._active.get()
        if current:
            if current[1] != key:
                raise RuntimeError('Cross-session transaction is not allowed')
            try:                       # see connection(): transient failures only
                yield current[0]
            except psycopg.OperationalError:
                raise StateUnavailable() from None
            return
        lock_id = int.from_bytes(hashlib.sha256(('ctrlai-runtime:' + key).encode()).digest()[:8],
                                 'big', signed=True)
        try:
            with self.settings.connect() as conn:
                conn.execute('SELECT pg_advisory_lock(%s)', (lock_id,))
                token = self._active.set((conn, key))
                records = self._records.set({})
                try:
                    yield conn
                finally:
                    self._records.reset(records)
                    self._active.reset(token)
                    # Closing the dedicated connection releases the advisory lock,
                    # including exception/rollback paths. Never return it to a pool.
        except psycopg.Error:
            raise StateUnavailable() from None

    @contextmanager
    def atomic(self, key=None):
        scope = self.session_lock(key) if key is not None else self.connection()
        with scope as conn:
            try:
                with conn.transaction():
                    yield conn
            except BaseException:
                # Rolled back (or savepoint released by an error): what this
                # scope cached may now be ahead of the database. Forget it.
                records = self._records.get()
                if records:
                    records.clear()
                raise

    def record_cache(self):
        """(records, key) inside a session-lock scope, else (None, None).

        2026-11-23 (perf): an evaluation record can only change under its
        session's lock (receive, every status transition, the active pin and
        the Metadata wait all take it), so while this thread holds that lock
        a record it has read or written cannot change underneath it. The
        PostgreSQL store uses this to avoid re-reading and re-decoding the
        same multi-MB PROFILE_READY record several times in one PRE. The
        cache lives exactly as long as the lock and is cleared on rollback."""
        current = self._active.get()
        records = self._records.get()
        if current is None or records is None:
            return None, None
        return records, current[1]

    def row(self, table, key, *, key_column='evaluation_id', conn=None, columns=None):
        """One row by key. `columns` (2026-11-22, perf): a fixed tuple of plain
        column names for metadata-only lookups, so the multi-MB `payload` of
        runtime_sessions/runtime_evaluations is not transferred and decoded
        just to read a lifecycle, epoch or status. None keeps `SELECT *`."""
        from psycopg.rows import dict_row
        if key_column not in ('evaluation_id', 'session_key'):
            raise ValueError('Invalid Runtime key')
        if columns is None:
            selected = '*'
        else:
            if (not isinstance(columns, tuple) or not columns
                    or not all(isinstance(c, str) and c.isascii() and c.isidentifier()
                               and c == c.lower() for c in columns)):
                raise ValueError('Invalid Runtime column list')
            selected = ','.join(columns)
        if conn is None:
            with self.connection() as connection:
                return self.row(table, key, key_column=key_column, conn=connection, columns=columns)
        # Parsing a multi-MB jsonb payload builds many containers: see gc_pause.
        with conn.cursor(row_factory=dict_row) as cursor, gc_paused():
            cursor.execute(f'SELECT {selected} FROM {self.table(table)} WHERE {key_column}=%s', (key,))
            return cursor.fetchone()

    def check(self):
        with self.connection() as conn:
            versions = {row[0] for row in conn.execute(f'SELECT version FROM {self.table("schema_migrations")}')}
            if not {v for v, _ in self.MIGRATIONS}.issubset(versions):
                raise ValueError('Runtime migrations 001 and 002 must be applied first')
            if os.environ.get('ARSF_POLICY_BACKEND','file')=='postgres':
                policy_schema=self.schema.replace('ctrlai_runtime','policy',1)
                for name in ('enterprise_versions','policy_applies'):
                    if conn.execute('SELECT to_regclass(%s)',(policy_schema+'.'+name,)).fetchone()[0] is None:
                        raise ValueError('Console migration 001 must be applied for PostgreSQL policies')

    def migrate(self, *, target=None):
        directory = Path(__file__).resolve().parents[2] / 'migrations'
        if target is not None and target not in {v for v, _ in self.MIGRATIONS}:
            raise ValueError('Unknown Runtime migration target')
        changed = False
        with self.atomic('schema-migration:' + self.schema) as conn:
            conn.execute(f'CREATE SCHEMA IF NOT EXISTS {self.schema}')
            conn.execute(f'CREATE TABLE IF NOT EXISTS {self.table("schema_migrations")} '
                         '(version integer PRIMARY KEY, checksum text NOT NULL, '
                         'applied_at timestamptz NOT NULL DEFAULT clock_timestamp())')
            for version, filename in self.MIGRATIONS:
                if target is not None and version > target:
                    break
                original = (directory / filename).read_text(encoding='utf-8-sig')
                checksum = hashlib.sha256(original.encode()).hexdigest()
                row = conn.execute(f'SELECT checksum FROM {self.table("schema_migrations")} WHERE version=%s', (version,)).fetchone()
                if row:
                    if row[0] != checksum:
                        raise ValueError('Runtime migration checksum mismatch')
                    continue
                conn.execute(original.replace('ctrlai_runtime', self.schema))
                conn.execute(f'INSERT INTO {self.table("schema_migrations")} (version,checksum) VALUES (%s,%s)', (version, checksum))
                changed = True
        return changed
