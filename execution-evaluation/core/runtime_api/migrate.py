"""Explicit migration runner; no secrets are accepted as CLI arguments.

python -B -m runtime_api.migrate --env-file PATH --apply
python -B -m runtime_api.migrate --env-file PATH --check
"""
import argparse
import os

from .postgres_db import DBSettings, RuntimeDB, StateUnavailable


def main(argv=None):
    parser = argparse.ArgumentParser(description='Runtime PostgreSQL additive migration')
    parser.add_argument('--env-file')
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--apply', action='store_true')
    action.add_argument('--check', action='store_true')
    args = parser.parse_args(argv)
    env = dict(os.environ)
    if args.env_file:
        env['ARSF_DB_ENV_FILE'] = args.env_file
    try:
        db = RuntimeDB(DBSettings.from_environment(env))
        if args.apply:
            changed = db.migrate()
            print('Runtime migrations through 002: ' + ('APPLIED' if changed else 'ALREADY_APPLIED'))
        db.check()
        with db.connection() as conn:
            for table in ('runtime_sessions', 'runtime_evaluations', 'runtime_call_history', 'runtime_decisions'):
                count = conn.execute(f'SELECT count(*) FROM {db.table(table)}').fetchone()[0]
                print(f'{table}: READY (rows={count})')
        return 0
    except (ValueError, StateUnavailable):
        print('Runtime DB check failed. Check DB configuration, TLS, network and migration version.')
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
