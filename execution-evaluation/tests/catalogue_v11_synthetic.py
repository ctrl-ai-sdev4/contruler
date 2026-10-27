"""SYNTHETIC Catalogue / Profile Schema 1.1 responses, built for tests from the
AGREED CONTRACT TEXT (ARSF <-> Static Profile Server, 2026-10-27).

THIS IS NOT A GOLDEN FIXTURE. The Static Profile Server has not implemented
P8/P9 or issued a 1.1 Golden Fixture yet; nothing here came from that server.
The `catalogue`/`snapshot` key spellings `source` and `classifier` are this
repository's reading of the agreed message, pending the server's fixture.

INDEPENDENT RECIPES. Every hash below is computed with hashlib/json directly
from the contract wording -- deliberately NOT through
capability_supply.hashing_v11 -- so a recipe mistake on either side shows up
as a failing test instead of agreeing with itself.

The core_result entries come from classifying the synthetic snapshot ONCE in
the test harness (as the 1.0 tests do); the code path under test never
classifies.
"""

from __future__ import annotations

import copy
import hashlib
import json

SERVER_ID = "google_workspace"
SERVER_VERSION = "1.26.2"
CLASSIFIER = {"name": "ctrlai-static-classifier", "version": "SYNTHETIC-1"}
ISSUED_AT = "2026-10-27T00:00:00Z"
PROFILE_VERSION_KEYS = ("profile_schema_version", "tool", "snapshot_id",
                        "catalogue_id", "metadata_hash", "classifier",
                        "core_result")


def cdigest(value) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True,
                     separators=(",", ":"), allow_nan=False).encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def schema_hash(tool) -> str:
    return cdigest({"inputSchema": tool.get("inputSchema", tool.get("input_schema")),
                    "outputSchema": tool.get("outputSchema", tool.get("output_schema"))})


def normalized(tools):
    """Name-sorted deep copy. No schema is added, removed or re-ordered."""
    return sorted(copy.deepcopy(list(tools)), key=lambda t: t["name"])


def reseal(entry):
    """Recompute profile_version and profile_digest after a deliberate edit,
    so a test isolates ONE disagreement instead of tripping the digest."""
    profile = entry["profile"]
    profile["profile_version"] = cdigest({k: profile[k] for k in PROFILE_VERSION_KEYS})
    entry["integrity"]["profile_digest"] = cdigest(profile)
    return entry


def build(tools, core_by_name, *, catalogue_id="cat-SYN-A", snapshot_id="snap-SYN-A",
          server=SERVER_ID, server_version=SERVER_VERSION, classifier=None,
          expires_at=None):
    """{"active": ACTIVE body, "p8": P8 body} for one synthetic catalogue."""
    classifier = dict(classifier or CLASSIFIER)
    tools = normalized(tools)
    source = {"tool_origin": "MCP", "mcp_server_id": server,
              "mcp_server_version": server_version}
    metadata_hash = cdigest({"snapshot_schema_version": "1.0", "source": source,
                             "tools": tools})
    snapshot = {"snapshot_id": snapshot_id, "snapshot_schema_version": "1.0",
                "source": copy.deepcopy(source), "tools": tools,
                "metadata_hash": metadata_hash}
    catalogue = {"catalogue_id": catalogue_id, "snapshot_id": snapshot_id,
                 "metadata_hash": metadata_hash, "source": copy.deepcopy(source),
                 "classifier": classifier, "profile_schema_version": "1.1",
                 "tool_count": len(tools), "status": "ACTIVE"}
    profiles = []
    for tool in tools:
        core = copy.deepcopy(core_by_name[tool["name"]])
        profile = {
            "profile_schema_version": "1.1",
            "profile_id": "cap-" + cdigest([server, tool["name"]]).split(":", 1)[1],
            "tool": {"tool_origin": "MCP", "mcp_server_id": server,
                     "tool_name": tool["name"], "tool_schema_hash": schema_hash(tool)},
            "snapshot_id": snapshot_id, "catalogue_id": catalogue_id,
            "metadata_hash": metadata_hash,
            "capability": {axis: {**copy.deepcopy(d), "state": d["fill_state"],
                                  "source": "metadata.classifier"}
                           for axis, d in core["detail"].items()},
            "classifier": dict(classifier), "issued_at": ISSUED_AT,
            "expires_at": expires_at, "core_result": core}
        profiles.append(reseal({"profile": profile, "integrity": {
            "digest_algorithm": "SHA-256", "profile_digest": None,
            "signature_status": "NOT_CONFIGURED", "key_id": None, "signature": None}}))
    return {"active": {"catalogue": copy.deepcopy(catalogue)},
            "p8": {"catalogue": copy.deepcopy(catalogue), "snapshot": snapshot,
                   "profiles": profiles}}


def rehash_snapshot(p8, active=None):
    """After a deliberate snapshot edit: recompute metadata_hash everywhere
    (snapshot, catalogue, profiles, optionally ACTIVE) and reseal profiles."""
    snap = p8["snapshot"]
    mh = cdigest({k: snap[k] for k in ("snapshot_schema_version", "source", "tools")})
    snap["metadata_hash"] = mh
    p8["catalogue"]["metadata_hash"] = mh
    if active is not None:
        active["catalogue"]["metadata_hash"] = mh
    for entry in p8["profiles"]:
        entry["profile"]["metadata_hash"] = mh
        reseal(entry)
    return mh
