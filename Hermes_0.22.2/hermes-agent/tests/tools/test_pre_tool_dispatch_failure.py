"""The model-level guard must stop before dispatch when its hook dispatcher fails."""
import model_tools


def test_dispatcher_failure_returns_plugin_block(monkeypatch):
    def failed(*args, **kwargs):
        raise RuntimeError("dispatcher unavailable")
    monkeypatch.setattr("hermes_cli.plugins._dispatch_pre_tool_call_hooks", failed)
    args = {"path": "example.txt"}
    ids = model_tools._CallIds(task_id="task", session_id="s", tool_call_id="c", turn_id="t", api_request_id="a")
    final_args, stopped = model_tools._pre_dispatch_guards("read_file", args, False, ids, [])
    assert final_args is args
    assert stopped[1] == "plugin_block"
    assert "BLOCKED" in stopped[2]
