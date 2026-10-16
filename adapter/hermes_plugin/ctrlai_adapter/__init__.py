"""Observe Hermes pre-tool calls without modifying arguments or enforcing policy."""

import logging


logger = logging.getLogger(__name__)


def adapter_entry(tool_name: str = "", tool_call_id: str = "") -> None:
    """Record Adapter entry using only the tool name and call identifier."""
    logger.info(
        "CTRL+AI Adapter entry: tool_name=%r tool_call_id=%r",
        tool_name,
        tool_call_id,
    )


def _on_pre_tool_call(tool_name: str = "", tool_call_id: str = "", **kwargs) -> None:
    """Observe the call; None contributes no execution directive to Hermes."""
    adapter_entry(tool_name=tool_name, tool_call_id=tool_call_id)
    return None


def register(ctx) -> None:
    """Register the observation hook; let Hermes report registration failures."""
    ctx.register_hook("pre_tool_call", _on_pre_tool_call)
