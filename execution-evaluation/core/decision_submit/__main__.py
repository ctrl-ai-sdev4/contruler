"""Explicit verification entry point: ARSF /d1 -> Decision HTTP, once.

    ARSF_PEI_AUTH_TOKEN=...   (ARSF read token, for GET /d1)
    ARSF_DECISION_API_TOKEN=... (Decision service token, for POST)
    python -B -m decision_submit --evaluation-id eval-... \
        [--arsf-url http://127.0.0.1:8200] [--decision-url http://127.0.0.1:8002]

Run from `core/`. It reads the D1 for ONE evaluation with the ARSF read
token, POSTs those exact bytes to the Decision server with the Decision token,
checks the ACK, and prints a JSON summary: outcome labels, HTTP statuses,
error codes, correlation ids, body size and SHA-256. Never a token, never the
D1 body, never a Decision. Nothing is retried; nothing is written to ARSF's
state. Exit status: 0 ACCEPTED, 1 Decision side refused or failed, 2 the D1
could not be read from ARSF, 64 usage/configuration error.

ACCEPTED is a receipt. It is not an ALLOW and not permission to run the tool.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys

import httpx

from .client import (NOT_PERMISSION, Timeouts, check_base_url, fetch_d1,
                     submit_d1)

ENV_ARSF_TOKEN = "ARSF_PEI_AUTH_TOKEN"
ENV_DECISION_TOKEN = "ARSF_DECISION_API_TOKEN"
ENV_ARSF_URL = "ARSF_RUNTIME_API_URL"
ENV_DECISION_URL = "ARSF_DECISION_API_URL"


def run(evaluation_id: str, *, arsf_url: str, arsf_token: str,
        decision_url: str, decision_token: str,
        timeouts: Timeouts = Timeouts(),
        arsf_client: httpx.Client | None = None,
        decision_client: httpx.Client | None = None) -> tuple[int, dict]:
    """The whole path, returning (exit status, summary). Clients may be
    injected (tests); otherwise each side gets its own short-lived client
    that never follows redirects."""
    if not arsf_token or not decision_token:
        raise ValueError(f"both {ENV_ARSF_TOKEN} and {ENV_DECISION_TOKEN} "
                         "are required")
    if arsf_token == decision_token:
        raise ValueError("the ARSF read token and the Decision service token "
                         "must differ: one service's credential is never "
                         "sent to the other")
    own = []
    if arsf_client is None:
        arsf_client = httpx.Client(follow_redirects=False, trust_env=False)
        own.append(arsf_client)
    if decision_client is None:
        decision_client = httpx.Client(follow_redirects=False, trust_env=False)
        own.append(decision_client)
    try:
        fetched = fetch_d1(arsf_client, arsf_url, evaluation_id,
                           token=arsf_token, timeouts=timeouts)
        summary = {"evaluation_id": evaluation_id, "arsf_d1": fetched.summary()}
        if not fetched.ok:
            summary["decision_submission"] = None
            return 2, summary
        result = submit_d1(decision_client, decision_url, fetched.body,
                           token=decision_token, timeouts=timeouts)
        summary["decision_submission"] = result.as_dict()
        summary["note"] = NOT_PERMISSION
        return (0 if result.accepted else 1), summary
    finally:
        for client in own:
            client.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -B -m decision_submit",
        description="Read one evaluation's D1 from ARSF and submit it, "
                    "unchanged, to the Decision HTTP API (verification "
                    "path; not a production integration).")
    parser.add_argument("--evaluation-id", required=True)
    parser.add_argument("--arsf-url", default=os.environ.get(
        ENV_ARSF_URL, "http://127.0.0.1:8200"))
    parser.add_argument("--decision-url", default=os.environ.get(
        ENV_DECISION_URL, "http://127.0.0.1:8002"))
    parser.add_argument("--connect-timeout", type=float, default=2.0)
    parser.add_argument("--read-timeout", type=float, default=5.0)
    parser.add_argument("--allow-insecure-http", action="store_true",
                        help="permit plain http to a non-loopback host")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        arsf_url = check_base_url(args.arsf_url,
                                  allow_insecure_http=args.allow_insecure_http)
        decision_url = check_base_url(
            args.decision_url, allow_insecure_http=args.allow_insecure_http)
        for value in (args.connect_timeout, args.read_timeout):
            if not (0 < value <= 60):
                raise ValueError("timeouts must be in (0, 60] seconds")
        status, summary = run(
            args.evaluation_id, arsf_url=arsf_url,
            arsf_token=os.environ.get(ENV_ARSF_TOKEN, ""),
            decision_url=decision_url,
            decision_token=os.environ.get(ENV_DECISION_TOKEN, ""),
            timeouts=Timeouts(connect=args.connect_timeout,
                              read=args.read_timeout,
                              write=args.read_timeout))
    except ValueError as exc:
        print(json.dumps({"error": "CONFIGURATION", "message": str(exc)}),
              file=sys.stderr)
        return 64
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return status


if __name__ == "__main__":
    sys.exit(main())
