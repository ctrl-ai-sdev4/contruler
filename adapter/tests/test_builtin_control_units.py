"""Hermes built-in Tool control (product, 2026-11-12): request shape, settings, router branch, and the
generic built-in identity / gate with fake loaded modules.

No Hermes import, no Tool execution (every synthetic Handler raises if run). One case opens a
loopback socket to a port with no listener (connection refused)."""

import importlib
from pathlib import Path
import sys
from types import FunctionType, ModuleType
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes_plugin"))
from test_hermes_registry import FakeEntry, FakeRegistry, SCOPE_A, forbidden_handler  # noqa: E402

request = importlib.import_module("ctrlai_adapter.request")
bridge = importlib.import_module("ctrlai_adapter.hermes_registry")
intake = importlib.import_module("ctrlai_adapter.pre_intake")
control = importlib.import_module("ctrlai_adapter.guard_control")


def build(tool):
    return request.build_request(session_id="s", call_id="c", tool=tool, arguments={},
                                 data_source="LIVE", continuity={"session_start": True})


class RequestShapeTests(unittest.TestCase):
    def test_builtin_with_and_without_agent_id(self):
        self.assertEqual({"origin": "built_in", "tool_name": "read_file", "agent_id": "hermes-local-agent"},
                         build({"origin": "built_in", "tool_name": "read_file",
                                "agent_id": "hermes-local-agent"})["tool"])
        self.assertEqual({"origin": "built_in", "tool_name": "read_file"},
                         build({"origin": "built_in", "tool_name": "read_file"})["tool"])

    def test_refused_shapes(self):
        for tool in ({"origin": "built_in", "tool_name": "read_file", "agent_id": " "},
                     {"origin": "built_in", "tool_name": "read_file", "agent_id": 1},
                     {"origin": "mcp", "tool_name": "t", "mcp_server_id": "s", "agent_id": "a"},
                     {"origin": "built_in", "tool_name": "read_file", "mcp_server_id": "s"}):
            with self.subTest(tool=tool), self.assertRaises(request.RequestError):
                build(tool)


class SettingsTests(unittest.TestCase):
    def test_neither_is_off(self):
        self.assertIsNone(control._builtin_settings(None, None, loop_on=True))

    def test_agent_id_alone_controls_every_builtin(self):
        self.assertEqual(("hermes-local-agent", None),
                         control._builtin_settings("hermes-local-agent", None, loop_on=True))

    def test_an_optional_list_narrows(self):
        self.assertEqual(("hermes-local-agent", frozenset({"read_file", "write_file"})),
                         control._builtin_settings("hermes-local-agent", ["read_file", "write_file"], loop_on=True))

    def test_refused(self):
        cases = [(None, ["read_file"], True), ("", None, True), ("a b", None, True), ("a" * 129, None, True),
                 ("\u00e9", None, True), (1, None, True), ("a", [], True), ("a", ["read_file", "read_file"], True),
                 ("a", "read_file", True), ("a", ["mcp__srv__tool"], True), ("a", ["bad name"], True),
                 ("a", [3], True), ("a", [f"t{i}" for i in range(513)], True),
                 ("a", None, False), ("a", ["read_file"], False)]
        for agent, tools, loop in cases:
            with self.subTest(agent=agent, tools=tools if not isinstance(tools, list) or len(tools) < 5 else len(tools),
                              loop=loop), self.assertRaises(intake.IntakeConfigError):
                control._builtin_settings(agent, tools, loop_on=loop)

    def test_router_refuses_bad_builtin_settings(self):
        self.assertIsNone(control.make_control_router(
            "http://127.0.0.1:9", "control-token", result_token="result-token",
            builtin_agent_id="a", builtin_tools=["mcp__srv__tool"]))
        self.assertIsNone(control.make_control_router(
            "http://127.0.0.1:9", "control-token", builtin_agent_id="a"))          # no loop


class RouterDispatchTests(unittest.TestCase):
    def router(self, tools=("read_file",), agent="hermes-local-agent"):
        r = control.make_control_router("http://127.0.0.1:9", "control-token", result_token="result-token",
                                         builtin_agent_id=agent, builtin_tools=None if tools is None else list(tools))
        self.assertIsNotNone(r)
        self.addCleanup(r.links.close)
        return r

    def call(self, r, name, args=None):
        return r(tool_name=name, tool_call_id="c", session_id="s", args=args or {}, task_id="t",
                 turn_id="u", api_request_id="a")

    def test_configured_builtin_goes_to_the_loop_with_its_agent_id(self):
        r = self.router()
        with patch.object(control, "run_guard_control", return_value=None) as run:
            self.assertIsNone(self.call(r, "read_file"))
        self.assertEqual("hermes-local-agent", run.call_args.kwargs["builtin_agent_id"])
        self.assertEqual("read_file", run.call_args.kwargs["registry_name"])

    def test_agent_only_sends_every_non_mcp_name_to_the_loop(self):
        r = self.router(tools=None)
        for name in ("read_file", "write_file", "terminal", "patch"):
            with self.subTest(name=name), patch.object(control, "run_guard_control", return_value=None) as run:
                self.call(r, name)
                self.assertEqual(("hermes-local-agent", name),
                                 (run.call_args.kwargs["builtin_agent_id"], run.call_args.kwargs["registry_name"]))

    def test_other_builtin_is_blocked_without_sending_when_narrowed(self):
        r = self.router()
        with patch.object(control, "run_guard_control") as run:
            out = self.call(r, "terminal")
        run.assert_not_called()
        self.assertEqual("block", out["action"])

    def test_without_builtin_settings_every_builtin_stays_blocked(self):
        r = control.make_control_router("http://127.0.0.1:9", "control-token", result_token="result-token")
        self.addCleanup(r.links.close)
        self.assertIsNone(r.builtin)
        with patch.object(control, "run_guard_control") as run:
            out = self.call(r, "read_file")
        run.assert_not_called()
        self.assertEqual("block", out["action"])

    def test_mcp_path_unchanged(self):
        r = self.router(tools=None)
        with patch.object(control, "run_guard_control", return_value=None) as run:
            self.call(r, "mcp__srv__read_file")
        self.assertNotIn("builtin_agent_id", run.call_args.kwargs)
        self.assertEqual("mcp__srv__read_file", run.call_args.kwargs["registry_name"])

    def test_arguments_never_reach_the_routing_decision(self):
        r = self.router(tools=None)
        with patch.object(control, "run_guard_control", return_value=None) as run:
            self.call(r, "read_file", {"origin": "mcp", "mcp_server_id": "x", "agent_id": "y",
                                       "tool_name": "mcp__x__read_file"})
        self.assertEqual(("hermes-local-agent", "read_file"),
                         (run.call_args.kwargs["builtin_agent_id"], run.call_args.kwargs["registry_name"]))


TOOLS_DIR = "/synthetic/hermes-agent/tools"


class AllEntriesRegistry(FakeRegistry):
    """FakeRegistry plus Hermes' get_all_entries() (current-scope merged snapshot)."""
    def get_all_entries(self):
        if self._lock.depth != 1:
            raise AssertionError("entry snapshot must be under the bridge lock")
        merged = dict(self.global_entries)
        merged.update(self.overlays.get(self.scope, {}))
        return list(merged.values())


class BuiltinGateTests(unittest.TestCase):
    def setUp(self):
        self.registry = AllEntriesRegistry()
        reg_mod = ModuleType("tools.registry")
        reg_mod.registry, reg_mod.ToolRegistry, reg_mod.ToolEntry = self.registry, AllEntriesRegistry, FakeEntry
        reg_mod.__file__ = TOOLS_DIR + "/registry.py"           # paths only; nothing is read
        self.reg_mod = reg_mod
        self.file_mod = ModuleType("tools.file_tools")
        self.file_mod.__file__ = TOOLS_DIR + "/file_tools.py"
        self.file_mod.registry = self.registry
        self.reference = FunctionType(forbidden_handler.__code__, vars(self.file_mod), "_handle_read_file")
        self.file_mod._handle_read_file = self.reference
        self.entry = FakeEntry("read_file", "file", self.reference)
        self.registry.global_entries["read_file"] = self.entry
        mods = patch.dict(sys.modules, {"tools.registry": reg_mod, "tools.file_tools": self.file_mod})
        mods.start()
        self.addCleanup(mods.stop)
        self.addCleanup(bridge.uninstall_handler_probes)

    def test_gate_wraps_once_and_identity_still_matches(self):
        identity = bridge.observe_builtin_identity("read_file")
        self.assertTrue(identity.matches_at_lookup)
        probe = bridge.builtin_handler_gate(identity)
        self.assertIs(bridge.HandlerProbe, type(probe))
        self.assertIs(probe, self.entry.handler)
        self.assertIs(self.reference, probe.original)
        self.assertIs(probe, bridge.builtin_handler_gate(bridge.observe_builtin_identity("read_file")))
        self.assertTrue(bridge.observe_builtin_identity("read_file").matches_at_lookup)
        # the allow_hook mode's terminal/read_file identity still accepts this module's probe
        self.assertTrue(bridge.observe_loaded_builtin_identity("read_file").matches_at_lookup)

    def test_foreign_handler_is_not_gated_and_not_identified(self):
        self.entry.handler = forbidden_handler
        self.assertFalse(bridge.observe_loaded_builtin_identity("read_file").matches_at_lookup)
        matched = bridge.BuiltinIdentityObservation(True, "matched_at_lookup", "read_file", "file", SCOPE_A)
        self.assertIsNone(bridge.builtin_handler_gate(matched))
        self.assertEqual(0, bridge.guard_registered_builtin_entries({"read_file"}))
        self.assertIs(forbidden_handler, self.entry.handler)

    def test_sweep_wraps_configured_reference_only(self):
        self.assertEqual(1, bridge.guard_registered_builtin_entries({"read_file", "write_file", 3}))
        self.assertIs(self.reference, bridge._probe_original(self.entry.handler))
        self.assertEqual(0, bridge.guard_registered_builtin_entries({"read_file"}))

    def test_probe_without_gate_refuses_and_never_calls_the_original(self):
        probe = bridge.builtin_handler_gate(bridge.observe_builtin_identity("read_file"))
        bridge.set_execution_gate(None)
        with self.assertRaises(bridge.ExecutionNotPermitted):
            probe({"path": "x"})            # the original would raise AssertionError if called

    # -- generic identity (2026-11-12) -------------------------------------------------
    def add(self, name, module, toolset="file", *, attr=None, is_async=False, lam=False):
        """Register `name` with a synthetic function of `module` (its globals). Returns (entry, fn)."""
        if lam:
            fn = eval("lambda args, **kw: _forbidden()", vars(module))
            module._forbidden = forbidden_handler
        else:
            fn = FunctionType(forbidden_handler.__code__, vars(module), attr or f"_handle_{name}")
            setattr(module, attr or f"_handle_{name}", fn)
        entry = FakeEntry(name, toolset, fn, is_async)
        self.registry.global_entries[name] = entry
        return entry, fn

    def module(self, name, path):
        mod = ModuleType(name)
        mod.__file__ = path
        mod.registry = self.registry
        patcher = patch.dict(sys.modules, {name: mod})
        patcher.start()
        self.addCleanup(patcher.stop)
        return mod

    def reason(self, name):
        return bridge.observe_builtin_identity(name).reason

    def test_any_builtin_of_a_tools_module_is_identified(self):
        _, write = self.add("write_file", self.file_mod)
        _, lam = self.add("patch", self.file_mod, lam=True)
        web = self.module("tools.web_tools", TOOLS_DIR + "/web_tools.py")
        self.add("web_search", web, "web")
        for name in ("read_file", "write_file", "patch", "web_search"):
            with self.subTest(name=name):
                identity = bridge.observe_builtin_identity(name)
                self.assertTrue(identity.matches_at_lookup, identity.reason)
                self.assertEqual((name, SCOPE_A), (identity.tool_name, identity.scope))
        self.assertIs(self.registry.global_entries["patch"].handler, lam)      # observing never wraps

    def test_callables_that_are_not_hermes_builtins_are_refused(self):
        plugin = self.module("my_plugin.tools", "/synthetic/plugins/my_plugin/tools.py")
        self.add("plugin_tool", plugin, "plugin")
        outside = self.module("tools.outside", "/elsewhere/tools/outside.py")
        self.add("outside_tool", outside)
        nested = self.module("tools.registry_helper", TOOLS_DIR + "/../tools_evil/x.py")
        self.add("nested_tool", nested)
        other_reg = self.module("tools.other_registry", TOOLS_DIR + "/other_registry.py")
        other_reg.registry = AllEntriesRegistry()
        self.add("other_reg_tool", other_reg)
        self.add("registry_fn", self.reg_mod)
        copy_globals = FunctionType(forbidden_handler.__code__, dict(vars(self.file_mod)), "_handle_copy")
        self.registry.global_entries["copy_tool"] = FakeEntry("copy_tool", "file", copy_globals)
        self.registry.global_entries["not_fn"] = FakeEntry("not_fn", "file", object())
        cases = {"plugin_tool": "handler_not_a_builtin_module", "outside_tool": "handler_not_a_builtin_module",
                 "nested_tool": "handler_not_a_builtin_module", "other_reg_tool": "handler_not_a_builtin_module",
                 "registry_fn": "handler_not_a_builtin_module", "copy_tool": "handler_not_a_builtin_module",
                 "not_fn": "handler_not_a_function"}
        for name, why in cases.items():
            with self.subTest(name=name):
                self.assertEqual(why, self.reason(name))
                self.assertEqual(0, bridge.guard_registered_builtin_entries({name}))

    def test_registration_shapes_that_are_refused(self):
        self.add("async_tool", self.file_mod, is_async=True)
        self.add("mcp_toolset", self.file_mod, "mcp-srv")
        self.add("empty_toolset", self.file_mod, "")
        terminal = self.module("tools.other_terminal", TOOLS_DIR + "/other_terminal.py")
        self.add("terminal", terminal, "terminal")                      # spec'd name, wrong module
        self.registry.global_entries["renamed"] = FakeEntry("other_name", "file", self.reference)
        for name in ("async_tool", "mcp_toolset", "empty_toolset", "terminal", "renamed"):
            with self.subTest(name=name):
                self.assertEqual("registration_mismatch", self.reason(name))
        for name in ("mcp__srv__read_file", "bad name", "", 3, None):
            with self.subTest(name=name):
                self.assertEqual("unsupported_name", self.reason(name))
        self.assertEqual("registration_mismatch", self.reason("missing_tool"))

    def test_agent_runtime_tools_are_never_identified(self):
        for name in ("memory", "todo_list", "clarify", "delegate_task", "session_search"):
            self.add(name, self.file_mod)
            with self.subTest(name=name):
                self.assertEqual("agent_runtime_tool", self.reason(name))
        # names from Hermes' loaded tables are added, never imported
        loop_tools = ModuleType("model_tools")
        loop_tools._AGENT_LOOP_TOOLS = {"future_loop_tool"}
        with patch.dict(sys.modules, {"model_tools": loop_tools}):
            self.add("future_loop_tool", self.file_mod)
            self.assertEqual("agent_runtime_tool", self.reason("future_loop_tool"))
            self.assertEqual(1, bridge.guard_registered_builtin_entries(None))   # read_file only
        del self.registry.global_entries["future_loop_tool"]
        self.assertEqual(0, bridge.guard_registered_builtin_entries(None))   # read_file already wrapped
        for name in ("memory", "todo_list", "clarify", "delegate_task", "session_search"):
            self.assertIsNone(bridge._probe_original(self.registry.global_entries[name].handler))

    def test_the_first_handler_is_pinned_and_a_later_one_refused(self):
        self.assertTrue(bridge.observe_builtin_identity("read_file").matches_at_lookup)
        other = FunctionType(forbidden_handler.__code__, vars(self.file_mod), "_handle_read_file")
        self.file_mod._handle_read_file = other
        self.entry.handler = other
        self.assertEqual("handler_changed", self.reason("read_file"))
        matched = bridge.BuiltinIdentityObservation(True, "matched_at_lookup", "read_file", "file", SCOPE_A)
        self.assertIsNone(bridge.builtin_handler_gate(matched))
        self.assertEqual(0, bridge.guard_registered_builtin_entries({"read_file"}))
        bridge.uninstall_handler_probes()                              # unload forgets the pins
        self.assertTrue(bridge.observe_builtin_identity("read_file").matches_at_lookup)

    def test_sweep_without_names_wraps_every_eligible_builtin_only(self):
        _, write = self.add("write_file", self.file_mod)
        _, lam = self.add("patch", self.file_mod, lam=True)
        self.add("memory", self.file_mod, "memory")
        plugin = self.module("my_plugin.tools", "/synthetic/plugins/my_plugin/tools.py")
        _, plugin_fn = self.add("plugin_tool", plugin, "plugin")
        _, mcp_fn = self.add("mcp__srv__tool", self.file_mod, "mcp-srv")
        self.assertEqual(3, bridge.guard_registered_builtin_entries(None))
        for name, fn in (("read_file", self.reference), ("write_file", write), ("patch", lam)):
            self.assertIs(fn, bridge._probe_original(self.registry.global_entries[name].handler))
        for name, fn in (("memory", self.registry.global_entries["memory"].handler),
                         ("plugin_tool", plugin_fn), ("mcp__srv__tool", mcp_fn)):
            self.assertIsNone(bridge._probe_original(self.registry.global_entries[name].handler))
        self.assertEqual(0, bridge.guard_registered_builtin_entries(None))     # never twice
        bridge.uninstall_handler_probes()
        self.assertIs(write, self.registry.global_entries["write_file"].handler)

    def test_gate_on_a_lambda_builtin(self):
        entry, lam = self.add("patch", self.file_mod, lam=True)
        probe = bridge.builtin_handler_gate(bridge.observe_builtin_identity("patch"))
        self.assertIs(lam, probe.original)
        self.assertIs(probe, entry.handler)
        self.assertTrue(bridge.observe_builtin_identity("patch").matches_at_lookup)   # probe accepted
        bridge.set_execution_gate(None)
        with self.assertRaises(bridge.ExecutionNotPermitted):
            probe({"path": "x"})

    def test_an_unreachable_contruler_blocks_the_builtin_without_running_it(self):
        import socket
        with socket.socket() as sock:            # a loopback port with no listener
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        r = control.make_control_router(f"http://127.0.0.1:{port}", "control-token", result_token="result-token",
                                         builtin_agent_id="hermes-local-agent", deadline=1.0, poll=0.05)
        self.addCleanup(r.links.close)
        out = r(tool_name="read_file", tool_call_id="c", session_id="s", args={"path": "x"}, task_id="t",
                turn_id="u", api_request_id="a")
        self.assertEqual("block", out["action"])
        self.assertIn("control=intake_transport_failed", out["message"])
        v = r.links.lookup("s", "c")
        self.assertEqual(("NOT_EXECUTED", 0, None), (v["execution"], v["entries"], v["evaluation_id"]))
        self.assertIs(self.reference, bridge._probe_original(self.entry.handler))   # gated, never entered

    def test_intake_builtin_sends_origin_built_in_with_agent_id(self):
        store = intake.IntakeStore()
        with patch.object(intake, "send_pre_request", return_value=intake.OUTCOME_ACCEPTED) as send:
            outcome, record = intake.intake_builtin_call(
                tool_name="read_file", agent_id="hermes-local-agent", session_id="s", tool_call_id="c",
                args={"path": "x"}, endpoint=object(), store=store)
        self.assertEqual(intake.OUTCOME_ACCEPTED, outcome)
        sent = send.call_args.args[1]
        self.assertIs(record, sent)
        import json
        body = json.loads(sent.payload)
        self.assertEqual({"origin": "built_in", "tool_name": "read_file", "agent_id": "hermes-local-agent"},
                         body["tool"])
        self.assertEqual({"session_start": True}, body["context"]["continuity"])

    def test_intake_builtin_refuses_unidentified_or_unconfigured(self):
        store = intake.IntakeStore()
        self.entry.handler = forbidden_handler
        with patch.object(intake, "send_pre_request") as send:
            self.assertEqual((intake.OUTCOME_NOT_SENT, None), intake.intake_builtin_call(
                tool_name="read_file", agent_id="a", session_id="s", tool_call_id="c", args={},
                endpoint=object(), store=store))
            self.assertEqual((intake.OUTCOME_NOT_SENT, None), intake.intake_builtin_call(
                tool_name="read_file", agent_id=" ", session_id="s", tool_call_id="c", args={},
                endpoint=object(), store=store))
        send.assert_not_called()
        self.assertEqual(0, len(store))


if __name__ == "__main__":
    unittest.main()
