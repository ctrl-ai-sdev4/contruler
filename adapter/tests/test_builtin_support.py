"""Fake Registry + actual Adapter Hook; Mock Guard decisions, no EV/PD or Tools."""
import builtins
import copy
from dataclasses import dataclass, replace
import importlib
import os
from pathlib import Path
import sys
from types import FunctionType, ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes_plugin"))
adapter = importlib.import_module("ctrlai_adapter")
allow = importlib.import_module("ctrlai_adapter.allow_hook")
registry_bridge = importlib.import_module("ctrlai_adapter.hermes_registry")
import test_hermes_registry as fixtures


@dataclass
class Entry:
    name: str
    toolset: str
    handler: object
    is_async: bool = False


def forbidden_handler(*args, **kwargs):
    raise AssertionError("synthetic Handler must never execute")


def response(request, **kwargs):
    return {"tool_call": {key: request[key] for key in allow._IDS},
            "decision": "ALLOW", "directive": "CONTINUE"}


class BuiltinSupportTests(unittest.TestCase):
    def setUp(self):
        self.registry = fixtures.FakeRegistry()
        registry_module = ModuleType("tools.registry")
        registry_module.registry = self.registry
        registry_module.ToolRegistry = fixtures.FakeRegistry
        registry_module.ToolEntry = Entry
        self.modules = {"tools.registry": registry_module}
        for name, module_name, handler_name, toolset in (
            ("terminal", "tools.terminal_tool", "_handle_terminal", "terminal"),
            ("read_file", "tools.file_tools", "_handle_read_file", "file"),
        ):
            module = ModuleType(module_name)
            module.registry = self.registry
            handler = FunctionType(forbidden_handler.__code__, vars(module), handler_name)
            setattr(module, handler_name, handler)
            self.modules[module_name] = module
            self.registry.global_entries[name] = Entry(name, toolset, handler)
        self.enterContext(patch.dict(sys.modules, self.modules))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.enterContext(patch("socket.socket", side_effect=AssertionError("network forbidden")))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("process forbidden")))
        self.enterContext(patch("os.system", side_effect=AssertionError("Tool execution forbidden")))
        real_import = builtins.__import__

        def no_hermes_import(name, *args, **kwargs):
            if name.split(".", 1)[0] in {"tools", "model_tools", "hermes_cli", "run_agent"}:
                raise AssertionError("Hermes import forbidden")
            return real_import(name, *args, **kwargs)
        self.enterContext(patch("builtins.__import__", side_effect=no_hermes_import))
        self.sender = self.enterContext(patch.object(allow, "send_policy_request", side_effect=response))
        self.mcp = self.enterContext(patch.object(
            allow, "observe_registered_mcp_identity", wraps=allow.observe_registered_mcp_identity))
        self.g3 = self.enterContext(patch.object(
            importlib.import_module("ctrlai_adapter.g3_trial"), "send_mock_request",
            side_effect=AssertionError("G3 fallback forbidden")))

    def tearDown(self):
        self.registry.dispatch.assert_not_called()
        self.registry.register.assert_not_called()
        self.registry.deregister.assert_not_called()
        self.g3.assert_not_called()
        self.assertEqual(0, self.registry._lock.depth)

    def inputs(self, tool="read_file", args=None):
        return {"tool_name": tool, "session_id": " session_fixture ",
                "tool_call_id": " call_fixture ",
                "args": ({"path": "/synthetic/file.txt", "offset": 1, "limit": 20}
                         if args is None else args)}

    def call(self, **changes):
        inputs = self.inputs()
        inputs.update(changes)
        return adapter._on_allow_pre_tool_call(port=12345, **inputs)

    def assert_block(self, result):
        self.assertEqual({"action": "block", "message": allow._BLOCK_MESSAGE}, result)

    def test_both_builtin_identities_use_current_registry_and_independent_handler(self):
        for name, toolset in (("terminal", "terminal"), ("read_file", "file")):
            observed = registry_bridge.observe_loaded_builtin_identity(name)
            self.assertTrue(observed.matches_at_lookup)
            self.assertEqual((name, toolset, fixtures.SCOPE_A),
                             (observed.tool_name, observed.toolset, observed.scope))
            self.assertFalse(observed.dispatch_identity_guaranteed)
        self.assertEqual([("terminal", fixtures.SCOPE_A), ("read_file", fixtures.SCOPE_A)],
                         self.registry.queries)
        self.sender.assert_not_called()

    def test_allow_preserves_read_file_snapshot_ids_and_sends_once(self):
        inputs = self.inputs()
        before = copy.deepcopy(inputs)
        self.assertIsNone(adapter._on_allow_pre_tool_call(port=12345, **inputs))
        request = self.sender.call_args.args[0]
        self.assertEqual(before, inputs)
        self.assertEqual({"origin": "built_in", "tool_name": "read_file"}, request["tool"])
        self.assertEqual({"data_source": "LIVE"}, request["context"])
        self.assertEqual(before["session_id"], request["session_id"])
        self.assertEqual(before["tool_call_id"], request["call_id"])
        self.assertEqual(before["args"], request["arguments"])
        self.assertIsNot(inputs["args"], request["arguments"])
        self.sender.assert_called_once_with(request, host="127.0.0.1", port=12345)
        self.mcp.assert_not_called()

    def test_guard_deny_is_a_hook_block(self):
        self.sender.side_effect = lambda request, **kw: {
            **response(request), "decision": "DENY", "directive": "BLOCK"}
        self.assert_block(self.call())
        self.sender.assert_called_once()
        self.mcp.assert_not_called()

    def test_bad_entries_handlers_and_toolsets_block_before_guard(self):
        good = self.registry.global_entries["read_file"]
        cases = [None, {}, replace(good, name="terminal"), replace(good, toolset="mcp-file"),
                 replace(good, handler=forbidden_handler), replace(good, is_async=True)]
        for entry in cases:
            with self.subTest(entry_type=type(entry).__name__), patch.dict(
                    self.registry.global_entries, {"read_file": entry}):
                self.assert_block(self.call())
        self.sender.assert_not_called()
        self.mcp.assert_not_called()

    def test_scoped_shadow_and_missing_or_foreign_module_reference_block(self):
        good = self.registry.global_entries["read_file"]
        with patch.dict(self.registry.overlays, {
                fixtures.SCOPE_A: {"read_file": replace(good, handler=forbidden_handler)}}):
            self.assert_block(self.call())
        file_module = self.modules["tools.file_tools"]
        with patch.object(file_module, "_handle_read_file", forbidden_handler):
            self.assert_block(self.call())
        with patch.object(file_module, "registry", fixtures.FakeRegistry()):
            self.assert_block(self.call())
        with patch.dict(sys.modules):
            del sys.modules["tools.file_tools"]
            self.assert_block(self.call())
            self.assertNotIn("tools.file_tools", sys.modules)
        self.sender.assert_not_called()

    def test_invalid_scope_and_loading_module_are_unavailable(self):
        for scope in (None, "", " ", True, "\ud800"):
            self.registry.scope = scope
            self.assert_block(self.call())
        self.registry.scope = fixtures.SCOPE_A
        with patch.object(self.modules["tools.file_tools"], "__spec__",
                          SimpleNamespace(_initializing=True)):
            self.assert_block(self.call())
        self.sender.assert_not_called()

    def test_snapshot_does_not_pin_later_registry_replacement(self):
        observed = registry_bridge.observe_loaded_builtin_identity("read_file")
        self.registry.global_entries["read_file"].handler = forbidden_handler
        self.assertTrue(observed.matches_at_lookup)
        self.assertFalse(observed.dispatch_identity_guaranteed)
        self.assertFalse(registry_bridge.observe_loaded_builtin_identity("read_file").matches_at_lookup)

    def test_unsupported_builtin_does_not_become_trusted_by_name(self):
        good = self.registry.global_entries["read_file"]
        self.registry.global_entries["write_file"] = replace(good, name="write_file")
        self.assert_block(self.call(tool_name="write_file"))
        self.mcp.assert_called_once_with("write_file")
        self.sender.assert_not_called()
        for name in ("write_file", "READ_FILE", " read_file ", None, True):
            self.assert_block(allow.run_builtin_allow(
                tool_name=name, args={}, session_id="session", tool_call_id="call", port=12345))

    def test_mutation_during_lookup_is_rejected_before_send(self):
        args = {"path": "/synthetic/file.txt", "limit": 1}
        real_lookup = allow.observe_loaded_builtin_identity
        for change in (lambda value: value.update(path="/changed"),
                       lambda value: value.update(limit=True)):
            args = {"path": "/synthetic/file.txt", "limit": 1}
            def mutate(name):
                observation = real_lookup(name)
                change(args)
                return observation
            with patch.object(allow, "observe_loaded_builtin_identity", side_effect=mutate):
                self.assert_block(self.call(args=args))
        self.sender.assert_not_called()

    def test_wrong_observation_type_or_target_is_not_authority(self):
        good = registry_bridge.observe_loaded_builtin_identity("read_file")
        for value in (None, True, replace(good, matches_at_lookup=1),
                      replace(good, tool_name="terminal"), replace(good, toolset="terminal"),
                      replace(good, scope="")):
            with patch.object(allow, "observe_loaded_builtin_identity", return_value=value):
                self.assert_block(self.call())
        self.sender.assert_not_called()

    def test_json_and_source_ids_are_validated_before_lookup(self):
        for changes in ({"args": []}, {"args": {"path": object()}},
                        {"args": {"limit": float("nan")}}, {"session_id": ""}, {"tool_call_id": None}):
            self.assert_block(self.call(**changes))
        self.assertEqual([], self.registry.queries)
        self.sender.assert_not_called()

    def test_guard_errors_and_bad_responses_never_continue_or_retry(self):
        for stage in ("connect_failed", "response_timeout", "response_lost"):
            self.sender.side_effect = RuntimeError(stage)
            self.assert_block(self.call())
        for decision, directive in (("ESCALATE", "CONTINUE"), ("ALLOW", "BLOCK"), ("DENY", "CONTINUE")):
            self.sender.side_effect = lambda request, **kw: {
                **response(request), "decision": decision, "directive": directive}
            self.assert_block(self.call())
        for bad in (None, {}, {"mock_received": True}):
            self.sender.side_effect = None
            self.sender.return_value = bad
            self.assert_block(self.call())
        self.assertEqual(9, self.sender.call_count)

    def test_each_response_id_must_match(self):
        for field in allow._IDS:
            def mismatch(request, **kw):
                result = response(request)
                result["tool_call"][field] = "different_fixture"
                return result
            self.sender.side_effect = mismatch
            self.assert_block(self.call())

    def test_legacy_g3_remains_terminal_only_and_never_sends_read_file(self):
        trial = importlib.import_module("ctrlai_adapter.g3_trial")
        with patch.dict(os.environ, {"CTRLAI_ADAPTER_G3_TEST_ENABLED": "1"}), \
             patch.object(trial, "run_terminal_trial", return_value=None) as g3:
            self.assertIsNone(adapter._on_pre_tool_call(**self.inputs()))
            g3.assert_not_called()
            terminal = self.inputs(tool="terminal", args={"command": "pwd"})
            self.assertIsNone(adapter._on_pre_tool_call(**terminal))
            g3.assert_called_once_with(
                session_id=terminal["session_id"], tool_call_id=terminal["tool_call_id"],
                args=terminal["args"])
        self.sender.assert_not_called()
        self.mcp.assert_not_called()

    def test_actual_registered_policy_hook_routes_builtins_and_keeps_g3_gate(self):
        context = Mock()
        settings = {"ctrlai_execution_mode": "policy", "ctrlai_guard_port": 12345}
        context.get_config.side_effect = lambda key, default=None: settings.get(key, default)
        adapter.register(context)
        hook_name, callback = context.register_hook.call_args.args
        self.assertEqual("pre_tool_call", hook_name)
        self.assertIsNone(callback(**self.inputs()))
        self.assertIsNone(callback(**self.inputs(tool="terminal", args={"command": "ls"})))
        self.mcp.assert_not_called()
        self.assertEqual(2, self.sender.call_count)
        with patch.dict(os.environ, {"CTRLAI_ADAPTER_G3_TEST_ENABLED": "1"}):
            self.assert_block(callback(**self.inputs()))
        self.assertEqual(2, self.sender.call_count)


if __name__ == "__main__":
    unittest.main()
