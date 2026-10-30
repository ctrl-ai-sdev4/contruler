"""Real HTTP contracts for ACTIVE catalogue resolve and snapshot bindings."""
import copy
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from capability_server.api import create_http_server
from capability_server.catalogue import prepare_catalogue
from capability_server.catalogue_repository import JsonCatalogueRepository
from capability_server.catalogue_service import CatalogueService
from capability_server.classifier import StaticClassifier
from capability_server.errors import RepositoryError
from capability_server.metadata_normalizer import normalize
from capability_server.models import ToolOrigin
from capability_server.profiles import digest


class CatalogueHttpTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = JsonCatalogueRepository(Path(self.temp.name) / 'catalogues.json')
        from capability_server.service import CapabilityService
        from capability_server.repository import JsonProfileRepository
        from capability_server.metadata import SnapshotMetadataProvider
        metadata = Path(self.temp.name) / 'mcp.json'
        metadata.write_text(json.dumps([{'name':'terminal'}]),encoding='utf-8')
        legacy = CapabilityService(JsonProfileRepository(Path(self.temp.name)/'legacy.json'),
                                   SnapshotMetadataProvider(metadata,'mcp'),StaticClassifier('mcp'),'mcp')
        self.service = CatalogueService(self.repo,legacy_service=legacy)
        raw = {'source':{'version':'v1'},'tools':[{'schema':{'name':'terminal','description':'Execute a shell command','parameters':{'type':'object'}}}]}
        self.hermes = self.repo.save_catalogue(prepare_catalogue(normalize(raw,ToolOrigin.HERMES_BUILTIN,'hermes'),StaticClassifier('hermes')))
        self.mcp = self.repo.save_catalogue(prepare_catalogue(normalize([{'name':'terminal'}],ToolOrigin.MCP,'mcp'),StaticClassifier('mcp')))
        self.server = create_http_server(self.service, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever,kwargs={'poll_interval':0.01},daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def http(self, method, path, body=None):
        connection = http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=10)
        try:
            data = json.dumps(body).encode() if body is not None else None
            connection.request(method,path,data,{'Content-Type':'application/json'})
            response = connection.getresponse()
            return response.status,json.loads(response.read())
        finally:
            connection.close()

    def body(self):
        return {'request_id':'http-test','tool':{'tool_origin':'HERMES_BUILTIN','mcp_server_id':None,
                'agent_id':'hermes','tool_name':'terminal'},'client':{'profile_schema_versions_supported':['1.1']}}

    def test_discover_full_catalogue_hash_and_pinned_resolve_match(self):
        status, active = self.http('GET','/v1/capability-profiles/catalogues/active?tool_origin=HERMES_BUILTIN&agent_id=hermes')
        self.assertEqual(status,200)
        status, catalogue = self.http('GET','/v1/capability-profiles/catalogues/'+active['catalogue_id'])
        self.assertEqual((status,catalogue['status']),(200,'CATALOGUE_FOUND'))
        self.assertEqual(digest({k:catalogue['snapshot'][k] for k in ('snapshot_schema_version','source','tools')}),active['metadata_hash'])
        body = self.body()
        body.update(snapshot_id=active['snapshot_id'],catalogue_id=active['catalogue_id'])
        status, result = self.http('POST','/v1/capability-profiles/resolve',body)
        self.assertEqual(status,200)
        self.assertEqual(result['profile'],catalogue['profiles'][0]['profile'])
        self.assertEqual(result['integrity'],catalogue['profiles'][0]['integrity'])
        self.assertIsNone(result['profile']['tool']['mcp_server_id'])

    def test_old_mcp_request_and_mixed_batch(self):
        body = self.body()
        body['tool'] = {'mcp_server_id':'mcp','tool_name':'terminal'}
        body['client']['profile_schema_versions_supported'] = ['1.0']
        status,legacy = self.http('POST','/v1/capability-profiles/resolve',body)
        self.assertEqual(status,200)
        self.assertEqual(legacy['profile']['profile_schema_version'],'1.0')
        batch = {'request_id':'batch','tools':[body['tool'], self.body()['tool'],
                 {'tool_origin':'HERMES_BUILTIN','agent_id':'hermes','tool_name':'missing'}],
                 'profile_schema_versions_supported':['1.1']}
        status, response = self.http('POST','/v1/capability-profiles/batch-resolve',batch)
        self.assertEqual(status,200)
        self.assertEqual([r['http_status'] for r in response['results']],[200,409,409])
        self.assertEqual(response['results'][0]['profile']['profile_schema_version'],'1.1')

    def test_snapshot_mismatch_schema_mismatch_missing_source_and_database_error(self):
        for field in ('snapshot_id','catalogue_id'):
            body = self.body()
            body[field] = 'wrong'
            status,error = self.http('POST','/v1/capability-profiles/resolve',body)
            self.assertEqual((status,error['error']['code']), (404,'CATALOGUE_NOT_FOUND') if field == 'catalogue_id' else (409,'SNAPSHOT_MISMATCH'))
        body = self.body()
        body['tool']['tool_schema_hash'] = 'sha256:'+'0'*64
        status,error = self.http('POST','/v1/capability-profiles/resolve',body)
        self.assertEqual((status,error['error']['code']),(409,'SCHEMA_MISMATCH'))
        body = self.body()
        body['tool']['agent_id'] = 'unregistered'
        status,error = self.http('POST','/v1/capability-profiles/resolve',body)
        self.assertEqual((status,error['error']['code']),(428,'METADATA_REQUIRED'))
        with patch.object(self.repo,'get_active',side_effect=RepositoryError('DB unavailable')):
            status,error = self.http('POST','/v1/capability-profiles/resolve',self.body())
        self.assertEqual((status,error['error']['cause_code']),(503,'REPOSITORY_ERROR'))

    def test_exact_version_and_catalogue_survive_replacement(self):
        old = self.hermes
        raw = copy.deepcopy(old['raw_metadata'])
        raw['tools'][0]['schema']['description'] += ' updated'
        new = self.repo.save_catalogue(prepare_catalogue(normalize(raw,ToolOrigin.HERMES_BUILTIN,'hermes'),StaticClassifier('hermes')))
        profile = old['profiles'][0]['profile']
        status,result = self.http('GET',f"/v1/capability-profiles/{profile['profile_id']}/versions/{profile['profile_version']}")
        self.assertEqual((status,result['profile']),(200,profile))
        status,result = self.http('GET','/v1/capability-profiles/catalogues/'+old['catalogue_id'])
        self.assertEqual((status,result['catalogue']['status']),(200,'INACTIVE'))
        status,result = self.http('POST','/v1/capability-profiles/resolve',self.body())
        self.assertEqual(result['catalogue_id'],new['catalogue_id'])

    def test_expiry_is_not_a_miss_and_readiness_does_not_classify(self):
        catalogue = copy.deepcopy(self.hermes)
        record = catalogue['profiles'][0]
        record['profile']['expires_at'] = '2000-01-01T00:00:00Z'
        record['integrity']['profile_digest'] = digest(record['profile'])
        with patch.object(self.repo,'get_active',return_value=catalogue):
            status,error = self.http('POST','/v1/capability-profiles/resolve',self.body())
        self.assertEqual((status,error['error']['code']),(410,'PROFILE_EXPIRED'))
        with patch.object(StaticClassifier,'classify_corpus',side_effect=AssertionError('runtime classification')):
            self.assertEqual(self.http('GET','/readyz')[0],200)
            self.assertEqual(self.http('POST','/v1/capability-profiles/resolve',self.body())[0],200)
        self.assertEqual(self.http('POST','/v1/capability-profiles/catalogues',{})[0],404)


if __name__ == '__main__':
    unittest.main()
