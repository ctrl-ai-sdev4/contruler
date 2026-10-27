"""Snapshot/catalogue tests; classifier regression uses the full real corpora."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from capability_server.catalogue import prepare_catalogue, validate_catalogue
from capability_server.catalogue_repository import JsonCatalogueRepository
from capability_server.catalogue_service import CatalogueService
from capability_server.classifier import StaticClassifier
from capability_server.errors import ClassificationError, InvalidMetadata, InvalidToolIdentity, MetadataRequired, RepositoryError, ToolNotFound
from capability_server.metadata_normalizer import load_snapshot, normalize
from capability_server.models import ResolveRequest, ToolIdentity, ToolOrigin
from capability_server.postgres_repository import record_to_row, row_to_record
from capability_server.profiles import digest, schema_hash
from capability_server.settings import ROOT, Settings


class CatalogueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hermes = load_snapshot(ROOT / 'Hermes_v0.22.2_Builtin_Tool_Registry.json', ToolOrigin.HERMES_BUILTIN, 'hermes')
        cls.mcp = load_snapshot(ROOT / 'google_workspace_tools.json', ToolOrigin.MCP, 'google_workspace')
        cls.hermes_cat = prepare_catalogue(cls.hermes, StaticClassifier('hermes'))
        cls.mcp_cat = prepare_catalogue(cls.mcp, StaticClassifier('google_workspace'))

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.repository = JsonCatalogueRepository(Path(self.folder.name) / 'catalogues.json')
        self.service = CatalogueService(self.repository)

    def request(self, tool='terminal', origin='HERMES_BUILTIN', source_id='hermes'):
        identity = {'tool_origin': origin, 'tool_name': tool}
        identity['agent_id' if origin == 'HERMES_BUILTIN' else 'mcp_server_id'] = source_id
        return ResolveRequest.from_request({'request_id': 'test', 'tool': identity,
                  'client': {'profile_schema_versions_supported': ['1.1']}})

    def test_full_registry_normalization_and_raw_preservation(self):
        snapshot = self.hermes
        self.assertEqual(len(snapshot.tools), 83)
        self.assertEqual(snapshot.source['agent_version'], '0.22.2')
        self.assertNotIn('mcp_server_id',snapshot.source)
        raw_by_name = {t['name']: t for t in snapshot.raw_metadata['tools']}
        for tool in snapshot.tools:
            raw = raw_by_name[tool['name']]
            self.assertEqual(tool['name'], raw['schema']['name'])
            self.assertEqual(tool['description'], raw['schema']['description'])
            self.assertEqual(tool['inputSchema'], raw['schema']['parameters'])
            self.assertIn('handler', raw)
            self.assertIn('requires_env', raw)

    def test_invalid_and_duplicate_metadata_rejected(self):
        for value in (None, {}, [], {'tools': [None]}, {'tools': [{'name': 'x'}]},
                      {'source': {'version':'v1'}, 'tools':[{'schema':{'name':'x','parameters':[]}}]}):
            with self.subTest(value=value), self.assertRaises(InvalidMetadata):
                normalize(value, ToolOrigin.HERMES_BUILTIN, 'hermes')
        raw = copy.deepcopy(self.hermes.raw_metadata)
        raw['tools'].append(copy.deepcopy(raw['tools'][0]))
        with self.assertRaises(InvalidMetadata):
            normalize(raw, ToolOrigin.HERMES_BUILTIN, 'hermes')
        raw = copy.deepcopy(self.hermes.raw_metadata)
        raw['tools'][0]['schema']['name'] = 'disagrees'
        with self.assertRaises(InvalidMetadata):
            normalize(raw, ToolOrigin.HERMES_BUILTIN, 'hermes')

    def test_conflicting_versions_and_malformed_schema_are_rejected(self):
        with self.assertRaises(InvalidMetadata):
            normalize(self.hermes.raw_metadata,ToolOrigin.HERMES_BUILTIN,'hermes','9.9')
        for schema in ({'properties':[]},{'required':'x'},{'type':42}):
            with self.subTest(schema=schema), self.assertRaises(InvalidMetadata):
                normalize([{'name':'x','inputSchema':schema}],ToolOrigin.MCP,'mcp')
        path = Path(self.folder.name) / 'invalid.json'
        for text in ('{"tools":[],"tools":[]}', '{"tools":[{"name":"x","inputSchema":{"number":NaN}}]}'):
            path.write_text(text,encoding='utf-8')
            with self.assertRaises(InvalidMetadata):
                load_snapshot(path,ToolOrigin.MCP,'mcp')

    def test_missing_fields_not_invented(self):
        snapshot = normalize({'source':{'version':'v1'},'tools':[{'schema':{'name':'x'}}]}, ToolOrigin.HERMES_BUILTIN, 'hermes')
        self.assertEqual(snapshot.tools, [{'name':'x'}])

    def test_hash_canonical_key_order_and_schema_change(self):
        self.assertEqual(digest({'b':1,'a':2}), digest({'a':2,'b':1}))
        self.assertEqual(digest(self.hermes_cat['metadata']), self.hermes.metadata_hash)
        self.assertEqual(normalize(self.hermes.raw_metadata, ToolOrigin.HERMES_BUILTIN, 'hermes'), self.hermes)
        changed = copy.deepcopy(self.hermes.raw_metadata)
        changed['tools'][0]['schema']['parameters']['additionalProperties'] = False
        snap = normalize(changed, ToolOrigin.HERMES_BUILTIN, 'hermes')
        self.assertNotEqual(snap.metadata_hash, self.hermes.metadata_hash)
        self.assertNotEqual(schema_hash(snap.tools[0]), schema_hash(self.hermes.tools[0]))
        changed = copy.deepcopy(self.hermes.raw_metadata)
        changed['tools'][0]['handler'] = 'changed'
        self.assertEqual(normalize(changed, ToolOrigin.HERMES_BUILTIN, 'hermes').metadata_hash, self.hermes.metadata_hash)
        with self.assertRaises(InvalidMetadata):
            normalize([{'name':'x','inputSchema':{'bad':float('nan')}}], ToolOrigin.MCP, 'mcp')

    def test_origin_identity_and_collision_free_profile_ids(self):
        hermes = ToolIdentity.from_dict({'tool_origin':'HERMES_BUILTIN','agent_id':'hermes','mcp_server_id':None,'tool_name':'terminal'})
        mcp = ToolIdentity.from_dict({'mcp_server_id':'hermes','tool_name':'terminal'})
        self.assertNotEqual(hermes.key, mcp.key)
        self.assertIsNone(hermes.server)
        for raw in ({'tool_origin':'HERMES_BUILTIN','agent_id':'hermes','mcp_server_id':'fake','tool_name':'terminal'},
                    {'tool_origin':'MCP','agent_id':'hermes','mcp_server_id':'x','tool_name':'terminal'}):
            with self.assertRaises(InvalidToolIdentity):
                ToolIdentity.from_dict(raw)
        self.assertTrue(Settings().catalogue_mode)

    def test_all_tools_classified_and_partial_result_fails_before_storage(self):
        classifier = StaticClassifier('hermes')
        with patch.object(classifier, 'classify_corpus', wraps=classifier.classify_corpus) as call:
            cat = prepare_catalogue(self.hermes, classifier)
        self.assertEqual(call.call_args.args[0], self.hermes.tools)
        self.assertEqual(cat['profile_count'], 83)
        classifier.last_classifier_info = {'name':'broken','version':'1'}
        with patch.object(classifier, 'classify_corpus', return_value={}), self.assertRaises(ClassificationError):
            prepare_catalogue(self.hermes, classifier)
        self.assertFalse(self.repository.path.exists())

    def test_profile_rows_lossless_and_all_bindings(self):
        for record in self.hermes_cat['profiles'] + self.mcp_cat['profiles']:
            self.assertEqual(row_to_record(record_to_row(record)), record)
            self.assertIsNotNone(record['profile']['catalogue_id'])
            self.assertIsNotNone(record['profile']['snapshot_id'])
        self.assertEqual(len({r['profile']['catalogue_id'] for r in self.hermes_cat['profiles']}), 1)
        self.assertTrue(all(r['profile']['tool']['mcp_server_id'] is None for r in self.hermes_cat['profiles']))

    def test_atomic_failure_keeps_previous_active_bytes(self):
        old = self.repository.save_catalogue(self.hermes_cat)
        before = self.repository.path.read_bytes()
        changed = copy.deepcopy(self.hermes.raw_metadata)
        changed['tools'][0]['schema']['description'] += ' changed'
        new = prepare_catalogue(normalize(changed, ToolOrigin.HERMES_BUILTIN, 'hermes'), StaticClassifier('hermes'))
        with patch('capability_server.catalogue_repository.os.replace', side_effect=OSError('failure')):
            with self.assertRaises(RepositoryError):
                self.repository.save_catalogue(new)
        self.assertEqual(self.repository.path.read_bytes(), before)
        self.assertEqual(self.repository.get_active('HERMES_BUILTIN','hermes'), old)

    def test_new_active_preserves_history_and_replay_does_not_reactivate(self):
        old = self.repository.save_catalogue(self.hermes_cat)
        changed = copy.deepcopy(self.hermes.raw_metadata)
        changed['tools'] = [t for t in changed['tools'] if t['name'] != 'terminal']
        new = prepare_catalogue(normalize(changed, ToolOrigin.HERMES_BUILTIN, 'hermes'), StaticClassifier('hermes'))
        active = self.repository.save_catalogue(new)
        self.assertEqual(self.repository.get_catalogue(old['catalogue_id'])['status'], 'INACTIVE')
        self.assertEqual(self.repository.get_active('HERMES_BUILTIN','hermes'), active)
        self.repository.save_catalogue(self.hermes_cat)
        self.assertEqual(self.repository.get_active('HERMES_BUILTIN','hermes'), active)
        p = old['profiles'][0]['profile']
        self.assertIsNotNone(self.repository.get_version(p['profile_id'], p['profile_version']))
        with self.assertRaises(ToolNotFound):
            self.service.resolve(self.request())

    def test_idempotency_returns_original_digest_and_issuance(self):
        old = self.repository.save_catalogue(self.hermes_cat)
        again = prepare_catalogue(self.hermes, StaticClassifier('hermes'))
        self.assertEqual(self.repository.save_catalogue(again), old)
        self.assertEqual(len(self.repository._read()), 1)

    def test_runtime_never_classifies_missing_profile_or_database_error(self):
        with patch.object(StaticClassifier, 'classify_corpus', side_effect=AssertionError('runtime classifier')):
            with self.assertRaises(MetadataRequired):
                self.service.resolve(self.request())
            self.repository.save_catalogue(self.hermes_cat)
            result = self.service.resolve(self.request())
            self.assertEqual(result['catalogue_id'], self.hermes_cat['catalogue_id'])
            self.assertEqual(result['profile']['metadata_hash'], self.hermes.metadata_hash)
            with self.assertRaises(ToolNotFound):
                self.service.resolve(self.request('does-not-exist'))
            with patch.object(self.repository, 'get_active', side_effect=RepositoryError('DB_ERROR')):
                with self.assertRaises(RepositoryError):
                    self.service.resolve(self.request())

    def test_mcp_core_regression_for_all_123_tools_and_logical_ids(self):
        reference = json.loads((ROOT / 'tests/fixtures/reference_profiles.json').read_text(encoding='utf-8'))
        raw = json.loads((ROOT / 'google_workspace_tools.json').read_text(encoding='utf-8-sig'))
        original = raw['tools'] if isinstance(raw, dict) else raw
        by_name = {p['tool']: p for p in StaticClassifier('google_workspace').classify_corpus(original).values()}
        for pinned in reference['profiles']:
            self.assertEqual(by_name[pinned['tool']], pinned)
        self.assertEqual(len(self.mcp_cat['profiles']), 123)
        for record in self.mcp_cat['profiles']:
            p = record['profile']
            self.assertEqual(p['core_result'], by_name[p['tool']['tool_name']])
            self.assertEqual(p['profile_id'], 'cap-' + digest(['google_workspace',p['tool']['tool_name']])[7:])

    def test_classifier_version_change_issues_a_new_catalogue(self):
        first = self.repository.save_catalogue(self.hermes_cat)
        classifier = StaticClassifier('hermes')
        original = classifier.classify_corpus
        def changed(tools):
            result = original(tools)
            classifier.last_classifier_info['version'] = 'changed-config-fingerprint'
            return result
        with patch.object(classifier, 'classify_corpus', side_effect=changed):
            second = self.repository.save_catalogue(prepare_catalogue(self.hermes, classifier))
        self.assertEqual(first['metadata_hash'], second['metadata_hash'])
        self.assertEqual(first['snapshot_id'], second['snapshot_id'])
        self.assertNotEqual(first['catalogue_id'], second['catalogue_id'])
        self.assertNotEqual(first['profiles'][0]['profile']['profile_version'], second['profiles'][0]['profile']['profile_version'])

    def test_same_source_id_and_tool_name_do_not_collide_between_origins(self):
        mcp = prepare_catalogue(normalize([{'name':'terminal'}],ToolOrigin.MCP,'hermes'),StaticClassifier('hermes'))
        builtin = next(r for r in self.hermes_cat['profiles'] if r['profile']['tool']['tool_name']=='terminal')
        self.assertNotEqual(mcp['profiles'][0]['profile']['profile_id'],builtin['profile']['profile_id'])
        self.assertNotEqual(mcp['catalogue_id'],self.hermes_cat['catalogue_id'])

    def test_shared_consumer_fixture_hashes_rows_and_responses(self):
        from capability_server.profiles import timestamp, validate_record
        fixture = json.loads((ROOT / 'tests/fixtures/hermes_catalogue_contract.json').read_text(encoding='utf-8'))
        self.assertEqual(digest(fixture['metadata']), fixture['metadata_hash'])
        self.assertEqual(len(fixture['metadata']['tools']),83)
        for example in fixture['examples']:
            record = example['profile_record']
            validate_record(record)
            row = copy.deepcopy(example['database_row'])
            for field in ('issued_at','expires_at'):
                if row[field] is not None:
                    row[field] = timestamp(row[field])
            self.assertEqual(row_to_record(row),record)
            self.assertEqual(example['resolve_response']['profile'],record['profile'])
            self.assertEqual(example['normalized_tool']['name'],example['raw_tool']['schema']['name'])
            self.assertEqual(record['profile']['metadata_hash'],fixture['metadata_hash'])

    def test_binding_corruption_is_rejected(self):
        for key, value in (('metadata_hash', 'sha256:' + '0'*64), ('catalogue_id','wrong'), ('snapshot_id','wrong')):
            bad = copy.deepcopy(self.hermes_cat)
            bad[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_catalogue(bad)
            with self.assertRaises(RepositoryError):
                self.repository.save_catalogue(bad)


if __name__ == '__main__':
    unittest.main()
