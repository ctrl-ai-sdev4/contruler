"""A failed plugin dispatcher must not authorize any executor path."""
from types import SimpleNamespace
import pytest
from agent.tool_executor import _pre_tool_block
from agent.agent_runtime_helpers import _pre_tool_block_message


def call_guard(route, args):
    agent = SimpleNamespace(session_id="s", _current_turn_id="t", _current_api_request_id="a")
    if route == "executor":
        ref = SimpleNamespace(name="read_file", args=args, task_id="task", call_id="c", trace=[])
        return _pre_tool_block(agent, ref)
    return _pre_tool_block_message(agent, "read_file", args, "task", "c", [])


@pytest.mark.parametrize("route", ["executor", "runtime"])
def test_dispatcher_failure_blocks_and_preserves_arguments(monkeypatch, route):
    def failed(*args, **kwargs):
        raise RuntimeError("dispatcher unavailable")
    monkeypatch.setattr("hermes_cli.plugins._dispatch_pre_tool_call_hooks", failed)
    args = {"path": "example.txt"}
    message, final_args = call_guard(route, args)
    assert "BLOCKED" in message
    assert final_args is args


@pytest.mark.parametrize("route", ["executor", "runtime"])
def test_successful_dispatcher_keeps_modified_arguments(monkeypatch, route):
    revised = {"path": "approved.txt"}
    monkeypatch.setattr("hermes_cli.plugins._dispatch_pre_tool_call_hooks", lambda *a, **kw: (None, revised))
    assert call_guard(route, {"path": "original.txt"}) == (None, revised)
