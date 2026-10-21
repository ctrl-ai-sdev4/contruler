"""Synthetic Hook inputs and fake senders only; no Hermes, sockets or Tools."""

import builtins
import copy
import importlib
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes_plugin"))
adapter = importlib.import_module("ctrlai_adapter")
allow = importlib.import_module("ctrlai_adapter.allow_hook")
trial = importlib.import_module("ctrlai_adapter.g3_trial")
transport = importlib.import_module("ctrlai_adapter.policy_transport")
identity = importlib.import_module("ctrlai_adapter.terminal_identity")


def fixture():
    return {"tool_name": "terminal", "args": {"command": "pwd"},
            "session_id": " session_fixture ", "tool_call_id": " call_fixture ",
            "task_id": "task_fixture", "turn_id": "turn_fixture",
            "api_request_id": "api_fixture"}


def normal_result(request, **kwargs):
    return {"tool_call": {key: request[key] for key in allow._IDS},
            "decision": "ALLOW", "directive": "CONTINUE"}


class AllowHookTests(unittest.TestCase):
    def setUp(self):
        self.direct_tool = Mock(side_effect=AssertionError("Tool execution forbidden"))
        patches = [
            patch.dict(os.environ, {}, clear=True),
            patch("socket.socket", side_effect=AssertionError("network forbidden")),
            patch("subprocess.Popen", side_effect=AssertionError("process forbidden")),
            patch.dict(sys.modules, {
                "model_tools": SimpleNamespace(handle_function_call=self.direct_tool),
                "tools.registry": SimpleNamespace(registry=SimpleNamespace(dispatch=self.direct_tool)),
                "tools.terminal_tool": SimpleNamespace(_handle_terminal=self.direct_tool,
                                                       terminal_tool=self.direct_tool),
            }),
            patch.object(allow, "observe_loaded_terminal_identity", return_value=
                         identity.TerminalIdentityObservation(True, "matched_at_lookup")),
            patch.object(allow, "send_policy_request", side_effect=normal_result),
            patch.object(adapter, "adapter_entry", wraps=adapter.adapter_entry),
            patch.object(trial, "send_mock_request", side_effect=AssertionError("Mock send forbidden")),
        ]
        values = []
        for item in patches:
            values.append(item.start())
            self.addCleanup(item.stop)
        self.identity, self.sender, self.observer, self.mock_sender = values[4:]

    def tearDown(self):
        self.direct_tool.assert_not_called()

    def call(self, **overrides):
        inputs = fixture()
        inputs.update(overrides)
        return adapter._on_allow_pre_tool_call(port=12345, **inputs)

    def assert_block(self, result):
        self.assertEqual({"action": "block", "message": allow._BLOCK_MESSAGE}, result)
        self.assertTrue(result["message"])

    def test_allow_preserves_observation_arguments_ids_and_sends_once(self):
        inputs = fixture()
        before = copy.deepcopy(inputs)
        self.assertIsNone(adapter._on_allow_pre_tool_call(port=12345, **inputs))
        self.assertEqual(before, inputs)
        self.observer.assert_called_once_with(**inputs)
        self.assertIs(inputs["args"], self.observer.call_args.kwargs["args"])
        request = self.sender.call_args.args[0]
        self.sender.assert_called_once_with(request, host="127.0.0.1", port=12345)
        self.assertEqual({"origin": "built_in", "tool_name": inputs["tool_name"]}, request["tool"])
        self.assertEqual(inputs["args"], request["arguments"])
        self.assertIsNot(inputs["args"], request["arguments"])
        self.assertEqual(inputs["tool_call_id"], request["call_id"])
        self.assertEqual(inputs["session_id"], request["session_id"])
        self.assertNotEqual(inputs["api_request_id"], request["request_id"])
        self.assertEqual({"data_source": "LIVE"}, request["context"])
        self.mock_sender.assert_not_called()

    def test_normal_deny_blocks_without_mutating_inputs(self):
        self.sender.side_effect = lambda request, **kw: {
            **normal_result(request), "decision": "DENY", "directive": "BLOCK"}
        for args in ({"command": "pwd"}, {"command": "ls"},
                     {"command": "ls", "workdir": "/synthetic", "timeout": 30}):
            with self.subTest(args=args):
                self.sender.reset_mock()
                inputs = {**fixture(), "args": args}
                before = copy.deepcopy(inputs)
                self.assert_block(adapter._on_allow_pre_tool_call(port=12345, **inputs))
                self.assertEqual(before, inputs)
                self.assertEqual(1, self.sender.call_count)
                self.assertEqual(args, self.sender.call_args.args[0]["arguments"])

    def test_transport_and_validation_errors_block_without_retry_or_disclosure(self):
        errors = [transport.PolicyResponseError(stage, processing_unknown=True)
                  for stage in ("connect_failed", "send_failed", "response_timeout",
                                "response_lost", "response_structure", "id_mismatch")]
        errors += [RuntimeError("SYNTHETIC_PRIVATE_VALUE"), SystemExit("SYNTHETIC_PRIVATE_VALUE")]
        for error in errors:
            with self.subTest(error=type(error).__name__):
                self.sender.reset_mock()
                self.sender.side_effect = error
                self.assert_block(self.call())
                self.assertEqual(1, self.sender.call_count)

    def test_mock_ack_and_unexpected_results_never_allow(self):
        def candidates(request):
            good = normal_result(request)
            return [None, True, [], {},
                    {"mock_received": True, **good["tool_call"]},
                    {**good, "mock_received": True},
                    {**good, "decision": "DENY"},
                    {**good, "directive": "BLOCK"},
                    {**good, "decision": "ESCALATE"},
                    {**good, "directive": "continue"},
                    {**good, "tool_call": None}]
        for index in range(11):
            with self.subTest(index=index):
                self.sender.reset_mock()
                self.sender.side_effect = lambda request, **kw: candidates(request)[index]
                self.assert_block(self.call())
                self.assertEqual(1, self.sender.call_count)

    def test_each_response_identifier_must_match(self):
        for key in allow._IDS:
            with self.subTest(key=key):
                def mismatch(request, **kwargs):
                    result = normal_result(request)
                    result["tool_call"][key] = "different_fixture"
                    return result
                self.sender.side_effect = mismatch
                self.assert_block(self.call())

    def test_response_ids_are_bound_before_sender_mutation(self):
        def mutate(request, **kwargs):
            request["call_id"] = "changed_fixture"
            return normal_result(request)
        self.sender.side_effect = mutate
        self.assert_block(self.call())

    def test_untrusted_or_missing_identity_blocks_before_send(self):
        for observation in (None, True, identity.TerminalIdentityObservation(False, "handler_mismatch"),
                            identity.TerminalIdentityObservation(1, "invalid")):
            with self.subTest(observation=observation):
                self.identity.return_value = observation
                self.assert_block(self.call())
        self.sender.assert_not_called()

    def test_identity_lookup_errors_are_sanitized(self):
        for error in (RuntimeError("SYNTHETIC_PRIVATE_VALUE"), SystemExit("SYNTHETIC_PRIVATE_VALUE")):
            self.identity.side_effect = error
            self.assert_block(self.call())
        self.sender.assert_not_called()

    def test_terminal_bridge_rejects_other_tool_names_before_identity_or_send(self):
        for tool_name in ("mcp__server__terminal", " terminal ", "read_file", None, True):
            with self.subTest(tool_name=tool_name):
                self.assert_block(allow.run_terminal_allow(
                    tool_name=tool_name, session_id="session_fixture",
                    tool_call_id="call_fixture", args={"command": "ls"}, port=12345))
        self.identity.assert_not_called()
        self.sender.assert_not_called()

    def test_commands_and_optional_arguments_reach_guard_unchanged(self):
        cases = ({"command": "pwd"}, {"command": "ls"}, {"command": "pwd "},
                 {"command": "ls", "workdir": "/synthetic", "timeout": 30,
                  "background": False, "pty": False},
                 {"command": "printf '안녕'", "background": True, "notify": ["ready"]})
        for args in cases:
            with self.subTest(args=args):
                self.sender.reset_mock()
                before = copy.deepcopy(args)
                self.assertIsNone(self.call(args=args))
                self.assertEqual(before, args)
                self.sender.assert_called_once()
                request = self.sender.call_args.args[0]
                self.assertEqual(before, request["arguments"])
                self.assertIsNot(args, request["arguments"])

    def test_invalid_json_arguments_block_before_identity_or_send(self):
        circular = {}
        circular["self"] = circular
        cases = (None, [], "pwd", {1: "invalid key"}, {"command": object()},
                 {"timeout": float("nan")}, {"timeout": float("inf")},
                 {"command": "\ud800"}, {"notify": ("ready",)}, circular)
        for index, args in enumerate(cases):
            with self.subTest(index=index):
                self.assert_block(self.call(args=args))
        self.identity.assert_not_called()
        self.sender.assert_not_called()

    def test_nested_request_snapshot_is_independent_of_source_arguments(self):
        args = {"command": "ls", "background": True, "notify": ["ready"]}
        before = copy.deepcopy(args)
        self.assertIsNone(self.call(args=args))
        request = self.sender.call_args.args[0]
        self.assertIsNot(args["notify"], request["arguments"]["notify"])
        args["command"] = "pwd"
        args["notify"].append("changed_after_return")
        self.assertEqual(before, request["arguments"])

    def test_invalid_source_ids_block_before_send(self):
        for key in ("session_id", "tool_call_id"):
            for value in (None, "", " ", 1):
                with self.subTest(key=key, value=value):
                    self.assert_block(self.call(**{key: value}))
        self.sender.assert_not_called()

    def test_invalid_explicit_port_blocks_before_identity_or_send(self):
        for port in (None, True, "12345", 0, 65536):
            self.assert_block(adapter._on_allow_pre_tool_call(port=port, **fixture()))
        self.identity.assert_not_called()
        self.sender.assert_not_called()

    def test_args_changed_during_lookup_cannot_expand_scope(self):
        args = {"command": "pwd"}
        def mutate():
            args["command"] = "synthetic_other_command"
            return identity.TerminalIdentityObservation(True, "matched_at_lookup")
        self.identity.side_effect = mutate
        self.assert_block(self.call(args=args))
        self.sender.assert_not_called()

    def test_lookup_changes_to_optional_or_nested_arguments_block_before_send(self):
        cases = (
            ({"command": "ls"}, lambda args: args.update(workdir="/changed")),
            ({"command": "ls", "workdir": "/synthetic"}, lambda args: args.pop("workdir")),
            ({"command": "ls", "background": True, "notify": ["ready"]},
             lambda args: args["notify"].append("changed")),
            ({"command": "ls", "timeout": 1}, lambda args: args.update(timeout=True)),
            ({"command": "ls", "timeout": 1}, lambda args: args.update(timeout=1.0)),
            ({"command": "ls"}, lambda args: args.update(command=object())),
        )
        for index, (args, change) in enumerate(cases):
            with self.subTest(index=index):
                def mutate():
                    change(args)
                    return identity.TerminalIdentityObservation(True, "matched_at_lookup")
                self.identity.side_effect = mutate
                self.assert_block(self.call(args=args))
        self.sender.assert_not_called()

    def test_http_202_is_rejected_with_mock_connection_without_retry(self):
        connection = Mock()
        response = connection.getresponse.return_value
        response.status = 202
        self.sender.side_effect = transport.send_policy_request
        with patch.object(transport, "HTTPConnection", return_value=connection) as factory:
            self.assert_block(self.call(args={"command": "ls"}))
        factory.assert_called_once_with("127.0.0.1", 12345, timeout=2.0)
        connection.connect.assert_called_once_with()
        connection.request.assert_called_once()
        connection.getresponse.assert_called_once_with()
        response.read.assert_not_called()
        connection.close.assert_called_once_with()
        self.sender.assert_called_once()

    def test_each_call_sends_once_with_independent_request_id(self):
        self.assertIsNone(self.call(tool_call_id="call_a"))
        self.assertIsNone(self.call(tool_call_id="call_b"))
        first, second = [call.args[0] for call in self.sender.call_args_list]
        self.assertEqual(2, self.sender.call_count)
        self.assertNotEqual(first["request_id"], second["request_id"])
        self.assertEqual(("call_a", "call_b"), (first["call_id"], second["call_id"]))

    def test_enabled_g3_cannot_bypass_policy_allow_deny_or_failure(self):
        os.environ.update(CTRLAI_ADAPTER_G3_TEST_ENABLED="1", CTRLAI_ADAPTER_G3_TEST_PORT="54321")
        with patch.object(trial, "run_terminal_trial", return_value=None) as g3:
            self.assertIsNone(self.call())
            self.sender.side_effect = lambda request, **kw: {
                **normal_result(request), "decision": "DENY", "directive": "BLOCK"}
            self.assert_block(self.call())
            self.sender.side_effect = transport.PolicyResponseError("response_timeout")
            self.assert_block(self.call())
            g3.assert_not_called()
        self.assertEqual(3, self.sender.call_count)
        self.mock_sender.assert_not_called()

    def test_registered_hook_remains_inactive_for_policy_and_preserves_g3(self):
        ctx = Mock()
        ctx.get_config.side_effect = lambda key, default=None: default
        adapter.register(ctx)
        ctx.register_hook.assert_called_once_with("pre_tool_call", adapter._on_pre_tool_call)
        self.assertIsNone(adapter._on_pre_tool_call(**fixture()))
        self.sender.assert_not_called()
        os.environ.update(CTRLAI_ADAPTER_G3_TEST_ENABLED="1", CTRLAI_ADAPTER_G3_TEST_PORT="54321")
        with patch.object(trial, "run_terminal_trial", return_value=None) as g3:
            self.assertIsNone(adapter._on_pre_tool_call(**fixture()))
            g3.assert_called_once()
        self.sender.assert_not_called()

    def test_helper_import_errors_return_static_block_without_observation_or_send(self):
        original_import = builtins.__import__
        for error in (ImportError("SYNTHETIC_PRIVATE_VALUE"), SystemExit("SYNTHETIC_PRIVATE_VALUE")):
            def fail_import(name, *args, **kwargs):
                if name == "allow_hook":
                    raise error
                return original_import(name, *args, **kwargs)
            with patch("builtins.__import__", side_effect=fail_import):
                self.assert_block(self.call())
        self.observer.assert_not_called()
        self.sender.assert_not_called()

    def test_observation_errors_return_static_block_without_send(self):
        for error in (RuntimeError("SYNTHETIC_PRIVATE_VALUE"), SystemExit("SYNTHETIC_PRIVATE_VALUE")):
            self.observer.side_effect = error
            self.assert_block(self.call())
        self.sender.assert_not_called()

    def test_helper_call_errors_return_static_block(self):
        with patch.object(allow, "run_terminal_allow", side_effect=RuntimeError("SYNTHETIC_PRIVATE_VALUE")):
            self.assert_block(self.call())
        self.observer.assert_called_once()
        self.sender.assert_not_called()

    def test_real_parser_accepts_synthetic_allow_and_deny_without_network(self):
        for decision, directive in (("ALLOW", "CONTINUE"), ("DENY", "BLOCK")):
            def parsed_sender(request, **kwargs):
                result = {**normal_result(request), "decision": decision, "directive": directive}
                return transport._parse_policy_response(
                    json.dumps(result).encode("utf-8"),
                    expected_ids=tuple(request[key] for key in allow._IDS))
            self.sender.reset_mock()
            self.sender.side_effect = parsed_sender
            result = self.call()
            if decision == "ALLOW":
                self.assertIsNone(result)
            else:
                self.assert_block(result)
            self.assertEqual(1, self.sender.call_count)

    def test_real_parser_rejects_mock_ack_mismatch_and_bad_json(self):
        for variant in ("ack", *allow._IDS, "pair", "json", "duplicate"):
            with self.subTest(variant=variant):
                def parsed_sender(request, **kwargs):
                    result = normal_result(request)
                    if variant == "ack":
                        result = {"mock_received": True, **result["tool_call"]}
                    elif variant in allow._IDS:
                        result["tool_call"][variant] = "other_fixture"
                    elif variant == "pair":
                        result["directive"] = "BLOCK"
                    raw = json.dumps(result).encode("utf-8")
                    if variant == "json":
                        raw = b"{"
                    elif variant == "duplicate":
                        raw = b'{"decision":"ALLOW","decision":"ALLOW"}'
                    return transport._parse_policy_response(
                        raw, expected_ids=tuple(request[key] for key in allow._IDS))
                self.sender.reset_mock()
                self.sender.side_effect = parsed_sender
                self.assert_block(self.call())
                self.assertEqual(1, self.sender.call_count)


if __name__ == "__main__":
    unittest.main()
