"""Memory-only MCP identity observations; no installed Hermes imports or I/O."""

import builtins
from dataclasses import dataclass, FrozenInstanceError
import importlib
from pathlib import Path
import sys
import threading
from types import FunctionType, ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes_plugin"))
bridge = importlib.import_module("ctrlai_adapter.hermes_registry")
SCOPE_A = "/synthetic/profile_a"
SCOPE_B = "/synthetic/profile_b"


def synthetic_factory(server_name, tool_name, tool_timeout, *, native_images=False):
    factory_calls.append(True)
    def _handler(args, **kwargs):
        # This fake has the inspected closure shape but cannot execute a Tool.
        handler_calls.append((server_name, tool_name, native_images))
        raise AssertionError("handler execution forbidden")
    return _handler


def foreign_handler(*args, **kwargs):
    raise AssertionError("foreign handler execution forbidden")


@dataclass
class FakeEntry:
    name: str
    toolset: str
    handler: object
    is_async: bool = False


class FakeRegistry:
    def __init__(self):
        self._lock = threading.RLock()
        self.scope = SCOPE_A
        self.overlays = {}
        self.global_entries = {}
        self.queries = []
        self.register = Mock(side_effect=AssertionError("registration forbidden"))
        self.dispatch = Mock(side_effect=AssertionError("dispatch forbidden"))
        self.discover = Mock(side_effect=AssertionError("discovery forbidden"))

    def current_scope_key(self):
        return self.scope

    def get_entry(self, name, *, scope=None):
        if scope is None:
            raise AssertionError("explicit current scope required")
        self.queries.append((name, scope))
        return self.overlays.get(scope, {}).get(name, self.global_entries.get(name))


class MCPIdentityTests(unittest.TestCase):
    def setUp(self):
        self.registry = FakeRegistry()
        self.registry_module = ModuleType("tools.registry")
        self.registry_module.registry = self.registry
        self.registry_module.ToolRegistry = FakeRegistry
        self.registry_module.ToolEntry = FakeEntry
        self.core = ModuleType("tools.mcp_tool")
        self.core._lock = threading.Lock()
        self.core._mcp_tool_server_names = {}
        self.handlers = ModuleType("tools.mcp_tool_handlers")
        self.handlers.factory_calls = []
        self.handlers.handler_calls = []
        self.factory = FunctionType(
            synthetic_factory.__code__, vars(self.handlers), "_make_tool_handler")
        self.factory.__kwdefaults__ = {"native_images": False}
        self.handlers._make_tool_handler = self.factory
        self.registration = ModuleType("tools.mcp_tool_registration")
        self.registration._handlers = self.handlers
        self.modules = {
            "tools.registry": self.registry_module,
            "tools.mcp_tool": self.core,
            "tools.mcp_tool_handlers": self.handlers,
            "tools.mcp_tool_registration": self.registration,
        }
        self.enterContext(patch.dict(sys.modules, self.modules))
        self.name = "mcp__fixture_server__original_tool"
        self.server = "fixture_server"
        self.original = "original_tool"
        self.add_entry()
        self.expected_factory_calls = len(self.handlers.factory_calls)
        self.addCleanup(self.assert_no_execution)

    def add_entry(self, *, name=None, server=None, tool=None, scope=None, native=True):
        name = self.name if name is None else name
        server = self.server if server is None else server
        tool = self.original if tool is None else tool
        handler = self.factory(server, tool, 2, native_images=native)
        entry = FakeEntry(name, "mcp-" + server, handler)
        target = self.registry.global_entries if scope is None else self.registry.overlays.setdefault(scope, {})
        target[name] = entry
        self.core._mcp_tool_server_names[name] = server
        return entry

    def observe(self, name=None):
        return bridge.observe_registered_mcp_identity(self.name if name is None else name)

    def assert_failed(self, result):
        self.assertFalse(result.matches_at_lookup)
        self.assertFalse(result.dispatch_identity_guaranteed)
        self.assertEqual((None, None, None, None), (
            result.registry_name, result.server_name, result.original_tool_name, result.scope))

    def assert_no_execution(self):
        self.registry.register.assert_not_called()
        self.registry.dispatch.assert_not_called()
        self.registry.discover.assert_not_called()
        self.assertEqual([], self.handlers.handler_calls)
        self.assertEqual(self.expected_factory_calls, len(self.handlers.factory_calls))

    def test_matching_identity_keeps_three_names_separate_and_immutable(self):
        result = self.observe()
        self.assertTrue(result.matches_at_lookup)
        self.assertEqual("matched_at_lookup", result.reason)
        self.assertEqual((self.name, self.server, self.original, SCOPE_A), (
            result.registry_name, result.server_name, result.original_tool_name, result.scope))
        self.assertFalse(result.dispatch_identity_guaranteed)
        with self.assertRaises(FrozenInstanceError):
            result.server_name = "changed"

    def test_missing_mapping_never_parses_the_registry_name(self):
        self.core._mcp_tool_server_names.clear()
        self.assertEqual("server_mapping_missing", self.observe().reason)
        self.assert_failed(self.observe())

    def test_raw_server_must_match_toolset_and_handler(self):
        entry = self.registry.global_entries[self.name]
        self.core._mcp_tool_server_names[self.name] = "other_server"
        self.assertEqual("toolset_mismatch", self.observe().reason)
        entry.toolset = "mcp-other_server"
        self.assertEqual("handler_server_mismatch", self.observe().reason)
        self.assert_failed(self.observe())

    def test_foreign_or_wrapped_handler_is_rejected(self):
        entry = self.registry.global_entries[self.name]
        genuine = entry.handler
        for replacement in (None, foreign_handler, Mock(wraps=genuine),
                            FunctionType(genuine.__code__, {"__name__": "foreign"},
                                         closure=genuine.__closure__),
                            FunctionType(foreign_handler.__code__, vars(self.handlers))):
            with self.subTest(replacement=type(replacement).__name__):
                entry.handler = replacement
                self.assert_failed(self.observe())

    def test_genuine_factory_handler_for_another_tool_is_rejected(self):
        self.registry.global_entries[self.name].handler = self.factory(
            self.server, "other_tool", 2, native_images=True)
        self.expected_factory_calls += 1
        self.assertEqual("registry_name_mismatch", self.observe().reason)
        self.assert_failed(self.observe())

    def test_direct_call_factory_variant_is_not_a_registry_handler(self):
        self.add_entry(native=False)
        self.expected_factory_calls += 1
        self.assertEqual("handler_mismatch", self.observe().reason)

    def test_other_scope_entry_is_not_used(self):
        self.registry.global_entries.clear()
        self.add_entry(scope=SCOPE_B)
        self.expected_factory_calls += 1
        self.assertEqual("not_registered", self.observe().reason)
        self.assertTrue(all(scope == SCOPE_A for _, scope in self.registry.queries))
        self.registry.scope = SCOPE_B
        self.assertTrue(self.observe().matches_at_lookup)

    def test_current_overlay_shadows_global_and_other_overlays(self):
        self.registry.overlays[SCOPE_A] = {
            self.name: FakeEntry(self.name, "mcp-" + self.server, foreign_handler)}
        self.assert_failed(self.observe())
        del self.registry.overlays[SCOPE_A]
        self.registry.overlays[SCOPE_B] = {
            self.name: FakeEntry(self.name, "mcp-" + self.server, foreign_handler)}
        self.assertTrue(self.observe().matches_at_lookup)

    def test_missing_or_invalid_scope_never_falls_back_to_a_default(self):
        for invalid in (None, "", " ", False, 1, "\ud800"):
            self.registry.scope = invalid
            self.assertEqual("invalid_scope", self.observe().reason)
            self.assert_failed(self.observe())
        self.assertEqual([], self.registry.queries)

    def test_normalized_and_double_underscore_names_use_original_cells(self):
        name = "mcp__raw_server__part__read_tool__part"
        server, tool = "raw-server__part", "read-tool__part"
        self.add_entry(name=name, server=server, tool=tool)
        self.expected_factory_calls += 1
        result = self.observe(name)
        self.assertTrue(result.matches_at_lookup)
        self.assertEqual((server, tool), (result.server_name, result.original_tool_name))

    def test_hash_clamped_name_keeps_full_original_tool(self):
        # Independent, fixed fixture: 55-char prefix + 8-hex digest, not reversible.
        server = "fixture_server"
        tool = "long_tool_" + "x" * 70
        name = "mcp__fixture_server__long_tool_xxxxxxxxxxxxxxxxxxxxxxxx_6d789643"
        self.add_entry(name=name, server=server, tool=tool)
        self.expected_factory_calls += 1
        result = self.observe(name)
        self.assertTrue(result.matches_at_lookup)
        self.assertEqual(tool, result.original_tool_name)

    def test_builtin_and_mcp_shaped_foreign_registration_are_not_mcp(self):
        for name in ("terminal", "mcp__fake__tool"):
            self.registry.global_entries[name] = FakeEntry(name, "terminal", foreign_handler)
            self.assert_failed(self.observe(name))
            self.core._mcp_tool_server_names[name] = "fake"
            self.assert_failed(self.observe(name))

    def test_missing_loading_or_foreign_modules_fail_without_import(self):
        for name, module in self.modules.items():
            for replacement in (None, SimpleNamespace()):
                with patch.dict(sys.modules, {name: replacement}):
                    self.assert_failed(self.observe())
            with patch.object(module, "__spec__", SimpleNamespace(_initializing=True)):
                self.assert_failed(self.observe())
            with patch.dict(sys.modules):
                del sys.modules[name]
                self.assert_failed(self.observe())
                self.assertNotIn(name, sys.modules)

    def test_bad_reference_or_registration_alias_is_not_trusted(self):
        with patch.object(self.registration, "_handlers", ModuleType("foreign")):
            self.assert_failed(self.observe())
        with patch.object(self.handlers, "_make_tool_handler", foreign_handler):
            self.assert_failed(self.observe())

    def test_malformed_registry_mapping_entries_and_names_fail_closed(self):
        for name in ("", " ", 1, None, "\ud800"):
            self.assert_failed(bridge.observe_registered_mcp_identity(name))
        with patch.object(self.core, "_mcp_tool_server_names", []):
            self.assert_failed(self.observe())
        for value in (None, "", " ", 1, "\ud800"):
            self.core._mcp_tool_server_names[self.name] = value
            self.assert_failed(self.observe())
        self.core._mcp_tool_server_names[self.name] = self.server
        for entry in (None, {}, FakeEntry("other", "mcp-" + self.server, foreign_handler),
                      FakeEntry(self.name, "mcp-" + self.server, foreign_handler, True)):
            self.registry.global_entries[self.name] = entry
            self.assert_failed(self.observe())

    def test_read_failure_returns_only_safe_diagnostic(self):
        with patch.object(self.registry, "get_entry", side_effect=RuntimeError("SYNTHETIC_SECRET")):
            result = self.observe()
        self.assert_failed(result)
        self.assertEqual("identity_read_failed", result.reason)
        self.assertNotIn("SYNTHETIC_SECRET", repr(result))

    def test_change_during_observation_is_rejected(self):
        original = self.registry.get_entry
        def changed(name, *, scope):
            entry = original(name, scope=scope)
            if len(self.registry.queries) == 2:
                entry.handler = foreign_handler
            return entry
        with patch.object(self.registry, "get_entry", side_effect=changed):
            self.assertEqual("registration_changed", self.observe().reason)

    def test_scope_change_during_lookup_is_rejected(self):
        original = self.registry.current_scope_key
        reads = []
        def changed_scope():
            reads.append(True)
            return original() if len(reads) == 1 else SCOPE_B
        with patch.object(self.registry, "current_scope_key", side_effect=changed_scope):
            self.assertEqual("scope_changed", self.observe().reason)

    def test_mapping_change_during_lookup_is_rejected(self):
        original = self.registry.get_entry
        def changed_mapping(name, *, scope):
            entry = original(name, scope=scope)
            if len(self.registry.queries) == 2:
                self.core._mcp_tool_server_names[name] = "other_server"
            return entry
        with patch.object(self.registry, "get_entry", side_effect=changed_mapping):
            self.assertEqual("mapping_changed", self.observe().reason)

    def test_snapshot_does_not_pin_later_registration_or_scope(self):
        first = self.observe()
        self.registry.global_entries[self.name].handler = foreign_handler
        self.assertTrue(first.matches_at_lookup)
        self.assertFalse(first.dispatch_identity_guaranteed)
        self.assert_failed(self.observe())

    def test_lookup_imports_no_hermes_and_performs_no_io_or_dispatch(self):
        original_import = builtins.__import__
        def guarded_import(name, *args, **kwargs):
            if name.split(".")[0] in {"tools", "model_tools", "hermes_cli", "run_agent"}:
                raise AssertionError("Hermes import forbidden")
            return original_import(name, *args, **kwargs)
        before = dict(self.core._mcp_tool_server_names)
        entry = self.registry.global_entries[self.name]
        with patch("builtins.__import__", side_effect=guarded_import), \
             patch("builtins.open", side_effect=AssertionError("file read forbidden")), \
             patch("socket.socket", side_effect=AssertionError("socket forbidden")), \
             patch("subprocess.Popen", side_effect=AssertionError("process forbidden")):
            self.assertTrue(self.observe().matches_at_lookup)
        self.assertEqual(before, self.core._mcp_tool_server_names)
        self.assertIs(entry, self.registry.global_entries[self.name])


if __name__ == "__main__":
    unittest.main()
