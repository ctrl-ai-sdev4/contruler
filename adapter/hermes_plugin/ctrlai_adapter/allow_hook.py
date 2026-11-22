"""Opt-in terminal/read_file policy bridges with bounded ESCALATE continuation.

MCP original-name/server mapping is a development candidate, not a final API.
A trusted caller explicitly binds a receiver port; no G3 settings are reused.
The Hermes v0.22.2 classic CLI Deny and Allow once input paths were exercised;
both produced policy-blocked Tool results in CTRLAI-47. CTRLAI-48 can continue
only with a current execution frame and registered builtin wrapper. Native
MCP in policy mode retains ALLOW/DENY without a CLI ESCALATE bridge;
Guard Control reuses the shared input boundary after native identity validation.
LIVE describes the intended Hook boundary, not authenticated provenance.
Lookup identity and request snapshots do not pin final arguments or handlers.
Independent Runtime Handler non-entry and whole-Hermes protection are unverified.
"""

import json
import sys
import time
from types import MethodType, ModuleType

from .hermes_registry import (
    BUILTIN_SPECS, BuiltinIdentityObservation, MCPIdentityObservation,
    observe_loaded_builtin_identity, observe_loaded_terminal_identity, observe_registered_mcp_identity,
)
from .policy_transport import _parse_policy_response, send_policy_request
from .request import _json_value, build_request, serialize_request
from .terminal_identity import TerminalIdentityObservation


_IDS = ("request_id", "session_id", "call_id")
_BLOCK_MESSAGE = "CONTRULER policy check did not permit continuation."
_INPUT_POC_NOTICE = "Allow once: 검증 통과 시 1회 실행 허용. Deny: 실행 거부."


def _block():
    return {"action": "block", "message": _BLOCK_MESSAGE}


def _revision_block(transform):
    """Return a validated revision instruction as Hermes' blocked Tool result.

    Both policy and guard_control validate their own wire contracts first.
    Hermes sends this message to the Agent; only a new call can be evaluated
    again. This response never modifies arguments or grants execution.
    """
    return {"action": "block", "message": transform["instruction"]}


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


def _terminal_escalate_poc(result, expected_ids, *, input_callback=None,
                           resume=None, execution_ids=None, arguments=None, tool_name="terminal"):
    """Validate before CLI lookup; once continues only through the wrapper.

    input_callback retains the synthetic test seam. Normal Hook calls obtain
    only the current thread's existing classic CLI callback after validation.
    Full description delivery is not proof of full display or human reading.
    No approval cache or setting write; no frame means every outcome blocks.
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

    call = None
    if resume is not None:
        try:
            call = resume.prepare(ids=execution_ids, tool_name=tool_name, arguments=arguments)
            if call is None:
                return _block()
        except (Exception, SystemExit, KeyboardInterrupt):
            return _block()
    if input_callback is None:
        input_callback = _current_classic_cli_callback()
    if input_callback is not None:
        try:
            choice, _ = _request_user_decision(
                snapshot["message"], tool_name, arguments, input_callback)
            if (type(choice) is str and choice == "once" and call is not None
                    and resume.approve(call)):
                return None
        except (Exception, SystemExit, KeyboardInterrupt):
            # Never expose callback errors, which may contain PD text or IDs.
            pass
    # Every other outcome fails closed; Host still owns dispatch and POST.
    return _block()


def _approval_description(message, tool_name, arguments, mcp_tool=None):
    """Display caller-verified identity; never infer Tool origin from arguments.

    Callers validate builtin names or supply matched native MCP metadata before
    entering this display-only helper. JSON values retain all request/policy data.
    """
    def value(data):
        return json.dumps(data, ensure_ascii=False, allow_nan=False)

    if mcp_tool is None:
        rows = ["Tool 유형: 내장 (origin=\"built_in\")", "Tool 이름: " + value(tool_name)]
    else:
        rows = [
            "MCP 서버: " + value(mcp_tool["mcp_server_id"]),
            "Tool 이름: " + value(mcp_tool["tool_name"]),
            "등록명: " + value(tool_name) + " (origin=" + value(mcp_tool["origin"]) + ")",
        ]
    rows.extend(["실행 인자: " + value(arguments), "정책 제목: " + value(message["title"])])
    for field, label in (("risks", "위험"), ("unchecked", "미확인")):
        items = message[field]
        if not items:
            rows.append(label + ": []")
        for index, item in enumerate(items, 1):
            rows.append(f"{label} [{index}]: " + value(item))
    # Unknown fields are still approval information. Never drop them to fit the UI.
    for data, known, label in (
            (message, {"title", "risks", "unchecked"}, "추가 정책 정보"),
            (mcp_tool if mcp_tool is not None else {},
             {"origin", "mcp_server_id", "tool_name"}, "추가 Tool 정보")):
        extra = {key: item for key, item in data.items() if key not in known}
        if extra:
            rows.append(label + ": " + value(extra))
    return "\n".join(rows)


def _request_user_decision(message, tool_name, arguments, input_callback, *, clock=time.monotonic,
                           mcp_tool=None):
    """Shared input/display boundary only; callers validate their OWN response contract.

    Return the choice and time actually inside the existing CLI callback. No
    policy parsing, approval cache, permit issuance or Tool dispatch happens here.
    The Host owns prompt timeout, approval-lock serialization and wait accounting.
    Every supported CONTRULER ESCALATE uses the same title, notice and policy rows.
    CONTRULER opts into Hermes' native render/selection completeness gate. A
    clipped or unverifiable display returns display_incomplete, never once or deny.
    Hosts without this keyword fail closed through the callers' error handling.
    """
    description = _approval_description(message, tool_name, arguments, mcp_tool)
    from tools.approval_human_wait import human_wait_window
    # Use the Host's current session key. Serialization and validation stay outside.
    with human_wait_window():
        started = clock()
        choice = input_callback(_INPUT_POC_NOTICE, description,
                                allow_session=False, allow_permanent=False,
                                require_complete_display=True,
                                approval_title="CONTRULER 실행 승인 요청")
        elapsed = clock() - started
    return choice, elapsed


def run_terminal_allow(*, tool_name, session_id, tool_call_id, args, port,
                       resume=None, task_id=None, turn_id=None, api_request_id=None):
    """Preserve the terminal helper; route validated JSON objects, not pwd only."""
    if type(tool_name) is not str or tool_name != "terminal":
        return _block()
    return _run_builtin_allow(
        tool_name=tool_name, session_id=session_id, tool_call_id=tool_call_id, args=args, port=port,
        resume=resume, task_id=task_id, turn_id=turn_id, api_request_id=api_request_id,
        observe_identity=observe_loaded_terminal_identity, observation_type=TerminalIdentityObservation)


def run_builtin_allow(*, tool_name, session_id, tool_call_id, args, port,
                      resume=None, task_id=None, turn_id=None, api_request_id=None):
    """Bounded builtin routing; names alone never establish Handler identity."""
    if type(tool_name) is not str or tool_name not in BUILTIN_SPECS:
        return _block()
    if tool_name == "terminal":
        return run_terminal_allow(
            tool_name=tool_name, session_id=session_id, tool_call_id=tool_call_id, args=args, port=port,
            resume=resume, task_id=task_id, turn_id=turn_id, api_request_id=api_request_id)
    return _run_builtin_allow(
        tool_name=tool_name, session_id=session_id, tool_call_id=tool_call_id, args=args, port=port,
        resume=resume, task_id=task_id, turn_id=turn_id, api_request_id=api_request_id,
        observe_identity=lambda: observe_loaded_builtin_identity(tool_name),
        observation_type=BuiltinIdentityObservation)


def _run_builtin_allow(*, tool_name, session_id, tool_call_id, args, port, resume,
                       task_id, turn_id, api_request_id, observe_identity, observation_type):
    """Continue matching ALLOW or call-local wrapped ESCALATE once only.

    The port is trusted caller configuration, never inferred from Tool input or
    environment. Send once; no retry, Mock fallback or direct Tool dispatch.
    """
    try:
        if type(port) is not int or not 1 <= port <= 65535:
            return _block()
        request = build_request(
            session_id=session_id, call_id=tool_call_id,
            tool={"origin": "built_in", "tool_name": tool_name},
            arguments=args, data_source="LIVE",
        )
        encoded = serialize_request(request)
        identity = observe_identity()
        if type(identity) is not observation_type or identity.matches_at_lookup is not True:
            return _block()
        if (observation_type is BuiltinIdentityObservation
                and (identity.tool_name != tool_name or identity.toolset != BUILTIN_SPECS[tool_name][0]
                     or type(identity.scope) is not str or not identity.scope.strip())):
            return _block()
        if serialize_request({**request, "arguments": args}) != encoded:
            return _block()
        expected_ids = tuple(request[name] for name in _IDS)
        approved_arguments = json.loads(encoded)["arguments"]
        result = send_policy_request(request, host="127.0.0.1", port=port)
        if (type(result) is dict and type(result.get("decision")) is str
                and result["decision"] == "TRANSFORM"):
            # Recheck substituted senders without duplicating the wire contract.
            _json_value(result, set())
            raw = json.dumps(result, ensure_ascii=False, allow_nan=False,
                             separators=(",", ":")).encode("utf-8")
            snapshot = _parse_policy_response(raw, expected_ids=expected_ids)
            return _revision_block(snapshot["transform"])
        if (type(result) is dict and type(result.get("decision")) is str
                and result["decision"] == "ESCALATE"):
            if resume is None:
                return _terminal_escalate_poc(result, expected_ids, tool_name=tool_name,
                                             arguments=approved_arguments)
            return _terminal_escalate_poc(
                result, expected_ids, resume=resume,
                execution_ids=(task_id, session_id, tool_call_id, turn_id, api_request_id),
                arguments=approved_arguments, tool_name=tool_name)
        # Keep the execution boundary explicit even if the sender is replaced.
        # Capture IDs before the sender can mutate its request argument.
        # Trace IDs are checked as text, not against an independent evaluation record.
        _json_value(result, set())
        raw = json.dumps(result, ensure_ascii=False, allow_nan=False,
                         separators=(",", ":")).encode("utf-8")
        snapshot = _parse_policy_response(raw, expected_ids=expected_ids)
        if snapshot["decision"] != "ALLOW" or snapshot["directive"] != "CONTINUE":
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
        if (type(result) is dict and type(result.get("decision")) is str
                and result["decision"] == "TRANSFORM"):
            # Keep the same substituted-sender boundary as the builtin path.
            _json_value(result, set())
            raw = json.dumps(result, ensure_ascii=False, allow_nan=False,
                             separators=(",", ":")).encode("utf-8")
            snapshot = _parse_policy_response(raw, expected_ids=expected_ids)
            return _revision_block(snapshot["transform"])
        # Match the terminal boundary even when a test replaces the sender.
        _json_value(result, set())
        raw = json.dumps(result, ensure_ascii=False, allow_nan=False,
                         separators=(",", ":")).encode("utf-8")
        snapshot = _parse_policy_response(raw, expected_ids=expected_ids)
        if snapshot["decision"] != "ALLOW" or snapshot["directive"] != "CONTINUE":
            return _block()
        return None
    except (Exception, SystemExit):
        return _block()
