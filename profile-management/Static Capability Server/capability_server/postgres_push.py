"""Durable Push state and Catalogue writes in one PostgreSQL transaction.

The state row preserves the existing delivery protocol, including event deduplication,
source sequence and disconnects. Normalized data is also written to the three public
Snapshot/Catalogue/Profile tables. No JSON files or runtime DDL are used.
"""
import copy
import threading
from contextlib import contextmanager
from psycopg.types.json import Jsonb
from .push import PushStore
from .errors import RepositoryError, ServerError
from .postgres_catalogue_repository import PostgresCatalogueRepository


class PostgresPushStore(PushStore):
    def __init__(self, settings, registrations, token):
        if not isinstance(token, str) or len(token) < 24:
            raise ValueError('Push token must have at least 24 characters')
        self.settings, self.registrations, self.token = settings, registrations, token
        self.lock = threading.RLock()
        self.connection = None
        self.repository = PostgresCatalogueRepository(settings)
        self.repository.check_ready()
        self.state()  # Fail closed if migration 005 has not been applied.

    def close(self):
        pass

    def state(self):
        with self.lock:
            try:
                if self.connection is not None:
                    row = self.connection.execute('SELECT state FROM public.metadata_push_state WHERE singleton = true FOR UPDATE').fetchone()
                else:
                    with self.settings.connect() as connection:
                        row = connection.execute('SELECT state FROM public.metadata_push_state WHERE singleton = true').fetchone()
                if row is None:
                    raise ValueError('Missing Push state row')
                # save_catalogue may set dict_row on the transaction connection.
                return copy.deepcopy(row['state'] if isinstance(row, dict) else row[0])
            except Exception:
                raise RepositoryError('PostgreSQL Push state unavailable; check connection and migration 005.') from None

    @contextmanager
    def transaction(self):
        try:
            with self.settings.connect() as connection:
                self.connection = connection
                try:
                    yield
                finally:
                    self.connection = None
        except ServerError:
            raise
        except Exception:
            raise RepositoryError('PostgreSQL Push transaction failed; all changes rolled back.') from None

    def persist(self, state, key, event):
        current = state['sources'][key]
        origin = current['source']['tool_origin']
        source_id = current['source'].get('mcp_server_id') or current['source']['agent_id']
        if current.get('available'):
            snapshot = state['snapshots'][current['snapshot_id']]
            saved = self.repository.save_catalogue(snapshot['catalogue'], connection=self.connection, reactivate=True)
            snapshot['catalogue'] = saved
            response = state['events'][event['event_id']]['response']
            response.update(snapshot_id=saved['snapshot_id'], metadata_hash=saved['metadata_hash'], catalogue_id=saved['catalogue_id'])
        else:
            self.connection.execute("UPDATE public.capability_catalogues SET status = 'INACTIVE' WHERE source_key = %s AND status = 'ACTIVE'", (origin + ':' + source_id,))
        state['events'][event['event_id']]['response']['storage_backend'] = 'postgres-push'
        self.connection.execute('UPDATE public.metadata_push_state SET state = %s, updated_at = CURRENT_TIMESTAMP WHERE singleton = true', (Jsonb(state),))


class PostgresPushCatalogueRepository:
    """Read Profiles from their normalized DB tables, honoring Push availability."""
    def __init__(self, fallback, push):
        self.fallback, self.push = fallback, push

    def get_active(self, origin, source_id):
        from .push_contract import source_key
        key = source_key({'tool_origin':origin, 'agent_id' if origin == 'HERMES_BUILTIN' else 'mcp_server_id':source_id})
        current = self.push.state()['sources'].get(key)
        if current is not None and not current.get('available'):
            return None
        return self.fallback.get_active(origin, source_id)

    def get_catalogue(self, catalogue_id):
        return self.fallback.get_catalogue(catalogue_id)

    def get_version(self, profile_id, profile_version):
        return self.fallback.get_version(profile_id, profile_version)

    def check_ready(self):
        self.push.state()
        self.fallback.check_ready()
