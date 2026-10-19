"""The Profile Server's published hash recipes, reimplemented independently.

Source of truth: profile-management "Static Capability Server"
docs/API_CONTRACT.md, section "해시 정의". These are REIMPLEMENTED from that
contract rather than imported from the server package, so a change on either
side surfaces as a verification failure instead of being absorbed silently.

The canonical JSON is the contract's local definition (not RFC 8785):
json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
allow_nan=False), UTF-8, prefixed "sha256:" + lowercase hex.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping, Sequence


def canonical_digest(value: Any) -> str:
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True,
                           separators=(",", ":"), allow_nan=False)
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def tool_schema_hash(metadata_tool: Mapping[str, Any]) -> str:
    """Canonical hash of the tool's input/output schema, alias-aware.

    The contract reads `inputSchema` first and the `input_schema` alias
    second, the same priority the Core reads them with.
    """
    return canonical_digest({
        "inputSchema": metadata_tool.get("inputSchema",
                                         metadata_tool.get("input_schema")),
        "outputSchema": metadata_tool.get("outputSchema",
                                          metadata_tool.get("output_schema")),
    })


def metadata_hash(tools: Sequence[Mapping[str, Any]]) -> str:
    """Canonical hash of the WHOLE tools array, order preserved.

    The whole array, because classification uses full-corpus suppression: a
    profile is a function of the corpus it was classified inside, not of one
    tool's metadata alone.
    """
    return canonical_digest(list(tools))


def profile_id(server_id: str, tool_name: str) -> str:
    return "cap-" + canonical_digest([server_id, tool_name]).split(":", 1)[1]


def profile_version(profile: Mapping[str, Any]) -> str:
    """Recompute the immutable content version from the profile's own parts."""
    return canonical_digest({key: profile[key] for key in
                             ("profile_schema_version", "tool", "metadata_hash",
                              "classifier", "core_result")})


def profile_digest(profile: Mapping[str, Any]) -> str:
    return canonical_digest(profile)
