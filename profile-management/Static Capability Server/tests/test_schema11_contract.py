"""Final ARSF Schema 1.1 contract, independently recomputed hashes and exact pins."""
import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from capability_server.catalogue import prepare_catalogue
from capability_server.catalogue_repository import JsonCatalogueRepository
from capability_server.catalogue_service import CatalogueService
from capability_server.classifier import StaticClassifier
from capability_server.errors import (CatalogueNotFound, CatalogueNotReady, CatalogueRevoked, MetadataRequired,
                                     ProfileValidationError, SnapshotMismatch, UnsupportedProfileSchema)
from capability_server.metadata_normalizer import normalize
from capability_server.models import BatchResolveRequest, ResolveRequest, ToolOrigin
from capability_server.profiles import build_record, digest, schema_hash, validate_record
from capability_server.service import build_service
from capability_server.settings import ROOT, Settings


class Schema11ContractTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.base = Path(self.folder.name)
        self.repository = JsonCatalogueRepository(self.base/'catalogues.json')
        self.legacy = MagicMock()
        self.service = CatalogueService(self.repository, self.legacy)
        self.raw = {'source':{'version':'v0.22.2'},'tools':[
            {'name':'terminal','handler':'handler.v1','schema':{'name':'terminal','description':'Run a shell command','parameters':{'type':'object'}}},
            {'name':'read_file','schema':{'name':'read_file','description':'Read a file','parameters':{'type':'object'}}}]}
        self.a = self.repository.save_catalogue(self.prepare(self.raw))

    def prepare(self, raw):
        return prepare_catalogue(normalize(raw,ToolOrigin.HERMES_BUILTIN,'hermes'),StaticClassifier('hermes'))

    def change_active(self):
        raw = copy.deepcopy(self.raw)
        raw['tools'][0]['schema']['description'] += ' updated'
        return self.repository.save_catalogue(self.prepare(raw))

    def request(self, name='terminal', catalogue_id=None, snapshot_id=None, versions=None):
        body = {'request_id':'contract','tool':{'tool_origin':'HERMES_BUILTIN','agent_id':'hermes',
                'mcp_server_id':None,'tool_name':name},'client':{'profile_schema_versions_supported':versions or ['1.1']}}
        if catalogue_id is not None:
            body['catalogue_id'] = catalogue_id
        if snapshot_id is not None:
            body['snapshot_id'] = snapshot_id
        return ResolveRequest.from_request(body)

    def batch(self, pin=None):
        body={'request_id':'batch-contract','tools':[self.request('terminal').tool.as_dict(),self.request('read_file').tool.as_dict()],
              'profile_schema_versions_supported':['1.1']}
        if pin:
            body['catalogue_id']=pin
        return BatchResolveRequest.from_request(body)

    def test_raw_audit_and_array_order_do_not_change_normalized_hash(self):
        original=normalize(self.raw,ToolOrigin.HERMES_BUILTIN,'hermes')
        changed=copy.deepcopy(self.raw)
        changed['tools'].reverse()
        changed['tools'][1]['handler']='different.raw.audit.only'
        changed['observed_at']='different transport timestamp'
        second=normalize(changed,ToolOrigin.HERMES_BUILTIN,'hermes')
        self.assertNotEqual(original.raw_metadata,second.raw_metadata)
        self.assertEqual(original.normalized_metadata,second.normalized_metadata)
        self.assertEqual(original.metadata_hash,second.metadata_hash)
        self.assertEqual(original.snapshot_id,second.snapshot_id)
        self.assertEqual(self.repository.save_catalogue(prepare_catalogue(second,StaticClassifier('hermes'))),self.a)
        self.assertEqual(self.repository.get_catalogue(self.a['catalogue_id'])['raw_metadata'],self.raw)

    def test_normalizer_version_is_recorded_but_not_in_metadata_hash(self):
        a=normalize(self.raw,ToolOrigin.HERMES_BUILTIN,'hermes')
        b=normalize(self.raw,ToolOrigin.HERMES_BUILTIN,'hermes',normalizer_version='2.0')
        c=normalize(self.raw,ToolOrigin.HERMES_BUILTIN,'hermes',snapshot_schema_version='2.0')
        self.assertEqual(a.metadata_hash,b.metadata_hash)
        self.assertNotEqual(a.snapshot_id,b.snapshot_id)
        self.assertNotEqual(a.metadata_hash,c.metadata_hash)
        new=prepare_catalogue(b,StaticClassifier('hermes'))
        self.assertNotEqual(new['catalogue_id'],self.a['catalogue_id'])
        self.assertEqual(new['normalizer_version'],'2.0')

    def test_schema_hash_nulls_and_arrays_keep_exact_meaning(self):
        self.assertEqual(schema_hash({}),digest({'inputSchema':None,'outputSchema':None}))
        self.assertEqual(schema_hash({'inputSchema':{}}),digest({'inputSchema':{},'outputSchema':None}))
        self.assertEqual(schema_hash({'input_schema':{}}),schema_hash({'inputSchema':{}}))
        self.assertNotEqual(schema_hash({'inputSchema':{'enum':['a','b']}}),schema_hash({'inputSchema':{'enum':['b','a']}}))
        self.assertNotEqual(schema_hash({'inputSchema':{}}),schema_hash({'inputSchema':{},'outputSchema':{}}))

    def test_pinned_inactive_catalogue_succeeds_after_new_active(self):
        b=self.change_active()
        self.assertEqual(self.repository.get_catalogue(self.a['catalogue_id'])['status'],'INACTIVE')
        with patch.object(StaticClassifier,'classify_corpus',side_effect=AssertionError('runtime classification')):
            old=self.service.resolve(self.request(catalogue_id=self.a['catalogue_id']))
            current=self.service.resolve(self.request())
        self.assertEqual(old['catalogue_id'],self.a['catalogue_id'])
        self.assertEqual(current['catalogue_id'],b['catalogue_id'])
        self.assertEqual(old['profile'],next(r['profile'] for r in self.a['profiles'] if r['profile']['tool']['tool_name']=='terminal'))
        self.legacy._resolve.assert_not_called()

    def test_invalid_status_pins_and_missing_pin_never_fall_back(self):
        for state,error in (('REVOKED',CatalogueRevoked),('FAILED',CatalogueNotReady),('READY',CatalogueNotReady),('CLASSIFYING',CatalogueNotReady)):
            cat=copy.deepcopy(self.a);cat['status']=state
            with self.subTest(state=state),patch.object(self.repository,'get_catalogue',return_value=cat),self.assertRaises(error):
                self.service.resolve(self.request(catalogue_id=cat['catalogue_id'],versions=['1.0','1.1']))
        with self.assertRaises(CatalogueNotFound):
            self.service.resolve(self.request(catalogue_id='missing',versions=['1.0','1.1']))
        self.legacy._resolve.assert_not_called()

    def test_batch_pin_stays_on_a_when_b_becomes_active(self):
        original=self.repository.get_catalogue
        def switch(catalogue_id):
            cat=original(catalogue_id)
            self.change_active()
            return cat
        with patch.object(self.repository,'get_catalogue',side_effect=switch) as read:
            result=self.service.batch_resolve(self.batch(self.a['catalogue_id']))
        self.assertEqual(read.call_count,1)
        for entry in result['results']:
            self.assertEqual(entry['http_status'],200)
            self.assertEqual(entry['catalogue_id'],self.a['catalogue_id'])
            self.assertEqual(entry['snapshot_id'],self.a['snapshot_id'])
        self.legacy.batch_resolve.assert_not_called()

    def test_unpinned_batch_freezes_first_catalogue_for_all_tools(self):
        original=self.service._resolve
        calls=[]
        def resolve(request,context):
            result=original(request,context)
            if not calls:
                self.change_active()
            calls.append(result)
            return result
        with patch.object(self.service,'_resolve',side_effect=resolve):
            results=self.service.batch_resolve(self.batch())['results']
        self.assertEqual({r['catalogue_id'] for r in results},{self.a['catalogue_id']})

    def test_batch_foreign_source_is_rejected_without_selecting_another_catalogue(self):
        batch=self.batch(self.a['catalogue_id'])
        foreign={'tool_origin':'MCP','mcp_server_id':'hermes','tool_name':'terminal'}
        body={'request_id':'foreign','catalogue_id':batch.catalogue_id,'tools':[foreign],
              'profile_schema_versions_supported':['1.1']}
        result=self.service.batch_resolve(BatchResolveRequest.from_request(body))['results'][0]
        self.assertEqual(result['status'],'SNAPSHOT_MISMATCH')
        self.assertNotIn('profile',result)

    def test_snapshot_mismatch_and_unsupported_legacy_pin(self):
        with self.assertRaises(SnapshotMismatch):
            self.service.resolve(self.request(catalogue_id=self.a['catalogue_id'],snapshot_id='wrong'))
        with self.assertRaises(UnsupportedProfileSchema):
            self.service.resolve(self.request(catalogue_id=self.a['catalogue_id'],versions=['1.0']))
        self.legacy._resolve.assert_not_called()

    def test_p8_p9_and_p1_p2_share_issued_body_and_digest(self):
        active=self.service.active({'tool_origin':'HERMES_BUILTIN','agent_id':'hermes'})
        p8=self.service.catalogue(active['catalogue_id'])
        snap=p8['snapshot'];cat=p8['catalogue']
        normalized={k:snap[k] for k in ('snapshot_schema_version','source','tools')}
        self.assertEqual(digest(normalized),cat['metadata_hash'])
        self.assertEqual(cat['normalizer_version'],'1.0')
        self.assertEqual(active['status'],'ACTIVE')
        self.assertEqual(active['profile_schema_version'],'1.1')
        self.assertEqual(active['tool_origin'],'HERMES_BUILTIN')
        self.assertEqual([t['name'] for t in snap['tools']],sorted(t['name'] for t in snap['tools']))
        self.assertEqual([r['profile']['tool']['tool_name'] for r in p8['profiles']],sorted(t['name'] for t in snap['tools']))
        batch=self.service.batch_resolve(self.batch(cat['catalogue_id']))
        by_name={r['profile']['tool']['tool_name']:r for r in p8['profiles']}
        for item in batch['results']:
            expected=by_name[item['profile']['tool']['tool_name']]
            self.assertEqual(item['profile'],expected['profile'])
            self.assertEqual(item['integrity'],expected['integrity'])
            self.assertEqual(set(item['integrity']),{'digest_algorithm','profile_digest','signature_status','key_id','signature'})
            self.assertEqual(digest(item['profile']),item['integrity']['profile_digest'])

    def test_golden_catalogues_independently_recompute_every_binding(self):
        for name,count in (('google_workspace',123),('hermes_builtin',83)):
            doc=json.loads((ROOT/'tests/fixtures/contracts/catalogues'/f'{name}.catalogue-1.1.json').read_text(encoding='utf-8'))
            cat,snap=doc['catalogue'],doc['snapshot']
            self.assertEqual(len(doc['profiles']),count)
            self.assertEqual(len(snap['tools']),count)
            self.assertEqual(digest({k:snap[k] for k in ('snapshot_schema_version','source','tools')}),cat['metadata_hash'])
            tools={t['name']:t for t in snap['tools']}
            for entry in doc['profiles']:
                p=entry['profile'];t=p['tool'];validate_record(entry)
                self.assertEqual(p['profile_schema_version'],'1.1')
                self.assertEqual(p['snapshot_id'],snap['snapshot_id'])
                self.assertEqual(p['catalogue_id'],cat['catalogue_id'])
                self.assertEqual(p['metadata_hash'],cat['metadata_hash'])
                self.assertEqual(t['tool_schema_hash'],schema_hash(tools[t['tool_name']]))
                parts=[t['mcp_server_id'],t['tool_name']] if t['tool_origin']=='MCP' else ['HERMES_BUILTIN',t['agent_id'],t['tool_name']]
                self.assertEqual(p['profile_id'],'cap-'+digest(parts)[7:])
                self.assertEqual(p['profile_version'],digest({k:p[k] for k in ('profile_schema_version','tool','snapshot_id','catalogue_id','metadata_hash','classifier','core_result')}))
                self.assertEqual(entry['integrity']['profile_digest'],digest(p))

    def test_legacy_builder_matches_frozen_pre_change_records_exactly(self):
        data=json.loads((ROOT/'tests/fixtures/contracts/legacy/profiles-1.0.json').read_text(encoding='utf-8'))
        raw=json.loads((ROOT/'google_workspace_tools.json').read_text(encoding='utf-8-sig'))
        tools=raw['tools'] if isinstance(raw,dict) else raw
        class FixedTime(datetime):
            @classmethod
            def now(cls,tz=None):
                return cls(2026,10,27,tzinfo=timezone.utc)
        for record in data['records']:
            p=record['profile'];tool=next(t for t in tools if t['name']==p['tool']['tool_name'])
            with patch('capability_server.profiles.datetime',FixedTime):
                actual=build_record(p['core_result'],tool,tools,p['classifier'])
            self.assertEqual(actual,record)
            self.assertNotIn('key_id',actual['integrity'])
            self.assertNotIn('catalogue_id',actual['profile'])

    def test_same_server_negotiates_legacy_without_catalogue_fallback(self):
        metadata=self.base/'mcp.json';metadata.write_text(json.dumps([{'name':'terminal'}]),encoding='utf-8')
        service=build_service(Settings(repository_backend='json-fixture',repository_path=self.base/'new.json',
            legacy_repository_path=self.base/'legacy.json',metadata_path=metadata,server_id='mcp'))
        body={'request_id':'legacy','tool':{'mcp_server_id':'mcp','tool_name':'terminal'},
              'client':{'profile_schema_versions_supported':['1.0']}}
        result=service.resolve(ResolveRequest.from_request(body))
        self.assertEqual(result['profile']['profile_schema_version'],'1.0')
        before=(self.base/'legacy.json').read_bytes()
        body['client']['profile_schema_versions_supported']=['1.0','1.1']
        with self.assertRaises(MetadataRequired):
            service.resolve(ResolveRequest.from_request(body))
        self.assertEqual((self.base/'legacy.json').read_bytes(),before)
        body['catalogue_id']='missing'
        with self.assertRaises(CatalogueNotFound):
            service.resolve(ResolveRequest.from_request(body))

    def test_incomplete_binding_is_validation_error_not_safe(self):
        cat=copy.deepcopy(self.a);cat['profiles'].pop()
        with patch.object(self.repository,'get_catalogue',return_value=cat),self.assertRaises(ProfileValidationError):
            self.service.resolve(self.request(catalogue_id=cat['catalogue_id']))
        self.legacy._resolve.assert_not_called()


if __name__ == '__main__':
    unittest.main()
