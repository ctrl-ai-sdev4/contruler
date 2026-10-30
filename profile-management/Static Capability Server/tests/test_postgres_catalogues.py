"""Real PostgreSQL tests, opt-in on an isolated localhost test cluster only.

Set CAPABILITY_TEST_PG_PORT; no production settings or .env is read here.
Each test creates a new disposable database; no shared RDS writes or DROP SQL.
"""
from concurrent.futures import ThreadPoolExecutor
import copy
import os
import unittest
import uuid

import psycopg
from psycopg import sql

from capability_server.catalogue import prepare_catalogue
from capability_server.classifier import StaticClassifier
from capability_server.errors import RepositoryError, ProfileValidationError
from capability_server.metadata_normalizer import normalize
from capability_server.models import ToolOrigin
from capability_server.postgres_catalogue_repository import PostgresCatalogueRepository
from capability_server.postgres_repository import PostgresProfileRepository
from capability_server.profiles import build_record
from capability_server.settings import ROOT

BASE_SCHEMA = '''CREATE TABLE public.static_capability_profiles (
    profile_id TEXT NOT NULL, profile_version TEXT NOT NULL, profile_schema_version TEXT NOT NULL,
    mcp_server_id TEXT NOT NULL, mcp_server_version TEXT, tool_name TEXT NOT NULL, tool_schema_hash TEXT,
    action JSONB NOT NULL, resource JSONB NOT NULL, data JSONB NOT NULL, scope JSONB NOT NULL,
    side_effect JSONB NOT NULL, privilege JSONB NOT NULL, egress JSONB NOT NULL, impact JSONB NOT NULL,
    classifier_name TEXT, classifier_version TEXT, metadata_hash TEXT, issued_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ, integrity_algorithm TEXT, integrity_key_id TEXT, integrity_signature TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP, core_result JSONB, integrity_digest TEXT,
    PRIMARY KEY(profile_id, profile_version));'''


class LocalSettings:
    def __init__(self, dbname):
        self.dbname = dbname

    def connect(self):
        return psycopg.connect(host='127.0.0.1', port=int(os.environ['CAPABILITY_TEST_PG_PORT']),
                               user='capability_test', dbname=self.dbname, connect_timeout=5)


@unittest.skipUnless(os.environ.get('CAPABILITY_TEST_PG_PORT'), 'isolated PostgreSQL not requested')
class PostgresCatalogueTests(unittest.TestCase):
    def setUp(self):
        name = 'staticcapability_v3_test_' + uuid.uuid4().hex
        with LocalSettings('postgres').connect() as connection:
            connection.autocommit = True
            connection.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
        self.settings = LocalSettings(name)
        with self.settings.connect() as connection:
            connection.execute(BASE_SCHEMA)
        # Preserve a real old-format MCP row through two migration applications.
        self.raw = [{'name':'read_item','description':'Read a file','inputSchema':{'type':'object'}},
                    {'name':'write_item','description':'Write a file','inputSchema':{'type':'object'}}]
        classifier = StaticClassifier('mcp-test')
        results = classifier.classify_corpus(self.raw)
        self.legacy = build_record(results[('mcp-test','read_item')], self.raw[0], self.raw, classifier.last_classifier_info)
        PostgresProfileRepository(self.settings).save(self.legacy)
        migration = ((ROOT / 'migrations/003_snapshot_catalogues.sql').read_text(encoding='utf-8-sig') + '\n' +
                     (ROOT / 'migrations/004_catalogue_1_1_contract.sql').read_text(encoding='utf-8-sig'))
        for _ in range(2):
            with self.settings.connect() as connection:
                connection.execute(migration)
        self.repository = PostgresCatalogueRepository(self.settings)
        self.old = self.make_catalogue(self.raw)

    def make_catalogue(self, raw):
        return prepare_catalogue(normalize(raw, ToolOrigin.MCP, 'mcp-test'), StaticClassifier('mcp-test'))

    def counts(self):
        with self.settings.connect() as connection:
            return tuple(connection.execute('SELECT count(*) FROM public.' + table).fetchone()[0]
                         for table in ('metadata_snapshots','capability_catalogues','static_capability_profiles'))

    def test_preexisting_three_tables_without_catalogue_version_are_preserved(self):
        name = 'staticcapability_v3_test_' + uuid.uuid4().hex
        with LocalSettings('postgres').connect() as connection:
            connection.autocommit = True
            connection.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
        settings = LocalSettings(name)
        with settings.connect() as connection:
            connection.execute(BASE_SCHEMA)
            connection.execute("ALTER TABLE public.static_capability_profiles ADD COLUMN tool_origin TEXT")
            connection.execute("""CREATE TABLE public.metadata_snapshots (
                snapshot_id TEXT PRIMARY KEY, tool_origin TEXT NOT NULL, mcp_server_id TEXT,
                mcp_server_version TEXT, agent_id TEXT, agent_version TEXT, metadata_hash TEXT NOT NULL,
                raw_metadata JSONB NOT NULL, created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP);
                CREATE TABLE public.capability_catalogues (
                catalogue_id TEXT PRIMARY KEY, snapshot_id TEXT REFERENCES public.metadata_snapshots(snapshot_id),
                tool_origin TEXT NOT NULL, metadata_hash TEXT NOT NULL, classifier_name TEXT,
                classifier_version TEXT, profile_schema_version TEXT, status TEXT NOT NULL,
                created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP, activated_at TIMESTAMPTZ);
                INSERT INTO public.metadata_snapshots(snapshot_id,tool_origin,mcp_server_id,metadata_hash,raw_metadata)
                VALUES('existing-snapshot','MCP','mcp-test','old-hash','{}');
                INSERT INTO public.capability_catalogues(catalogue_id,snapshot_id,tool_origin,metadata_hash,status)
                VALUES('existing-catalogue','existing-snapshot','MCP','old-hash','ACTIVE');""")
        PostgresProfileRepository(settings).save(self.legacy)
        migration = ((ROOT / 'migrations/003_snapshot_catalogues.sql').read_text(encoding='utf-8-sig') + '\n' +
                     (ROOT / 'migrations/004_catalogue_1_1_contract.sql').read_text(encoding='utf-8-sig'))
        for _ in range(2):
            with settings.connect() as connection:
                connection.execute(migration)
        repository = PostgresCatalogueRepository(settings)
        repository.save_catalogue(self.old)
        with settings.connect() as connection:
            row = connection.execute("SELECT status,catalogue_version FROM public.capability_catalogues WHERE catalogue_id='existing-catalogue'").fetchone()
            self.assertEqual(row,('INACTIVE',None))
            self.assertEqual(connection.execute("SELECT tool_origin FROM public.static_capability_profiles WHERE catalogue_id IS NULL").fetchone(),('MCP',))
        self.assertEqual(repository.get_version(self.legacy['profile']['profile_id'],self.legacy['profile']['profile_version']),self.legacy)

    def test_atomic_save_null_builtin_and_lossless_roundtrip(self):
        saved = self.repository.save_catalogue(self.old)
        self.assertEqual(saved['status'], 'ACTIVE')
        self.assertEqual(saved['profiles'], self.old['profiles'])
        self.assertEqual(self.counts(), (1,1,3))  # legacy + full two-tool catalogue
        hermes_raw = {'source':{'version':'v1'},'tools':[{'schema':{'name':'read_item','parameters':{'type':'object'}}}]}
        hermes = prepare_catalogue(normalize(hermes_raw, ToolOrigin.HERMES_BUILTIN, 'hermes'), StaticClassifier('hermes'))
        built_in = self.repository.save_catalogue(hermes)
        with self.settings.connect() as connection:
            row = connection.execute('SELECT mcp_server_id, agent_id, agent_version FROM public.static_capability_profiles WHERE catalogue_id = %s',
                                     (built_in['catalogue_id'],)).fetchone()
        self.assertEqual(row, (None,'hermes','1'))
        self.assertNotEqual(hermes['profiles'][0]['profile']['profile_id'], self.old['profiles'][0]['profile']['profile_id'])

    def test_migration_twice_preserves_legacy_and_exact_version(self):
        record = self.repository.get_version(self.legacy['profile']['profile_id'],self.legacy['profile']['profile_version'])
        self.assertEqual(record, self.legacy)
        self.assertEqual(self.counts(), (0,0,1))
        self.repository.check_ready()

    def test_failure_on_later_insert_rolls_back_everything(self):
        active = self.repository.save_catalogue(self.old)
        before = self.counts()
        with self.settings.connect() as connection:
            connection.execute('''CREATE FUNCTION fail_new_profile() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN IF NEW.tool_name = 'z_failure' THEN RAISE EXCEPTION 'injected failure'; END IF; RETURN NEW; END $$;
                CREATE TRIGGER fail_insert BEFORE INSERT ON public.static_capability_profiles FOR EACH ROW EXECUTE FUNCTION fail_new_profile();''')
        new = self.make_catalogue(self.raw + [{'name':'z_failure'}])
        with self.assertRaises(RepositoryError):
            self.repository.save_catalogue(new)
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.repository.get_active('MCP','mcp-test'), active)
        self.assertIsNone(self.repository.get_catalogue(new['catalogue_id']))

    def test_silently_skipped_insert_fails_readback_validation_and_rolls_back(self):
        active = self.repository.save_catalogue(self.old)
        before = self.counts()
        with self.settings.connect() as connection:
            connection.execute('''CREATE FUNCTION skip_new_profile() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN IF NEW.tool_name = 'z_skip' THEN RETURN NULL; END IF; RETURN NEW; END $$;
                CREATE TRIGGER skip_insert BEFORE INSERT ON public.static_capability_profiles FOR EACH ROW EXECUTE FUNCTION skip_new_profile();''')
        with self.assertRaises(ProfileValidationError):
            self.repository.save_catalogue(self.make_catalogue(self.raw + [{'name':'z_skip'}]))
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.repository.get_active('MCP','mcp-test'), active)

    def test_complete_real_123_mcp_and_83_hermes_catalogues_roundtrip(self):
        from capability_server.catalogue import CatalogueImporter
        from capability_server.catalogue_service import CatalogueService
        from capability_server.profiles import digest
        importer=CatalogueImporter(self.repository)
        mcp=importer.import_local(ROOT/'google_workspace_tools.json',ToolOrigin.MCP,'google_workspace')
        hermes=importer.import_local(ROOT/'Hermes_v0.22.2_Builtin_Tool_Registry.json',ToolOrigin.HERMES_BUILTIN,'hermes')
        self.assertEqual(self.counts(),(2,2,207))
        service=CatalogueService(self.repository)
        for saved,count in ((mcp,123),(hermes,83)):
            response=service.catalogue(saved['catalogue_id'])
            self.assertEqual(len(response['profiles']),count)
            self.assertEqual(len(response['snapshot']['tools']),count)
            self.assertEqual(response['profiles'],saved['profiles'])
            for record in response['profiles']:
                self.assertEqual(record['integrity']['profile_digest'],digest(record['profile']))
                self.assertEqual(record['profile']['catalogue_id'],saved['catalogue_id'])
                self.assertEqual(record['profile']['snapshot_id'],saved['snapshot_id'])

    def test_p8_returns_database_issued_digest_and_normalized_snapshot(self):
        from capability_server.catalogue_service import CatalogueService
        from capability_server.profiles import digest
        from capability_server.errors import ProfileValidationError
        saved = self.repository.save_catalogue(self.old)
        response = CatalogueService(self.repository).catalogue(saved['catalogue_id'])
        with self.settings.connect() as connection:
            snapshot = connection.execute("SELECT normalized_metadata,normalizer_version,snapshot_schema_version FROM public.metadata_snapshots WHERE snapshot_id=%s",(saved['snapshot_id'],)).fetchone()
            rows = connection.execute("SELECT profile_id,profile_version,integrity_digest FROM public.static_capability_profiles WHERE catalogue_id=%s",(saved['catalogue_id'],)).fetchall()
            columns = connection.execute("SELECT column_name,is_nullable FROM information_schema.columns WHERE table_schema='public' AND table_name='metadata_snapshots' AND column_name IN ('normalized_metadata','normalizer_version','snapshot_schema_version')").fetchall()
        self.assertEqual(snapshot,(saved['metadata'],'1.0','1.0'))
        self.assertEqual(len(columns),3)
        self.assertTrue(all(nullable=='YES' for _,nullable in columns))
        stored = {(pid,version):value for pid,version,value in rows}
        for entry in response['profiles']:
            p=entry['profile']
            self.assertEqual(p['profile_schema_version'],'1.1')
            self.assertEqual(entry['integrity']['profile_digest'],stored[(p['profile_id'],p['profile_version'])])
            self.assertEqual(entry['integrity']['profile_digest'],digest(p))
            self.assertIsNone(entry['integrity']['key_id'])
            self.assertIsNone(entry['integrity']['signature'])
        with self.settings.connect() as connection:
            connection.execute("UPDATE public.static_capability_profiles SET integrity_digest='corrupt' WHERE catalogue_id=%s",(saved['catalogue_id'],))
        with self.assertRaises(ProfileValidationError):
            self.repository.get_catalogue(saved['catalogue_id'])

    def test_legacy_hit_remains_1_0_after_catalogue_1_1_is_active(self):
        from unittest.mock import MagicMock
        from capability_server.catalogue_service import CatalogueService
        from capability_server.models import ResolveRequest
        from capability_server.service import CapabilityService
        self.repository.save_catalogue(self.old)
        legacy = CapabilityService(PostgresProfileRepository(self.settings),MagicMock(),MagicMock(),'mcp-test')
        service = CatalogueService(self.repository,legacy)
        body={'request_id':'legacy-hit','tool':{'mcp_server_id':'mcp-test','tool_name':'read_item'},
              'client':{'profile_schema_versions_supported':['1.0']}}
        result=service.resolve(ResolveRequest.from_request(body))
        self.assertEqual(result['profile'],self.legacy['profile'])
        self.assertEqual(result['integrity'],self.legacy['integrity'])
        self.assertNotIn('catalogue_id',result)
        legacy.metadata.load.assert_not_called()
        legacy.classifier.classify_corpus.assert_not_called()
        body['client']['profile_schema_versions_supported']=['1.1']
        result=service.resolve(ResolveRequest.from_request(body))
        self.assertEqual(result['profile']['profile_schema_version'],'1.1')

    def test_exact_pin_uses_inactive_a_and_revoked_a_is_rejected(self):
        from capability_server.catalogue_service import CatalogueService
        from capability_server.models import ResolveRequest
        from capability_server.errors import CatalogueRevoked
        a=self.repository.save_catalogue(self.old)
        changed=copy.deepcopy(self.raw);changed[0]['description']+=' changed'
        b=self.repository.save_catalogue(self.make_catalogue(changed))
        service=CatalogueService(self.repository)
        body={'request_id':'pin','catalogue_id':a['catalogue_id'],
              'tool':{'mcp_server_id':'mcp-test','tool_name':'read_item'},
              'client':{'profile_schema_versions_supported':['1.1']}}
        self.assertEqual(service.resolve(ResolveRequest.from_request(body))['catalogue_id'],a['catalogue_id'])
        self.assertEqual(self.repository.get_active('MCP','mcp-test')['catalogue_id'],b['catalogue_id'])
        with self.settings.connect() as connection:
            connection.execute("UPDATE public.capability_catalogues SET status='REVOKED' WHERE catalogue_id=%s",(a['catalogue_id'],))
        with self.assertRaises(CatalogueRevoked):
            service.resolve(ResolveRequest.from_request(body))

    def test_history_idempotency_concurrent_writers_and_old_replay(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.repository.save_catalogue(copy.deepcopy(self.old)), range(4)))
        self.assertTrue(all(result == results[0] for result in results))
        self.assertEqual(self.counts(), (1,1,3))
        changed = copy.deepcopy(self.raw)
        changed[0]['description'] += ' changed'
        new = self.repository.save_catalogue(self.make_catalogue(changed))
        self.assertEqual(self.counts(), (2,2,5))
        self.assertEqual(self.repository.get_catalogue(self.old['catalogue_id'])['status'], 'INACTIVE')
        self.repository.save_catalogue(self.old)
        self.assertEqual(self.repository.get_active('MCP','mcp-test')['catalogue_id'], new['catalogue_id'])
        old_profile = self.old['profiles'][0]['profile']
        self.assertEqual(self.repository.get_version(old_profile['profile_id'],old_profile['profile_version']),self.old['profiles'][0])


if __name__ == '__main__':
    unittest.main()
