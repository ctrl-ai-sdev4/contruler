import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.request import Request,urlopen

MODULE=Path(__file__).resolve().parents[2]/'Metadata Module for Hermes'
sys.path.insert(0,str(MODULE))
from metadata_bridge import Bridge
from metadata_bridge.publisher import HttpPublisher
from capability_server.push import PushStore,PushCatalogueRepository
from capability_server.push_contract import source_key
from capability_server.catalogue_repository import JsonCatalogueRepository
from capability_server.catalogue_service import CatalogueService
from capability_server.api import create_http_server

class PathFixTests(unittest.TestCase):
 def test_real_module_http_and_catalogue_reads(self):
  root=Path(__file__).resolve().parents[1]/'work';root.mkdir(exist_ok=True)
  with tempfile.TemporaryDirectory(dir=root) as directory:
   directory=Path(directory)
   token='local-test-only-token-not-a-secret'
   sources=[({'tool_origin':'MCP','mcp_server_id':'google_workspace','source_version':None},'google_workspace_tools.json',123),({'tool_origin':'HERMES_BUILTIN','agent_id':'hermes','source_version':'0.22.2'},'Hermes_v0.22.2_Builtin_Tool_Registry.json',83)]
   push=PushStore(directory/'server/state.json',{source_key(s):{'publisher_id':'test','publisher_epoch':'epoch'} for s,_,_ in sources},token)
   service=CatalogueService(PushCatalogueRepository(JsonCatalogueRepository(directory/'fallback.json'),push))
   server=create_http_server(service,port=0,push=push)
   thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
   try:
    bridge=Bridge(directory/'module','test','epoch')
    publisher=HttpPublisher('http://127.0.0.1:'+str(server.server_port),token)
    for source,filename,count in sources:
     bridge.enqueue_snapshot(source,json.loads((MODULE/filename).read_text(encoding='utf-8-sig')),snapshot_complete=True,collection_generation=1)
    while bridge.deliver_once(publisher):pass
    self.assertTrue(all(row['state']=='ACKNOWLEDGED' for row in bridge.inspect()['events']))
    self.assertEqual(len(push.state()['events']),2)
    for source,_,count in sources:
     query='tool_origin='+source['tool_origin']+'&'+('agent_id=hermes' if source['tool_origin']=='HERMES_BUILTIN' else 'mcp_server_id=google_workspace')
     with urlopen('http://127.0.0.1:'+str(server.server_port)+'/v1/capability-profiles/catalogues/active?'+query) as response:
      body=json.load(response)
     self.assertEqual(body['tool_count'],count)
     self.assertEqual(body['profile_schema_version'],'1.1')
     self.assertEqual(service.catalogue(body['catalogue_id'])['status'],'CATALOGUE_FOUND')
   finally:
    server.shutdown();thread.join();server.server_close();push.close()
