import hashlib
from datetime import datetime
from .storage import encode

def digest(value):
    return "sha256:" + hashlib.sha256(encode(value).encode("utf-8")).hexdigest()

def source_key(source):
    origin = source.get("tool_origin")
    field = {"MCP": "mcp_server_id", "HERMES_BUILTIN": "agent_id"}.get(origin)
    if field is None or not isinstance(source.get(field), str) or not source[field].strip():
        raise ValueError("Explicit source identity required")
    other = "agent_id" if origin == "MCP" else "mcp_server_id"
    if source.get(other) is not None:
        raise ValueError("Mixed source identities")
    return encode([origin, source[field]])

def normalize(raw, source):
    source_key(source)
    entries = raw.get("tools") if isinstance(raw, dict) else raw
    if not isinstance(entries, list):
        raise ValueError("Complete tools array required")
    supplied = raw.get("source", {}) if isinstance(raw, dict) else {}
    if not isinstance(supplied, dict):
        raise ValueError("Invalid source metadata")
    for key in ("tool_origin", "agent_id", "mcp_server_id"):
        if key in supplied and supplied[key] != source.get(key):
            raise ValueError("Source mismatch")
    builtin = source["tool_origin"] == "HERMES_BUILTIN"
    version = source.get("source_version")
    if builtin and (not isinstance(version, str) or not version.strip()):
        raise ValueError("Builtin source version required")
    if builtin and supplied.get("version", version).removeprefix("v") != version.removeprefix("v"):
        raise ValueError("Version mismatch")
    tools, names = [], set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("Tool object required")
        if builtin:
            schema = entry.get("schema")
            if not isinstance(schema, dict):
                raise ValueError("Builtin schema required")
            tool = {"name": schema.get("name")}
            for old, new in (("description", "description"), ("parameters", "inputSchema"), ("outputSchema", "outputSchema"), ("annotations", "annotations")):
                if old in schema:
                    tool[new] = schema[old]
            if entry.get("name", tool["name"]) != tool["name"]:
                raise ValueError("Registry name mismatch")
        else:
            tool = dict(entry)
            if "_server" in tool and tool["_server"] != source["mcp_server_id"]:
                raise ValueError("Foreign tool source")
            for old, new in (("input_schema", "inputSchema"), ("output_schema", "outputSchema")):
                if old in tool:
                    if new in tool and tool[new] != tool[old]:
                        raise ValueError("Conflicting schema aliases")
                    tool[new] = tool.pop(old)
        name = tool.get("name")
        if not isinstance(name, str) or not name.strip() or name in names:
            raise ValueError("Missing or duplicate tool name")
        if "description" in tool and not isinstance(tool["description"], str):
            raise ValueError("Description must be text")
        for key in ("inputSchema", "outputSchema", "annotations"):
            if key in tool and not isinstance(tool[key], dict):
                raise ValueError("Schema/annotations must be objects")
        names.add(name)
        tools.append(tool)
    normalized_source = {"tool_origin": source["tool_origin"]}
    if builtin:
        normalized_source.update(agent_id=source["agent_id"], agent_version=version.removeprefix("v"))
    else:
        normalized_source.update(mcp_server_id=source["mcp_server_id"], mcp_server_version=version)
    result = {"snapshot_schema_version": "1.0", "source": normalized_source, "tools": sorted(tools, key=lambda t: t["name"])}
    encode(result)
    return result

def validate_event(event):
    source_key(event["source"])
    for field in ("event_id", "publisher_id", "publisher_epoch", "trigger"):
        if not isinstance(event.get(field), str) or not event[field].strip():
            raise ValueError("Missing event field: " + field)
    version = event.get("delivery_schema_version")
    if version == "1.1":
        from .identity import validate_identity
        validate_identity(event.get("identity"))
    elif version != "1.0" or "identity" in event:
        raise ValueError("Unsupported delivery schema or identity on legacy event")
    if type(event.get("source_sequence")) is not int or event["source_sequence"] < 1:
        raise ValueError("Invalid sequence")
    dt = datetime.fromisoformat(event["collected_at"].replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("Timezone required")
    if event["event_type"] == "TOOL_SNAPSHOT":
        if event.get("snapshot_complete") is not True or event.get("normalizer_version") != "prototype-1":
            raise ValueError("Incomplete snapshot or incompatible normalizer")
        snapshot = normalize(event["raw_metadata"], event["source"])
        if type(event.get("declared_tool_count")) is not int or event["declared_tool_count"] != len(snapshot["tools"]):
            raise ValueError("Tool count mismatch")
        return snapshot
    if event["event_type"] != "SOURCE_STATUS" or event.get("status") not in {"CONNECTED", "DISCONNECTED", "COLLECTION_FAILED"}:
        raise ValueError("Invalid status event")
    if "raw_metadata" in event or "raw_tools" in event:
        raise ValueError("Status is not an empty snapshot")


def delivery_source_key(event):
    if event.get("delivery_schema_version") == "1.1":
        from .identity import FIELDS, validate_identity
        owner = validate_identity(event.get("identity"))
        return encode([*[owner[k] for k in FIELDS], source_key(event["source"])])
    return source_key(event["source"])


def delivery_event_key(event):
    return encode([delivery_source_key(event), event["event_id"]]) if event.get("delivery_schema_version") == "1.1" else event["event_id"]
