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
    parser.add_argument("--server-id", default=defaults.server_id)
    parser.add_argument("--mcp-server-version", default=None, help="Only set a version independently known to match the snapshot")
    args = parser.parse_args()
    settings = Settings(metadata_path=args.metadata,
                        repository_path=args.fixture_repository or defaults.repository_path,
                        repository_backend="json-fixture" if args.fixture_repository else "postgres",
                        server_id=args.server_id, mcp_server_version=args.mcp_server_version)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    server = create_http_server(build_service(settings), args.host, args.port)
    logging.info("Listening at http://%s:%s%s", args.host, server.server_port, "/v1/capability-profiles/resolve")
    logging.info("Metadata: %s; repository: %s; server identity: %s",
                 settings.metadata_path, settings.repository_backend, settings.server_id)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
