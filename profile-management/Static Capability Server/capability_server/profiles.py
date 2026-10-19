"""Transport envelope and hashes; no capability classification is performed here."""
import copy
from datetime import datetime, timezone
import hashlib
import json

from .errors import ProfileExpired, SchemaMismatch, InvalidToolIdentity
from .repository import validate_profile

PROFILE_SCHEMA_VERSION = "1.0"


def digest(value):
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def schema_hash(tool):
    return digest({"inputSchema": tool.get("inputSchema", tool.get("input_schema")),
                   "outputSchema": tool.get("outputSchema", tool.get("output_schema"))})


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError("Expected an ISO-8601 timestamp.")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Timestamp must include a timezone.")
    return parsed


def bind_request(identity, tool):
    if identity.schema_hash is not None and identity.schema_hash != tool["tool_schema_hash"]:
        raise SchemaMismatch("Requested Tool Schema Hash does not match the stored metadata binding.")
    if identity.server_version is not None and identity.server_version != tool.get("mcp_server_version"):
        raise InvalidToolIdentity("The requested MCP server version is not bound to this snapshot.")


def require_current(record):
    expires = record["profile"].get("expires_at")
    if expires is not None and timestamp(expires) <= datetime.now(timezone.utc):
        raise ProfileExpired("The stored profile has expired; it cannot be used as a current profile.")


def build_record(core_result, metadata_tool, corpus, classifier_info, server_version=None):
    validate_profile(core_result)
    tool = {"mcp_server_id": core_result["server"], "tool_name": core_result["tool"],
            "tool_schema_hash": schema_hash(metadata_tool)}
    if server_version is not None:
        tool["mcp_server_version"] = server_version
    metadata_hash = digest(corpus)
    version_input = {"profile_schema_version": PROFILE_SCHEMA_VERSION, "tool": tool,
                     "metadata_hash": metadata_hash, "classifier": classifier_info,
                     "core_result": core_result}
    profile = {"profile_schema_version": PROFILE_SCHEMA_VERSION,
               "profile_id": "cap-" + digest([tool["mcp_server_id"], tool["tool_name"]]).split(":", 1)[1],
               "profile_version": digest(version_input), "tool": tool,
               "capability": {axis: {**copy.deepcopy(detail), "state": detail["fill_state"],
                                     "source": "metadata.classifier"}
                              for axis, detail in core_result["detail"].items()},
               "classifier": copy.deepcopy(classifier_info), "metadata_hash": metadata_hash,
               "issued_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
               "expires_at": None, "core_result": copy.deepcopy(core_result)}
    return {"profile": profile, "integrity": {"digest_algorithm": "SHA-256",
            "profile_digest": digest(profile), "signature_status": "NOT_CONFIGURED"}}


def validate_record(record):
    # Deferred imports keep raw Core profile validation available to the adapter.
    from .repository import AXES
    from .models import HASH, ToolIdentity, nonempty_string
    if not isinstance(record, dict) or set(record) != {"profile", "integrity"}:
        raise ValueError("Repository entry must contain profile and integrity.")
    profile, integrity = record["profile"], record["integrity"]
    if not isinstance(profile, dict) or not isinstance(integrity, dict):
        raise ValueError("Invalid Profile record.")
    required = {"profile_schema_version", "profile_id", "profile_version", "tool", "capability", "classifier",
                "metadata_hash", "issued_at", "expires_at", "core_result"}
    if not required <= profile.keys() or profile["profile_schema_version"] != PROFILE_SCHEMA_VERSION:
        raise ValueError("Unsupported or incomplete stored Profile schema.")
    identity = ToolIdentity.from_dict(profile["tool"])
    if identity.schema_hash is None:
        raise ValueError("Stored profile must have a Tool Schema Hash.")
    validate_profile(profile["core_result"])
    raw = profile["core_result"]
    if (identity.server, identity.tool) != (raw["server"], raw["tool"]):
        raise ValueError("Tool Identity and original Core result disagree.")
    if not isinstance(profile["capability"], dict) or set(profile["capability"]) != AXES:
        raise ValueError("All eight Capability Axes are required.")
    for axis, detail in raw["detail"].items():
        expected = {**detail, "state": detail["fill_state"], "source": "metadata.classifier"}
        if profile["capability"][axis] != expected:
            raise ValueError("Capability must retain every Core detail field and its exact value.")
    for key in ("profile_version", "metadata_hash"):
        if not isinstance(profile[key], str) or not HASH.fullmatch(profile[key]):
            raise ValueError(f"Invalid {key}.")
    expected_id = "cap-" + digest([identity.server, identity.tool]).split(":", 1)[1]
    if profile["profile_id"] != expected_id:
        raise ValueError("Invalid logical Profile ID.")
    classifier = profile["classifier"]
    if not isinstance(classifier, dict) or not all(nonempty_string(classifier.get(k)) for k in ("name", "version")):
        raise ValueError("Classifier provenance is required.")
    version_input = {key: profile[key] for key in ("profile_schema_version", "tool", "metadata_hash", "classifier", "core_result")}
    if profile["profile_version"] != digest(version_input):
        raise ValueError("Profile content does not match its immutable version.")
    timestamp(profile["issued_at"])
    if profile["expires_at"] is not None:
        timestamp(profile["expires_at"])
    if (integrity.get("digest_algorithm") != "SHA-256" or integrity.get("profile_digest") != digest(profile)
            or integrity.get("signature_status") != "NOT_CONFIGURED"):
        raise ValueError("Profile digest or unsigned prototype integrity state is invalid.")
