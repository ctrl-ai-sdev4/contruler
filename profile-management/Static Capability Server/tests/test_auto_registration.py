"""Automatic discovery without source lists, using isolated stores and real HTTP."""
import copy
import json
import sys
import tempfile
import threading
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from capability_server.api import create_http_server
from capability_server.catalogue_repository import JsonCatalogueRepository
from capability_server.catalogue_service import CatalogueService
from capability_server.push import PushStore, PushCatalogueRepository, PushError
from capability_server.push_contract import source_key

MODULE = Path(__file__).resolve().parents[2] / 'Metadata Module for Hermes'
sys.path.insert(0, str(MODULE))
from metadata_bridge import Bridge
from metadata_bridge.publisher import HttpPublisher

TOKEN = 'isolated-test-only-token-for-auto-push'
CONFIG = {'mode': 'auto', 'publishers': {
    'test': {'publisher_epoch': 'epoch'}, 'other': {'publisher_epoch': 'epoch'}}}


def make_event(seq=1, source_id='new_mcp', publisher='test', status=None):
    event = {'delivery_schema_version': '1.0', 'event_id': str(uuid.uuid4()),
             'publisher_id': publisher, 'publisher_epoch': 'epoch', 'source_sequence': seq,
             'source': {'tool_origin': 'MCP', 'mcp_server_id': source_id, 'source_version': None},
             'trigger': 'TEST', 'collected_at': datetime.now(timezone.utc).isoformat()}
    if status:
        event.update(event_type='SOURCE_STATUS', status=status)
    else:
        event.update(event_type='TOOL_SNAPSHOT', snapshot_complete=True, normalizer_version='prototype-1',
                     declared_tool_count=1, raw_metadata=[{'name': 'read_item', 'description': 'Read a file'}])
    return event


class AutoRegistrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'server/state.json'
        self.store = PushStore(self.path, CONFIG, TOKEN)
        self.addCleanup(lambda: self.store.close())

    def send(self, event):
        return self.store.apply(event, event['event_type'])

    def test_new_source_restart_duplicate_and_status_lifecycle(self):
        event = make_event()
        ack = self.send(event)
        key = source_key(event['source'])
        self.assertEqual(self.store.state()['registrations'][key]['publisher_id'], 'test')
        self.store.close()
        self.store = PushStore(self.path, CONFIG, TOKEN)
        self.assertEqual(self.send(event), ack)
        self.send(make_event(2, status='DISCONNECTED'))
        self.assertFalse(self.store.state()['sources'][key]['available'])
        self.assertEqual(self.send(make_event(3))['result'], 'NO_CHANGE')
        self.assertTrue(self.store.state()['sources'][key]['available'])

    def test_unknown_publisher_epoch_and_source_owner_conflict_do_not_write(self):
        self.send(make_event())
        before = self.store.state()
        for event, code in [(make_event(2, publisher='unknown'), 'PUBLISHER_FORBIDDEN'),
                            (make_event(2, publisher='other'), 'SOURCE_OWNER_CONFLICT')]:
            with self.assertRaises(PushError) as caught:
                self.send(event)
            self.assertEqual(caught.exception.code, code)
        wrong = make_event(2)
        wrong['publisher_epoch'] = 'new-epoch'
        with self.assertRaises(PushError) as caught:
            self.send(wrong)
        self.assertEqual(caught.exception.code, 'EPOCH_CONFLICT')
        self.assertEqual(self.store.state(), before)

    def test_failed_classification_does_not_claim_source(self):
        with patch('capability_server.push.StaticClassifier.check_ready', side_effect=RuntimeError('unready')):
            with self.assertRaises(RuntimeError):
                self.send(make_event())
        self.assertNotIn('registrations', self.store.state())
        self.send(make_event(publisher='other'))

    def test_first_status_or_empty_snapshot_is_registered_but_unavailable(self):
        self.send(make_event(status='COLLECTION_FAILED'))
        empty = make_event(source_id='empty')
        empty.update(raw_metadata=[], declared_tool_count=0)
        self.send(empty)
        self.assertTrue(self.store.state()['registrations'])
        self.assertTrue(all(not source['available'] for source in self.store.state()['sources'].values()))

    def test_static_mode_migration_preserves_owner_and_sequence(self):
        event = make_event()
        self.store.close()
        self.store = PushStore(self.path, {source_key(event['source']): {
            'publisher_id': 'test', 'publisher_epoch': 'epoch'}}, TOKEN)
        ack = self.send(event)
        self.store.close()
        self.store = PushStore(self.path, CONFIG, TOKEN)
        with self.assertRaises(PushError) as caught:
            self.send(make_event(2, publisher='other'))
        self.assertEqual(caught.exception.code, 'SOURCE_OWNER_CONFLICT')
        self.assertEqual(self.send(event), ack)
        self.send(make_event(2))
        with self.assertRaises(PushError):
            self.send(make_event(1))

    def test_real_module_http_discovers_two_unlisted_sources_and_reads_profiles(self):
        fallback = JsonCatalogueRepository(Path(self.temp.name) / 'fallback.json')
        service = CatalogueService(PushCatalogueRepository(fallback, self.store))
        server = create_http_server(service, port=0, push=self.store)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            bridge = Bridge(Path(self.temp.name) / 'module', 'test', 'epoch')
            for name in ['previously_unknown', 'another_new_mcp']:
                event = make_event(source_id=name)
                bridge.enqueue_snapshot(event['source'], event['raw_metadata'],
                                        snapshot_complete=True, collection_generation=1)
            sender = HttpPublisher('http://127.0.0.1:' + str(server.server_port), TOKEN)
            while bridge.deliver_once(sender):
                pass
            self.assertTrue(all(row['state'] == 'ACKNOWLEDGED' for row in bridge.inspect()['events']))
            for name in ['previously_unknown', 'another_new_mcp']:
                catalogue = service.repository.get_active('MCP', name)
                self.assertEqual(catalogue['tool_count'], 1)
        finally:
            server.shutdown()
            worker.join(timeout=5)
            server.server_close()
