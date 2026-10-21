"""Development builtin and native MCP policy bridges; no Tool execution.

MCP original-name/server mapping is a development candidate, not a final API.
A trusted caller explicitly binds a receiver port; no G3 settings are reused.
Runtime activation is deferred. LIVE describes the intended Hook boundary,
not proof that synthetic inputs came from Hermes. Lookup identity and request
snapshots do not pin final execution arguments or handlers.
"""

from .hermes_registry import (
    MCPIdentityObservation, BUILTIN_TOOLSETS, SUPPORTED_BUILTIN_TOOLS, observe_loaded_builtin_identity,
    observe_loaded_terminal_identity, observe_registered_mcp_identity,
)
from .policy_transport import send_policy_request
from .request import build_request, serialize_request
from .terminal_identity import TerminalIdentityObservation
from .builtin_identity import BuiltinIdentityObservation


_IDS = ("request_id", "session_id", "call_id")
_BLOCK_MESSAGE = "CTRL+AI policy check did not permit continuation."


def _block():
    return {"action": "block", "message": _BLOCK_MESSAGE}


def run_terminal_allow(*, tool_name, session_id, tool_call_id, args, port):
    """Keep the existing terminal-only public Hook helper and test seam."""
    if type(tool_name) is not str or tool_name != "terminal":
        return _block()
    return _run_builtin_allow(
        tool_name=tool_name, session_id=session_id, tool_call_id=tool_call_id,
        args=args, port=port, observe_identity=observe_loaded_terminal_identity,
        observation_type=TerminalIdentityObservation)


def run_builtin_allow(*, tool_name, session_id, tool_call_id, args, port):
    """Candidate routing is bounded; Registry identity is checked before send."""
    if type(tool_name) is not str or tool_name not in SUPPORTED_BUILTIN_TOOLS:
        return _block()
    if tool_name == "terminal":
        return run_terminal_allow(
            tool_name=tool_name, session_id=session_id, tool_call_id=tool_call_id,
            args=args, port=port)
    return _run_builtin_allow(
        tool_name=tool_name, session_id=session_id, tool_call_id=tool_call_id,
        args=args, port=port, observe_identity=lambda: observe_loaded_builtin_identity(tool_name),
        observation_type=BuiltinIdentityObservation)


def _run_builtin_allow(*, tool_name, session_id, tool_call_id, args, port,
                       observe_identity, observation_type):
    """Return None only for a matching ALLOW/CONTINUE; otherwise a static veto.

    The port is trusted caller configuration, never inferred from Tool input or
    environment. Send once; no retry, Mock fallback or direct Tool dispatch.
    """
    try:
        if (type(tool_name) is not str or tool_name not in SUPPORTED_BUILTIN_TOOLS
                or type(port) is not int or not 1 <= port <= 65535):
            return _block()
        request = build_request(
            session_id=session_id, call_id=tool_call_id,
            tool={"origin": "built_in", "tool_name": tool_name},
            arguments=args, data_source="LIVE",
        )
        snapshot = serialize_request(request)
        identity = observe_identity()
        if (type(identity) is not observation_type
                or identity.matches_at_lookup is not True):
            return _block()
        if (observation_type is BuiltinIdentityObservation
                and (identity.tool_name != tool_name or identity.toolset != BUILTIN_TOOLSETS[tool_name]
                     or type(identity.scope) is not str or not identity.scope.strip())):
            return _block()
        # Reject changes during identity lookup, including nested values and
        # JSON type changes (Python equality treats True and 1 as equal).
        # This check does not pin arguments after this boundary or the Handler.
        if serialize_request({**request, "arguments": args}) != snapshot:
            return _block()
        expected_ids = tuple(request[name] for name in _IDS)
        result = send_policy_request(request, host="127.0.0.1", port=port)
        # Keep the execution boundary explicit even if the sender is replaced.
        # Capture IDs before the sender can mutate its request argument.
        if (type(result) is not dict
                or set(result) != {"tool_call", "decision", "directive"}
                or type(result["decision"]) is not str or result["decision"] != "ALLOW"
                or type(result["directive"]) is not str or result["directive"] != "CONTINUE"):
            return _block()
        call = result["tool_call"]
        if (type(call) is not dict or set(call) != set(_IDS)
                or any(type(call[name]) is not str or call[name] != expected
                       for name, expected in zip(_IDS, expected_ids))):
            return _block()
        return None
    except (Exception, SystemExit):
        # Hermes may expose callback exceptions in logs and Tool results.
        return _block()


def run_mcp_allow(*, registry_name, session_id, tool_call_id, args, port):
    """Inactive native-MCP bridge; preserve the Hook name for identity lookup.

    Sending original_tool_name/server_name is a development mapping candidate,
    not a final Guard API contract. No Handler is called; None only continues
    the caller's Hermes path. Lookup cannot pin final arguments or dispatch.
    """
    try:
        if (type(registry_name) is not str or not registry_name.strip()
                or type(port) is not int or not 1 <= port <= 65535):
            return _block()
        registry_name.encode("utf-8")
        identity = observe_registered_mcp_identity(registry_name)
        if (type(identity) is not MCPIdentityObservation
                or identity.matches_at_lookup is not True
                or type(identity.registry_name) is not str
                or identity.registry_name != registry_name):
            return _block()
        names = (identity.server_name, identity.original_tool_name, identity.scope)
        if any(type(value) is not str or not value.strip() for value in names):
            return _block()
        for value in names:
            value.encode("utf-8")
        request = build_request(
            session_id=session_id, call_id=tool_call_id,
            tool={"origin": "mcp", "tool_name": identity.original_tool_name,
                  "mcp_server_id": identity.server_name},
            arguments=args, data_source="LIVE",
        )
        expected_ids = tuple(request[name] for name in _IDS)
        result = send_policy_request(request, host="127.0.0.1", port=port)
        # Match the terminal boundary even when a test replaces the sender.
        if (type(result) is not dict
                or set(result) != {"tool_call", "decision", "directive"}
                or type(result["decision"]) is not str or result["decision"] != "ALLOW"
                or type(result["directive"]) is not str or result["directive"] != "CONTINUE"):
            return _block()
        call = result["tool_call"]
        if (type(call) is not dict or set(call) != set(_IDS)
                or any(type(call[name]) is not str or call[name] != expected
                       for name, expected in zip(_IDS, expected_ids))):
            return _block()
        return None
    except (Exception, SystemExit):
        return _block()
