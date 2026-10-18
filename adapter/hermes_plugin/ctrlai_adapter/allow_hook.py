"""Inactive terminal/pwd ALLOW bridge; no registration or Tool execution.

Only the existing G3 terminal/pwd scope is supported. A trusted caller must
explicitly bind a development receiver port; no G3 settings are reused.
Runtime activation is deferred. LIVE describes the intended Hook boundary,
not proof that synthetic inputs came from Hermes. Lookup identity and request
snapshots do not pin final execution arguments or handlers.
"""

from .hermes_registry import observe_loaded_terminal_identity
from .policy_transport import send_policy_request
from .request import build_request
from .terminal_identity import TerminalIdentityObservation


_IDS = ("request_id", "session_id", "call_id")
_BLOCK_MESSAGE = "CTRL+AI policy check did not permit continuation."


def _block():
    return {"action": "block", "message": _BLOCK_MESSAGE}


def _is_pwd(args):
    return (type(args) is dict and len(args) == 1
            and all(type(key) is str for key in args)
            and type(args.get("command")) is str and args["command"] == "pwd")


def run_terminal_allow(*, tool_name, session_id, tool_call_id, args, port):
    """Return None only for a matching ALLOW/CONTINUE; otherwise a static veto.

    The port is trusted caller configuration, never inferred from Tool input or
    environment. Send once; no retry, Mock fallback or direct Tool dispatch.
    """
    try:
        if (type(tool_name) is not str or tool_name != "terminal" or not _is_pwd(args)
                or type(port) is not int or not 1 <= port <= 65535):
            return _block()
        identity = observe_loaded_terminal_identity()
        if (type(identity) is not TerminalIdentityObservation
                or identity.matches_at_lookup is not True):
            return _block()
        request = build_request(
            session_id=session_id, call_id=tool_call_id,
            tool={"origin": "built_in", "tool_name": tool_name},
            arguments=args, data_source="LIVE",
        )
        if not _is_pwd(request["arguments"]):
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
