"""Fake Hook inputs and mocked transport only; no Hermes/HTTP/Tool execution.

LIVE assertions verify construction in the selected code path, not that these
synthetic unit fixtures were observed from a running Hermes process.
"""

import builtins
from contextlib import redirect_stderr, redirect_stdout
import copy
import importlib
import io
import logging
import os
from pathlib import Path
import sys
import traceback
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes_plugin"))
adapter = importlib.import_module("ctrlai_adapter")
trial = importlib.import_module("ctrlai_adapter.g3_trial")
requests = importlib.import_module("ctrlai_adapter.request")
transport = importlib.import_module("ctrlai_adapter.mock_transport")
identity = importlib.import_module("ctrlai_adapter.terminal_identity")
ENABLE = "CTRLAI_ADAPTER_G3_TEST_ENABLED"
PORT = "CTRLAI_ADAPTER_G3_TEST_PORT"


def fixture():
    return {"tool_name": "terminal", "args": {"command": "pwd"},
            "session_id": "session_g3_fixture", "tool_call_id": "call_g3_fixture",
            "task_id": "task_g3_fixture", "turn_id": "turn_g3_fixture",
            "api_request_id": "model_api_g3_fixture"}


def ack_for(request, **kwargs):
    return {"mock_received": True, **{name: request[name] for name in trial._IDS}}


class G3TrialTests(unittest.TestCase):
    def setUp(self):
        patches = [
            patch.dict(os.environ, {}, clear=True),
            patch.object(adapter, "adapter_entry", wraps=adapter.adapter_entry),
            patch.object(trial, "observe_loaded_terminal_identity", return_value=
                         identity.TerminalIdentityObservation(True, "matched_at_lookup")),
            patch.object(trial, "build_request", wraps=trial.build_request),
            patch.object(trial, "send_mock_request", side_effect=ack_for),
        ]
        values = []
        for item in patches:
            values.append(item.start())
            self.addCleanup(item.stop)
        _, self.observer, self.identity, self.builder, self.sender = values

    def enable(self, port="12345", flag="1"):
        os.environ[ENABLE] = flag
        if port is not None:
            os.environ[PORT] = port

    def call(self, **overrides):
        inputs = fixture()
        inputs.update(overrides)
        return adapter._on_pre_tool_call(**inputs)

    def assert_block(self, result):
        self.assertEqual({"action", "message"}, set(result))
        self.assertEqual("block", result["action"])
        self.assertIs(str, type(result["message"]))
        self.assertTrue(result["message"])
        self.assertNotIn("DENY", result["message"])

    def test_default_disabled_preserves_observation_and_none(self):
        inputs = fixture()
        self.assertIsNone(adapter._on_pre_tool_call(**inputs))
        self.observer.assert_called_once_with(**inputs)
        self.assertIs(inputs["args"], self.observer.call_args.kwargs["args"])
        self.identity.assert_not_called()
        self.builder.assert_not_called()
        self.sender.assert_not_called()
        with patch("builtins.__import__", side_effect=AssertionError("disabled path must not import")):
            self.assertIsNone(self.call())

    def test_explicit_zero_disables_even_with_invalid_port_and_args(self):
        self.enable(port="invalid", flag="0")
        self.assertIsNone(self.call(args={"command": "synthetic_other_command"}))
        self.sender.assert_not_called()
        self.identity.assert_not_called()

    def test_valid_terminal_pwd_builds_live_request_and_matching_ack_returns_none(self):
        self.enable()
        self.assertIsNone(self.call())
        self.identity.assert_called_once_with()
        self.builder.assert_called_once_with(
            session_id="session_g3_fixture", call_id="call_g3_fixture",
            tool={"origin": "built_in", "tool_name": "terminal"},
            arguments={"command": "pwd"}, data_source="LIVE")
        request = self.sender.call_args.args[0]
        self.sender.assert_called_once_with(request, host="127.0.0.1", port=12345)
        self.assertEqual({"request_id", "session_id", "call_id", "tool", "arguments", "context"}, set(request))
        self.assertEqual({"data_source": "LIVE"}, request["context"])
        self.assertNotEqual("model_api_g3_fixture", request["request_id"])
        self.assertEqual("session_g3_fixture", request["session_id"])
        self.assertEqual("call_g3_fixture", request["call_id"])
        self.assertIsNone(requests.validate_request(request))

    def test_source_ids_and_input_are_preserved(self):
        self.enable()
        inputs = fixture()
        inputs.update(session_id=" session_g3 ", tool_call_id=" call_g3 ")
        before = copy.deepcopy(inputs)
        self.assertIsNone(adapter._on_pre_tool_call(**inputs))
        self.assertEqual(before, inputs)
        request = self.sender.call_args.args[0]
        self.assertEqual(inputs["session_id"], request["session_id"])
        self.assertEqual(inputs["tool_call_id"], request["call_id"])
        self.assertIsNot(inputs["args"], request["arguments"])

    def test_handler_mismatch_blocks_without_build_or_send(self):
        self.enable()
        self.identity.return_value = identity.TerminalIdentityObservation(False, "handler_mismatch")
        self.assert_block(self.call())
        self.builder.assert_not_called()
        self.sender.assert_not_called()

    def test_registry_failure_or_exception_blocks(self):
        self.enable()
        self.identity.return_value = identity.TerminalIdentityObservation(False, "registry_read_failed")
        self.assert_block(self.call())
        self.identity.side_effect = RuntimeError("synthetic registry failure")
        self.assert_block(self.call())
        self.sender.assert_not_called()

    def test_ambiguous_identity_and_truthy_nonboolean_are_not_accepted(self):
        self.enable()
        for observation in (None, True, SimpleNamespace(matches_at_lookup=True),
                            identity.TerminalIdentityObservation(1, "invalid")):
            self.identity.return_value = observation
            self.assert_block(self.call())
        self.sender.assert_not_called()

    def test_missing_session_or_call_id_blocks(self):
        self.enable()
        for field in ("session_id", "tool_call_id"):
            inputs = fixture()
            del inputs[field]
            self.assert_block(adapter._on_pre_tool_call(**inputs))
        self.sender.assert_not_called()

    def test_invalid_ids_block_without_repair(self):
        self.enable()
        for field in ("session_id", "tool_call_id"):
            for value in (None, "", " ", "\t", False, 1, [], {}):
                self.assert_block(self.call(**{field: value}))
        self.sender.assert_not_called()

    def test_non_pwd_commands_block(self):
        self.enable()
        for command in ("pwd ", " pwd", "PWD", "pwd\n", "pwd; synthetic_other", "echo synthetic", "", None):
            self.assert_block(self.call(args={"command": command}))
        self.identity.assert_not_called()
        self.sender.assert_not_called()

    def test_wrong_argument_types_extra_keys_and_spoofed_values_block(self):
        self.enable()
        class LooksLikePwd:
            def __eq__(self, other):
                return True
        class ArgumentSubclass(dict):
            pass
        for args in (None, [], "pwd", {}, {"command": "pwd", "workdir": "/synthetic"},
                     {"command": "pwd", "port": 12345}, {"command": LooksLikePwd()},
                     {"command": True}, ArgumentSubclass(command="pwd")):
            self.assert_block(self.call(args=args))
        self.sender.assert_not_called()

    def test_invalid_or_missing_port_never_sends(self):
        for port in (None, "", "0", "65536", "-1", "1.5", " 1234", "localhost:1234", "１２３４", "999999"):
            os.environ.pop(PORT, None)
            self.enable(port=port)
            self.assert_block(self.call())
        self.identity.assert_not_called()
        self.sender.assert_not_called()

    def test_invalid_explicit_activation_blocks_terminal(self):
        for flag in ("", "true", "false", "yes", " 1", "2"):
            self.enable(flag=flag)
            self.assert_block(self.call())
        self.sender.assert_not_called()

    def test_tool_and_hook_inputs_cannot_enable_or_select_destination(self):
        self.assertIsNone(self.call(g3_test_enabled=True, g3_test_port=12345,
                                    args={"command": "pwd", ENABLE: "1", PORT: "12345"}))
        self.sender.assert_not_called()
        self.enable()
        self.assert_block(self.call(args={"command": "pwd", "url": "http://192.0.2.1"}))
        self.sender.assert_not_called()

    def test_other_tools_keep_observation_even_with_invalid_trial_config(self):
        self.enable(port="invalid")
        for name in ("read_file", "mcp__server__terminal", "Terminal", " terminal ", None):
            self.assertIsNone(self.call(tool_name=name, args={"synthetic": "value"}))
        self.assertEqual(5, self.observer.call_count)
        self.identity.assert_not_called()
        self.sender.assert_not_called()

    def test_transport_failure_stages_and_timeout_block_without_retry(self):
        self.enable()
        failures = [transport.MockTransportError(stage) for stage in (
            "local_validation", "serialization", "connect_failed", "send_failed",
            "response_timeout", "response_lost", "http_rejected", "response_structure", "ack_mismatch")]
        failures.extend((TimeoutError("synthetic timeout"), OSError("synthetic connection failure")))
        for failure in failures:
            self.sender.reset_mock()
            self.sender.side_effect = failure
            self.assert_block(self.call())
            self.assertEqual(1, self.sender.call_count)

    def test_each_ack_identifier_mismatch_blocks(self):
        self.enable()
        for field in trial._IDS:
            def mismatched(request, field=field, **kwargs):
                return {**ack_for(request), field: "other_synthetic_id"}
            self.sender.side_effect = mismatched
            self.assert_block(self.call())

    def test_ack_requires_exact_shape_types_and_true(self):
        self.enable()
        def invalid_acks(request):
            good = ack_for(request)
            return [None, [], True, {}, {**good, "mock_received": False},
                    {**good, "mock_received": 1}, {**good, "mock_received": "true"},
                    {**good, "decision": "synthetic_extra"},
                    *[{key: value for key, value in good.items() if key != field} for field in good],
                    *[{**good, field: value} for field in trial._IDS for value in (None, 1, "")]]
        request = requests.build_request(session_id="s", call_id="c",
            tool={"origin": "built_in", "tool_name": "terminal"}, arguments={"command": "pwd"}, data_source="LIVE")
        for ack in invalid_acks(request):
            self.sender.side_effect = None
            self.sender.return_value = ack
            self.assert_block(self.call())

    def test_request_or_serialization_failure_blocks(self):
        self.enable()
        for error in (requests.RequestError("request", "serialization_failed"), RuntimeError("synthetic builder failure")):
            self.builder.side_effect = error
            self.assert_block(self.call())
        self.sender.assert_not_called()

    def test_args_changed_during_identity_lookup_are_not_sent(self):
        self.enable()
        args = {"command": "pwd"}
        def change_args():
            args["command"] = "synthetic_changed_command"
            return identity.TerminalIdentityObservation(True, "matched_at_lookup")
        self.identity.side_effect = change_args
        self.assert_block(self.call(args=args))
        self.sender.assert_not_called()

    def test_consecutive_calls_get_independent_request_ids(self):
        self.enable()
        self.assertIsNone(self.call(tool_call_id="synthetic_call_a"))
        self.assertIsNone(self.call(tool_call_id="synthetic_call_b"))
        first, second = [call.args[0] for call in self.sender.call_args_list]
        self.assertNotEqual(first["request_id"], second["request_id"])
        self.assertEqual("synthetic_call_a", first["call_id"])
        self.assertEqual("synthetic_call_b", second["call_id"])

    def test_ack_is_compared_to_ids_captured_before_sender_call(self):
        self.enable()
        def mutate(request, **kwargs):
            request["call_id"] = "other_call"
            return ack_for(request)
        self.sender.side_effect = mutate
        self.assert_block(self.call())

    def test_sensitive_values_do_not_escape_errors_logs_or_directives(self):
        self.enable()
        secret = "SYNTHETIC-G3-3B-DO-NOT-LOG"
        output = io.StringIO()
        handler = logging.StreamHandler(output)
        root = logging.getLogger()
        root.addHandler(handler)
        try:
            with redirect_stdout(output), redirect_stderr(output):
                output.write(repr(self.call(args={"command": secret})))
                for dependency in (self.identity, self.builder, self.sender):
                    dependency.side_effect = RuntimeError(secret)
                    output.write(repr(self.call()))
                    dependency.side_effect = None
                self.sender.side_effect = SystemExit(secret)
                output.write(repr(self.call()))
        except BaseException as error:
            output.write("".join(traceback.format_exception(error)))
            self.fail("trial dependency exception escaped")
        finally:
            root.removeHandler(handler)
        self.assertNotIn(secret, output.getvalue())

    def test_helper_import_and_plugin_registration_do_not_use_network(self):
        self.enable()
        with patch("socket.socket", side_effect=AssertionError("socket forbidden")), \
             patch("subprocess.Popen", side_effect=AssertionError("process forbidden")):
            importlib.reload(trial)
            context = Mock()
            context.get_config.side_effect = lambda key, default=None: default
            adapter.register(context)
            self.assertEqual(2, context.register_hook.call_count)
            context.register_hook.assert_any_call("pre_tool_call", adapter._on_pre_tool_call)
            context.register_hook.assert_any_call("post_tool_call", adapter._on_post_tool_call)

    def test_enabled_helper_import_failure_returns_static_block(self):
        self.enable()
        original_import = builtins.__import__
        def fail_trial_import(name, *args, **kwargs):
            if name == "g3_trial":
                raise ImportError("SYNTHETIC-IMPORT-SECRET")
            return original_import(name, *args, **kwargs)
        with patch("builtins.__import__", side_effect=fail_trial_import):
            result = self.call()
        self.assert_block(result)
        self.assertNotIn("SYNTHETIC-IMPORT-SECRET", repr(result))
        self.sender.assert_not_called()


if __name__ == "__main__":
    unittest.main()
