"""Inactive MCP Hook wiring only: synthetic identities/senders, no Hermes or I/O."""

import builtins
import copy
from dataclasses import replace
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
transport = importlib.import_module("ctrlai_adapter.policy_transport")
trial = importlib.import_module("ctrlai_adapter.g3_trial")


def fixture():
    return {"tool_name": "mcp__fixture_server__read_tool",
            "args": {"filter": {"labels": ["synthetic_label"]}, "limit": 2},
            "session_id": " session_mcp ", "tool_call_id": " call_mcp ",
            "task_id": "task_mcp", "turn_id": "turn_mcp", "api_request_id": "api_mcp"}


def allow_response(request, **kwargs):
    return {"tool_call": {name: request[name] for name in allow._IDS},
            "decision_id": " 결정_mcp ", "evaluation_id": " 평가_mcp ",
            "decision": "ALLOW", "directive": "CONTINUE"}


class MCPAllowHookTests(unittest.TestCase):
    def setUp(self):
        self.direct_tool = Mock(side_effect=AssertionError("Tool execution forbidden"))
        self.enterContext(patch.dict(sys.modules, {
            "model_tools": SimpleNamespace(handle_function_call=self.direct_tool),
            "tools.registry": SimpleNamespace(registry=SimpleNamespace(dispatch=self.direct_tool)),
            "tools.mcp_tool_handlers": SimpleNamespace(_make_tool_handler=self.direct_tool),
        }))
        self.socket = self.enterContext(patch(
            "socket.socket", side_effect=AssertionError("network forbidden")))
        self.process = self.enterContext(patch(
            "subprocess.Popen", side_effect=AssertionError("process forbidden")))
        self.observation = allow.MCPIdentityObservation(
            True, "matched_at_lookup", fixture()["tool_name"],
            "fixture-server", "read-tool", "/synthetic/profile")
        self.lookup = self.enterContext(patch.object(
            allow, "observe_registered_mcp_identity", return_value=self.observation))
        self.sender = self.enterContext(patch.object(
            allow, "send_policy_request", side_effect=allow_response))
        self.observer = self.enterContext(patch.object(
            adapter, "adapter_entry", wraps=adapter.adapter_entry))
        self.terminal = self.enterContext(patch.object(
            allow, "run_terminal_allow", return_value=None))
        self.g3 = self.enterContext(patch.object(trial, "run_terminal_trial", return_value=None))
        self.mock_sender = self.enterContext(patch.object(
            trial, "send_mock_request", side_effect=AssertionError("Mock ACK path forbidden")))

    def tearDown(self):
        self.direct_tool.assert_not_called()
        self.socket.assert_not_called()
        self.process.assert_not_called()
        self.g3.assert_not_called()
        self.mock_sender.assert_not_called()

    def invoke(self, *, port=12345, **overrides):
        inputs = fixture()
        inputs.update(overrides)
        return adapter._on_allow_pre_tool_call(port=port, **inputs)

    def assert_block(self, result):
        self.assertEqual({"action": "block", "message": allow._BLOCK_MESSAGE}, result)
        self.assertTrue(result["message"])

    def test_allow_uses_original_names_preserves_hook_inputs_and_sends_once(self):
        inputs = fixture()
        before = copy.deepcopy(inputs)
        replies = []

        def sender(request, **kwargs):
            reply = allow_response(request)
            replies.append((reply, copy.deepcopy(reply)))
            return reply

        self.sender.side_effect = sender
        with patch.object(allow, "_parse_policy_response", wraps=allow._parse_policy_response) as parser:
            self.assertIsNone(adapter._on_allow_pre_tool_call(port=12345, **inputs))
            parser.assert_called_once()
            self.assertEqual(replies[0][1], json.loads(parser.call_args.args[0]))
            request = self.sender.call_args.args[0]
            self.assertEqual(tuple(request[name] for name in allow._IDS),
                             parser.call_args.kwargs["expected_ids"])
        self.assertEqual(replies[0][1], replies[0][0])
        self.assertEqual(before, inputs)
        self.observer.assert_called_once_with(**inputs)
        self.assertIs(inputs["args"], self.observer.call_args.kwargs["args"])
        self.lookup.assert_called_once_with(inputs["tool_name"])
        self.terminal.assert_not_called()
        request = self.sender.call_args.args[0]
        self.sender.assert_called_once_with(request, host="127.0.0.1", port=12345)
        self.assertEqual({"origin": "mcp", "tool_name": "read-tool",
                          "mcp_server_id": "fixture-server"}, request["tool"])
        self.assertEqual(inputs["args"], request["arguments"])
        self.assertIsNot(inputs["args"], request["arguments"])
        self.assertIsNot(inputs["args"]["filter"], request["arguments"]["filter"])
        self.assertEqual(inputs["session_id"], request["session_id"])
        self.assertEqual(inputs["tool_call_id"], request["call_id"])
        self.assertNotEqual(inputs["api_request_id"], request["request_id"])
        self.assertEqual({"data_source": "LIVE"}, request["context"])
        self.assertEqual({"request_id", "session_id", "call_id", "tool", "arguments", "context"},
                         set(request))

    def test_identity_failure_wrong_type_or_incomplete_identity_never_sends(self):
        cases = [None, True, SimpleNamespace(matches_at_lookup=True),
                 allow.MCPIdentityObservation(False, "handler_mismatch"),
                 replace(self.observation, matches_at_lookup=1),
                 replace(self.observation, registry_name="another_registry")]
        for field in ("server_name", "original_tool_name", "scope"):
            for invalid in (None, "", " ", 1, "\ud800"):
                cases.append(replace(self.observation, **{field: invalid}))
        for observation in cases:
            with self.subTest(case=type(observation).__name__):
                self.lookup.return_value = observation
                self.assert_block(self.invoke())
        self.sender.assert_not_called()

    def test_non_mcp_builtin_cannot_fall_back_to_allow(self):
        self.lookup.return_value = allow.MCPIdentityObservation(False, "server_mapping_missing")
        self.assert_block(self.invoke(tool_name="read_file"))
        self.lookup.assert_not_called()  # Supported builtin never falls through to native MCP.
        self.terminal.assert_not_called()
        self.sender.assert_not_called()

    def test_identity_exception_is_sanitized_before_send(self):
        for error in (RuntimeError("SYNTHETIC_PRIVATE"), SystemExit("SYNTHETIC_PRIVATE")):
            self.lookup.side_effect = error
            self.assert_block(self.invoke())
        self.sender.assert_not_called()

    def test_deny_blocks_after_one_send(self):
        self.sender.side_effect = lambda request, **kwargs: {
            **allow_response(request), "decision": "DENY", "directive": "BLOCK"}
        self.assert_block(self.invoke())
        self.sender.assert_called_once()
        self.lookup.assert_called_once()

    def test_substituted_sender_cannot_bypass_five_field_allow_validation(self):
        changes = [lambda result: (result.pop("decision_id"), result.pop("evaluation_id"))]
        for field in ("tool_call", "decision_id", "evaluation_id", "decision", "directive"):
            changes.append(lambda result, field=field: result.pop(field))
        for field in ("decision_id", "evaluation_id"):
            for value in (None, True, 1, 1.5, [], {}, "", " \t\n", "\ud800"):
                changes.append(lambda result, field=field, value=value: result.update({field: value}))
        for field in allow._IDS:
            changes.append(lambda result, field=field: result["tool_call"].pop(field))
        for field in ("extra", "message", "transform"):
            changes.append(lambda result, field=field: result.update({field: None}))
        changes.extend((lambda result: result.update(directive="BLOCK"),
                        lambda result: result.update(directive=None),
                        lambda result: result.update(decision="allow"),
                        lambda result: result.update(decision=True),
                        lambda result: result["tool_call"].update(extra="unexpected")))
        for index, change in enumerate(changes):
            def sender(request, **kwargs):
                result = allow_response(request)
                change(result)
                return result

            self.sender.reset_mock()
            self.sender.side_effect = sender
            with self.subTest(case=index):
                self.assert_block(self.invoke())
            self.sender.assert_called_once()

    def test_mock_ack_and_unexpected_response_never_allow(self):
        def candidates(request):
            good = allow_response(request)
            return [None, True, {}, {"mock_received": True, **good["tool_call"]},
                    {**good, "mock_received": True}, {**good, "directive": "BLOCK"},
                    {**good, "decision": "DENY"}, {**good, "decision": "allow"},
                    {**good, "tool_call": []}]
        for index in range(9):
            with self.subTest(index=index):
                self.sender.reset_mock()
                self.sender.side_effect = lambda request, **kwargs: candidates(request)[index]
                self.assert_block(self.invoke())
                self.sender.assert_called_once()

    def test_all_three_response_ids_must_match(self):
        for name in allow._IDS:
            with self.subTest(name=name):
                def mismatched(request, **kwargs):
                    result = allow_response(request)
                    result["tool_call"][name] = "different"
                    return result
                self.sender.reset_mock()
                self.sender.side_effect = mismatched
                self.assert_block(self.invoke())
                self.sender.assert_called_once()

    def test_expected_ids_are_captured_before_sender_mutation(self):
        def changed_request(request, **kwargs):
            request["call_id"] = "changed"
            return allow_response(request)
        self.sender.side_effect = changed_request
        self.assert_block(self.invoke())
        self.sender.assert_called_once()

    def test_transport_and_unexpected_exceptions_block_without_retry(self):
        errors = [transport.PolicyResponseError(stage, processing_unknown=True)
                  for stage in ("connect_failed", "response_structure", "id_mismatch")]
        errors += [RuntimeError("SYNTHETIC_PRIVATE"), SystemExit("SYNTHETIC_PRIVATE")]
        for error in errors:
            with self.subTest(error=type(error).__name__):
                self.sender.reset_mock()
                self.sender.side_effect = error
                self.assert_block(self.invoke())
                self.sender.assert_called_once()

    def test_invalid_port_or_registry_name_blocks_before_lookup(self):
        for port in (None, True, "12345", 0, 65536):
            self.assert_block(self.invoke(port=port))
        for name in (None, 1, "", " ", "\ud800"):
            self.assert_block(self.invoke(tool_name=name))
        self.lookup.assert_not_called()
        self.sender.assert_not_called()

    def test_invalid_call_fields_are_rejected_by_existing_builder(self):
        for name in ("session_id", "tool_call_id"):
            for invalid in (None, "", 1):
                self.assert_block(self.invoke(**{name: invalid}))
        for args in ([], {"invalid": object()}):
            self.assert_block(self.invoke(args=args))
        self.sender.assert_not_called()

    def test_exact_terminal_uses_existing_path_without_mcp_lookup(self):
        inputs = {**fixture(), "tool_name": "terminal", "args": {"command": "pwd"}}
        self.assertIsNone(adapter._on_allow_pre_tool_call(port=12345, **inputs))
        self.terminal.assert_called_once_with(
            tool_name="terminal", session_id=inputs["session_id"],
            tool_call_id=inputs["tool_call_id"], args=inputs["args"], port=12345)
        self.lookup.assert_not_called()
        self.sender.assert_not_called()

    def test_enabled_g3_does_not_bypass_mcp_policy(self):
        with patch.dict(os.environ, {"CTRLAI_ADAPTER_G3_TEST_ENABLED": "1",
                                     "CTRLAI_ADAPTER_G3_TEST_PORT": "54321"}):
            self.sender.side_effect = lambda request, **kwargs: {
                **allow_response(request), "decision": "DENY", "directive": "BLOCK"}
            self.assert_block(self.invoke())
        self.sender.assert_called_once()
        self.assertEqual(12345, self.sender.call_args.kwargs["port"])

    def test_mcp_helper_import_and_observation_failures_block(self):
        original_import = builtins.__import__
        def fail_import(name, globals=None, locals=None, fromlist=(), level=0):
            if name == "allow_hook" and "run_mcp_allow" in fromlist:
                raise ImportError("SYNTHETIC_PRIVATE")
            return original_import(name, globals, locals, fromlist, level)
        with patch("builtins.__import__", side_effect=fail_import):
            self.assert_block(self.invoke())
        self.observer.side_effect = RuntimeError("SYNTHETIC_PRIVATE")
        self.assert_block(self.invoke())
        self.lookup.assert_not_called()
        self.sender.assert_not_called()

    def test_native_mcp_escalate_is_explicitly_unsupported_without_callback(self):
        def escalate(request, **kwargs):
            return {'tool_call': {key: request[key] for key in allow._IDS},
                    'decision': 'ESCALATE', 'directive': 'REQUEST_USER_DECISION',
                    'decision_id': 'd', 'evaluation_id': 'e',
                    'message': {'title': 'Decide', 'risks': ['synthetic'], 'unchecked': []}}
        self.sender.side_effect=escalate
        with patch.object(allow,'_current_classic_cli_callback') as callback:
            self.assert_block(self.invoke())
        callback.assert_not_called()
        self.sender.assert_called_once()


if __name__ == "__main__":
    unittest.main()
