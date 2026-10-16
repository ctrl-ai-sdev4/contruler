"""Observe Hermes pre-tool calls without modifying arguments or enforcing policy."""

import logging


logger = logging.getLogger(__name__)


def adapter_entry(
    tool_name: str = "", tool_call_id: str = "", *, args: dict | None = None
) -> None:
    """Receive arguments in memory and record only identifiers and argument metadata."""
    logger.info(
        "CTRL+AI Adapter entry: tool_name=%r tool_call_id=%r args_type=%s args_count=%d",
        tool_name,
        tool_call_id,
        type(args).__name__,
        len(args) if isinstance(args, dict) else 0,
    )


def _on_pre_tool_call(
    tool_name: str = "", tool_call_id: str = "", *, args: dict | None = None, **kwargs
) -> None:
    """Observe the call; None contributes no execution directive to Hermes."""
    adapter_entry(tool_name=tool_name, tool_call_id=tool_call_id, args=args)
    return None


def register(ctx) -> None:
    """Register the observation hook; let Hermes report registration failures."""
    ctx.register_hook("pre_tool_call", _on_pre_tool_call)
