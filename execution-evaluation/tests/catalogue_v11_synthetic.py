"""SYNTHETIC Catalogue / Profile Schema 1.1 responses, built for tests in the
SHAPE THE STATIC PROFILE SERVER ACTUALLY SERVES (server main, commit 86c2b48:
catalogue_service.active / .catalogue, catalogue.prepare_catalogue,
profiles.build_catalogue_record):

  * P9 is FLAT (catalogue_id, ..., classifier_name, classifier_version, ...,
    tool_origin, active) -- not {"catalogue": {...}};
  * P8 is {"status": "CATALOGUE_FOUND", "catalogue": <header>, "snapshot",
    "profiles"}; the header names the classifier as classifier_name /
    classifier_version, each profile as classifier {"name", "version"}.

THIS IS NOT THE SERVER'S GOLDEN FIXTURE. The server-issued Golden Fixture is
read in place by tests/test_catalogue_v11_golden.py; nothing here came from
the server, and no test substitutes this module for that fixture.

INDEPENDENT RECIPES. Every hash and identifier below is computed with
hashlib/json directly from the contract wording -- deliberately NOT through
capability_supply.hashing_v11 -- so a recipe mistake on either side shows up
as a failing test instead of agreeing with itself.
"""

from __future__ import annotations

import copy
import hashlib
import json

SERVER_ID = "google_workspace"
SERVER_VERSION = "1.26.2"
CLASSIFIER = {"name": "ctrlai-static-classifier", "version": "SYNTHETIC-1"}
ISSUED_AT = "2026-10-27T00:00:00Z"
NORMALIZER_VERSION = "1.0"
PROFILE_VERSION_KEYS = ("profile_schema_version", "tool", "snapshot_id",
                        "catalogue_id", "metadata_hash", "classifier",
                        "core_result")
BINDING_KEYS = ("catalogue_id", "catalogue_version", "snapshot_id",
                "normalizer_version", "snapshot_schema_version", "source",
                "metadata_hash", "classifier_name", "classifier_version",
                "profile_schema_version", "tool_count", "profile_count")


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


def identities(source, metadata_hash, classifier, normalizer=NORMALIZER_VERSION):
    snapshot_id = "snap-" + cdigest({"metadata_hash": metadata_hash,
                                     "normalizer_version": normalizer}).split(":", 1)[1]
    version = cdigest({"source": source, "metadata_hash": metadata_hash,
                       "classifier": {"name": classifier["name"], "version": classifier["version"]},
                       "normalizer_version": normalizer, "profile_schema_version": "1.1"})
    return snapshot_id, version, "cat-" + version.split(":", 1)[1]


def reseal(entry):
    """Recompute profile_version and profile_digest after a deliberate edit,
    so a test isolates ONE disagreement instead of tripping the digest."""
    profile = entry["profile"]
    profile["profile_version"] = cdigest({k: profile[k] for k in PROFILE_VERSION_KEYS})
    entry["integrity"]["profile_digest"] = cdigest(profile)
    return entry


def p9_of(header):
    """P9 exactly as catalogue_service.active() builds it from a header."""
    return {**{k: copy.deepcopy(header[k]) for k in (*BINDING_KEYS, "status", "activated_at")},
            "tool_origin": header["source"]["tool_origin"], "active": True}


def build(tools, core_by_name, *, server=SERVER_ID, server_version=SERVER_VERSION,
          classifier=None, expires_at=None):
    """{"active": P9 body, "p8": P8 body} for one synthetic catalogue."""
    classifier = dict(classifier or CLASSIFIER)
    tools = normalized(tools)
    source = {"tool_origin": "MCP", "mcp_server_id": server,
              "mcp_server_version": server_version}
    metadata_hash = cdigest({"snapshot_schema_version": "1.0", "source": source,
                             "tools": tools})
    snapshot_id, version, catalogue_id = identities(source, metadata_hash, classifier)
    header = {"catalogue_id": catalogue_id, "catalogue_version": version,
              "snapshot_id": snapshot_id, "normalizer_version": NORMALIZER_VERSION,
              "snapshot_schema_version": "1.0", "source": copy.deepcopy(source),
              "metadata_hash": metadata_hash, "classifier_name": classifier["name"],
              "classifier_version": classifier["version"], "profile_schema_version": "1.1",
              "status": "ACTIVE", "created_at": ISSUED_AT, "activated_at": ISSUED_AT,
              "tool_count": len(tools), "profile_count": len(tools)}
    snapshot = {"snapshot_id": snapshot_id, "normalizer_version": NORMALIZER_VERSION,
                "metadata_hash": metadata_hash, "snapshot_schema_version": "1.0",
                "source": copy.deepcopy(source), "tools": tools}
    profiles = []
    for tool in tools:
        core = copy.deepcopy(core_by_name[tool["name"]])
        ptool = {"mcp_server_id": server, "tool_name": tool["name"],
                 "tool_schema_hash": schema_hash(tool), "tool_origin": "MCP"}
        if server_version is not None:
            ptool["mcp_server_version"] = server_version
        profile = {
            "profile_schema_version": "1.1",
            "profile_id": "cap-" + cdigest([server, tool["name"]]).split(":", 1)[1],
            "tool": ptool, "snapshot_id": snapshot_id, "catalogue_id": catalogue_id,
            "metadata_hash": metadata_hash,
            "capability": {axis: {**copy.deepcopy(d), "state": d["fill_state"],
                                  "source": "metadata.classifier"}
                           for axis, d in core["detail"].items()},
            "classifier": dict(classifier), "issued_at": ISSUED_AT,
            "expires_at": expires_at, "core_result": core}
        profiles.append(reseal({"profile": profile, "integrity": {
            "digest_algorithm": "SHA-256", "profile_digest": None,
            "signature_status": "NOT_CONFIGURED", "key_id": None, "signature": None}}))
    return {"active": p9_of(header),
            "p8": {"status": "CATALOGUE_FOUND", "catalogue": header,
                   "snapshot": snapshot, "profiles": profiles}}


def rehash_snapshot(p8, active=None):
    """After a deliberate snapshot edit: recompute metadata_hash and the
    identifiers that follow from it everywhere (snapshot, header, profiles,
    optionally P9), and reseal the profiles."""
    snap, head = p8["snapshot"], p8["catalogue"]
    mh = cdigest({k: snap[k] for k in ("snapshot_schema_version", "source", "tools")})
    sid, version, cid = identities(snap["source"], mh,
                                   {"name": head["classifier_name"], "version": head["classifier_version"]},
                                   head["normalizer_version"])
    snap.update(metadata_hash=mh, snapshot_id=sid)
    head.update(metadata_hash=mh, snapshot_id=sid, catalogue_version=version,
                catalogue_id=cid, source=copy.deepcopy(snap["source"]), tool_count=len(snap["tools"]))
    if active is not None:
        active.update(metadata_hash=mh, snapshot_id=sid, catalogue_version=version,
                      catalogue_id=cid, source=copy.deepcopy(snap["source"]),
                      tool_count=len(snap["tools"]))
    for entry in p8["profiles"]:
        entry["profile"].update(metadata_hash=mh, snapshot_id=sid, catalogue_id=cid)
        reseal(entry)
    return mh
