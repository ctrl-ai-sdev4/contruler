from dataclasses import dataclass
import re

from .errors import InvalidRequest, InvalidToolIdentity

HASH = re.compile(r"sha256:[0-9a-f]{64}\Z")


def nonempty_string(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


@dataclass(frozen=True)
class ToolIdentity:
    server: str
    tool: str
    schema_hash: str | None = None
    server_version: str | None = None

    @classmethod
    def from_dict(cls, value):
        required = {"mcp_server_id", "tool_name"}
        allowed = required | {"mcp_server_version", "tool_schema_hash"}
        if not isinstance(value, dict) or not required <= value.keys():
            raise InvalidRequest("tool.mcp_server_id and tool.tool_name are required.")
        if value.keys() - allowed:
            raise InvalidToolIdentity("Unsupported Tool Identity fields.")
        for key in required | ({"mcp_server_version"} if "mcp_server_version" in value else set()):
            if not nonempty_string(value[key]):
                raise InvalidToolIdentity(f"tool.{key} must be a non-empty string without surrounding whitespace.")
        if "tool_schema_hash" in value and (not isinstance(value["tool_schema_hash"], str)
                                            or not HASH.fullmatch(value["tool_schema_hash"])):
            raise InvalidToolIdentity("tool.tool_schema_hash must be sha256 followed by 64 lowercase hexadecimal digits.")
        return cls(value["mcp_server_id"], value["tool_name"], value.get("tool_schema_hash"), value.get("mcp_server_version"))

    def as_dict(self):
        return {"mcp_server_id": self.server, "tool_name": self.tool,
                **({"mcp_server_version": self.server_version} if self.server_version is not None else {}),
                **({"tool_schema_hash": self.schema_hash} if self.schema_hash is not None else {})}


@dataclass(frozen=True)
class ResolveRequest:
    request_id: str
    tool: ToolIdentity
    supported_versions: tuple[str, ...]

    @classmethod
    def from_request(cls, body):
        if not isinstance(body, dict) or set(body) != {"request_id", "tool", "client"}:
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
        return cls(body["request_id"], ToolIdentity.from_dict(body["tool"]), tuple(versions))


# Bounded batch size; the HTTP body limit also applies to P2.
MAX_BATCH_TOOLS = 256


@dataclass(frozen=True)
class BatchResolveRequest:
    request_id: str
    tools: tuple
    supported_versions: tuple[str, ...]

    @classmethod
    def from_request(cls, body):
        required = {"request_id", "tools", "profile_schema_versions_supported"}
        if not isinstance(body, dict) or set(body) != required:
            raise InvalidRequest("Batch request must contain request_id, tools and profile_schema_versions_supported.")
        if not nonempty_string(body["request_id"]):
            raise InvalidRequest("request_id must be a non-empty string without surrounding whitespace.")
        tools = body["tools"]
        if not isinstance(tools, list) or not 1 <= len(tools) <= MAX_BATCH_TOOLS:
            raise InvalidRequest(f"tools must contain between 1 and {MAX_BATCH_TOOLS} entries.")
        versions = body["profile_schema_versions_supported"]
        if not isinstance(versions, list) or not versions or not all(nonempty_string(v) for v in versions):
            raise InvalidRequest("profile_schema_versions_supported must be a non-empty string array.")
        # Identity errors are deliberately validated per item by the service.
        return cls(body["request_id"], tuple(tools), tuple(versions))
