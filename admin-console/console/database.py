"""Explicit PostgreSQL selection. DB errors never fall back to demo records."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]


class DatabaseUnavailable(RuntimeError):
    def __init__(self):
        super().__init__('Console DB를 읽지 못했습니다. 연결 설정과 migration을 확인하세요.')


class QueryLimitExceeded(ValueError):
    pass


def enabled():
    mode = os.environ.get('CONSOLE_BACKEND', 'demo')
    if mode not in ('demo', 'postgres'):
        raise ValueError('CONSOLE_BACKEND must be demo or postgres')
    if mode == 'postgres' and not os.environ.get('CONSOLE_COMPANY_ID', '').strip():
        raise ValueError('CONSOLE_COMPANY_ID is required for PostgreSQL')
    return mode == 'postgres'


def company():
    value = os.environ.get('CONSOLE_COMPANY_ID', '').strip()
    if not value or len(value) > 200:
        raise ValueError('A server-configured company scope is required')
    return value


class Database:
    def __init__(self, settings=None, *, audit='audit', policy='policy', runtime='ctrlai_runtime'):
        for schema, base in ((audit,'audit'),(policy,'policy'),(runtime,'ctrlai_runtime')):
            if not re.fullmatch(base + r'(?:_test_[a-f0-9]+)?', schema):
                raise ValueError('Invalid DB schema')
        self.audit, self.policy, self.runtime = audit, policy, runtime
        core_path=str(ROOT/'execution-evaluation'/'core')
        if core_path not in sys.path:
            sys.path.insert(0,core_path)
        if settings is None:
            from runtime_api.postgres_db import DBSettings
            env = dict(os.environ)
            if env.get('CONSOLE_DB_ENV_FILE'):
                env['ARSF_DB_ENV_FILE'] = env['CONSOLE_DB_ENV_FILE']
            if env.get('CONSOLE_DATABASE_URL'):
                env['ARSF_DATABASE_URL'] = env['CONSOLE_DATABASE_URL']
            try:
                settings = DBSettings.from_environment(env)
            except ValueError:
                raise DatabaseUnavailable() from None
        self.settings = settings

    @contextmanager
    def connect(self):
        import psycopg
        from runtime_api.postgres_db import StateUnavailable
        try:
            with self.settings.connect() as conn:
                yield conn
        except (psycopg.Error, StateUnavailable):
            raise DatabaseUnavailable() from None

    def migrate(self):
        original = (ROOT/'admin-console'/'migrations'/'001_console.sql').read_text(encoding='utf-8-sig')
        checksum = hashlib.sha256(original.encode()).hexdigest()
        sql = original.replace('ctrlai_runtime.', self.runtime+'.').replace('audit.', self.audit+'.').replace('policy.', self.policy+'.')
        sql = sql.replace('SCHEMA IF NOT EXISTS audit;', f'SCHEMA IF NOT EXISTS {self.audit};').replace('SCHEMA IF NOT EXISTS policy;', f'SCHEMA IF NOT EXISTS {self.policy};')
        with self.connect() as conn, conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (self.audit+':migration',))
            exists = conn.execute('SELECT to_regclass(%s)', (self.audit+'.schema_migrations',)).fetchone()[0]
            if exists:
                row=conn.execute(f'SELECT checksum FROM {self.audit}.schema_migrations WHERE version=1').fetchone()
                if not row or row[0] != checksum:
                    raise ValueError('Console migration checksum mismatch')
            else:
                conn.execute(sql)
                conn.execute(f'INSERT INTO {self.audit}.schema_migrations(version,checksum) VALUES(1,%s)', (checksum,))
            change, digest = self._approval_migration()
            row = conn.execute(f'SELECT checksum FROM {self.audit}.schema_migrations WHERE version=2').fetchone()
            if row:
                if row[0] != digest:
                    raise ValueError('Console migration checksum mismatch')
                return False
            conn.execute(change.replace('audit.', self.audit+'.'))
            conn.execute(f'INSERT INTO {self.audit}.schema_migrations(version,checksum) VALUES(2,%s)', (digest,))
        return True

    @staticmethod
    def _approval_migration():
        sql = (ROOT/'admin-console'/'migrations'/'002_user_decision.sql').read_text(encoding='utf-8')
        return sql, hashlib.sha256(sql.encode()).hexdigest()

    def check(self):
        with self.connect() as conn:
            original=(ROOT/'admin-console'/'migrations'/'001_console.sql').read_text(encoding='utf-8-sig')
            row=conn.execute(f'SELECT checksum FROM {self.audit}.schema_migrations WHERE version=1').fetchone()
            if not row or row[0] != hashlib.sha256(original.encode()).hexdigest():
                raise DatabaseUnavailable()
            row = conn.execute(f'SELECT checksum FROM {self.audit}.schema_migrations WHERE version=2').fetchone()
            if not row or row[0] != self._approval_migration()[1]:
                raise DatabaseUnavailable()
