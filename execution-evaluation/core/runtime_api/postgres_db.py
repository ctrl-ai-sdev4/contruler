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


class StateUnavailable(RuntimeError):
    def __init__(self):
        super().__init__('Runtime PostgreSQL state store is unavailable')


@dataclass(frozen=True)
class DBSettings:
    parameters: dict = field(repr=False)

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
        return cls(params)

    def connect(self):
        import psycopg
        try:
            return psycopg.connect(**self.parameters, autocommit=True)
        except psycopg.Error:
            raise StateUnavailable() from None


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
            yield current[0]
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
            yield current[0]
            return
        lock_id = int.from_bytes(hashlib.sha256(('ctrlai-runtime:' + key).encode()).digest()[:8],
                                 'big', signed=True)
        try:
            with self.settings.connect() as conn:
                conn.execute('SELECT pg_advisory_lock(%s)', (lock_id,))
                token = self._active.set((conn, key))
                try:
                    yield conn
                finally:
                    self._active.reset(token)
                    # Closing the dedicated connection releases the advisory lock,
                    # including exception/rollback paths. Never return it to a pool.
        except psycopg.Error:
            raise StateUnavailable() from None

    @contextmanager
    def atomic(self, key=None):
        scope = self.session_lock(key) if key is not None else self.connection()
        with scope as conn:
            with conn.transaction():
                yield conn

    def row(self, table, key, *, key_column='evaluation_id', conn=None):
        from psycopg.rows import dict_row
        if key_column not in ('evaluation_id', 'session_key'):
            raise ValueError('Invalid Runtime key')
        if conn is None:
            with self.connection() as connection:
                return self.row(table, key, key_column=key_column, conn=connection)
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(f'SELECT * FROM {self.table(table)} WHERE {key_column}=%s', (key,))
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
