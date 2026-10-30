"""Local source normalization with lossless raw metadata preservation."""
import copy
from dataclasses import dataclass
import json
from pathlib import Path

from .errors import InvalidMetadata, MetadataSourceError
from .models import ToolOrigin, nonempty_string
from .profiles import digest


NORMALIZER_VERSION = "1.0"
SNAPSHOT_SCHEMA_VERSION = "1.0"


@dataclass(frozen=True)
class MetadataSnapshot:
    source: dict
    raw_metadata: object
    tools: list[dict]
    metadata_hash: str
    snapshot_id: str
    normalized_metadata: dict
    normalizer_version: str = NORMALIZER_VERSION
    snapshot_schema_version: str = SNAPSHOT_SCHEMA_VERSION


def _validate_schema(schema: dict) -> None:
    """Reject malformed structural fields without interpreting absent evidence."""
    if 'properties' in schema:
        if not isinstance(schema['properties'], dict):
            raise ValueError('Schema properties must be an object')
        for child in schema['properties'].values():
            if isinstance(child, dict):
                _validate_schema(child)
            elif not isinstance(child, bool):
                raise ValueError('Property schema must be an object or boolean')
    if 'required' in schema:
        required = schema['required']
        if not isinstance(required, list) or not all(isinstance(k,str) for k in required) or len(set(required)) != len(required):
            raise ValueError('Schema required must contain unique strings')
    if 'type' in schema:
        types = schema['type'] if isinstance(schema['type'],list) else [schema['type']]
        if not types or not all(isinstance(t,str) and t in {'null','boolean','object','array','number','string','integer'} for t in types):
            raise ValueError('Invalid JSON Schema type')
    for key in ('allOf','anyOf','oneOf'):
        if key in schema:
            if not isinstance(schema[key],list) or not schema[key]:
                raise ValueError('Schema composition must be a non-empty array')
            for child in schema[key]:
                if isinstance(child,dict):
                    _validate_schema(child)
                elif not isinstance(child,bool):
                    raise ValueError('Invalid composed schema')


def normalize(raw: object, origin: ToolOrigin, source_id: str,
              source_version: str | None = None, *, normalizer_version: str = NORMALIZER_VERSION,
              snapshot_schema_version: str = SNAPSHOT_SCHEMA_VERSION) -> MetadataSnapshot:
    try:
        if not nonempty_string(normalizer_version) or not nonempty_string(snapshot_schema_version):
            raise ValueError('Normalizer and snapshot schema versions are required')
        origin = ToolOrigin(origin)
        if not nonempty_string(source_id):
            raise ValueError('Invalid source ID')
        digest(raw)
        entries = raw.get('tools') if isinstance(raw, dict) else raw
        if not isinstance(entries, list) or not entries:
            raise ValueError('A complete non-empty tool array is required')
        supplied = raw.get('source', {}) if isinstance(raw, dict) else {}
        if not isinstance(supplied, dict):
            raise ValueError('Invalid source')
        source = {'tool_origin': origin.value}
        if origin == ToolOrigin.MCP:
            source['mcp_server_id'] = source_id
            source_version = source_version or supplied.get('mcp_server_version')
            source['mcp_server_version'] = source_version
        else:
            source_version = source_version or supplied.get('agent_version') or supplied.get('version')
            if not nonempty_string(source_version):
                raise ValueError('Agent version is required')
            source_version = source_version.removeprefix('v')
            source.update(agent_id=source_id, agent_version=source_version)
        if source_version is not None and not nonempty_string(source_version):
            raise ValueError('Invalid source version')
        version_key = 'mcp_server_version' if origin == ToolOrigin.MCP else 'agent_version'
        declared_version = supplied.get(version_key)
        if declared_version is None and origin == ToolOrigin.HERMES_BUILTIN:
            declared_version = supplied.get('version')
        if declared_version is not None:
            if origin == ToolOrigin.HERMES_BUILTIN and isinstance(declared_version,str):
                declared_version = declared_version.removeprefix('v')
            if declared_version != source_version:
                raise ValueError('Configured and declared source versions disagree')
        for key in ('tool_origin', 'mcp_server_id', 'agent_id'):
            if key in supplied and supplied[key] != source.get(key):
                raise ValueError('Source identity disagrees with configuration')
        tools, seen = [], set()
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError('Tool must be an object')
            if origin == ToolOrigin.HERMES_BUILTIN:
                schema = entry.get('schema')
                if not isinstance(schema, dict):
                    raise ValueError('Built-in schema is required')
                tool = {'name': schema.get('name')}
                for old, new in (('description', 'description'), ('parameters', 'inputSchema'),
                                 ('annotations', 'annotations'), ('outputSchema', 'outputSchema')):
                    if old in schema:
                        tool[new] = copy.deepcopy(schema[old])
                if entry.get('name', tool['name']) != tool['name']:
                    raise ValueError('Registry and schema names disagree')
            else:
                tool = copy.deepcopy(entry)
                if '_server' in tool and tool['_server'] != source_id:
                    raise ValueError('Tool belongs to another source')
                for old, new in (('input_schema', 'inputSchema'), ('output_schema', 'outputSchema')):
                    if old in tool:
                        if new in tool and tool[new] != tool[old]:
                            raise ValueError('Conflicting schema aliases')
                        tool[new] = tool.pop(old)
            name = tool.get('name')
            if not nonempty_string(name) or name in seen:
                raise ValueError('Missing or duplicate tool name')
            if 'description' in tool and not isinstance(tool['description'], str):
                raise ValueError('Description must be text when provided')
            for key in ('inputSchema', 'outputSchema', 'annotations'):
                if key in tool and not isinstance(tool[key], dict):
                    raise ValueError('Schema and annotations must be objects')
            for key in ('inputSchema','outputSchema'):
                if key in tool:
                    _validate_schema(tool[key])
            seen.add(name)
            tools.append(tool)
        tools.sort(key=lambda tool: tool['name'])
        normalized = {'snapshot_schema_version': snapshot_schema_version,
                      'source': copy.deepcopy(source), 'tools': copy.deepcopy(tools)}
        metadata_hash = digest(normalized)
        snapshot_id = 'snap-' + digest({'metadata_hash': metadata_hash, 'normalizer_version': normalizer_version})[7:]
        return MetadataSnapshot(source, copy.deepcopy(raw), tools, metadata_hash, snapshot_id,
                                normalized, normalizer_version, snapshot_schema_version)
    except (ValueError, TypeError, RecursionError) as exc:
        raise InvalidMetadata('Local metadata is not a valid complete source snapshot.') from exc


def load_snapshot(path: Path, origin: ToolOrigin, source_id: str,
                  source_version: str | None = None) -> MetadataSnapshot:
    from .api import reject_constant, reject_duplicate_keys
    try:
        raw = json.loads(Path(path).read_text(encoding='utf-8-sig'),
                         object_pairs_hook=reject_duplicate_keys, parse_constant=reject_constant)
    except FileNotFoundError:
        raise MetadataSourceError('Local metadata file is not available.', reason_code='METADATA_NOT_FOUND') from None
    except (OSError, UnicodeError, ValueError, RecursionError):
        raise InvalidMetadata('Local metadata could not be decoded as strict JSON.') from None
    return normalize(raw, origin, source_id, source_version)
