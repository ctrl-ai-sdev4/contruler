"""Observe Hermes pre-tool calls without modifying arguments or enforcing policy."""

import logging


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
) -> None:
    """Observe the call; None contributes no execution directive to Hermes."""
    adapter_entry(
        tool_name=tool_name,
        tool_call_id=tool_call_id,
        args=args,
        task_id=task_id,
        session_id=session_id,
        turn_id=turn_id,
        api_request_id=api_request_id,
    )
    return None


def register(ctx) -> None:
    """Register the observation hook; let Hermes report registration failures."""
    ctx.register_hook("pre_tool_call", _on_pre_tool_call)
