"""Catalogue / Profile Schema 1.1 consumer: P9 ACTIVE lookup, P8 fetch, ACCEPTANCE
for use. All or nothing; no local classification; no 1.0 fallback.

FLOW (Static Profile Server main, commit 86c2b48 -- P8/P9 implemented):

    GET  /v1/capability-profiles/catalogues/active?tool_origin=MCP&mcp_server_id=<id>   (P9)
         -> accept_active()            the catalogue the server calls ACTIVE now
    GET  /v1/capability-profiles/catalogues/{catalogue_id}                              (P8)
         -> accept_catalogue()         shape, correspondence, completeness, currency
         => AcceptedCatalogue          pinned to that ONE catalogue_id

RESPONSE SHAPES -- the server's (catalogue_service.active / .catalogue, Golden
Fixture):

  * P9 is FLAT: catalogue_id, catalogue_version, snapshot_id, metadata_hash,
    normalizer_version, snapshot_schema_version, classifier_name,
    classifier_version, profile_schema_version, tool_count, profile_count,
    status, activated_at, source, tool_origin, active.
  * P8 is {"status": "CATALOGUE_FOUND", "catalogue": <header>, "snapshot",
    "profiles"}; the header carries the same identifiers as P9.

The catalogue_id chosen from P9 is the only one fetched for the evaluation:
if the server switches ACTIVE meanwhile, P8 by id still answers for the
pinned catalogue (the server serves an INACTIVE pin), and anything that
answers for another one fails.

TRUST MODEL (2026-10-30). The Static Profile Server OWNS static processing:
collecting and normalising metadata, classifying it, checking its own static
consistency, issuing identifiers, versions and digests. ARSF TRUSTS the
configured server's answer and does NOT re-derive any of it:

    NOT recomputed here   metadata_hash, snapshot_id, catalogue_version /
                          catalogue_id, tool_schema_hash, profile_id,
                          profile_version, profile_digest, classifier
                          agreement, capability-vs-core_result retention
    NOT judged here       whether a profile is a correct classification of
                          its tool, whether the snapshot is a faithful
                          normalisation of the server's tools/list

What IS checked is the minimum a computation needs from a transport:

    transport             connection, timeout, HTTP status, body size cap
    format                JSON (no duplicate keys, no NaN/Infinity), object
                          shapes, required fields and types, supported
                          profile_schema_version / snapshot_schema_version
    correspondence        the P8 answer is for the catalogue id P9 named and
                          for the requested origin/server; every profile names
                          this catalogue/snapshot and its own tool identity;
                          each core_result names the tool it is attached to
    completeness          one profile per snapshot tool, no missing, no extra,
                          no ambiguous duplicate; counts match the header
    currency              `expires_at` (a usage-lifetime policy, kept)

The server-issued identifiers (profile_id, profile_version, profile_digest,
catalogue_id, snapshot_id, profile_schema_version) are carried through as
PROVENANCE into PEI/D1 exactly as served. A pass therefore means "the
configured Static Profile Server answered coherently for what was asked", not
"ARSF verified the static content" -- there is no signature and no digest
check here, and nothing here claims one.
"""

from __future__ import annotations

import copy
import json
import math
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping

from .errors import (BindingMismatch, CatalogueMismatch, CatalogueUnavailable, CataloguePending,
                     ExpiredProfile, IncompleteCatalogue, InvalidResponse,
                     ServerUnavailable)
from .common import AXES, CORE_RESULT_REQUIRED, timestamp as _timestamp

ACTIVE_ENDPOINT = "/v1/capability-profiles/catalogues/active"
CATALOGUE_ENDPOINT = "/v1/capability-profiles/catalogues/"
TOOL_ORIGIN_MCP = "MCP"
#: 2026-11-11 (overlay E3): the Hermes built-in source, identified by agent_id
#: (SPS `catalogue_service.active` / `models.ToolIdentity`). Same contract, other
#: identity key: {tool_origin, agent_id, agent_version} instead of the MCP triple.
TOOL_ORIGIN_BUILTIN = "HERMES_BUILTIN"
_ID_KEY = {TOOL_ORIGIN_MCP: "mcp_server_id", TOOL_ORIGIN_BUILTIN: "agent_id"}
_VERSION_KEY = {TOOL_ORIGIN_MCP: "mcp_server_version", TOOL_ORIGIN_BUILTIN: "agent_version"}
#: The only profile schema this consumer reads; anything else is refused loudly.
PROFILE_SCHEMA_VERSION = "1.1"
SNAPSHOT_SCHEMA_VERSIONS_SUPPORTED = frozenset({"1.0"})
#: A full catalogue is one body; refuse an unbounded one rather than buffer it.
MAX_RESPONSE_BYTES = 64 * 1024 * 1024

#: The identifiers on which a P8 header must agree with the ACTIVE answer it
#: was fetched for, and which a cached copy must still agree with. These are
#: CORRESPONDENCE keys (is this the catalogue that was asked for, for this
#: server, with these counts), not content hashes: metadata_hash,
#: catalogue_version and the classifier fields are the server's provenance
#: and are carried, not compared. `status` is deliberately NOT a key: the
#: pinned catalogue may stop being ACTIVE while it is fetched (the server
#: then serves it as INACTIVE), and that is exactly the case the pin exists for.
CATALOGUE_BINDING_KEYS = ("catalogue_id", "snapshot_id", "source",
                          "profile_schema_version", "tool_count", "profile_count")
#: Provenance the header carries; required to be present (the server's
#: contract), never recomputed.
CATALOGUE_PROVENANCE_KEYS = ("catalogue_version", "metadata_hash", "normalizer_version",
                             "snapshot_schema_version", "classifier_name",
                             "classifier_version")
_CATALOGUE_REQUIRED = frozenset(CATALOGUE_BINDING_KEYS) | frozenset(CATALOGUE_PROVENANCE_KEYS) | {"status"}
_ACTIVE_REQUIRED = _CATALOGUE_REQUIRED | {"tool_origin", "active"}
_SNAPSHOT_REQUIRED = frozenset({"snapshot_id", "snapshot_schema_version",
                                "normalizer_version", "source", "tools",
                                "metadata_hash"})
#: Server error codes that mean "there is no usable catalogue" (P9 428
#: METADATA_REQUIRED, P8 404/410/409) -- not a transport failure.
_NO_CATALOGUE_CODES = frozenset({"METADATA_REQUIRED", "CATALOGUE_NOT_FOUND",
                                 "CATALOGUE_REVOKED", "CATALOGUE_NOT_READY"})
_MCP_SOURCE_KEYS = frozenset({"tool_origin", "mcp_server_id", "mcp_server_version"})
#: What a 1.1 profile must carry for ARSF to use it. The server's contract
#: has more (capability, classifier, metadata_hash, ...); those are carried
#: along inside the response, not required and not read by the dynamic stage.
_PROFILE_REQUIRED = frozenset({"profile_schema_version", "profile_id", "profile_version",
                               "tool", "snapshot_id", "catalogue_id", "issued_at",
                               "expires_at", "core_result"})
_PROFILE_TOOL_REQUIRED = frozenset({"tool_origin", "mcp_server_id", "tool_name"})


@dataclass(frozen=True)
class AcceptedCatalogue:
    """One catalogue as accepted for use. `entries` are the server's
    core_results (the `classify_tools` shape) in snapshot order and `tools` is
    the server's normalised snapshot -- together they become the Core's
    `runtime.supplied.SuppliedCatalogue(source=SPS_CATALOGUE_1_1)`. The hash
    and version fields are the server's statements, carried as provenance."""
    catalogue_id: str
    snapshot_id: str
    #: Server-stated; carried, not recomputed.
    metadata_hash: str
    profile_schema_version: str
    source: Mapping[str, Any]
    #: {"name": classifier_name, "version": classifier_version}, server-stated.
    classifier: Any
    tool_count: int
    tools: tuple = field(repr=False)
    entries: tuple = field(repr=False)
    #: {tool_name: {profile_id, profile_version, profile_digest,
    #:  profile_schema_version, expires_at, catalogue_id, snapshot_id,
    #:  signature_status}} -- exactly as served.
    refs: Mapping[str, Mapping[str, Any]] = field(repr=False)
    earliest_expiry: float | None = None
    #: The P8 header's CATALOGUE_BINDING_KEYS values.
    header_binding: Mapping[str, Any] = field(repr=False, default_factory=dict)

    def binding(self) -> dict:
        """The correspondence values a cached copy must still agree with --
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
        details = _error_details(exc)
        code = details.get('code')
        if exc.code >= 500:
            raise ServerUnavailable(f"{what}: the Profile Server answered HTTP {exc.code}") from exc
        if (urllib.parse.urlsplit(url).path == ACTIVE_ENDPOINT and exc.code == 428
                and code == 'METADATA_REQUIRED' and details.get('cause_code') == 'METADATA_NOT_AVAILABLE'):
            raise CataloguePending('The owned Metadata catalogue is not available yet') from exc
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
    return _error_details(exc).get('code')


def _error_details(exc):
    try:
        body = json.loads(exc.read(64 * 1024).decode("utf-8"))
        error = body.get('error', {})
        return {k: v for k, v in error.items() if k in ('code', 'cause_code')
                and isinstance(v, str) and v.isupper() and len(v) <= 64}
    except Exception:
        return {}


def _owner_query(identity):
    if identity is None:
        return {}
    from runtime_api.owner_identity import validate_identity
    return validate_identity(identity)


def check_owner(response, identity):
    if identity is not None and response.get("identity") != _owner_query(identity):
        raise CatalogueMismatch("catalogue owner differs from requested identity")


def _origin(tool_origin: str) -> str:
    if tool_origin not in _ID_KEY:
        raise ValueError(f"unsupported tool_origin {tool_origin!r}")
    return tool_origin


def get_active(base_url: str, *, mcp_server_id: str, timeout: float = 10.0,
               tool_origin: str = TOOL_ORIGIN_MCP, identity=None) -> dict:
    """P9. `mcp_server_id` is the SOURCE id: the MCP server id, or -- with
    tool_origin=HERMES_BUILTIN -- the agent_id (overlay E3)."""
    origin = _origin(tool_origin)
    query = urllib.parse.urlencode({"tool_origin": origin, _ID_KEY[origin]: mcp_server_id, **_owner_query(identity)})
    return _get_json(base_url.rstrip("/") + ACTIVE_ENDPOINT + "?" + query,
                     timeout=timeout, what="ACTIVE catalogue lookup")


def get_catalogue(base_url: str, catalogue_id: str, *, timeout: float = 10.0, identity=None) -> dict:
    _nonempty_text(catalogue_id, "catalogue_id")
    return _get_json(base_url.rstrip("/") + CATALOGUE_ENDPOINT
                     + urllib.parse.quote(catalogue_id, safe="")
                     + (("?" + urllib.parse.urlencode(_owner_query(identity))) if identity is not None else ""),
                     timeout=timeout, what="catalogue fetch")


# -------------------------------------------------------------- acceptance

def _nonempty_text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidResponse(f"{name} must be a non-empty string")
    return value


def _keys(obj: Any, required: frozenset, name: str) -> dict:
    if not isinstance(obj, dict):
        raise InvalidResponse(f"{name} is not an object")
    missing = sorted(required - set(obj))
    if missing:
        raise InvalidResponse(f"{name}: missing {missing}")
    return obj


def _check_source(source: Any, mcp_server_id: str, name: str,
                  tool_origin: str = TOOL_ORIGIN_MCP) -> dict:
    """An MCP Source is {tool_origin, mcp_server_id, mcp_server_version}; a
    Hermes built-in Source is {tool_origin, agent_id, agent_version} (the
    version may be null). Shape problems are InvalidResponse; a source for
    another origin or source id is a BindingMismatch -- the answer is not for
    what was asked."""
    origin = _origin(tool_origin)
    idk, vk = _ID_KEY[origin], _VERSION_KEY[origin]
    _keys(source, frozenset({"tool_origin", idk, vk}), name)
    if source["tool_origin"] != origin:
        raise BindingMismatch(f"{name}.tool_origin is not {origin!r}")
    if source[idk] != mcp_server_id:
        raise BindingMismatch(f"{name}.{idk} is not the requested source")
    if source[vk] is not None:
        _nonempty_text(source[vk], f"{name}.{vk}")
    return source


def _positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise InvalidResponse(f"{name} must be a positive integer")
    return value


def _check_catalogue_object(catalogue: Any, mcp_server_id: str, name: str,
                            required: frozenset = _CATALOGUE_REQUIRED,
                            tool_origin: str = TOOL_ORIGIN_MCP) -> dict:
    """One catalogue header (P9 answer or P8 `catalogue`): shape, supported
    versions, counts, and the requested origin/server. Identifiers are read
    as the server states them; none is recomputed."""
    _keys(catalogue, required, name)
    for key in ("catalogue_id", "catalogue_version", "snapshot_id", "metadata_hash",
                "normalizer_version", "snapshot_schema_version",
                "classifier_name", "classifier_version"):
        _nonempty_text(catalogue[key], f"{name}.{key}")
    if catalogue["profile_schema_version"] != PROFILE_SCHEMA_VERSION:
        raise InvalidResponse(f"{name}.profile_schema_version is not "
                              f"{PROFILE_SCHEMA_VERSION!r}")
    if catalogue["snapshot_schema_version"] not in SNAPSHOT_SCHEMA_VERSIONS_SUPPORTED:
        raise InvalidResponse(f"{name}.snapshot_schema_version is not supported")
    _positive_int(catalogue["tool_count"], f"{name}.tool_count")
    _positive_int(catalogue["profile_count"], f"{name}.profile_count")
    _check_source(catalogue["source"], mcp_server_id, f"{name}.source", tool_origin)
    return catalogue


def accept_active(response: Mapping[str, Any], *, mcp_server_id: str,
                  tool_origin: str = TOOL_ORIGIN_MCP) -> dict:
    """The FLAT P9 answer, checked for shape and for being an ACTIVE catalogue
    of the requested origin/server; a detached copy of its binding (plus
    status) is returned."""
    origin = _origin(tool_origin)
    _check_catalogue_object(response, mcp_server_id, "P9 ACTIVE", required=_ACTIVE_REQUIRED,
                            tool_origin=origin)
    if response["status"] != "ACTIVE" or response["active"] is not True:
        raise InvalidResponse("P9 ACTIVE: status is not 'ACTIVE' / active is not true")
    if response["tool_origin"] != origin or response["source"]["tool_origin"] != origin:
        raise BindingMismatch(f"P9 ACTIVE: tool_origin is not {origin!r}")
    return copy.deepcopy({key: response[key] for key in (*CATALOGUE_BINDING_KEYS, "status")})


def _finite(value: Any, where: str) -> None:
    if isinstance(value, float):
        if not math.isfinite(value):
            raise InvalidResponse(f"{where} carries a non-finite number")
    elif isinstance(value, dict):
        for k, v in value.items():
            _finite(v, f"{where}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            _finite(v, f"{where}[{i}]")


def _check_core(core: Any, mcp_server_id: str, name: str) -> dict:
    """The core_result the dynamic stage computes with: the keys it indexes,
    the eight axes it iterates, finite numbers, and the identity of the tool
    it is attached to. Its CONTENT -- whether the classification is right --
    is the server's, not judged here."""
    if not isinstance(core, dict):
        raise InvalidResponse(f"{name}: core_result is not an object")
    missing = sorted(CORE_RESULT_REQUIRED - set(core))
    if missing:
        raise InvalidResponse(f"{name}: core_result lacks {missing}")
    if (core["server"], core["tool"]) != (mcp_server_id, name):
        raise BindingMismatch(f"{name}: core_result identity disagrees with the profile")
    for part in ("static_profile", "fill_state", "detail"):
        if not isinstance(core[part], dict) or set(core[part]) != AXES:
            raise InvalidResponse(f"{name}: core_result.{part} does not carry exactly the eight axes")
    _finite(core["detail"], f"{name}: core_result.detail")
    return core


def _accept_profile(entry: Any, *, name: str, catalogue: Mapping[str, Any],
                    source: Mapping[str, Any], mcp_server_id: str,
                    now: datetime, tool_origin: str = TOOL_ORIGIN_MCP) -> tuple[dict, dict, float | None]:
    _keys(entry, frozenset({"profile", "integrity"}), f"{name}: profiles[] entry")
    profile = _keys(entry["profile"], _PROFILE_REQUIRED, f"{name}: profile")
    # The integrity block is carried as provenance: PEI/D1 publish the
    # server's profile_digest, so it must be present and well-formed; it is
    # NOT recomputed, and a signature (if the server ever adds one) is
    # recorded, not checked.
    integrity = _keys(entry.get("integrity"), frozenset({"profile_digest"}), f"{name}: integrity")
    _nonempty_text(integrity["profile_digest"], f"{name}: integrity.profile_digest")
    if profile["profile_schema_version"] != PROFILE_SCHEMA_VERSION:
        raise InvalidResponse(f"{name}: profile_schema_version is not {PROFILE_SCHEMA_VERSION!r}")
    for key in ("profile_id", "profile_version"):
        _nonempty_text(profile[key], f"{name}: profile.{key}")
    # -- identity and correspondence: is this the profile OF this tool, in
    #    THIS catalogue, for the requested server? (not: is it correct) ------
    origin = _origin(tool_origin)
    idk, vk = _ID_KEY[origin], _VERSION_KEY[origin]
    tool = _keys(profile["tool"], frozenset({"tool_origin", idk, "tool_name"}), f"{name}: profile.tool")
    if tool["tool_origin"] != origin:
        raise BindingMismatch(f"{name}: profile.tool.tool_origin is not {origin!r}")
    if tool[idk] != mcp_server_id or tool["tool_name"] != name:
        raise BindingMismatch(f"{name}: profile.tool names another tool identity")
    if origin == TOOL_ORIGIN_BUILTIN and tool.get("mcp_server_id") is not None:
        raise BindingMismatch(f"{name}: a built-in profile names an MCP server")
    if tool.get(vk) is not None and tool[vk] != source[vk]:
        raise BindingMismatch(f"{name}: profile.tool.{vk} disagrees with the snapshot source")
    for key in ("catalogue_id", "snapshot_id"):
        if profile[key] != catalogue[key]:
            raise BindingMismatch(f"{name}: profile.{key} names another catalogue/snapshot")
    # -- currency (usage lifetime policy, kept) -------------------------------
    try:
        _timestamp(profile["issued_at"], "issued_at")
        expires = (None if profile["expires_at"] is None
                   else _timestamp(profile["expires_at"], "expires_at"))
    except InvalidResponse as exc:
        raise InvalidResponse(f"{name}: {exc}") from None
    if expires is not None and expires <= now:
        raise ExpiredProfile(f"{name}: the profile has expired")
    core = _check_core(profile["core_result"], mcp_server_id, name)
    # -- provenance, exactly as served (never recomputed) --------------------
    ref = {"profile_id": profile["profile_id"],
           "profile_version": profile["profile_version"],
           "profile_digest": integrity["profile_digest"],
           "profile_schema_version": profile["profile_schema_version"],
           "expires_at": profile["expires_at"],
           "catalogue_id": profile["catalogue_id"],
           "snapshot_id": profile["snapshot_id"],
           "signature_status": integrity.get("signature_status")}
    return copy.deepcopy(core), ref, (expires.timestamp() if expires else None)


def accept_catalogue(active: Mapping[str, Any], response: Mapping[str, Any], *,
                     mcp_server_id: str, now: datetime | None = None,
                     tool_origin: str = TOOL_ORIGIN_MCP) -> AcceptedCatalogue:
    """Accept one P8 answer for use, against the ACTIVE catalogue it was fetched
    for. Raises a ProfileSupplyError subclass on the FIRST problem; nothing
    partial is ever returned. Static content is taken as served."""
    now = now or datetime.now(timezone.utc)
    _keys(response, frozenset({"status", "catalogue", "snapshot", "profiles"}),
          "catalogue fetch")
    if response["status"] != "CATALOGUE_FOUND":
        raise InvalidResponse("catalogue fetch: status is not 'CATALOGUE_FOUND'")
    catalogue = _check_catalogue_object(response["catalogue"], mcp_server_id, "P8 catalogue",
                                        tool_origin=tool_origin)
    for key in CATALOGUE_BINDING_KEYS:
        if catalogue[key] != active[key]:
            raise CatalogueMismatch(f"P8 catalogue.{key} disagrees with the ACTIVE answer it was fetched for")
    # -- snapshot: the tools the dynamic stage will observe against ----------
    snapshot = _keys(response["snapshot"], _SNAPSHOT_REQUIRED, "snapshot")
    if snapshot["snapshot_schema_version"] not in SNAPSHOT_SCHEMA_VERSIONS_SUPPORTED:
        raise InvalidResponse("snapshot.snapshot_schema_version is not supported")
    if snapshot["snapshot_id"] != catalogue["snapshot_id"]:
        raise CatalogueMismatch("snapshot.snapshot_id disagrees with the catalogue")
    source = _check_source(snapshot["source"], mcp_server_id, "snapshot.source", tool_origin)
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
        schema = tool.get("inputSchema", tool.get("input_schema"))
        if schema is not None and not isinstance(schema, dict):
            raise InvalidResponse(f"snapshot.tools[{i}].inputSchema is not an object")
    if len(set(names)) != len(names):
        raise IncompleteCatalogue("snapshot.tools repeats a tool name")
    if len(tools) != catalogue["tool_count"]:
        raise CatalogueMismatch("snapshot.tools length disagrees with catalogue.tool_count")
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
        core, ref, expiry = _accept_profile(
            by_name[name], name=name, catalogue=catalogue, source=source,
            mcp_server_id=mcp_server_id, now=now, tool_origin=tool_origin)
        entries.append(core)
        refs[name] = ref
        if expiry is not None:
            expiries.append(expiry)
    return AcceptedCatalogue(
        catalogue_id=catalogue["catalogue_id"], snapshot_id=catalogue["snapshot_id"],
        metadata_hash=catalogue["metadata_hash"],
        profile_schema_version=catalogue["profile_schema_version"],
        source=copy.deepcopy(source),
        classifier={"name": catalogue["classifier_name"],
                    "version": catalogue["classifier_version"]},
        tool_count=catalogue["tool_count"], tools=tuple(copy.deepcopy(tools)),
        entries=tuple(entries), refs=refs,
        earliest_expiry=min(expiries) if expiries else None,
        header_binding=copy.deepcopy({key: catalogue[key] for key in CATALOGUE_BINDING_KEYS}))


def fetch_accepted_catalogue(base_url: str, active: Mapping[str, Any], *,
                             mcp_server_id: str, timeout: float = 10.0,
                             now: datetime | None = None, identity=None,
                             tool_origin: str = TOOL_ORIGIN_MCP) -> AcceptedCatalogue:
    """P8 for the ACTIVE answer's catalogue_id -- and only that id."""
    options = {"identity": identity} if identity is not None else {}
    response = get_catalogue(base_url, active["catalogue_id"], timeout=timeout, **options)
    check_owner(response, identity)
    if identity is not None and response.get("source_connection_id") != active.get("source_connection_id"):
        raise CatalogueMismatch("source connection changed between ACTIVE and catalogue")
    return accept_catalogue(active, response, mcp_server_id=mcp_server_id, now=now, tool_origin=tool_origin)
