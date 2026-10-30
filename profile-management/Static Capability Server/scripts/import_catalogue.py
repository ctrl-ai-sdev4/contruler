"""Offline/local ingestion command; deliberately no P7 HTTP endpoint."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from capability_server.catalogue import CatalogueImporter
from capability_server.models import ToolOrigin
from capability_server.service import build_service
from capability_server.settings import Settings


def main():
    parser = argparse.ArgumentParser(description='Atomically classify and activate a complete local metadata snapshot')
    parser.add_argument('--metadata', type=Path, required=True)
    parser.add_argument('--tool-origin', choices=[x.value for x in ToolOrigin], required=True)
    parser.add_argument('--source-id', required=True)
    parser.add_argument('--source-version')
    parser.add_argument('--fixture-repository', type=Path)
    args = parser.parse_args()
    settings = Settings(repository_backend='json-fixture' if args.fixture_repository else 'postgres',
                        repository_path=args.fixture_repository or Settings().repository_path)
    repository = build_service(settings).repository
    catalogue = CatalogueImporter(repository).import_local(args.metadata, ToolOrigin(args.tool_origin), args.source_id, args.source_version)
    print(json.dumps({key: catalogue[key] for key in ('catalogue_id', 'catalogue_version', 'snapshot_id',
          'metadata_hash', 'tool_count', 'profile_count', 'status')}, ensure_ascii=False))


if __name__ == '__main__':
    main()
