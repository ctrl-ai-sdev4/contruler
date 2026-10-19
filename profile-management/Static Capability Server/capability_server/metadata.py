import json
from pathlib import Path

from .errors import MetadataSourceError


class SnapshotMetadataProvider:
    def __init__(self, path: Path, server_id: str):
        self.path = path
        self.server_id = server_id

    def load(self):
        """Read the complete tools/list snapshot without changing any metadata."""
        try:
            text = self.path.read_text(encoding="utf-8-sig")
        except FileNotFoundError as exc:
            raise MetadataSourceError("Metadata snapshot file does not exist.", reason_code="METADATA_NOT_FOUND") from exc
        except UnicodeError as exc:
            raise MetadataSourceError("Metadata snapshot is not valid UTF-8.", reason_code="METADATA_PARSE_ERROR") from exc
        except OSError as exc:
            raise MetadataSourceError("Metadata snapshot could not be read.", reason_code="METADATA_READ_ERROR") from exc
        try:
            raw = json.loads(text)
        except (ValueError, RecursionError) as exc:
            raise MetadataSourceError("Metadata snapshot JSON could not be parsed.", reason_code="METADATA_PARSE_ERROR") from exc
        try:
            tools = raw.get("tools") if isinstance(raw, dict) else raw
            if not isinstance(tools, list) or not tools:
                raise ValueError("Snapshot must be a non-empty tool array or an object containing tools.")
            seen = set()
            for tool in tools:
                if not isinstance(tool, dict):
                    raise ValueError("Each tool must be an object.")
                name = tool.get("name")
                if not isinstance(name, str) or not name.strip() or name != name.strip():
                    raise ValueError("Each tool must have a non-empty name without surrounding whitespace.")
                if name in seen:
                    raise ValueError(f"Duplicate tool identity: {name}.")
                seen.add(name)
                if "_server" in tool and tool["_server"] != self.server_id:
                    raise ValueError("Snapshot must belong to the configured single MCP server.")
            return tools
        except (ValueError, TypeError) as exc:
            raise MetadataSourceError("Metadata snapshot has an invalid Tool Metadata structure.",
                                      reason_code="METADATA_INVALID_FORMAT") from exc
