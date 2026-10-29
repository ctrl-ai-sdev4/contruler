"""Observe Hermes calls; register one legacy, policy or PRE-intake development route."""

import logging
import os


logger = logging.getLogger(__name__)
_NOT_PROVIDED = object()


def _observation_state(value: object, expected_type: type) -> str:
    """Describe received values only; do not decide whether a field is required."""
    if value is _NOT_PROVIDED:
        return "NOT_PROVIDED"
    if value is None:
        return "NULL"
    if not isinstance(value, expected_type):
        return "INVALID_TYPE"
    if isinstance(value, str):
        return "PRESENT" if value.strip() else "EMPTY"
    return "PRESENT" if value else "EMPTY"


def adapter_entry(
    tool_name: object = _NOT_PROVIDED,
    tool_call_id: object = _NOT_PROVIDED,
    *,
    args: object = _NOT_PROVIDED,
    task_id: object = _NOT_PROVIDED,
    session_id: object = _NOT_PROVIDED,
    turn_id: object = _NOT_PROVIDED,
    api_request_id: object = _NOT_PROVIDED,
) -> None:
    """Observe raw inputs in memory; log new IDs only as presence/type states.

    The sentinel distinguishes omitted inputs from explicit None here. Hermes may
    already have collapsed missing/None IDs to ""; that distinction is lost.
    """
    states = {
        name: _observation_state(value, str)
        for name, value in (
            ("tool_name", tool_name),
            ("tool_call_id", tool_call_id),
            ("task_id", task_id),
            ("session_id", session_id),
            ("turn_id", turn_id),
            ("api_request_id", api_request_id),
        )
    }
    states["args"] = _observation_state(args, dict)
    logger.info(
        "CTRL+AI Adapter entry: tool_name=%r tool_call_id=%r args_type=%s "
        "args_count=%d observation_states=%s",
        tool_name if isinstance(tool_name, str) else None,
        tool_call_id if isinstance(tool_call_id, str) else None,
        type(args).__name__ if args is not _NOT_PROVIDED else "NOT_PROVIDED",
        len(args) if isinstance(args, dict) else 0,
        states,
    )


def _on_pre_tool_call(
    tool_name: object = _NOT_PROVIDED,
    tool_call_id: object = _NOT_PROVIDED,
    *,
    args: object = _NOT_PROVIDED,
    task_id: object = _NOT_PROVIDED,
    session_id: object = _NOT_PROVIDED,
    turn_id: object = _NOT_PROVIDED,
    api_request_id: object = _NOT_PROVIDED,
    **kwargs,
) -> dict | None:
    """Observe every call; opt-in G3 trial applies only to exact terminal calls."""
    adapter_entry(
        tool_name=tool_name,
        tool_call_id=tool_call_id,
        args=args,
        task_id=task_id,
        session_id=session_id,
        turn_id=turn_id,
        api_request_id=api_request_id,
    )
    if type(tool_name) is str and tool_name == "terminal":
        try:
            flag = os.environ.get("CTRLAI_ADAPTER_G3_TEST_ENABLED")
            if flag is not None and (type(flag) is not str or flag != "0"):
                from .g3_trial import run_terminal_trial
                return run_terminal_trial(session_id=session_id, tool_call_id=tool_call_id, args=args)
        except (Exception, SystemExit):
            return {"action": "block",
                    "message": "CTRL+AI G3 trial setup failed; Mock receipt is unconfirmed (not a Guard Decision)."}
    return None


def _on_allow_pre_tool_call(
    tool_name: object = _NOT_PROVIDED,
    tool_call_id: object = _NOT_PROVIDED,
    *,
    port: int,
    args: object = _NOT_PROVIDED,
    task_id: object = _NOT_PROVIDED,
    session_id: object = _NOT_PROVIDED,
    turn_id: object = _NOT_PROVIDED,
    api_request_id: object = _NOT_PROVIDED,
    **kwargs,
) -> dict | None:
    """Terminal/pwd and native MCP policy entry; a trusted caller binds port.

    Never call G3 here: a Mock ACK cannot bypass policy. register() selects
    this path only through validated local development settings.
    """
    try:
        from .allow_hook import run_terminal_allow

        adapter_entry(
            tool_name=tool_name, tool_call_id=tool_call_id, args=args,
            task_id=task_id, session_id=session_id, turn_id=turn_id,
            api_request_id=api_request_id,
        )
        if type(tool_name) is str and tool_name == "terminal":
            return run_terminal_allow(
                tool_name=tool_name, session_id=session_id,
                tool_call_id=tool_call_id, args=args, port=port,
            )
        from .allow_hook import run_mcp_allow

        return run_mcp_allow(
            registry_name=tool_name, session_id=session_id,
            tool_call_id=tool_call_id, args=args, port=port,
        )
    except (Exception, SystemExit):
        # Also cover helper import and observation failures without exposing them.
        return {"action": "block",
                "message": "CTRL+AI policy check did not permit continuation."}


def _on_router_block(**payload) -> dict:
    """Observe a pre-policy rejection once, without disclosing its cause."""
    try:
        adapter_entry(**{
            key: payload[key] for key in (
                "tool_name", "tool_call_id", "args", "task_id", "session_id",
                "turn_id", "api_request_id",
            ) if key in payload
        })
    except (Exception, SystemExit):
        pass  # Observation failure cannot turn a rejection into continuation.
    return {"action": "block",
            "message": "CTRL+AI policy check did not permit continuation."}


def _policy_g3_disabled() -> bool:
    flag = os.environ.get("CTRLAI_ADAPTER_G3_TEST_ENABLED")
    return flag is None or (type(flag) is str and flag == "0")


def _make_policy_router(port):
    """Capture an approved local port; never read it from Hook/Tool input."""
    def policy_router(**payload):
        try:
            arguments = payload.get("args")
            if ("port" in payload
                    or (isinstance(arguments, dict) and "port" in arguments)
                    or not _policy_g3_disabled()):
                return _on_router_block(**payload)
        except (Exception, SystemExit):
            return _on_router_block(**payload)
        try:
            return _on_allow_pre_tool_call(port=port, **payload)
        except (Exception, SystemExit):
            # The delegated callback may already have observed this call.
            return {"action": "block",
                    "message": "CTRL+AI policy check did not permit continuation."}

    return policy_router


def register(ctx) -> None:
    """Register one local-development route, not a production enforcement gate.

    Mode/port are registration snapshots; G3 conflicts are checked again on
    policy calls. Hermes get_config may mask file-read errors as missing keys.
    Legacy retains its original callback and per-call G3 behavior.
    pre_intake sends native-MCP PRE requests to the configured ARSF address and
    always blocks: a 202 receipt is not an execution decision (see pre_intake).
    """
    callback = _on_router_block
    try:
        mode = ctx.get_config("ctrlai_execution_mode", _NOT_PROVIDED)
        if mode is _NOT_PROVIDED or (type(mode) is str and mode == "legacy"):
            callback = _on_pre_tool_call
        elif type(mode) is str and mode == "policy":
            port = ctx.get_config("ctrlai_guard_port", _NOT_PROVIDED)
            if type(port) is int and 1 <= port <= 65535 and _policy_g3_disabled():
                callback = _make_policy_router(port)
        elif type(mode) is str and mode == "pre_intake":
            url = ctx.get_config("ctrlai_arsf_url", _NOT_PROVIDED)
            timeout = ctx.get_config("ctrlai_arsf_timeout_seconds", _NOT_PROVIDED)
            if type(url) is str and _policy_g3_disabled():
                from .pre_intake import make_intake_router
                router = make_intake_router(
                    url, g3_disabled=_policy_g3_disabled,
                    **({} if timeout is _NOT_PROVIDED else {"timeout": timeout}))
                if router is not None:
                    callback = router
    except (Exception, SystemExit):
        # Query failures are distinct from explicit invalid values above,
        # but both register a rejecting callback with the same safe message.
        callback = _on_router_block
    ctx.register_hook("pre_tool_call", callback)
