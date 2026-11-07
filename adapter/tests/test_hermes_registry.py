"""Fake loaded Hermes modules only; no Hermes import, Tool or socket execution."""

import builtins
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass
import importlib
import io
import logging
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


def forbidden_handler(*args, **kwargs):
    raise AssertionError("synthetic handler must never execute")


@dataclass(eq=False, slots=True)
class FakeEntry:
    name: str
    toolset: str
    handler: object
    is_async: bool = False


class TrackingRLock:
    def __init__(self):
        self.lock = threading.RLock()
        self.depth = 0
    def __enter__(self):
        self.lock.acquire()
        self.depth += 1
        return self
    def __exit__(self, *exc):
        self.depth -= 1
        self.lock.release()


class FakeRegistry:
    def __init__(self):
        self._lock = TrackingRLock()
        self.scope = SCOPE_A
        self.global_entries = {}
        self.overlays = {}
        self.queries = []
        self.register = Mock(side_effect=AssertionError("registration forbidden"))
        self.deregister = Mock(side_effect=AssertionError("deregistration forbidden"))
        self.dispatch = Mock(side_effect=AssertionError("Tool execution forbidden"))
    def current_scope_key(self):
        if self._lock.depth != 1:
            raise AssertionError("scope must be read under the bridge lock")
        return self.scope
    def get_entry(self, name, *, scope=None):
        if self._lock.depth != 1:
            raise AssertionError("entry snapshot must be under the bridge lock")
        with self._lock:
            self.queries.append((name, scope))
            scoped = self.overlays.get(scope, {})
            return scoped[name] if name in scoped else self.global_entries.get(name)


class HermesRegistryTests(unittest.TestCase):
    def setUp(self):
        self.registry = FakeRegistry()
        self.registry_module = ModuleType("tools.registry")
        self.registry_module.registry = self.registry
        self.registry_module.ToolRegistry = FakeRegistry
        self.registry_module.ToolEntry = FakeEntry
        self.terminal_module = ModuleType("tools.terminal_tool")
        self.terminal_module.registry = self.registry
        # Synthetic function defined with this fake module's globals; never run.
        self.reference = FunctionType(forbidden_handler.__code__, vars(self.terminal_module),
                                      "_handle_terminal")
        self.terminal_module._handle_terminal = self.reference
        self.registry.global_entries["terminal"] = self.entry()
        modules = patch.dict(sys.modules, {
            "tools.registry": self.registry_module,
            "tools.terminal_tool": self.terminal_module,
        })
        modules.start()
        self.addCleanup(modules.stop)
        self.addCleanup(self.assert_read_only)

    def entry(self, handler=None):
        return FakeEntry("terminal", "terminal", self.reference if handler is None else handler)

    def observe(self):
        return bridge.observe_loaded_terminal_identity()

    def assert_read_only(self):
        self.registry.register.assert_not_called()
        self.registry.deregister.assert_not_called()
        self.registry.dispatch.assert_not_called()
        self.assertEqual(0, self.registry._lock.depth)

    def test_normal_builtin_and_snapshot_delegate_to_existing_validator(self):
        with patch.object(bridge, "observe_terminal_identity", wraps=bridge.observe_terminal_identity) as observe:
            result = self.observe()
        self.assertTrue(result.matches_at_lookup)
        self.assertEqual("matched_at_lookup", result.reason)
        self.assertFalse(result.dispatch_identity_guaranteed)
        self.assertEqual([("terminal", SCOPE_A)], self.registry.queries)
        self.assertIs(self.reference, observe.call_args.kwargs["reference_handler"])
        self.assertEqual(SCOPE_A, observe.call_args.kwargs["scope"])

    def test_global_fallback_is_preserved(self):
        self.registry.overlays[SCOPE_A] = {}
        self.assertTrue(self.observe().matches_at_lookup)

    def test_read_file_builtin_reference_scope_and_registration_checks(self):
        module=ModuleType('tools.file_tools'); module.registry=self.registry
        reference=FunctionType(forbidden_handler.__code__,vars(module),'_handle_read_file')
        module._handle_read_file=reference
        entry=FakeEntry('read_file','file',reference)
        self.registry.global_entries['read_file']=entry
        with patch.dict(sys.modules,{'tools.file_tools':module}):
            result=bridge.observe_loaded_builtin_identity('read_file')
            self.assertTrue(result.matches_at_lookup)
            self.assertEqual(('read_file','file',SCOPE_A),(result.tool_name,result.toolset,result.scope))
            self.registry.overlays[SCOPE_A]={'read_file':FakeEntry('read_file','file',forbidden_handler)}
            self.assertFalse(bridge.observe_loaded_builtin_identity('read_file').matches_at_lookup)
            self.registry.overlays.clear()
            entry.is_async=True
            self.assertFalse(bridge.observe_loaded_builtin_identity('read_file').matches_at_lookup)
            entry.is_async=False; module.registry=object()
            self.assertFalse(bridge.observe_loaded_builtin_identity('read_file').matches_at_lookup)

    def test_builtin_candidates_do_not_trust_unknown_names_or_missing_modules(self):
        for name in ('write_file','mcp__fixture__read_file','read_file'):
            self.assertFalse(bridge.observe_loaded_builtin_identity(name).matches_at_lookup)
        self.assertEqual([],self.registry.queries)

    def test_scoped_override_uses_other_handler(self):
        self.registry.overlays[SCOPE_A] = {"terminal": self.entry(forbidden_handler)}
        self.assertEqual("handler_mismatch", self.observe().reason)

    def test_other_scope_overlay_does_not_shadow_current_scope(self):
        self.registry.overlays[SCOPE_B] = {"terminal": self.entry(forbidden_handler)}
        self.assertTrue(self.observe().matches_at_lookup)
        self.registry.scope = SCOPE_B
        self.assertFalse(self.observe().matches_at_lookup)

    def test_reregistration_removal_and_fallback_are_observed_fresh(self):
        self.registry.overlays[SCOPE_A] = {"terminal": self.entry(forbidden_handler)}
        self.assertFalse(self.observe().matches_at_lookup)
        self.registry.overlays[SCOPE_A]["terminal"] = self.entry()
        self.assertTrue(self.observe().matches_at_lookup)
        del self.registry.overlays[SCOPE_A]["terminal"]
        self.assertTrue(self.observe().matches_at_lookup)
        self.registry.global_entries.clear()
        self.assertEqual("not_registered", self.observe().reason)

    def test_reference_never_comes_from_selected_entry(self):
        self.registry.global_entries["terminal"].handler = forbidden_handler
        self.assertIs(self.reference, self.terminal_module._handle_terminal)
        self.assertEqual("handler_mismatch", self.observe().reason)

    def test_missing_modules_are_not_imported(self):
        for name in ("tools.registry", "tools.terminal_tool"):
            with patch.dict(sys.modules):
                sys.modules.pop(name, None)
                self.assertEqual("hermes_modules_unavailable", self.observe().reason)
                self.assertNotIn(name, sys.modules)
        self.assertEqual([], self.registry.queries)

    def test_loading_or_nonmodule_cache_entries_are_unavailable(self):
        for name in ("tools.registry", "tools.terminal_tool"):
            for replacement in (None, {}, SimpleNamespace()):
                with patch.dict(sys.modules, {name: replacement}):
                    self.assertEqual("hermes_modules_unavailable", self.observe().reason)
            module = sys.modules[name]
            with patch.object(module, "__spec__", SimpleNamespace(_initializing=True)):
                self.assertEqual("hermes_modules_unavailable", self.observe().reason)
        self.assertEqual([], self.registry.queries)

    def test_missing_or_foreign_reference_is_unavailable(self):
        for reference in (None, "_handle_terminal", Mock(), forbidden_handler):
            with patch.object(self.terminal_module, "_handle_terminal", reference):
                self.assertEqual("reference_handler_unavailable", self.observe().reason)
        with patch.dict(vars(self.terminal_module)):
            del self.terminal_module._handle_terminal
            self.assertEqual("reference_handler_unavailable", self.observe().reason)
        self.assertEqual([], self.registry.queries)

    def test_inconsistent_registry_alias_is_not_trusted(self):
        self.terminal_module.registry = FakeRegistry()
        self.assertEqual("reference_handler_unavailable", self.observe().reason)
        self.assertEqual([], self.registry.queries)

    def test_invalid_registry_interfaces_and_types_do_not_match(self):
        for field, invalid in (("registry", None), ("ToolRegistry", None), ("ToolEntry", None)):
            with patch.object(self.registry_module, field, invalid):
                self.assertEqual("registry_unavailable", self.observe().reason)
        for field in ("current_scope_key", "get_entry"):
            with patch.object(self.registry, field, None):
                self.assertEqual("registry_unavailable", self.observe().reason)
        self.assertEqual([], self.registry.queries)

    def test_invalid_scope_is_rejected_before_entry_lookup(self):
        for scope in (None, "", " ", False, 1, {}, "\ud800"):
            self.registry.scope = scope
            self.assertEqual("invalid_scope", self.observe().reason)
        self.assertEqual([], self.registry.queries)

    def test_scope_read_error_is_safe_and_unlocks(self):
        with patch.object(self.registry, "current_scope_key", side_effect=RuntimeError("synthetic detail")):
            self.assertEqual("registry_read_failed", self.observe().reason)

    def test_entry_read_error_is_safe_and_unlocks(self):
        with patch.object(self.registry, "get_entry", side_effect=RuntimeError("synthetic detail")):
            self.assertEqual("lookup_failed", self.observe().reason)

    def test_nonentry_and_malformed_fields_are_rejected(self):
        for invalid in ({}, "terminal", SimpleNamespace(name="terminal", handler=self.reference),
                        FakeEntry(None, "terminal", self.reference),
                        FakeEntry("terminal", "mcp-server", self.reference),
                        FakeEntry("terminal", "terminal", None)):
            self.registry.global_entries["terminal"] = invalid
            self.assertFalse(self.observe().matches_at_lookup)

    def test_snapshot_does_not_pin_later_dispatch_or_scope(self):
        first = self.observe()
        self.registry.global_entries["terminal"].handler = forbidden_handler
        self.assertTrue(first.matches_at_lookup)
        self.assertFalse(first.dispatch_identity_guaranteed)
        self.assertFalse(self.observe().matches_at_lookup)
        self.registry.scope = SCOPE_B
        self.assertFalse(first.dispatch_identity_guaranteed)

    def test_no_registration_mutation_or_handler_execution(self):
        selected = self.registry.global_entries["terminal"]
        before = (selected.name, selected.toolset, selected.handler)
        self.assertTrue(self.observe().matches_at_lookup)
        self.assertIs(selected, self.registry.global_entries["terminal"])
        self.assertEqual(before, (selected.name, selected.toolset, selected.handler))
        self.assertEqual({}, self.registry.overlays)

    def test_import_and_lookup_do_not_import_hermes_or_use_io(self):
        original_import = builtins.__import__
        def guarded_import(name, *args, **kwargs):
            if name.split(".")[0] in {"tools", "model_tools", "hermes_cli", "run_agent"}:
                raise AssertionError("Hermes import forbidden")
            return original_import(name, *args, **kwargs)
        with patch("builtins.__import__", side_effect=guarded_import), \
             patch("socket.socket", side_effect=AssertionError("socket forbidden")), \
             patch("subprocess.Popen", side_effect=AssertionError("process forbidden")), \
             patch("os.system", side_effect=AssertionError("execution forbidden")):
            importlib.reload(bridge)
            self.assertTrue(self.observe().matches_at_lookup)
            with patch.dict(sys.modules):
                del sys.modules["tools.terminal_tool"]
                self.assertFalse(self.observe().matches_at_lookup)

    def test_synthetic_secrets_are_absent_from_logs_and_results(self):
        secret = "SYNTHETIC-G3-3A-DO-NOT-LOG"
        output = io.StringIO()
        log_handler = logging.StreamHandler(output)
        root = logging.getLogger()
        root.addHandler(log_handler)
        try:
            with redirect_stdout(output), redirect_stderr(output):
                with patch.object(self.registry, "get_entry", side_effect=RuntimeError(secret)):
                    output.write(repr(self.observe()))
                with patch.object(self.registry, "current_scope_key", side_effect=RuntimeError(secret)):
                    output.write(repr(self.observe()))
                self.registry.global_entries["terminal"].name = secret
                output.write(repr(self.observe()))
                self.registry.scope = secret
                output.write(repr(self.observe()))
                with patch.object(self.terminal_module, "_handle_terminal", secret):
                    output.write(repr(self.observe()))
        finally:
            root.removeHandler(log_handler)
        self.assertNotIn(secret, output.getvalue())


if __name__ == "__main__":
    unittest.main()
