"""Catalogue Snapshot / Profile Schema 1.1 hash recipes -- kept APART from the
1.0 recipes in hashing.py so neither version can drift into the other.

Agreed 1.1 contract (Static Profile Server <-> ARSF, 2026-10-27):

  canonical JSON   json.dumps(v, ensure_ascii=False, sort_keys=True,
                   separators=(",", ":"), allow_nan=False).encode("utf-8"),
                   digest "sha256:" + lowercase hex  -- the SAME rule as 1.0,
                   so `canonical_digest` is reused, not re-spelled.
  metadata_hash    over EXACTLY {snapshot_schema_version, source, tools} of the
                   normalized snapshot. snapshot_id, catalogue_id, request_id,
                   timestamps, the metadata_hash itself and normalizer_version
                   are NOT inputs. Nothing absent from the response is filled
                   in, and no array inside a tool schema is re-ordered.
  tool_schema_hash unchanged from 1.0: {"inputSchema", "outputSchema"} with a
                   missing schema hashed as null (the snapshot itself is never
                   given a fake empty schema).
  profile_id       unchanged from 1.0: "cap-" + sha256(canonical([server, tool])).
  profile_version  over EXACTLY the seven PROFILE_VERSION_KEYS below.
  profile_digest   over the WHOLE `profile` object; `integrity` is not an input.

Re-implemented here from that contract; the server package is never imported.
"""

from __future__ import annotations

from typing import Any, Mapping

from .hashing import canonical_digest, profile_id, tool_schema_hash

__all__ = ["PROFILE_SCHEMA_VERSION", "SNAPSHOT_SCHEMA_VERSIONS_SUPPORTED",
           "SNAPSHOT_HASH_KEYS", "PROFILE_VERSION_KEYS", "canonical_digest",
           "snapshot_metadata_hash", "profile_version", "profile_digest",
           "profile_id", "tool_schema_hash", "snapshot_id", "catalogue_version",
           "catalogue_id"]

PROFILE_SCHEMA_VERSION = "1.1"
SNAPSHOT_SCHEMA_VERSIONS_SUPPORTED = ("1.0",)
SNAPSHOT_HASH_KEYS = ("snapshot_schema_version", "source", "tools")
PROFILE_VERSION_KEYS = ("profile_schema_version", "tool", "snapshot_id",
                        "catalogue_id", "metadata_hash", "classifier",
                        "core_result")


def snapshot_metadata_hash(snapshot: Mapping[str, Any]) -> str:
    """The 1.1 metadata_hash of a normalized snapshot: only the three agreed
    keys, taken as received (KeyError if one is absent -- never invented)."""
    return canonical_digest({key: snapshot[key] for key in SNAPSHOT_HASH_KEYS})


def profile_version(profile: Mapping[str, Any]) -> str:
    return canonical_digest({key: profile[key] for key in PROFILE_VERSION_KEYS})


def profile_digest(profile: Mapping[str, Any]) -> str:
    return canonical_digest(profile)


# --- Catalogue / Snapshot identity (Static Profile Server docs/catalogue-
# profile-schema-1.1.md section D, server commit 86c2b48). Recomputed here so a
# header whose identifiers do not follow from its own binding is refused. ----

def snapshot_id(metadata_hash: str, normalizer_version: str) -> str:
    """'snap-' + hex(digest({metadata_hash, normalizer_version}))."""
    return "snap-" + canonical_digest({"metadata_hash": metadata_hash,
                                       "normalizer_version": normalizer_version}).split(":", 1)[1]


def catalogue_version(source: Mapping[str, Any], metadata_hash: str,
                      classifier_name: str, classifier_version: str,
                      normalizer_version: str, profile_schema_version: str) -> str:
    """digest({source, metadata_hash, classifier{name,version},
    normalizer_version, profile_schema_version}); catalogue_id is 'cat-' + hex."""
    return canonical_digest({"source": source, "metadata_hash": metadata_hash,
                             "classifier": {"name": classifier_name,
                                            "version": classifier_version},
                             "normalizer_version": normalizer_version,
                             "profile_schema_version": profile_schema_version})


def catalogue_id(version: str) -> str:
    return "cat-" + version.split(":", 1)[1]
