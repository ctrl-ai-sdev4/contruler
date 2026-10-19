"""Explicit development entry point. Importing this package opens no socket.

    python -B -m runtime_api [--host 127.0.0.1] [--port 8200]

Loopback by default, one process, one worker. This is the stage-P0 reception
boundary for development; it is NOT an authenticated, internet-facing
production server, and binding it beyond loopback is an operator's deliberate
choice, not a default.
"""

import argparse
import logging

import uvicorn

from .app import create_app


def main() -> None:
    parser = argparse.ArgumentParser(
        description="ARSF Runtime API, stage P0 (reception only)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8200)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    uvicorn.run(create_app(), host=args.host, port=args.port, workers=1,
                log_level="info")


if __name__ == "__main__":
    main()
