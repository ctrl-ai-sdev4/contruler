"""Catalogue / Profile Schema 1.1 consumer: P9 ACTIVE lookup, P8 fetch, independent
verification. All or nothing; no local classification; no 1.0 fallback.

FLOW (Static Profile Server main, commit 86c2b48 -- P8/P9 implemented):

    GET  /v1/capability-profiles/catalogues/active?tool_origin=MCP&mcp_server_id=<id>   (P9)
         -> verify_active()            the catalogue the server calls ACTIVE now
    GET  /v1/capability-profiles/catalogues/{catalogue_id}                              (P8)
         -> verify_catalogue()         header + snapshot + every profile, recomputed here
         => VerifiedCatalogue          pinned to that ONE catalogue_id

RESPONSE SHAPES -- taken from the server code (catalogue_service.active /
.catalogue) and its Golden Fixture, replacing this module's pre-server
assumptions (2026-10-28):

  * P9 is FLAT: catalogue_id, catalogue_version, snapshot_id, metadata_hash,
    normalizer_version, snapshot_schema_version, classifier_name,
    classifier_version, profile_schema_version, tool_count, profile_count,
    status, activated_at, source, tool_origin, active. (Not {"catalogue": ...}.)
  * P8 is {"status": "CATALOGUE_FOUND", "catalogue": <header>, "snapshot",
    "profiles"}; the header carries the same binding keys as P9.
  * The HEADER names the classifier as classifier_name / classifier_version;
    each PROFILE carries classifier = {"name", "version"}. The two are compared
    exactly; neither is skipped.

The catalogue_id chosen from P9 is the only one fetched for the evaluation:
if the server switches ACTIVE meanwhile, P8 by id still answers for the
pinned catalogue (the server serves an INACTIVE pin), and anything that
answers for another one fails.

WHAT A PASS MEANS. Every hash and identifier the server published recomputes
from the response itself (metadata_hash, snapshot_id, catalogue_version /
catalogue_id, tool_schema_hash, profile_id, profile_version, profile_digest),
every binding agrees across P9, P8 header, snapshot and profiles, nothing is
missing, duplicated, extra or expired. It does NOT mean the profiles were
cryptographically issued by the Profile Server: 1.1 profiles are unsigned
(signature_status NOT_CONFIGURED), and a digest only proves internal
consistency. A signed profile is REFUSED, because this consumer cannot verify
a signature and will not pretend it did.
"""

from __future__ import annotations

import copy
import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping

from . import hashing_v11 as h11
from .errors import (BindingMismatch, CatalogueMismatch, CatalogueUnavailable,
                     ExpiredProfile, IncompleteCatalogue, IntegrityMismatch,
                     InvalidResponse, ServerUnavailable)
from .validate import AXES, _CORE_RESULT_REQUIRED, _timestamp

ACTIVE_ENDPOINT = "/v1/capability-profiles/catalogues/active"
CATALOGUE_ENDPOINT = "/v1/capability-profiles/catalogues/"
TOOL_ORIGIN_MCP = "MCP"
#: A full catalogue is one body; refuse an unbounded one rather than buffer it.
MAX_RESPONSE_BYTES = 64 * 1024 * 1024

#: The binding every P9 answer and every P8 header must carry, and on which
#: the two must agree. `status` is deliberately NOT a binding key: the pinned
#: catalogue may stop being ACTIVE while it is fetched (the server then serves
#: it as INACTIVE), and that is exactly the case the pin exists for.
CATALOGUE_BINDING_KEYS = ("catalogue_id", "catalogue_version", "snapshot_id",
                          "normalizer_version", "snapshot_schema_version",
                          "source", "metadata_hash", "classifier_name",
                          "classifier_version", "profile_schema_version",
                          "tool_count", "profile_count")
_CATALOGUE_REQUIRED = frozenset(CATALOGUE_BINDING_KEYS) | {"status"}
_ACTIVE_REQUIRED = _CATALOGUE_REQUIRED | {"tool_origin", "active"}
_SNAPSHOT_REQUIRED = frozenset({"snapshot_id", "snapshot_schema_version",
                                "normalizer_version", "source", "tools",
                                "metadata_hash"})
#: Server error codes that mean "there is no usable catalogue" (P9 428
#: METADATA_REQUIRED, P8 404/410/409) -- not a transport failure.
_NO_CATALOGUE_CODES = frozenset({"METADATA_REQUIRED", "CATALOGUE_NOT_FOUND",
                                 "CATALOGUE_REVOKED", "CATALOGUE_NOT_READY"})
_MCP_SOURCE_KEYS = frozenset({"tool_origin", "mcp_server_id", "mcp_server_version"})
_PROFILE_KEYS = frozenset({
    "profile_schema_version", "profile_id", "profile_version", "tool",
    "snapshot_id", "catalogue_id", "metadata_hash", "capability", "classifier",
    "issued_at", "expires_at", "core_result"})
_INTEGRITY_KEYS = frozenset({"digest_algorithm", "profile_digest",
                             "signature_status", "key_id", "signature"})
_PROFILE_TOOL_REQUIRED = frozenset({"tool_origin", "mcp_server_id", "tool_name",
                                    "tool_schema_hash"})
_PROFILE_TOOL_OPTIONAL = frozenset({"mcp_server_version"})


@dataclass(frozen=True)
class VerifiedCatalogue:
    """One catalogue, verified whole. `entries` are the `classify_tools`-shaped
    core_results in snapshot order -- what the supplier wraps as
    `runtime.profiles.verified_profile_set(entries, source=SPS_CATALOGUE_1_1)`
    for `Evaluator(profiles=...)`; `tools` is the verified normalized snapshot
    -- what `Evaluator(tools)` takes in 1.1 mode instead of any locally held
    metadata file."""
    catalogue_id: str
    snapshot_id: str
    metadata_hash: str
    profile_schema_version: str
    source: Mapping[str, Any]
    #: {"name": classifier_name, "version": classifier_version} -- the form
    #: every profile carries, built from the header's two fields.
    classifier: Any
    tool_count: int
    tools: tuple = field(repr=False)
    entries: tuple = field(repr=False)
    #: {tool_name: {profile_id, profile_version, profile_digest,
    #:  profile_schema_version, expires_at, catalogue_id, snapshot_id}}
    refs: Mapping[str, Mapping[str, Any]] = field(repr=False)
    earliest_expiry: float | None = None
    #: The P8 header's CATALOGUE_BINDING_KEYS values, as verified.
    header_binding: Mapping[str, Any] = field(repr=False, default_factory=dict)

    def binding(self) -> dict:
        """The catalogue-level values a cached copy must still agree with --
        exactly CATALOGUE_BINDING_KEYS, as the P9 answer spells them."""
        return copy.deepcopy(dict(self.header_binding))


# ------------------------------------------------------------------ transport

def _no_duplicate_keys(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise ValueError("duplicate JSON key")
        seen[key] = value
    return seen


def _reject_constant(_name):
    raise ValueError("NaN/Infinity are not JSON")


def _get_json(url: str, *, timeout: float, what: str) -> dict:
    request = urllib.request.Request(url, method="GET",
                                     headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        code = _error_code(exc)
        if exc.code >= 500:
            raise ServerUnavailable(f"{what}: the Profile Server answered HTTP {exc.code}") from exc
        if exc.code in (404, 410, 428) or code in _NO_CATALOGUE_CODES:
            # No usable catalogue: absent (P9 428 METADATA_REQUIRED, P8 404),
            # revoked (410) or not published (409 CATALOGUE_NOT_READY).
            raise CatalogueUnavailable(f"{what}: no usable catalogue (HTTP {exc.code}"
                                       f"{', ' + code if code else ''})") from exc
        raise InvalidResponse(f"{what}: the server refused the request (HTTP {exc.code}"
                              f"{', ' + code if code else ''})") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ServerUnavailable(f"{what}: the Profile Server could not be reached") from exc
    if len(raw) > MAX_RESPONSE_BYTES:
        raise InvalidResponse(f"{what}: the response exceeds {MAX_RESPONSE_BYTES} bytes")
    try:
        decoded = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_duplicate_keys,
                             parse_constant=_reject_constant)
    except Exception as exc:
        raise InvalidResponse(f"{what}: the response body is not valid JSON") from exc
    if not isinstance(decoded, dict):
        raise InvalidResponse(f"{what}: the response body is not an object")
    return decoded


def _error_code(exc) -> str | None:
    """The server envelope's error.code (a fixed label), never its message."""
    try:
        body = json.loads(exc.read(64 * 1024).decode("utf-8"))
        code = body.get("error", {}).get("code")
        return code if isinstance(code, str) and code.isupper() and len(code) <= 64 else None
    except Exception:
        return None


def get_active(base_url: str, *, mcp_server_id: str, timeout: float = 10.0) -> dict:
    query = urllib.parse.urlencode({"tool_origin": TOOL_ORIGIN_MCP,
                                    "mcp_server_id": mcp_server_id})
    return _get_json(base_url.rstrip("/") + ACTIVE_ENDPOINT + "?" + query,
                     timeout=timeout, what="ACTIVE catalogue lookup")


def get_catalogue(base_url: str, catalogue_id: str, *, timeout: float = 10.0) -> dict:
    _nonempty_text(catalogue_id, "catalogue_id")
    return _get_json(base_url.rstrip("/") + CATALOGUE_ENDPOINT
                     + urllib.parse.quote(catalogue_id, safe=""),
                     timeout=timeout, what="catalogue fetch")


# ------------------------------------------------------------- verification

def _nonempty_text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidResponse(f"{name} must be a non-empty string")
    return value


def _hash_text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.startswith("sha256:"):
        raise InvalidResponse(f"{name} must be a 'sha256:' digest string")
    return value


def _keys(obj: Any, required: frozenset, name: str, *, exact: bool,
          optional: frozenset = frozenset()) -> dict:
    if not isinstance(obj, dict):
        raise InvalidResponse(f"{name} is not an object")
    missing = sorted(required - set(obj))
    extra = sorted(set(obj) - required - optional) if exact else []
    if missing or extra:
        raise InvalidResponse(f"{name}: missing {missing}, unexpected {extra}")
    return obj


def _check_source(source: Any, mcp_server_id: str, name: str) -> dict:
    """An MCP Source is exactly {tool_origin, mcp_server_id, mcp_server_version}
    (the version may be null). Shape problems are InvalidResponse; a source
    for another origin or server is a BindingMismatch."""
    _keys(source, _MCP_SOURCE_KEYS, name, exact=True)
    if source["tool_origin"] != TOOL_ORIGIN_MCP:
        raise BindingMismatch(f"{name}.tool_origin is not {TOOL_ORIGIN_MCP!r}")
    if source["mcp_server_id"] != mcp_server_id:
        raise BindingMismatch(f"{name}.mcp_server_id is not the requested MCP server")
    if source["mcp_server_version"] is not None:
        _nonempty_text(source["mcp_server_version"], f"{name}.mcp_server_version")
    return source


def _positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise InvalidResponse(f"{name} must be a positive integer")
    return value


def _check_catalogue_object(catalogue: Any, mcp_server_id: str, name: str,
                            required: frozenset = _CATALOGUE_REQUIRED) -> dict:
    """One catalogue header (P9 answer or P8 `catalogue`): shape, source, and
    identifiers that must follow from its own binding."""
    _keys(catalogue, required, name, exact=False)
    for key in ("catalogue_id", "snapshot_id", "normalizer_version",
                "snapshot_schema_version", "classifier_name", "classifier_version"):
        _nonempty_text(catalogue[key], f"{name}.{key}")
    _hash_text(catalogue["metadata_hash"], f"{name}.metadata_hash")
    _hash_text(catalogue["catalogue_version"], f"{name}.catalogue_version")
    if catalogue["profile_schema_version"] != h11.PROFILE_SCHEMA_VERSION:
        raise InvalidResponse(f"{name}.profile_schema_version is not "
                              f"{h11.PROFILE_SCHEMA_VERSION!r}")
    if catalogue["snapshot_schema_version"] not in h11.SNAPSHOT_SCHEMA_VERSIONS_SUPPORTED:
        raise InvalidResponse(f"{name}.snapshot_schema_version is not supported")
    _positive_int(catalogue["tool_count"], f"{name}.tool_count")
    _positive_int(catalogue["profile_count"], f"{name}.profile_count")
    _check_source(catalogue["source"], mcp_server_id, f"{name}.source")
    # Server identity recipes (docs/catalogue-profile-schema-1.1.md section D).
    if catalogue["snapshot_id"] != h11.snapshot_id(catalogue["metadata_hash"],
                                                   catalogue["normalizer_version"]):
        raise CatalogueMismatch(f"{name}.snapshot_id does not recompute from "
                                "metadata_hash and normalizer_version")
    version = h11.catalogue_version(
        catalogue["source"], catalogue["metadata_hash"], catalogue["classifier_name"],
        catalogue["classifier_version"], catalogue["normalizer_version"],
        catalogue["profile_schema_version"])
    if catalogue["catalogue_version"] != version or catalogue["catalogue_id"] != h11.catalogue_id(version):
        raise CatalogueMismatch(f"{name}.catalogue_version/catalogue_id do not recompute "
                                "from the catalogue binding")
    return catalogue


def verify_active(response: Mapping[str, Any], *, mcp_server_id: str) -> dict:
    """The FLAT P9 answer, checked; a detached copy of its binding (plus
    status) is returned. The pre-server nested {"catalogue": ...} form is not
    the server's contract and is refused like any other wrong shape."""
    _check_catalogue_object(response, mcp_server_id, "P9 ACTIVE", required=_ACTIVE_REQUIRED)
    if response["status"] != "ACTIVE" or response["active"] is not True:
        raise InvalidResponse("P9 ACTIVE: status is not 'ACTIVE' / active is not true")
    if response["tool_origin"] != TOOL_ORIGIN_MCP or response["source"]["tool_origin"] != TOOL_ORIGIN_MCP:
        raise BindingMismatch(f"P9 ACTIVE: tool_origin is not {TOOL_ORIGIN_MCP!r}")
    return copy.deepcopy({key: response[key] for key in (*CATALOGUE_BINDING_KEYS, "status")})


def _check_core(core: Any, capability: Any, mcp_server_id: str, name: str) -> dict:
    """The 1.0 core_result / capability completeness rules, unchanged."""
    if not isinstance(core, dict):
        raise InvalidResponse(f"{name}: core_result is not an object")
    missing = sorted(_CORE_RESULT_REQUIRED - set(core))
    if missing:
        raise InvalidResponse(f"{name}: core_result lacks {missing}")
    if (core["server"], core["tool"]) != (mcp_server_id, name):
        raise BindingMismatch(f"{name}: core_result identity disagrees with the profile")
    for part in ("static_profile", "fill_state", "detail"):
        if not isinstance(core[part], dict) or set(core[part]) != AXES:
            raise InvalidResponse(f"{name}: core_result.{part} does not carry exactly the eight axes")
    if not isinstance(capability, dict) or set(capability) != AXES:
        raise InvalidResponse(f"{name}: capability lacks the eight axes")
    for axis, detail in core["detail"].items():
        expected = {**detail, "state": detail.get("fill_state"),
                    "source": "metadata.classifier"}
        if capability[axis] != expected:
            raise IntegrityMismatch(f"{name}: capability[{axis}] does not retain every core detail field")
    return core


def _verify_profile(entry: Any, *, name: str, metadata_tool: Mapping[str, Any],
                    catalogue: Mapping[str, Any], recomputed_hash: str,
                    source: Mapping[str, Any], mcp_server_id: str,
                    now: datetime) -> tuple[dict, dict, float | None]:
    _keys(entry, frozenset({"profile", "integrity"}), f"{name}: profiles[] entry", exact=True)
    profile = _keys(entry["profile"], _PROFILE_KEYS, f"{name}: profile", exact=True)
    integrity = _keys(entry["integrity"], _INTEGRITY_KEYS, f"{name}: integrity", exact=True)
    if profile["profile_schema_version"] != h11.PROFILE_SCHEMA_VERSION:
        raise InvalidResponse(f"{name}: profile_schema_version is not {h11.PROFILE_SCHEMA_VERSION!r}")
    if (integrity["signature_status"] != "NOT_CONFIGURED"
            or integrity["key_id"] is not None or integrity["signature"] is not None):
        raise InvalidResponse(f"{name}: a signed (or partly signed) profile cannot be "
                              "verified by this consumer; it is refused, not trusted")
    # -- identity and bindings ----------------------------------------------
    tool = _keys(profile["tool"], _PROFILE_TOOL_REQUIRED, f"{name}: profile.tool",
                 exact=True, optional=_PROFILE_TOOL_OPTIONAL)
    if tool["tool_origin"] != TOOL_ORIGIN_MCP:
        raise BindingMismatch(f"{name}: profile.tool.tool_origin is not {TOOL_ORIGIN_MCP!r}")
    if tool["mcp_server_id"] != mcp_server_id or tool["tool_name"] != name:
        raise BindingMismatch(f"{name}: profile.tool names another tool identity")
    if ("mcp_server_version" in tool
            and tool["mcp_server_version"] != source["mcp_server_version"]):
        raise BindingMismatch(f"{name}: profile.tool.mcp_server_version disagrees with the snapshot source")
    if tool["tool_schema_hash"] != h11.tool_schema_hash(metadata_tool):
        raise BindingMismatch(f"{name}: tool_schema_hash does not match the snapshot's inputSchema/outputSchema")
    for key in ("catalogue_id", "snapshot_id"):
        if profile[key] != catalogue[key]:
            raise BindingMismatch(f"{name}: profile.{key} names another catalogue/snapshot")
    if profile["metadata_hash"] != recomputed_hash:
        raise BindingMismatch(f"{name}: profile.metadata_hash does not match the recomputed snapshot hash")
    if profile["classifier"] != {"name": catalogue["classifier_name"],
                                 "version": catalogue["classifier_version"]}:
        raise BindingMismatch(f"{name}: profile.classifier disagrees with the catalogue's "
                              "classifier_name/classifier_version")
    # -- recomputed integrity -------------------------------------------------
    if profile["profile_id"] != h11.profile_id(mcp_server_id, name):
        raise IntegrityMismatch(f"{name}: profile_id does not recompute")
    if profile["profile_version"] != h11.profile_version(profile):
        raise IntegrityMismatch(f"{name}: profile_version does not recompute")
    if integrity["digest_algorithm"] != "SHA-256":
        raise IntegrityMismatch(f"{name}: unknown digest algorithm")
    if integrity["profile_digest"] != h11.profile_digest(profile):
        raise IntegrityMismatch(f"{name}: integrity.profile_digest does not recompute")
    # -- currency -------------------------------------------------------------
    try:
        _timestamp(profile["issued_at"], "issued_at")
        expires = (None if profile["expires_at"] is None
                   else _timestamp(profile["expires_at"], "expires_at"))
    except InvalidResponse as exc:
        raise InvalidResponse(f"{name}: {exc}") from None
    if expires is not None and expires <= now:
        raise ExpiredProfile(f"{name}: the profile has expired")
    core = _check_core(profile["core_result"], profile["capability"], mcp_server_id, name)
    ref = {"profile_id": profile["profile_id"],
           "profile_version": profile["profile_version"],
           "profile_digest": integrity["profile_digest"],
           "profile_schema_version": profile["profile_schema_version"],
           "expires_at": profile["expires_at"],
           "catalogue_id": profile["catalogue_id"],
           "snapshot_id": profile["snapshot_id"]}
    return copy.deepcopy(core), ref, (expires.timestamp() if expires else None)


def verify_catalogue(active: Mapping[str, Any], response: Mapping[str, Any], *,
                     mcp_server_id: str, now: datetime | None = None) -> VerifiedCatalogue:
    """Verify one P8 answer against the ACTIVE catalogue it was fetched for.
    Raises a ProfileSupplyError subclass on the FIRST disagreement; nothing
    partial is ever returned."""
    now = now or datetime.now(timezone.utc)
    _keys(response, frozenset({"status", "catalogue", "snapshot", "profiles"}),
          "catalogue fetch", exact=False)
    if response["status"] != "CATALOGUE_FOUND":
        raise InvalidResponse("catalogue fetch: status is not 'CATALOGUE_FOUND'")
    catalogue = _check_catalogue_object(response["catalogue"], mcp_server_id, "P8 catalogue")
    for key in CATALOGUE_BINDING_KEYS:
        if catalogue[key] != active[key]:
            raise CatalogueMismatch(f"P8 catalogue.{key} disagrees with the ACTIVE answer it was fetched for")
    # -- snapshot -------------------------------------------------------------
    snapshot = _keys(response["snapshot"], _SNAPSHOT_REQUIRED, "snapshot", exact=False)
    if snapshot["snapshot_schema_version"] not in h11.SNAPSHOT_SCHEMA_VERSIONS_SUPPORTED:
        raise InvalidResponse("snapshot.snapshot_schema_version is not supported")
    for key in ("snapshot_id", "snapshot_schema_version", "normalizer_version"):
        if snapshot[key] != catalogue[key]:
            raise CatalogueMismatch(f"snapshot.{key} disagrees with the catalogue")
    source = _check_source(snapshot["source"], mcp_server_id, "snapshot.source")
    if source != catalogue["source"]:
        raise CatalogueMismatch("snapshot.source disagrees with the catalogue source")
    tools = snapshot["tools"]
    if not isinstance(tools, list) or not tools:
        raise InvalidResponse("snapshot.tools must be a non-empty array")
    names = []
    for i, tool in enumerate(tools):
        if not isinstance(tool, dict):
            raise InvalidResponse(f"snapshot.tools[{i}] is not an object")
        names.append(_nonempty_text(tool.get("name"), f"snapshot.tools[{i}].name"))
    if len(set(names)) != len(names):
        raise IncompleteCatalogue("snapshot.tools repeats a tool name")
    if names != sorted(names):
        raise InvalidResponse("snapshot.tools is not in ascending `name` order")
    if len(tools) != catalogue["tool_count"]:
        raise CatalogueMismatch("snapshot.tools length disagrees with catalogue.tool_count")
    recomputed = h11.snapshot_metadata_hash(snapshot)
    for where, reported in (("snapshot", snapshot["metadata_hash"]),
                            ("catalogue", catalogue["metadata_hash"])):
        if reported != recomputed:
            raise CatalogueMismatch(f"{where}.metadata_hash does not match the hash "
                                    "recomputed from the snapshot")
    # -- profiles: by identity, never by position -------------------------------
    profiles = response["profiles"]
    if not isinstance(profiles, list):
        raise InvalidResponse("profiles must be an array")
    by_name: dict[str, Any] = {}
    for i, entry in enumerate(profiles):
        tool = entry.get("profile", {}).get("tool") if isinstance(entry, dict) \
            and isinstance(entry.get("profile"), dict) else None
        name = tool.get("tool_name") if isinstance(tool, dict) else None
        if not isinstance(name, str) or not name:
            raise InvalidResponse(f"profiles[{i}] carries no profile.tool.tool_name")
        if name in by_name:
            raise IncompleteCatalogue(f"profiles[] repeats {name!r}")
        by_name[name] = entry
    if len(profiles) != catalogue["profile_count"]:
        raise IncompleteCatalogue("profiles[] length disagrees with catalogue.profile_count")
    missing, extra = sorted(set(names) - set(by_name)), sorted(set(by_name) - set(names))
    if missing or extra or len(profiles) != len(tools):
        raise IncompleteCatalogue(f"profiles[] does not cover the snapshot exactly: "
                                  f"missing {missing}, extra {extra}")
    entries, refs, expiries = [], {}, []
    for tool in tools:
        name = tool["name"]
        core, ref, expiry = _verify_profile(
            by_name[name], name=name, metadata_tool=tool, catalogue=catalogue,
            recomputed_hash=recomputed, source=source,
            mcp_server_id=mcp_server_id, now=now)
        entries.append(core)
        refs[name] = ref
        if expiry is not None:
            expiries.append(expiry)
    return VerifiedCatalogue(
        catalogue_id=catalogue["catalogue_id"], snapshot_id=catalogue["snapshot_id"],
        metadata_hash=recomputed, profile_schema_version=catalogue["profile_schema_version"],
        source=copy.deepcopy(source),
        classifier={"name": catalogue["classifier_name"],
                    "version": catalogue["classifier_version"]},
        tool_count=catalogue["tool_count"], tools=tuple(copy.deepcopy(tools)),
        entries=tuple(entries), refs=refs,
        earliest_expiry=min(expiries) if expiries else None,
        header_binding=copy.deepcopy({key: catalogue[key] for key in CATALOGUE_BINDING_KEYS}))


def fetch_verified_catalogue(base_url: str, active: Mapping[str, Any], *,
                             mcp_server_id: str, timeout: float = 10.0,
                             now: datetime | None = None) -> VerifiedCatalogue:
    """P8 for the ACTIVE answer's catalogue_id -- and only that id."""
    response = get_catalogue(base_url, active["catalogue_id"], timeout=timeout)
    return verify_catalogue(active, response, mcp_server_id=mcp_server_id, now=now)
