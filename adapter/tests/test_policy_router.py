"""Fake Plugin Context and policy helpers only; no Hermes, server or Tool."""

import copy
import importlib
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes_plugin"))
adapter = importlib.import_module("ctrlai_adapter")
allow = importlib.import_module("ctrlai_adapter.allow_hook")
trial = importlib.import_module("ctrlai_adapter.g3_trial")
BLOCK = {"action": "block", "message": "CONTRULER policy check did not permit continuation."}


def fixture():
    return {"tool_name": "terminal", "args": {"command": "pwd"},
            "tool_call_id": " call_router ", "session_id": " session_router ",
            "task_id": "task_router", "turn_id": "turn_router", "api_request_id": "api_router"}


class FakeContext:
    def __init__(self, settings=None, *, error_key=None, error=None):
        self.settings = {} if settings is None else dict(settings)
        self.error_key = error_key
        self.error = error
        self.queries = []
        self.defaults = []
        self.hooks = []
        self.unload_callbacks = []

    def get_config(self, key, default=None):
        self.queries.append(key)
        self.defaults.append(default)
        if key == self.error_key:
            raise self.error
        return self.settings.get(key, default)

    def register_hook(self, name, callback):
        self.hooks.append((name, callback))

    def on_unload(self, callback):
        self.unload_callbacks.append(callback)


class PolicyRouterTests(unittest.TestCase):
    def setUp(self):
        self.g3_flag = None
        self.environment = self.enterContext(patch.object(
            adapter.os.environ, "get", side_effect=self.env_get))
        self.observer = self.enterContext(patch.object(
            adapter, "adapter_entry", wraps=adapter.adapter_entry))
        self.terminal = self.enterContext(patch.object(allow, "run_terminal_allow", return_value=None))
        self.builtin = self.enterContext(patch.object(allow, "run_builtin_allow", return_value=None))
        self.mcp = self.enterContext(patch.object(allow, "run_mcp_allow", return_value=None))
        self.g3 = self.enterContext(patch.object(trial, "run_terminal_trial", return_value=None))
        self.sender = self.enterContext(patch.object(
            allow, "send_policy_request", side_effect=AssertionError("Guard connection forbidden")))
        self.mock_sender = self.enterContext(patch.object(
            trial, "send_mock_request", side_effect=AssertionError("Mock send forbidden")))
        self.direct = Mock(side_effect=AssertionError("Tool execution forbidden"))
        self.enterContext(patch.dict(sys.modules, {
            "model_tools": SimpleNamespace(handle_function_call=self.direct),
            "tools.registry": SimpleNamespace(registry=SimpleNamespace(dispatch=self.direct)),
            "tools.mcp_tool_handlers": SimpleNamespace(_make_tool_handler=self.direct),
        }))
        self.socket = self.enterContext(patch(
            "socket.socket", side_effect=AssertionError("socket forbidden")))
        self.process = self.enterContext(patch(
            "subprocess.Popen", side_effect=AssertionError("process forbidden")))

    def env_get(self, key, default=None):
        # Mock reads only: no environment-variable values are changed or read.
        if key == "CTRLAI_ADAPTER_G3_TEST_ENABLED":
            return self.g3_flag
        return default

    def tearDown(self):
        for mock in (self.sender, self.mock_sender, self.direct, self.socket, self.process):
            mock.assert_not_called()

    def register_route(self, settings=None, **errors):
        context = FakeContext(settings, **errors)
        adapter.register(context)
        self.assertEqual(2, len(context.hooks))
        name, callback = context.hooks[0]
        self.assertEqual("pre_tool_call", name)
        self.assertTrue(callable(callback))
        self.assertEqual(("post_tool_call", adapter._on_post_tool_call), context.hooks[1])
        self.assertEqual(1, len(context.unload_callbacks))
        return context, callback

    def policy_route(self, port=12345):
        return self.register_route(
            {"ctrlai_execution_mode": "policy", "ctrlai_guard_port": port})

    def assert_rejected(self, callback, **overrides):
        inputs = fixture()
        inputs.update(overrides)
        before = copy.deepcopy(inputs)
        self.assertEqual(BLOCK, callback(**inputs))
        self.assertEqual(before, inputs)
        self.terminal.assert_not_called()
        self.mcp.assert_not_called()
        self.g3.assert_not_called()

    def test_missing_mode_registers_original_legacy_callback(self):
        context, callback = self.register_route()
        self.assertIs(adapter._on_pre_tool_call, callback)
        self.assertEqual(["ctrlai_execution_mode"], context.queries)
        self.environment.assert_not_called()
        self.assertIsNone(callback(**fixture()))
        self.observer.assert_called_once_with(**fixture())
        self.terminal.assert_not_called()
        self.mcp.assert_not_called()
        self.g3.assert_not_called()

    def test_read_file_routes_as_builtin_without_terminal_or_mcp_fallback(self):
        _, callback = self.policy_route()
        inputs = {**fixture(), "tool_name": "read_file", "args": {"path": "/synthetic/input.txt"}}
        self.assertIsNone(callback(**inputs))
        self.builtin.assert_called_once_with(
            tool_name="read_file", session_id=inputs["session_id"],
            tool_call_id=inputs["tool_call_id"], args=inputs["args"], port=12345)
        self.terminal.assert_not_called()
        self.mcp.assert_not_called()
        self.observer.assert_called_once_with(**inputs)

    def test_existing_sentinel_distinguishes_missing_mode_from_explicit_none(self):
        context, legacy = self.register_route()
        self.assertIs(adapter._NOT_PROVIDED, context.defaults[0])
        self.assertIs(adapter._on_pre_tool_call, legacy)
        _, rejected = self.register_route({"ctrlai_execution_mode": None})
        self.assertIs(adapter._on_router_block, rejected)
        self.assert_rejected(rejected)

    def test_explicit_legacy_preserves_g3_and_ignores_policy_port(self):
        self.g3_flag = "1"
        context, callback = self.register_route(
            {"ctrlai_execution_mode": "legacy", "ctrlai_guard_port": "invalid"})
        self.assertIs(adapter._on_pre_tool_call, callback)
        self.assertEqual(["ctrlai_execution_mode"], context.queries)
        self.assertIsNone(callback(**fixture()))
        self.g3.assert_called_once_with(
            session_id=fixture()["session_id"], tool_call_id=fixture()["tool_call_id"],
            args=fixture()["args"])
        self.terminal.assert_not_called()
        self.mcp.assert_not_called()
        self.observer.assert_called_once()

    def test_policy_preserves_ids_arguments_and_observes_once(self):
        context, callback = self.policy_route()
        inputs = fixture()
        before = copy.deepcopy(inputs)
        with patch.object(adapter, "_on_pre_tool_call", side_effect=AssertionError("legacy forbidden")) as legacy:
            self.assertIsNone(callback(**inputs))
        legacy.assert_not_called()
        self.assertEqual(before, inputs)
        self.observer.assert_called_once_with(**inputs)
        self.assertIs(inputs["args"], self.observer.call_args.kwargs["args"])
        self.terminal.assert_called_once_with(
            tool_name="terminal", session_id=inputs["session_id"],
            tool_call_id=inputs["tool_call_id"], args=inputs["args"], port=12345)
        self.assertEqual(["ctrlai_execution_mode", "ctrlai_guard_port"], context.queries)
        self.mcp.assert_not_called()
        self.g3.assert_not_called()

    def test_policy_delegates_mcp_and_returns_its_block(self):
        _, callback = self.policy_route()
        self.mcp.return_value = BLOCK
        inputs = {**fixture(), "tool_name": "mcp__fixture__tool", "args": {"query": "synthetic"}}
        self.assertEqual(BLOCK, callback(**inputs))
        self.mcp.assert_called_once_with(
            registry_name=inputs["tool_name"], session_id=inputs["session_id"],
            tool_call_id=inputs["tool_call_id"], args=inputs["args"], port=12345)
        self.observer.assert_called_once_with(**inputs)
        self.terminal.assert_not_called()
        self.g3.assert_not_called()

    def test_valid_port_endpoints_are_passed_verbatim(self):
        for port in (1, 65535):
            self.terminal.reset_mock()
            _, callback = self.policy_route(port)
            self.assertIsNone(callback(**fixture()))
            self.terminal.assert_called_once()
            self.assertEqual(port, self.terminal.call_args.kwargs["port"])

    def test_mode_and_port_are_independent_registration_snapshots(self):
        first_context, first = self.policy_route(12345)
        _, second = self.policy_route(23456)
        first_context.settings.update(ctrlai_execution_mode="legacy", ctrlai_guard_port=34567)
        self.assertIsNone(first(**fixture()))
        self.assertIsNone(second(**fixture()))
        self.assertEqual([12345, 23456], [
            call.kwargs["port"] for call in self.terminal.call_args_list])
        self.assertEqual(2, len(first_context.queries))
        self.g3.assert_not_called()

    def test_hook_port_collision_blocks_even_if_equal_to_setting(self):
        _, callback = self.policy_route()
        for value in (12345, 23456, None):
            self.assert_rejected(callback, port=value)

    def test_tool_argument_port_collision_blocks(self):
        _, callback = self.policy_route()
        for value in (12345, 23456, None):
            self.assert_rejected(callback, tool_name="mcp__fixture__tool", args={"port": value})

    def test_invalid_explicit_modes_register_a_rejecting_callback(self):
        for mode in (None, True, 1, "", "Policy", " policy", [], {}):
            context, callback = self.register_route(
                {"ctrlai_execution_mode": mode, "ctrlai_guard_port": 12345})
            self.assertEqual(["ctrlai_execution_mode"], context.queries)
            self.assert_rejected(callback)

    def test_missing_or_invalid_policy_port_registers_rejection(self):
        _, missing = self.register_route({"ctrlai_execution_mode": "policy"})
        self.assert_rejected(missing)
        for port in (None, True, False, "12345", 1.0, 0, -1, 65536):
            _, callback = self.policy_route(port)
            self.assert_rejected(callback)
        self.assertTrue(all(call.args[0] != "CTRLAI_ADAPTER_G3_TEST_PORT"
                            for call in self.environment.call_args_list))

    def test_policy_rejects_enabled_or_invalid_g3_at_registration(self):
        for flag in ("1", "yes", "", " 0", "2", True, 0):
            self.g3_flag = flag
            _, callback = self.policy_route()
            self.assertIs(adapter._on_router_block, callback)
            self.assert_rejected(callback)

    def test_explicit_g3_disabled_allows_policy(self):
        self.g3_flag = "0"
        _, callback = self.policy_route()
        self.assertIsNone(callback(**fixture()))
        self.g3.assert_not_called()

    def test_g3_enabled_after_registration_is_rejected_without_fallback(self):
        _, callback = self.policy_route()
        self.g3_flag = "1"
        self.assert_rejected(callback)
        self.observer.assert_called_once_with(**fixture())
        self.g3_flag = "0"
        self.assertIsNone(callback(**fixture()))

    def test_setting_query_exceptions_still_register_one_block_callback(self):
        for key in ("ctrlai_execution_mode", "ctrlai_guard_port"):
            for error in (RuntimeError("SYNTHETIC_PRIVATE"), SystemExit("SYNTHETIC_PRIVATE")):
                _, callback = self.register_route(
                    {"ctrlai_execution_mode": "policy", "ctrlai_guard_port": 12345},
                    error_key=key, error=error)
                self.assert_rejected(callback)

    def test_g3_read_errors_block_at_registration_and_callback(self):
        self.environment.side_effect = RuntimeError("SYNTHETIC_PRIVATE")
        _, blocked = self.policy_route()
        self.assert_rejected(blocked)
        self.environment.side_effect = self.env_get
        _, callback = self.policy_route()
        self.environment.side_effect = SystemExit("SYNTHETIC_PRIVATE")
        self.assert_rejected(callback)

    def test_policy_exceptions_never_fall_back_or_duplicate_observation(self):
        _, callback = self.policy_route()
        for error in (RuntimeError("SYNTHETIC_PRIVATE"), SystemExit("SYNTHETIC_PRIVATE")):
            def fail_after_observation(*, port, **payload):
                adapter.adapter_entry(**payload)
                raise error
            self.observer.reset_mock()
            with patch.object(adapter, "_on_allow_pre_tool_call", side_effect=fail_after_observation), \
                 patch.object(adapter, "_on_pre_tool_call", side_effect=AssertionError("legacy forbidden")) as legacy:
                self.assertEqual(BLOCK, callback(**fixture()))
            self.observer.assert_called_once_with(**fixture())
            legacy.assert_not_called()
            self.g3.assert_not_called()

    def test_observation_failure_cannot_allow_or_retry(self):
        _, policy = self.policy_route()
        _, blocked = self.register_route({"ctrlai_execution_mode": None})
        self.observer.side_effect = RuntimeError("SYNTHETIC_PRIVATE")
        for callback in (policy, blocked):
            self.observer.reset_mock()
            self.assert_rejected(callback)
            self.observer.assert_called_once()


if __name__ == "__main__":
    unittest.main()
