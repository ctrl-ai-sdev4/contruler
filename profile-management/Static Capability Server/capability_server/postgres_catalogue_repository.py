"""Catalogue transactions; no runtime DDL, no shared-RDS initialization."""
from contextlib import nullcontext
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .catalogue import source_key, validate_catalogue
from .errors import ProfileStoreUnavailable as RepositoryError, ProfileValidationError
from .postgres_repository import COLUMNS, TABLE, iso_utc, record_to_row, row_to_record
from .profiles import timestamp

CATALOGUE_COLUMNS = COLUMNS + ('tool_origin', 'agent_id', 'agent_version', 'snapshot_id', 'catalogue_id')


def _validated_record(row):
    try:
        return row_to_record(row)
    except (KeyError, TypeError, ValueError):
        raise ProfileValidationError('Stored Profile failed content/digest validation.') from None


class PostgresCatalogueRepository:
    def __init__(self, settings):
        self.settings = settings

    def _load(self, connection, catalogue_id):
        row = connection.execute('''SELECT c.*, s.mcp_server_id, s.mcp_server_version,
            s.agent_id, s.agent_version, s.raw_metadata, s.normalized_metadata,
            s.normalizer_version, s.snapshot_schema_version
            FROM public.capability_catalogues c JOIN public.metadata_snapshots s USING(snapshot_id)
            WHERE c.catalogue_id = %s''', (catalogue_id,)).fetchone()
        if row is None:
            return None
        source = {'tool_origin': row['tool_origin']}
        if row['tool_origin'] == 'MCP':
            source.update(mcp_server_id=row['mcp_server_id'], mcp_server_version=row['mcp_server_version'])
        else:
            source.update(agent_id=row['agent_id'], agent_version=row['agent_version'])
        records = connection.execute(f"SELECT {', '.join(CATALOGUE_COLUMNS)} FROM {TABLE} WHERE catalogue_id = %s ORDER BY tool_name",
                                     (catalogue_id,)).fetchall()
        records.sort(key=lambda record: record['tool_name'])
        cat = {key: row[key] for key in ('catalogue_id', 'catalogue_version', 'snapshot_id', 'tool_origin',
               'metadata_hash', 'classifier_name', 'classifier_version', 'profile_schema_version', 'status', 'tool_count', 'profile_count')}
        cat.pop('tool_origin')
        cat.update(source=source, created_at=iso_utc(row['created_at']), activated_at=iso_utc(row['activated_at']),
                   metadata=row['normalized_metadata'], raw_metadata=row['raw_metadata'],
                   normalizer_version=row['normalizer_version'], snapshot_schema_version=row['snapshot_schema_version'],
                   profiles=[_validated_record(r) for r in records])
        if cat['profile_schema_version'] == '1.1' and cat['status'] in {'ACTIVE','INACTIVE'}:
            try:
                validate_catalogue(cat)
            except (KeyError, TypeError, ValueError):
                raise ProfileValidationError('Stored Catalogue failed binding validation.') from None
        return cat

    def save_catalogue(self, catalogue: dict, *, connection=None, reactivate=False, activate=True) -> dict:
        try:
            validate_catalogue(catalogue)
            cat, source = catalogue, catalogue['source']
            with (self.settings.connect() if connection is None else nullcontext(connection)) as connection:
                connection.row_factory = dict_row
                # Same-source writers serialize idempotency and activation together.
                connection.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))',
                                   (('catalogue:' + ':'.join(source_key(source))) if activate else ('catalogue-content:' + cat['catalogue_id']),))
                existing = self._load(connection, cat['catalogue_id'])
                if existing is not None:
                    if reactivate and activate:
                        if existing['status'] not in {'ACTIVE', 'INACTIVE'}:
                            raise ValueError('Cannot reactivate an unpublished Catalogue')
                        validate_catalogue(existing)
                        connection.execute("UPDATE public.capability_catalogues SET status = 'INACTIVE' WHERE source_key = %s AND status = 'ACTIVE' AND catalogue_id <> %s",
                                           (':'.join(source_key(source)), cat['catalogue_id']))
                        connection.execute("UPDATE public.capability_catalogues SET status = 'ACTIVE', activated_at = CASE WHEN status = 'ACTIVE' THEN activated_at ELSE CURRENT_TIMESTAMP END WHERE catalogue_id = %s", (cat['catalogue_id'],))
                        return self._load(connection, cat['catalogue_id'])
                    return existing
                connection.execute('''INSERT INTO public.metadata_snapshots
                    (snapshot_id, tool_origin, mcp_server_id, mcp_server_version, agent_id, agent_version,
                     metadata_hash, raw_metadata, normalized_metadata, normalizer_version, snapshot_schema_version)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (snapshot_id) DO NOTHING''',
                    (cat['snapshot_id'], source['tool_origin'], source.get('mcp_server_id'), source.get('mcp_server_version'),
                     source.get('agent_id'), source.get('agent_version'), cat['metadata_hash'],
                     Jsonb(cat['raw_metadata']), Jsonb(cat['metadata']), cat['normalizer_version'], cat['snapshot_schema_version']))
                connection.execute('''INSERT INTO public.capability_catalogues
                    (catalogue_id, catalogue_version, snapshot_id, tool_origin, metadata_hash, classifier_name,
                     classifier_version, profile_schema_version, status, created_at, tool_count, profile_count, source_key)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'READY',%s,%s,%s,%s)''',
                    tuple(cat[k] for k in ('catalogue_id', 'catalogue_version', 'snapshot_id')) +
                    (source['tool_origin'],) + tuple(cat[k] for k in ('metadata_hash', 'classifier_name',
                     'classifier_version', 'profile_schema_version')) + (timestamp(cat['created_at']), cat['tool_count'], cat['profile_count'], ':'.join(source_key(source))))
                for record in cat['profiles']:
                    row = record_to_row(record)
                    values = [Jsonb(row[k]) if k in ('action','resource','data','scope','side_effect','privilege','egress','impact','core_result')
                              else row[k] for k in CATALOGUE_COLUMNS]
                    connection.execute(f"INSERT INTO {TABLE} ({', '.join(CATALOGUE_COLUMNS)}) VALUES ({', '.join(['%s'] * len(CATALOGUE_COLUMNS))})", values)
                # Read back actual persisted rows; any corruption, missing row or
                # source/hash/provenance mismatch rolls back the entire transaction.
                saved = self._load(connection, cat['catalogue_id'])
                if saved is None:
                    raise ValueError('Catalogue disappeared')
                try:
                    validate_catalogue(saved)
                except (KeyError, TypeError, ValueError):
                    raise ProfileValidationError('Persisted Catalogue is incomplete or incorrectly bound.') from None
                if not activate:
                    return saved
                connection.execute('''UPDATE public.capability_catalogues c SET status = 'INACTIVE'
                    FROM public.metadata_snapshots s WHERE c.snapshot_id = s.snapshot_id AND c.status = 'ACTIVE'
                    AND s.tool_origin = %s AND COALESCE(s.mcp_server_id, s.agent_id) = %s''', source_key(source))
                connection.execute("UPDATE public.capability_catalogues SET status = 'ACTIVE', activated_at = CURRENT_TIMESTAMP WHERE catalogue_id = %s",
                                   (cat['catalogue_id'],))
                saved = self._load(connection, cat['catalogue_id'])
                return saved
        except ProfileValidationError:
            raise
        except Exception:
            # Suppress driver diagnostics: settings can contain credentials.
            raise RepositoryError('PostgreSQL catalogue transaction failed; all changes rolled back.') from None

    def get_active(self, origin: str, source_id: str) -> dict | None:
        try:
            with self.settings.connect() as connection:
                connection.row_factory = dict_row
                row = connection.execute('''SELECT c.catalogue_id FROM public.capability_catalogues c
                    JOIN public.metadata_snapshots s USING(snapshot_id) WHERE c.status = 'ACTIVE' AND c.profile_schema_version = '1.1'
                    AND s.tool_origin = %s AND COALESCE(s.mcp_server_id, s.agent_id) = %s''', (origin, source_id)).fetchone()
                return self._load(connection, row['catalogue_id']) if row else None
        except ProfileValidationError:
            raise
        except Exception:
            raise RepositoryError('PostgreSQL active catalogue lookup failed; this is not a MISS.') from None

    def get_catalogue(self, catalogue_id: str) -> dict | None:
        try:
            with self.settings.connect() as connection:
                connection.row_factory = dict_row
                return self._load(connection, catalogue_id)
        except ProfileValidationError:
            raise
        except Exception:
            raise RepositoryError('PostgreSQL catalogue lookup failed.') from None

    def get_version(self, profile_id: str, profile_version: str) -> dict | None:
        try:
            with self.settings.connect() as connection:
                connection.row_factory = dict_row
                row = connection.execute(f"SELECT {', '.join(CATALOGUE_COLUMNS)} FROM {TABLE} WHERE profile_id = %s AND profile_version = %s",
                                         (profile_id, profile_version)).fetchone()
                return _validated_record(row) if row else None
        except ProfileValidationError:
            raise
        except Exception:
            raise RepositoryError('PostgreSQL profile version lookup failed.') from None

    def check_ready(self) -> None:
        try:
            with self.settings.connect() as connection:
                connection.execute(f"SELECT {', '.join(CATALOGUE_COLUMNS)} FROM {TABLE} LIMIT 0")
                connection.execute('SELECT snapshot_id, raw_metadata, normalized_metadata, normalizer_version, snapshot_schema_version FROM public.metadata_snapshots LIMIT 0')
                connection.execute('SELECT catalogue_id, catalogue_version, tool_count, profile_count FROM public.capability_catalogues LIMIT 0')
        except ProfileValidationError:
            raise
        except Exception:
            raise RepositoryError('PostgreSQL catalogue schema is not ready; review/apply the migration.') from None
