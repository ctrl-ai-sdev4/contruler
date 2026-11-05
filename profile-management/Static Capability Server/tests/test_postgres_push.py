"""Real Push/DB contract tests in disposable localhost databases only."""
import copy
import json
import os
import sys
import tempfile
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from psycopg import sql
from capability_server.settings import ROOT
from capability_server.postgres_push import PostgresPushStore, PostgresPushCatalogueRepository
from capability_server.push import PushCatalogueRepository, PushError
from capability_server.push_contract import source_key
from capability_server.catalogue_service import CatalogueService
from capability_server.api import create_http_server
from capability_server.errors import RepositoryError
from test_postgres_catalogues import LocalSettings, BASE_SCHEMA

TOKEN = 'local-test-only-token-not-a-secret'
MODULE = Path('C:/KISIA/Metadata Module for Hermes')

@unittest.skipUnless(os.environ.get('CAPABILITY_TEST_PG_PORT'), 'isolated PostgreSQL not requested')
class PostgresPushTests(unittest.TestCase):
    def setUp(self):
        name = 'push_test_' + uuid.uuid4().hex
        with LocalSettings('postgres').connect() as c:
            c.autocommit = True
            c.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
        self.settings = LocalSettings(name)
        with self.settings.connect() as c:
            c.execute(BASE_SCHEMA)
        for filename in ['003_snapshot_catalogues.sql', '004_catalogue_1_1_contract.sql', '005_postgres_push.sql']:
            with self.settings.connect() as c:
                c.execute((ROOT/'migrations'/filename).read_text(encoding='utf-8-sig'))
        self.source = {'tool_origin':'MCP', 'mcp_server_id':'push-test', 'source_version':None}
        self.reg = {source_key(self.source):{'publisher_id':'test', 'publisher_epoch':'epoch'}}
        self.store = PostgresPushStore(self.settings, self.reg, TOKEN)

    def event(self, seq=1, raw=None, status=None):
        event = {'delivery_schema_version':'1.0', 'event_id':str(uuid.uuid4()), 'publisher_id':'test',
                 'publisher_epoch':'epoch', 'source_sequence':seq, 'source':self.source,
                 'trigger':'TEST', 'collected_at':datetime.now(timezone.utc).isoformat()}
        if status:
            event.update(event_type='SOURCE_STATUS', status=status)
        else:
            raw = raw if raw is not None else [{'name':'read_item','description':'Read a file','inputSchema':{'type':'object'}}]
            event.update(event_type='TOOL_SNAPSHOT', snapshot_complete=True, normalizer_version='prototype-1',
                         declared_tool_count=len(raw), raw_metadata=raw)
        return event

    def send(self, event):
        return self.store.apply(event, event['event_type'])

    def counts(self):
        with self.settings.connect() as c:
            return tuple(c.execute('SELECT count(*) FROM public.'+table).fetchone()[0]
                         for table in ['metadata_snapshots','capability_catalogues','static_capability_profiles'])

    def test_restart_duplicate_and_cross_process_serialization(self):
        event = self.event()
        other = PostgresPushStore(self.settings, self.reg, TOKEN)
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda store: store.apply(event, 'TOOL_SNAPSHOT'), [self.store, other]))
        self.assertEqual(replies[0], replies[1])
        self.assertEqual(replies[0]['storage_backend'], 'postgres-push')
        self.assertEqual(self.counts(), (1,1,1))
        self.assertEqual(PostgresPushStore(self.settings,self.reg,TOKEN).apply(event,'TOOL_SNAPSHOT'), replies[0])
        conflict = copy.deepcopy(event); conflict['trigger'] = 'CHANGED'
        with self.assertRaises(PushError): self.send(conflict)
        with self.assertRaises(PushError): self.send(self.event())

    def test_disconnect_empty_reconnect_and_previous_version(self):
        original = self.send(self.event())
        self.send(self.event(2,status='DISCONNECTED'))
        self.assertIsNone(self.store.repository.get_active('MCP','push-test'))
        self.send(self.event(3))
        self.assertEqual(self.store.repository.get_active('MCP','push-test')['catalogue_id'], original['catalogue_id'])
        changed = self.send(self.event(4,raw=[{'name':'write_item','description':'Write a file'}]))
        self.assertNotEqual(changed['catalogue_id'],original['catalogue_id'])
        self.send(self.event(5))
        self.assertEqual(self.store.repository.get_active('MCP','push-test')['catalogue_id'],original['catalogue_id'])
        self.assertEqual(self.store.repository.get_catalogue(changed['catalogue_id'])['status'],'INACTIVE')
        self.send(self.event(6,raw=[]))
        self.assertIsNone(self.store.repository.get_active('MCP','push-test'))
        self.assertEqual(self.counts(), (2,2,2))

    def test_catalogue_and_delivery_ack_rollback_together(self):
        event = self.event()
        original = self.store.repository.save_catalogue
        def fail_after_save(*args, **kwargs):
            original(*args, **kwargs)
            raise RuntimeError('Injected storage failure')
        with patch.object(self.store.repository, 'save_catalogue', side_effect=fail_after_save):
            with self.assertRaises(RepositoryError): self.send(event)
        self.assertEqual(self.counts(), (0,0,0))
        self.assertEqual(self.store.state()['events'], {})
        self.send(event)
        self.assertEqual(self.counts(), (1,1,1))

    def test_real_module_http_two_sources_and_db_readback(self):
        sys.path.insert(0,str(MODULE))
        from metadata_bridge import Bridge
        from metadata_bridge.publisher import HttpPublisher
        sources=[({'tool_origin':'MCP','mcp_server_id':'google_workspace','source_version':None},'google_workspace_tools.json',123),
                 ({'tool_origin':'HERMES_BUILTIN','agent_id':'hermes','source_version':'0.22.2'},'Hermes_v0.22.2_Builtin_Tool_Registry.json',83)]
        self.store.registrations = {source_key(s):{'publisher_id':'test','publisher_epoch':'epoch'} for s,_,_ in sources}
        service = CatalogueService(PostgresPushCatalogueRepository(self.store.repository,self.store))
        server = create_http_server(service,port=0,push=self.store)
        thread = threading.Thread(target=server.serve_forever,daemon=True); thread.start()
        try:
            with tempfile.TemporaryDirectory(dir=ROOT/'work') as directory:
                bridge = Bridge(Path(directory),'test','epoch')
                for source,filename,_ in sources:
                    bridge.enqueue_snapshot(source,json.loads((MODULE/filename).read_text(encoding='utf-8-sig')),snapshot_complete=True,collection_generation=1)
                publisher = HttpPublisher('http://127.0.0.1:'+str(server.server_port),TOKEN)
                while bridge.deliver_once(publisher): pass
                self.assertTrue(all(r['state']=='ACKNOWLEDGED' for r in bridge.inspect()['events']))
            self.assertEqual(self.counts(), (2,2,206))
            restarted = PostgresPushStore(self.settings,self.store.registrations,TOKEN)
            for source,_,count in sources:
                source_id=source.get('mcp_server_id') or source['agent_id']
                cat=restarted.repository.get_active(source['tool_origin'],source_id)
                self.assertEqual(cat['tool_count'],count)
                self.assertEqual(len(cat['profiles']),count)
                self.assertEqual(service.catalogue(cat['catalogue_id'])['status'],'CATALOGUE_FOUND')
        finally:
            server.shutdown(); thread.join(); server.server_close()
