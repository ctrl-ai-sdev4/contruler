"""Replay captured Push events into PostgreSQL without changing the input file.

Run from the server root with CAPABILITY_PUSH_TOKEN set. Idempotent on retry.
Input is a Module outbox (events list) or previous JSON server state (events map).
"""
import argparse
import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from capability_server.db_config import DatabaseSettings
from capability_server.postgres_push import PostgresPushStore
from capability_server.push_storage import read


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--identity-scoped', action='store_true', help='Replay existing 1.1 events with their original owner; never relabel 1.0 events')
    parser.add_argument('--registrations', type=Path, default=Path('docs/push-registrations.example.json'))
    args = parser.parse_args()
    try:
        data = read(args.input, None)
        rows = data['events']
        if isinstance(rows, dict): rows = list(rows.values())
        events = sorted((row['request'] for row in rows), key=lambda e:e['source_sequence'])
        store_type = PostgresPushStore
        if args.identity_scoped:
            from capability_server.postgres_scoped_push import PostgresScopedPushStore
            store_type = PostgresScopedPushStore
        store = store_type(DatabaseSettings.load(), read(args.registrations,None), os.environ.get('CAPABILITY_PUSH_TOKEN'))
        for event in events:
            response = store.apply(event, event['event_type'])
            print(response['storage_backend'], response['result'], response['source_sequence'], response.get('tool_count'))
        print('Replay complete; source file unchanged.')
    except Exception as exc:
        print('Replay failed:', type(exc).__name__, '(driver diagnostics suppressed)', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
