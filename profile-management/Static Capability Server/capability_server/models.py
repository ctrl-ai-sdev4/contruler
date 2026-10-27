from dataclasses import dataclass
import re
from enum import Enum

from .errors import InvalidRequest, InvalidToolIdentity

HASH = re.compile(r"sha256:[0-9a-f]{64}\Z")


def nonempty_string(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


class ToolOrigin(str, Enum):
    MCP = "MCP"
    HERMES_BUILTIN = "HERMES_BUILTIN"


@dataclass(frozen=True)
class ToolIdentity:
    server: str | None
    tool: str
    schema_hash: str | None = None
    server_version: str | None = None
    origin: ToolOrigin = ToolOrigin.MCP
    agent_id: str | None = None
    agent_version: str | None = None

    @property
    def source_id(self):
        return self.server if self.origin == ToolOrigin.MCP else self.agent_id

    @property
    def key(self):
        return self.origin.value, self.source_id, self.tool

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value, dict) or "tool_name" not in value:
            raise InvalidRequest("tool.tool_name is required.")
        try:
            origin = ToolOrigin(value.get("tool_origin", "MCP"))
        except (ValueError, TypeError):
            raise InvalidToolIdentity("Unsupported tool_origin.") from None
        allowed = {"tool_origin", "tool_name", "tool_schema_hash", "mcp_server_id",
                   "mcp_server_version", "agent_id", "agent_version"}
        if value.keys() - allowed or not nonempty_string(value["tool_name"]):
            raise InvalidToolIdentity("Invalid Tool Identity fields.")
        source_key = "mcp_server_id" if origin == ToolOrigin.MCP else "agent_id"
        if not nonempty_string(value.get(source_key)):
            raise InvalidToolIdentity(f"tool.{source_key} is required.")
        forbidden = ("agent_id", "agent_version") if origin == ToolOrigin.MCP else ("mcp_server_id", "mcp_server_version")
        if any(value.get(key) is not None for key in forbidden):
            raise InvalidToolIdentity("Origin identity fields cannot be mixed.")
        for key in ("mcp_server_version", "agent_version"):
            if value.get(key) is not None and not nonempty_string(value[key]):
                raise InvalidToolIdentity(f"Invalid {key}.")
        if "tool_schema_hash" in value and (not isinstance(value["tool_schema_hash"], str)
                                            or not HASH.fullmatch(value["tool_schema_hash"])):
            raise InvalidToolIdentity("Invalid tool_schema_hash.")
        return cls(value.get("mcp_server_id"), value["tool_name"], value.get("tool_schema_hash"),
                   value.get("mcp_server_version"), origin, value.get("agent_id"), value.get("agent_version"))

    def as_dict(self):
        value = {"mcp_server_id": self.server, "tool_name": self.tool}
        if self.origin == ToolOrigin.HERMES_BUILTIN:
            value.update(tool_origin=self.origin.value, agent_id=self.agent_id, agent_version=self.agent_version)
        elif self.server_version is not None:
            value["mcp_server_version"] = self.server_version
        if self.schema_hash is not None:
            value["tool_schema_hash"] = self.schema_hash
        return value


@dataclass(frozen=True)
class ResolveRequest:
    request_id: str
    tool: ToolIdentity
    supported_versions: tuple[str, ...]
    snapshot_id: str | None = None
    catalogue_id: str | None = None

    @classmethod
    def from_request(cls, body):
        if not isinstance(body, dict) or not {"request_id", "tool", "client"} <= body.keys() or body.keys() - {"request_id", "tool", "client", "snapshot_id", "catalogue_id"}:
            raise InvalidRequest("Request must contain request_id, tool and client.")
        if not nonempty_string(body["request_id"]):
            raise InvalidRequest("request_id must be a non-empty string without surrounding whitespace.")
        client = body["client"]
        if (not isinstance(client, dict) or "profile_schema_versions_supported" not in client
                or client.keys() - {"arsf_version", "profile_schema_versions_supported"}):
            raise InvalidRequest("client.profile_schema_versions_supported is required.")
        versions = client["profile_schema_versions_supported"]
        if not isinstance(versions, list) or not versions or not all(nonempty_string(v) for v in versions):
            raise InvalidRequest("profile_schema_versions_supported must be a non-empty string array.")
        if "arsf_version" in client and not nonempty_string(client["arsf_version"]):
            raise InvalidRequest("client.arsf_version must be a non-empty string.")
        for key in ("snapshot_id", "catalogue_id"):
            if key in body and not nonempty_string(body[key]):
                raise InvalidRequest(f"{key} must be non-empty when provided.")
        return cls(body["request_id"], ToolIdentity.from_dict(body["tool"]), tuple(versions),
                   body.get("snapshot_id"), body.get("catalogue_id"))


# Bounded batch size; the HTTP body limit also applies to P2.
MAX_BATCH_TOOLS = 256


@dataclass(frozen=True)
class BatchResolveRequest:
    request_id: str
    tools: tuple
    supported_versions: tuple[str, ...]
    catalogue_id: str | None = None
    snapshot_id: str | None = None

    @classmethod
    def from_request(cls, body):
        required = {"request_id", "tools", "profile_schema_versions_supported"}
        if not isinstance(body, dict) or not required <= body.keys() or body.keys() - required - {"catalogue_id", "snapshot_id"}:
            raise InvalidRequest("Batch request must contain request_id, tools and profile_schema_versions_supported.")
        if not nonempty_string(body["request_id"]):
            raise InvalidRequest("request_id must be a non-empty string without surrounding whitespace.")
        tools = body["tools"]
        if not isinstance(tools, list) or not 1 <= len(tools) <= MAX_BATCH_TOOLS:
            raise InvalidRequest(f"tools must contain between 1 and {MAX_BATCH_TOOLS} entries.")
        versions = body["profile_schema_versions_supported"]
        if not isinstance(versions, list) or not versions or not all(nonempty_string(v) for v in versions):
            raise InvalidRequest("profile_schema_versions_supported must be a non-empty string array.")
        for key in ("catalogue_id", "snapshot_id"):
            if key in body and not nonempty_string(body[key]):
                raise InvalidRequest(f"{key} must be non-empty when provided.")
        # Identity errors are deliberately validated per item by the service.
        return cls(body["request_id"], tuple(tools), tuple(versions), body.get("catalogue_id"), body.get("snapshot_id"))
