"""Source-default metadata for exactly terminal/read_file; no Hermes imports.

The source hashes establish reproducibility, not Registry identity or official
Profile Server verification. Runtime/user configuration and dynamic OCR schema
overrides are NOT evaluated. No actual Tool or target file is opened.
"""
import ast
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from jsonschema import Draft202012Validator

if __package__:
    from .terminal_metadata import HERMES_SOURCE, extract_terminal_metadata
else:
    from terminal_metadata import HERMES_SOURCE, extract_terminal_metadata

TOOLS_ROOT = HERMES_SOURCE.parent


def _assignments(path):
    raw = Path(path).read_bytes()
    values = {}
    for node in ast.parse(raw).body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    values[target.id] = node.value
    return raw, values


def extract_read_file_metadata(tools_root=TOOLS_ROOT):
    raw, values = _assignments(Path(tools_root) / "file_tools.py")
    constants_raw, constants = _assignments(Path(tools_root) / "file_operations_common.py")
    limit = ast.literal_eval(constants["DEFAULT_READ_LIMIT"])
    if type(limit) is not int:
        raise ValueError("invalid read limit source constant")

    def literal(node):
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name) and node.id == "DEFAULT_READ_LIMIT":
            return limit
        if isinstance(node, ast.Dict) and all(key is not None for key in node.keys):
            return {literal(key): literal(value) for key, value in zip(node.keys, node.values)}
        if isinstance(node, ast.List):
            return [literal(value) for value in node.elts]
        raise ValueError("unsupported static read_file schema expression")

    schema = literal(values["READ_FILE_SCHEMA"])
    tool = {"name": schema["name"], "description": schema["description"],
            "inputSchema": deepcopy(schema["parameters"])}
    return {"tool": tool, "provenance": {
        "kind": "test-only-local-source-default-snapshot",
        "source_file": "tools/file_tools.py", "source_sha256": sha256(raw).hexdigest(),
        "constant_source_sha256": sha256(constants_raw).hexdigest(),
        "runtime_settings_read": False}}


def validate_tools(tools):
    if not isinstance(tools, list) or len(tools) != 2:
        raise ValueError("exactly two builtin metadata entries required")
    expected = {"terminal": "command", "read_file": "path"}
    found = set()
    for tool in tools:
        if (type(tool) is not dict or set(tool) != {"name", "description", "inputSchema"}
                or type(tool["name"]) is not str or tool["name"] not in expected
                or tool["name"] in found or type(tool["description"]) is not str
                or not tool["description"].strip()):
            raise ValueError("invalid builtin metadata identity")
        schema = tool["inputSchema"]
        Draft202012Validator.check_schema(schema)
        field = expected[tool["name"]]
        if (schema.get("type") != "object" or field not in schema.get("required", [])
                or schema.get("properties", {}).get(field, {}).get("type") != "string"):
            raise ValueError("required builtin argument schema missing")
        found.add(tool["name"])
    return deepcopy(tools)


def load_demo_metadata(tools_root=TOOLS_ROOT):
    terminal = extract_terminal_metadata(Path(tools_root) / "terminal_tool.py")
    read_file = extract_read_file_metadata(tools_root)
    tools = validate_tools([terminal["tools"][0], read_file["tool"]])
    return {"tools": tools, "provenance": {
        "terminal": terminal["provenance"], "read_file": read_file["provenance"]}}
