"""Explicit ARSF <-> Static Profile Server Catalogue 1.1 joint DIAGNOSTIC.

DEVELOPMENT / CONTRACT-CHECK TOOL, not a production path (2026-10-30). The
production consumer (`catalogue_v11.accept_catalogue`) TRUSTS the server's
static content and recomputes none of its hashes. This tool still tallies
how many served identifiers recompute with `hashing_v11` -- useful when the
two teams compare contract recipes -- and nothing in the Runtime API imports
it or depends on its result.

    python -B -m capability_supply.joint_verify --p8 PATH (--p9 PATH | --server URL)
    python -B -m capability_supply.joint_verify --server URL

Every input is NAMED on the command line; there is no default fixture and no
substitution by a synthetic one. With --server, P9 and P8 are fetched over
real HTTP (P8 by the exact catalogue_id P9 returned). The files are read
byte for byte and never written. Output is a summary (counts, identifier
prefixes, recomputation tallies) -- never a profile body.

Exit 0 = the catalogue was accepted whole; 1 = refused (the reason is printed);
2 = usage error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from . import hashing_v11 as h11
from .catalogue_v11 import (fetch_accepted_catalogue, get_active, accept_active,
                            accept_catalogue)
from .errors import ProfileSupplyError


def _summary(active, p8, verified, p8_sha):
    profiles = p8["profiles"] if p8 is not None else None
    tally = None
    if profiles is not None:
        snap = {t["name"]: t for t in p8["snapshot"]["tools"]}
        tally = {"tool_schema_hash": 0, "profile_id": 0, "profile_version": 0, "profile_digest": 0}
        for e in profiles:
            p, name = e["profile"], e["profile"]["tool"]["tool_name"]
            tally["tool_schema_hash"] += p["tool"]["tool_schema_hash"] == h11.tool_schema_hash(snap[name])
            tally["profile_id"] += p["profile_id"] == h11.profile_id(p["tool"]["mcp_server_id"], name)
            tally["profile_version"] += p["profile_version"] == h11.profile_version(p)
            tally["profile_digest"] += e["integrity"]["profile_digest"] == h11.profile_digest(p)
    return {"result": "VERIFIED",
            "catalogue_id": verified.catalogue_id[:20] + "...",
            "snapshot_id": verified.snapshot_id[:21] + "...",
            "metadata_hash_recomputed": verified.metadata_hash[:23] + "...",
            "source": dict(verified.source), "classifier": verified.classifier,
            "p9_status": active.get("status"),
            "tools": len(verified.tools), "profiles": len(verified.entries),
            "unique_tool_names": len({t["name"] for t in verified.tools}),
            "recomputed_equal": tally, "p8_sha256": p8_sha}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -B -m capability_supply.joint_verify")
    ap.add_argument("--p8", type=Path, help="P8 response body (e.g. the server's Golden Fixture)")
    ap.add_argument("--p9", type=Path, help="P9 response body")
    ap.add_argument("--server", help="Static Profile Server base URL (real HTTP P9 and/or P8)")
    ap.add_argument("--mcp-server-id", default="google_workspace")
    ap.add_argument("--timeout", type=float, default=30.0)
    args = ap.parse_args(argv)
    if args.p9 is None and args.server is None:
        ap.error("name --p9 PATH or --server URL; there is no default")
    if args.p8 is None and args.server is None:
        ap.error("name --p8 PATH or --server URL; there is no default")
    try:
        raw9 = (args.p9.read_bytes() if args.p9 is not None
                else json.dumps(get_active(args.server, mcp_server_id=args.mcp_server_id,
                                           timeout=args.timeout)).encode())
        active = accept_active(json.loads(raw9), mcp_server_id=args.mcp_server_id)
        if args.p8 is not None:
            raw8 = args.p8.read_bytes()
            p8 = json.loads(raw8)
            verified = accept_catalogue(active, p8, mcp_server_id=args.mcp_server_id)
            p8_sha = hashlib.sha256(raw8).hexdigest()
        else:
            verified, p8, p8_sha = fetch_accepted_catalogue(
                args.server, active, mcp_server_id=args.mcp_server_id,
                timeout=args.timeout), None, None
    except ProfileSupplyError as exc:
        print(json.dumps({"result": "REFUSED", "error": type(exc).__name__, "reason": str(exc)[:300]}))
        return 1
    print(json.dumps(_summary(active, p8, verified, p8_sha), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
