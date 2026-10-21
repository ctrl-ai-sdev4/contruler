"""Read Hermes metadata as data, never import or execute Hermes source."""
import ast
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path


def _hermes_source_root():
    """Resolve configuration only; do not inspect or load a Hermes installation."""
    value = os.environ.get("CTRLAI_HERMES_SOURCE_ROOT")
    if value is None:
        return Path.home() / ".hermes" / "hermes-agent"
    if not value.strip():
        raise ValueError("CTRLAI_HERMES_SOURCE_ROOT must not be empty")
    root = Path(value).expanduser()
    if not root.is_absolute():
        raise ValueError("CTRLAI_HERMES_SOURCE_ROOT must be an absolute source root")
    return root


# Import-time snapshot, independent of HERMES_HOME; existence is checked on use.
HERMES_SOURCE = _hermes_source_root() / "tools" / "terminal_tool.py"
METADATA = Path(__file__).parent / "fixtures/terminal_metadata.json"


def extract_terminal_metadata(source=HERMES_SOURCE):
    raw = Path(source).read_bytes()
    assignments = {}
    for node in ast.parse(raw).body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    assignments[target.id] = node.value
    timeout = assignments["FOREGROUND_MAX_TIMEOUT"]
    if (not isinstance(timeout, ast.Call) or not isinstance(timeout.func, ast.Name)
            or timeout.func.id != "_safe_parse_import_env"):
        raise ValueError("unsupported timeout declaration")
    # Read the SOURCE DEFAULT only. No environment/config lookup or Call eval.
    default = ast.literal_eval(timeout.args[1])
    if type(default) is not int:
        raise ValueError("invalid timeout source default")
    bindings = {"TERMINAL_TOOL_DESCRIPTION": ast.literal_eval(assignments["TERMINAL_TOOL_DESCRIPTION"]),
                "FOREGROUND_MAX_TIMEOUT": default}

    def literal(node):
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            return bindings[node.id]
        if isinstance(node, ast.Dict) and all(key is not None for key in node.keys):
            return {literal(key): literal(value) for key, value in zip(node.keys, node.values)}
        if isinstance(node, ast.List):
            return [literal(value) for value in node.elts]
        if isinstance(node, ast.JoinedStr):
            return "".join(str(literal(value)) for value in node.values)
        if (isinstance(node, ast.FormattedValue) and node.conversion == -1
                and node.format_spec is None):
            return literal(node.value)
        raise ValueError("unsupported static metadata expression")

    schema = literal(assignments["TERMINAL_SCHEMA"])
    return {"provenance": {
        "kind": "test-only-local-source-default-snapshot",
        "source_file": "tools/terminal_tool.py", "source_sha256": sha256(raw).hexdigest(),
        "foreground_max_timeout_source_default": default, "runtime_settings_read": False,
    }, "tools": [{"name": schema["name"], "description": schema["description"],
                  "inputSchema": schema["parameters"]}]}


def load_terminal_metadata(path=METADATA):
    from jsonschema import Draft202012Validator
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    tools = document.get("tools")
    if not isinstance(tools, list) or len(tools) != 1:
        raise ValueError("one local terminal metadata entry required")
    tool = tools[0]
    if (not isinstance(tool, dict) or set(tool) != {"name", "description", "inputSchema"}
            or tool["name"] != "terminal" or type(tool["description"]) is not str
            or not tool["description"].strip()):
        raise ValueError("invalid local terminal metadata identity")
    schema = tool["inputSchema"]
    if (not isinstance(schema, dict) or schema.get("type") != "object"
            or "command" not in schema.get("required", [])
            or schema.get("properties", {}).get("command", {}).get("type") != "string"):
        raise ValueError("terminal input schema missing")
    Draft202012Validator.check_schema(schema)
    provenance = document.get("provenance", {})
    if (provenance.get("kind") != "test-only-local-source-default-snapshot"
            or provenance.get("runtime_settings_read") is not False):
        raise ValueError("source-default metadata provenance required")
    return deepcopy(document)
