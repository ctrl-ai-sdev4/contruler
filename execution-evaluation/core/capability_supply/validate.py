"""Verification of one resolve response against OUR snapshot and the contract.

The validator receives the metadata snapshot this evaluation will actually
run on, and binds the served profile to it: same tool identity, same
inputSchema/outputSchema, same whole-corpus metadata hash. Every hash the
server published is recomputed here (capability_supply.hashing) from the
contract's recipes; a profile the server could not have computed from this
snapshot does not pass, whatever it claims.

What this file deliberately does NOT verify: the CLASSIFICATION ITSELF. The
server's classifier is provenance-fingerprinted (`profile.classifier`), and
whether its output equals a local classification is a measurement
(regression test), not a per-request gate -- re-deriving it here would be
re-running the classifier, which is exactly what the server path removes.
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from profiler.classifier import AXIS_LABELS

from . import hashing
from .client import PROFILE_SCHEMA_VERSIONS_SUPPORTED
from .errors import (BindingMismatch, ExpiredProfile, IntegrityMismatch,
                     InvalidResponse)

#: The eight axis labels a complete profile carries (classifier.AXIS_LABELS
#: values -- imported, not retyped, so the two cannot drift apart).
AXES: frozenset[str] = frozenset(AXIS_LABELS.values())

#: The classify_tools entry keys the dynamic stage reads. `service` is
#: optional (an inferred label); everything else is required.
_CORE_RESULT_REQUIRED = frozenset({
    "tool", "server", "static_profile", "possible", "fill_state", "detail",
    "relationships", "runtime_profile"})

_ENVELOPE_REQUIRED = frozenset({"request_id", "status", "profile",
                                "integrity", "source"})
_PROFILE_REQUIRED = frozenset({
    "profile_schema_version", "profile_id", "profile_version", "tool",
    "capability", "classifier", "metadata_hash", "issued_at", "expires_at",
    "core_result"})


def _timestamp(value: Any, name: str) -> datetime:
    if not isinstance(value, str):
        raise InvalidResponse(f"{name} must be an ISO-8601 timestamp string")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise InvalidResponse(f"{name} is not a valid timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise InvalidResponse(f"{name} must carry a timezone")
    return parsed


def validated_core_result(response: Mapping[str, Any], *,
                          request_id: str,
                          server_id: str,
                          tool_name: str,
                          metadata_tool: Mapping[str, Any],
                          corpus_metadata_hash: str,
                          now: datetime | None = None) -> dict:
    """The verified classify_tools entry inside one resolve response.

    Raises a ProfileSupplyError subclass naming what failed. Returns a DEEP
    COPY of core_result, so nothing downstream can mutate the response the
    checks ran on.
    """
    # -- envelope -----------------------------------------------------------
    missing = _ENVELOPE_REQUIRED - set(response)
    if missing:
        raise InvalidResponse(f"{tool_name}: response lacks {sorted(missing)}")
    if response["request_id"] != request_id:
        raise InvalidResponse(
            f"{tool_name}: request_id echo mismatch -- this answer belongs to "
            f"another request")
    if response["status"] != "PROFILE_FOUND":
        raise InvalidResponse(f"{tool_name}: status is {response['status']!r}")
    if response["source"] not in ("repository", "generated"):
        raise InvalidResponse(f"{tool_name}: unknown source {response['source']!r}")
    profile, integrity = response["profile"], response["integrity"]
    if not isinstance(profile, dict) or not isinstance(integrity, dict):
        raise InvalidResponse(f"{tool_name}: profile/integrity are not objects")
    missing = _PROFILE_REQUIRED - set(profile)
    if missing:
        raise InvalidResponse(f"{tool_name}: profile lacks {sorted(missing)}")

    # -- schema version -----------------------------------------------------
    if profile["profile_schema_version"] not in PROFILE_SCHEMA_VERSIONS_SUPPORTED:
        raise InvalidResponse(
            f"{tool_name}: unsupported profile schema version "
            f"{profile['profile_schema_version']!r}")

    # -- identity and bindings ---------------------------------------------
    tool = profile["tool"]
    if not isinstance(tool, dict) or (tool.get("mcp_server_id"),
                                      tool.get("tool_name")) != (server_id, tool_name):
        raise BindingMismatch(
            f"{tool_name}: the profile answers for "
            f"{(tool.get('mcp_server_id'), tool.get('tool_name'))!r}, not for "
            f"{(server_id, tool_name)!r}")
    expected_schema = hashing.tool_schema_hash(metadata_tool)
    if tool.get("tool_schema_hash") != expected_schema:
        raise BindingMismatch(
            f"{tool_name}: tool_schema_hash does not match this snapshot's "
            f"inputSchema/outputSchema -- the profile was classified for a "
            f"different Tool schema")
    if profile["metadata_hash"] != corpus_metadata_hash:
        raise BindingMismatch(
            f"{tool_name}: metadata_hash does not match this evaluation's "
            f"whole metadata snapshot -- corpus suppression would differ")

    # -- recomputed integrity ----------------------------------------------
    if profile["profile_id"] != hashing.profile_id(server_id, tool_name):
        raise IntegrityMismatch(f"{tool_name}: profile_id does not recompute")
    if profile["profile_version"] != hashing.profile_version(profile):
        raise IntegrityMismatch(
            f"{tool_name}: profile_version does not recompute from the "
            f"profile's own content")
    if integrity.get("digest_algorithm") != "SHA-256":
        raise IntegrityMismatch(f"{tool_name}: unknown digest algorithm")
    if integrity.get("profile_digest") != hashing.profile_digest(profile):
        raise IntegrityMismatch(
            f"{tool_name}: integrity.profile_digest does not recompute")

    # -- currency -----------------------------------------------------------
    _timestamp(profile["issued_at"], "issued_at")
    if profile["expires_at"] is not None:
        expires = _timestamp(profile["expires_at"], "expires_at")
        if expires <= (now or datetime.now(timezone.utc)):
            raise ExpiredProfile(f"{tool_name}: the profile has expired")

    # -- core_result: a complete classify_tools entry ------------------------
    core = profile["core_result"]
    if not isinstance(core, dict):
        raise InvalidResponse(f"{tool_name}: core_result is not an object")
    missing = _CORE_RESULT_REQUIRED - set(core)
    if missing:
        raise InvalidResponse(f"{tool_name}: core_result lacks {sorted(missing)}")
    if (core["server"], core["tool"]) != (server_id, tool_name):
        raise BindingMismatch(
            f"{tool_name}: core_result identity "
            f"{(core['server'], core['tool'])!r} disagrees with the envelope")
    for part in ("static_profile", "fill_state", "detail"):
        keys = core[part]
        if not isinstance(keys, dict) or set(keys) != AXES:
            raise InvalidResponse(
                f"{tool_name}: core_result.{part} does not carry exactly the "
                f"eight axes")
    capability = profile["capability"]
    if not isinstance(capability, dict) or set(capability) != AXES:
        raise InvalidResponse(f"{tool_name}: capability lacks the eight axes")
    for axis, detail in core["detail"].items():
        expected = {**detail, "state": detail.get("fill_state"),
                    "source": "metadata.classifier"}
        if capability[axis] != expected:
            raise IntegrityMismatch(
                f"{tool_name}: capability[{axis}] does not retain every "
                f"core detail field")
    return copy.deepcopy(core)
