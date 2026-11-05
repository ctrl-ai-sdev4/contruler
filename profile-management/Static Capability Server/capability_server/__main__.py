import argparse
import logging
import sys
from pathlib import Path

from .api import create_http_server
from .service import build_service
from .settings import Settings


def main():
    # Python streams redirected to files may default to CP949 on Windows.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    defaults = Settings()
    parser = argparse.ArgumentParser(description="ARSF Static Capability Server: local P1 integration test")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--metadata", type=Path, default=defaults.metadata_path)
    parser.add_argument("--fixture-repository", type=Path, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--legacy-fixture-repository", type=Path, default=defaults.legacy_repository_path)
    parser.add_argument("--legacy-fixture", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--server-id", default=defaults.server_id)
    parser.add_argument("--mcp-server-version", default=None, help="Only set a version independently known to match the snapshot")
    parser.add_argument('--push-config', type=Path)
    parser.add_argument('--push-store', type=Path, default=Path('work/push-server/state.json'))
    args = parser.parse_args()
    if args.legacy_fixture and not args.fixture_repository:
        parser.error("--legacy-fixture requires --fixture-repository")
    settings = Settings(catalogue_mode=not args.legacy_fixture, metadata_path=args.metadata,
                        legacy_repository_path=args.legacy_fixture_repository,
                        repository_path=args.fixture_repository or defaults.repository_path,
                        repository_backend="json-fixture" if args.fixture_repository else "postgres",
                        server_id=args.server_id, mcp_server_version=args.mcp_server_version)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    service = build_service(settings)
    push = None
    if args.push_config:
        import os
        from .push import PushStore, PushCatalogueRepository
        from .push_storage import read
        registrations = read(args.push_config, None)
        if settings.repository_backend == 'postgres':
            from .db_config import DatabaseSettings
            from .postgres_push import PostgresPushStore, PostgresPushCatalogueRepository
            push = PostgresPushStore(DatabaseSettings.load(), registrations, os.environ.get('CAPABILITY_PUSH_TOKEN'))
        else:
            push = PushStore(args.push_store, registrations, os.environ.get('CAPABILITY_PUSH_TOKEN'))
        if settings.catalogue_mode:
            wrapper = PostgresPushCatalogueRepository if settings.repository_backend == "postgres" else PushCatalogueRepository
            service.repository = wrapper(service.repository, push)
        else:
            from .push import PushAwareService
            service = PushAwareService(service, push)
    server = create_http_server(service, args.host, args.port, push=push)
    logging.info("Listening at http://%s:%s%s", args.host, server.server_port, "/v1/capability-profiles/resolve")
    if settings.catalogue_mode:
        logging.info("ACTIVE catalogue lookup; repository: %s", settings.repository_backend)
    else:
        logging.info("Legacy fixture mode; metadata: %s", settings.metadata_path)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        if push: push.close()


if __name__ == "__main__":
    main()
