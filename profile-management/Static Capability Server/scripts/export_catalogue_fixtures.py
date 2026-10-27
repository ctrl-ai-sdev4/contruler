"""Export reproducible ARSF consumer fixtures from the complete built-in corpus."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from capability_server.catalogue import prepare_catalogue
from capability_server.classifier import StaticClassifier
from capability_server.metadata_normalizer import load_snapshot
from capability_server.models import ToolOrigin
from capability_server.postgres_repository import record_to_row
from capability_server.settings import ROOT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--contracts-dir', type=Path, default=ROOT / 'tests/fixtures/contracts')
    args = parser.parse_args()
    snapshot = load_snapshot(ROOT / 'Hermes_v0.22.2_Builtin_Tool_Registry.json', ToolOrigin.HERMES_BUILTIN, 'hermes')
    catalogue = prepare_catalogue(snapshot,StaticClassifier('hermes'))
    raw = {t['name']:t for t in snapshot.raw_metadata['tools']}
    normalized = {t['name']:t for t in snapshot.tools}
    records = {r['profile']['tool']['tool_name']:r for r in catalogue['profiles']}
    examples = []
    for name in ('terminal','web_search','annotate_preview'):
        record = records[name]
        row = record_to_row(record)
        row = {k: v.isoformat().replace('+00:00','Z') if isinstance(v,datetime) else v for k,v in row.items()}
        examples.append({'raw_tool':raw[name],'normalized_tool':normalized[name],'profile_record':record,'database_row':row,
                         'resolve_request':{'request_id':'fixture-'+name,'catalogue_id':catalogue['catalogue_id'],
                             'snapshot_id':snapshot.snapshot_id,'tool':record['profile']['tool'],
                             'client':{'profile_schema_versions_supported':['1.1']}},
                         'resolve_response':{'request_id':'fixture-'+name,'status':'PROFILE_FOUND','source':'repository',
                             'catalogue_id':catalogue['catalogue_id'],'snapshot_id':snapshot.snapshot_id,**record}})
    document = {'note':'Static source-code registry fixture, not a live Hermes registry; classified as a full 83-tool corpus.',
                'catalogue_id':catalogue['catalogue_id'],'snapshot_id':snapshot.snapshot_id,
                'metadata_hash':snapshot.metadata_hash,'metadata':catalogue['metadata'],'examples':examples}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(document,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    export_contracts(args.contracts_dir)
    print('Exported representative records and complete MCP/Hermes Schema 1.1 catalogues.')


def export_contracts(output):
    from capability_server.catalogue_repository import JsonCatalogueRepository
    from capability_server.catalogue_service import CatalogueService
    def write(path, value):
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    with tempfile.TemporaryDirectory(prefix='schema11-export-') as folder:
        repository = JsonCatalogueRepository(Path(folder)/'catalogues.json')
        service = CatalogueService(repository)
        for origin, source_id, filename, group, catalogue_name, names in (
            (ToolOrigin.MCP,'google_workspace','google_workspace_tools.json','mcp','google_workspace',('send_gmail_message',)),
            (ToolOrigin.HERMES_BUILTIN,'hermes','Hermes_v0.22.2_Builtin_Tool_Registry.json','hermes','hermes_builtin',('annotate_preview','terminal','web_search'))):
            snapshot = load_snapshot(ROOT/filename,origin,source_id)
            saved = repository.save_catalogue(prepare_catalogue(snapshot,StaticClassifier(source_id)))
            write(output/'catalogues'/(catalogue_name+'.catalogue-1.1.json'),service.catalogue(saved['catalogue_id']))
            entries = snapshot.raw_metadata.get('tools') if isinstance(snapshot.raw_metadata,dict) else snapshot.raw_metadata
            raw = {t['name']:t for t in entries}
            tools = {t['name']:t for t in snapshot.tools}
            records = {r['profile']['tool']['tool_name']:r for r in saved['profiles']}
            for name in names:
                write(output/group/(name+'.raw.json'),raw[name])
                write(output/group/(name+'.normalized.json'),tools[name])
                write(output/group/(name+'.profile-1.1.json'),records[name])


if __name__ == '__main__':
    main()
