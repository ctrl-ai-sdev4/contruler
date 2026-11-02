"""Opt-in policy bridges; terminal/pwd ESCALATE uses a classic CLI input PoC.

MCP original-name/server mapping is a development candidate, not a final API.
A trusted caller explicitly binds a receiver port; no G3 settings are reused.
The Hermes v0.22.2 classic CLI Deny and Allow once input paths were exercised;
both produced policy-blocked Tool results. Every input outcome still blocks.
Resumption after Allow once belongs to CTRLAI-48, not this input PoC. Native
MCP retains its ALLOW/DENY path without a CLI ESCALATE input bridge.
LIVE describes the intended Hook boundary, not authenticated provenance.
Lookup identity and request snapshots do not pin final arguments or handlers.
Independent Runtime Handler non-entry and whole-Hermes protection are unverified.
"""

import json
import sys
from types import MethodType, ModuleType

from .hermes_registry import (
    MCPIdentityObservation, observe_loaded_terminal_identity, observe_registered_mcp_identity,
)
from .policy_transport import _parse_policy_response, send_policy_request
from .request import _json_value, build_request
from .terminal_identity import TerminalIdentityObservation


_IDS = ("request_id", "session_id", "call_id")
_BLOCK_MESSAGE = "CONTRULER policy check did not permit continuation."
_INPUT_POC_NOTICE = "CONTRULER input test: Tool will NOT run (even after once)."


def _block():
    return {"action": "block", "message": _BLOCK_MESSAGE}


def _is_pwd(args):
    return (type(args) is dict and len(args) == 1
            and all(type(key) is str for key in args)
            and type(args.get("command")) is str and args["command"] == "pwd")


def _current_classic_cli_callback():
    """Best-effort v0.22.2 internal API checks, never bootstrap CLI or stdin.

    Only already-loaded modules are inspected. Object identity checks are
    compatibility checks, not source attestation or a mandatory Host guard.
    A default PRE worker has no caller TLS; require the existing timeout=0
    setting without changing it. CLI/ACP markers alone do not identify a UI.
    """
    try:
        plugins, context, terminal, cli, modal, application = (
            sys.modules.get(name) for name in (
                "hermes_cli.plugins", "tools.approval_context", "tools.terminal_tool",
                "cli", "hermes_cli.cli_modal_mixin", "prompt_toolkit.application.application"))
        if any(type(module) is not ModuleType
               for module in (plugins, context, terminal, cli, modal, application)):
            return None
        timeout = plugins._resolve_hook_callback_timeout()
        if type(timeout) not in (int, float) or timeout != 0:
            return None
        if (context._is_interactive_cli() is not True
                or context._no_user_can_answer() is not False):
            return None
        callback = terminal._get_approval_callback()
        if type(callback) is not MethodType:
            return None
        owner = callback.__self__
        if (type(owner) is not cli.HermesCLI
                or callback.__func__ is not modal.CLIModalMixin._approval_callback
                or cli.HermesCLI._approval_callback is not callback.__func__):
            return None
        app = owner._app
        if (not isinstance(app, application.Application) or app.is_running is not True
                or app.loop is None or app.loop.is_running() is not True):
            return None
        # Blocking on the UI's own event loop would prevent human input.
        from asyncio import get_running_loop
        try:
            if get_running_loop() is app.loop:
                return None
        except RuntimeError:  # normal Agent/tool caller thread has no loop
            pass
        return callback
    except (Exception, SystemExit, KeyboardInterrupt):
        return None


def _terminal_escalate_poc(result, expected_ids, *, input_callback=None):
    """Validate before CLI lookup; input never authorizes Tool execution.

    input_callback retains the synthetic test seam. Normal Hook calls obtain
    only the current thread's existing classic CLI callback after validation.
    Full description delivery is not proof of full display or human reading.
    No approval gate, cache, setting write or continuation is connected here.
    """
    try:
        # Recheck the boundary even with a substituted sender. Reject native
        # values JSON encoding would silently coerce; parse a detached snapshot
        # with the existing transport contract, including all three Call IDs.
        _json_value(result, set())
        raw = json.dumps(result, ensure_ascii=False, allow_nan=False,
                         separators=(",", ":")).encode("utf-8")
        snapshot = _parse_policy_response(raw, expected_ids=expected_ids)
        if snapshot["decision"] != "ESCALATE":
            return _block()
    except (Exception, SystemExit):
        return _block()

    if input_callback is None:
        input_callback = _current_classic_cli_callback()
    if input_callback is not None:
        try:
            # Only a static notice enters command: no Tool arguments or IDs.
            # JSON presentation retains every message field/value, including
            # nested extras, whitespace, order and duplicates in arrays. It is
            # not a claim that the real CLI can display this entire string.
            description = _INPUT_POC_NOTICE + "\n\n" + json.dumps(
                snapshot["message"], ensure_ascii=False, allow_nan=False, indent=2)
            from tools.approval_human_wait import human_wait_window
            # Use the Host's current approval session key, never CONTRULER IDs.
            # Match its prompt boundary: includes the callback's approval-lock
            # wait; overlapping windows and the ceiling remain Host-owned.
            with human_wait_window():
                input_callback(_INPUT_POC_NOTICE, description,
                               allow_session=False, allow_permanent=False)
        except (Exception, SystemExit, KeyboardInterrupt):
            # Never expose callback errors, which may contain PD text or IDs.
            pass
    # No input result (including once) is an execution authorization. No
    # response is stored or associated with a resumable Call in this PoC.
    # Preserve the existing Hook wire result; ESCALATE is distinguished by
    # this validated branch, not a new Failure/Decision payload or log entry.
    return _block()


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
        if (type(result) is dict and type(result.get("decision")) is str
                and result["decision"] == "ESCALATE"):
            return _terminal_escalate_poc(result, expected_ids)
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
    """Opt-in native-MCP bridge; no CLI ESCALATE input bridge is connected.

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
