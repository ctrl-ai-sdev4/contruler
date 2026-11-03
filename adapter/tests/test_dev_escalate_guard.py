"""Synthetic inputs and loopback HTTP only; no Hermes, model, Tool or MCP RPC."""

from contextlib import contextmanager, redirect_stderr, redirect_stdout
import copy
from http.client import HTTPConnection
import importlib
import importlib.abc
import io
import json
from pathlib import Path
import runpy
import socket
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import dev_escalate_guard as dev


sys.path.insert(0, str(dev.ROOT / "adapter/hermes_plugin"))
transport = importlib.import_module("ctrlai_adapter.policy_transport")
requests = importlib.import_module("ctrlai_adapter.request")
IDS = ("request_id", "session_id", "call_id")


def fixture(*, call=" call_fixture ", session=" session_fixture ", source="SYNTHETIC"):
    return requests.build_request(
        session_id=session, call_id=call,
        tool={"origin": "built_in", "tool_name": "terminal"},
        arguments={"command": "pwd"}, data_source=source)


class SafeTests(unittest.TestCase):
    def setUp(self):
        self.violations = []
        self.execution = Mock(side_effect=AssertionError("Tool/MCP execution forbidden"))
        self.process = self.enterContext(patch(
            "subprocess.Popen", side_effect=AssertionError("external process forbidden")))
        self.enterContext(patch.dict(sys.modules, {
            "model_tools": SimpleNamespace(handle_function_call=self.execution),
            "tools.registry": SimpleNamespace(registry=SimpleNamespace(dispatch=self.execution)),
            "tools.terminal_tool": SimpleNamespace(_handle_terminal=self.execution),
            "tools.mcp_tool_handlers": SimpleNamespace(_call_tool_racing_stdio_death=self.execution),
        }))
        violations = self.violations

        class NoRuntimeImports(importlib.abc.MetaPathFinder):
            def find_spec(self, fullname, path=None, target=None):
                if fullname.split(".")[0] in {"hermes_cli", "cli", "run_agent", "agent", "tools"}:
                    violations.append("runtime import")
                    raise AssertionError("Hermes/runtime import forbidden")

        guard = NoRuntimeImports()
        sys.meta_path.insert(0, guard)
        self.addCleanup(sys.meta_path.remove, guard)
        real_connect = socket.create_connection

        def loopback_only(address, *args, **kwargs):
            if address[0] != "127.0.0.1":
                violations.append("non-loopback connection")
                raise AssertionError("non-loopback connection forbidden")
            return real_connect(address, *args, **kwargs)

        self.enterContext(patch("socket.create_connection", side_effect=loopback_only))

    def tearDown(self):
        self.execution.assert_not_called()
        self.process.assert_not_called()
        self.assertEqual([], self.violations)


class ProcessorTests(SafeTests):
    def setUp(self):
        super().setUp()
        self.sockets = self.enterContext(patch(
            "socket.socket", side_effect=AssertionError("processor/import socket forbidden")))

    def tearDown(self):
        self.sockets.assert_not_called()
        super().tearDown()

    def test_import_does_not_start_receiver(self):
        runpy.run_path(str(Path(dev.__file__)), run_name="dev_guard_import_only")

    def test_real_en_builder_and_parser_preserve_six_fields_and_ids(self):
        for name, arguments in dev.ALLOWED_REQUESTS:
            for source in ("SYNTHETIC", "LIVE"):
                with self.subTest(tool=name, arguments=arguments, source=source):
                    self.assert_contract(name, arguments, source)

    def assert_contract(self, name, arguments, source):
        original = fixture(source=source)
        original["tool"] = {"origin": "built_in", "tool_name": name}
        original["arguments"] = copy.deepcopy(arguments)
        before = copy.deepcopy(original)
        with patch.object(dev.enforcement, "build_escalate_adapter_result",
                          wraps=dev.enforcement.build_escalate_adapter_result) as builder:
            result = dev.process_request(original)
        builder.assert_called_once()
        self.assertEqual(before, original)
        self.assertEqual({"tool_call", "decision_id", "evaluation_id", "decision", "directive", "message"},
                         set(result))
        self.assertEqual({key: original[key] for key in IDS}, result["tool_call"])
        self.assertEqual(("ESCALATE", "REQUEST_USER_DECISION"),
                         (result["decision"], result["directive"]))
        pd = builder.call_args.kwargs["pd_response"]
        self.assertEqual(original, builder.call_args.kwargs["original_call"])
        self.assertEqual(result["message"], pd["message"])
        self.assertIs(True, result["message"]["synthetic"])
        self.assertIn("합성", result["message"]["title"])
        for field in ("decision_id", "evaluation_id"):
            self.assertTrue(result[field].strip())
            result[field].encode("utf-8")
        raw = json.dumps(result, ensure_ascii=False).encode("utf-8")
        self.assertEqual(result, transport._parse_policy_response(
            raw, expected_ids=tuple(original[key] for key in IDS)))

    def test_each_request_has_fresh_development_trace_ids(self):
        first = dev.process_request(fixture(call="first"))
        second = dev.process_request(fixture(call="second"))
        for field in ("decision_id", "evaluation_id"):
            self.assertNotEqual(first[field], second[field])

    def test_only_exact_allowlisted_builtin_requests_reach_en(self):
        variants = [({"origin": "built_in", "tool_name": "other_fixture"}, {"command": "pwd"}),
                    ({"origin": "mcp", "tool_name": "terminal", "mcp_server_id": "fixture_server"},
                     {"command": "pwd"})]
        variants += [({"origin": "built_in", "tool_name": "terminal"}, args)
                     for args in ({}, {"command": "pwd "}, {"command": "pwd\n"},
                                  {"command": "synthetic_other"}, {"command": "pwd", "extra": True},
                                  {"command": dev.TERMINAL_SMOKE_COMMAND + "; pwd"},
                                  {"command": dev.TERMINAL_SMOKE_COMMAND, "timeout": 1})]
        variants += [({"origin": "built_in", "tool_name": "read_file"}, args)
                     for args in ({}, {"path": "/synthetic/other.txt"},
                                  {"path": "adapter/tests/fixtures/ctrlai48_read_file.txt"},
                                  {"path": str(dev.READ_FILE_SMOKE_PATH), "offset": 1},
                                  {"path": str(dev.READ_FILE_SMOKE_PATH), "limit": 2},
                                  {"path": str(dev.READ_FILE_SMOKE_PATH) + "/../other.txt"})]
        variants += [({"origin": "mcp", "tool_name": "read_file", "mcp_server_id": "fixture"},
                      {"path": str(dev.READ_FILE_SMOKE_PATH)})]
        for tool, args in variants:
            original = fixture()
            original.update(tool=tool, arguments=args)
            before = copy.deepcopy(original)
            with patch.object(dev.enforcement, "build_escalate_adapter_result") as builder:
                with self.assertRaises(ValueError):
                    dev.process_request(original)
            builder.assert_not_called()
            self.assertEqual(before, original)

    def test_allowlist_has_only_three_explicit_requests_and_non_sensitive_asset(self):
        self.assertEqual((
            ("terminal", {"command": "pwd"}),
            ("terminal", {"command": "printf 'CONTRULER_CTRLAI48_TERMINAL_OK\\n'"}),
            ("read_file", {"path": str(dev.ROOT / "adapter/tests/fixtures/ctrlai48_read_file.txt")}),
        ), dev.ALLOWED_REQUESTS)
        self.assertFalse(dev.READ_FILE_SMOKE_PATH.is_symlink())
        self.assertEqual(
            "CONTRULER_CTRLAI48_READ_FILE_OK\n"
            "Synthetic, non-sensitive content for the CONTRULER ESCALATE CLI smoke test.\n",
            dev.READ_FILE_SMOKE_PATH.read_text(encoding="utf-8"))

    def test_malformed_requests_fail_before_en(self):
        for field, value in (("request_id", None), ("session_id", ""), ("call_id", 1),
                             ("context", {}), ("arguments", [])):
            original = fixture()
            original[field] = value
            with patch.object(dev.enforcement, "build_escalate_adapter_result") as builder:
                with self.assertRaises(ValueError):
                    dev.process_request(original)
            builder.assert_not_called()

    def test_unsupported_error_does_not_disclose_input(self):
        original = fixture()
        original["arguments"]["command"] = "SYNTHETIC_PRIVATE_ARGUMENT"
        stdout, stderr = io.StringIO(), io.StringIO()
        with self.assertNoLogs(), redirect_stdout(stdout), redirect_stderr(stderr), \
                self.assertRaises(ValueError) as caught:
            dev.process_request(original)
        self.assertNotIn("SYNTHETIC_PRIVATE_ARGUMENT", str(caught.exception))
        self.assertEqual("", stdout.getvalue() + stderr.getvalue())


class HTTPTests(SafeTests):
    @contextmanager
    def server(self):
        server = None
        try:
            with dev.receiver.running_receiver(host="127.0.0.1", processor=dev.process_request) as server:
                self.assertEqual("127.0.0.1", server.server_address[0])
                self.assertTrue(1 <= server.server_port <= 65535)
                yield server
        finally:
            if server is not None:
                self.assertFalse(server.serving_thread.is_alive())
                self.assertEqual(-1, server.fileno())
                self.assertIsNone(server.receipt_snapshot()[1])
                self.assertEqual(0, server.error_count)

    def test_real_guard_validation_http_and_adapter_round_trip(self):
        original = fixture()
        before = copy.deepcopy(original)
        real_builder = dev.enforcement.build_escalate_adapter_result
        with patch.object(dev.enforcement, "build_escalate_adapter_result", wraps=real_builder) as builder, \
                patch.object(dev.receiver, "_validate_control_result",
                             wraps=dev.receiver._validate_control_result) as validation:
            with self.server() as server:
                result = transport.send_policy_request(original, port=server.server_port)
                self.assertEqual((1, tuple(original[key] for key in IDS)), server.receipt_snapshot())
        builder.assert_called_once()
        expected = real_builder(**builder.call_args.kwargs)
        validation.assert_called_once_with(expected, tuple(original[key] for key in IDS))
        self.assertEqual(expected, result)
        self.assertEqual(before, original)

    def test_other_tools_and_commands_close_without_allow(self):
        with self.server() as server, patch.object(dev.enforcement, "build_escalate_adapter_result") as builder:
            for variant in ("tool", "command", "extra", "mcp"):
                original = fixture()
                if variant == "tool":
                    original["tool"]["tool_name"] = "other_fixture"
                elif variant == "command":
                    original["arguments"]["command"] = "synthetic_other"
                elif variant == "extra":
                    original["arguments"]["extra"] = "fixture"
                else:
                    original["tool"] = {"origin": "mcp", "tool_name": "terminal", "mcp_server_id": "fixture"}
                with self.assertRaises(transport.PolicyResponseError) as caught:
                    transport.send_policy_request(original, port=server.server_port)
                self.assertEqual("response_lost", caught.exception.stage)
                self.assertIsNone(caught.exception.http_status)
            builder.assert_not_called()

    def test_processor_exception_is_silent_and_not_a_normal_decision(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(dev.enforcement, "build_escalate_adapter_result",
                          side_effect=RuntimeError("SYNTHETIC_PRIVATE_PD_TEXT")), \
                self.assertNoLogs(), redirect_stdout(stdout), redirect_stderr(stderr):
            with self.server() as server:
                with self.assertRaises(transport.PolicyResponseError) as caught:
                    transport.send_policy_request(fixture(), port=server.server_port)
        self.assertEqual("response_lost", caught.exception.stage)
        self.assertNotIn("SYNTHETIC_PRIVATE_PD_TEXT", str(caught.exception))
        self.assertEqual("", stdout.getvalue() + stderr.getvalue())

    def test_invalid_json_utf8_duplicate_keys_and_oversized_request_never_reach_processor(self):
        payloads = (b"{", b"\xff", b'{"request_id":"a","request_id":"b"}',
                    b"x" * (dev.receiver._MAX_BODY_BYTES + 1))
        with self.server() as server, patch.object(dev.enforcement, "build_escalate_adapter_result") as builder:
            for payload in payloads:
                connection = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
                try:
                    connection.request("POST", dev.receiver.PATH, body=payload,
                                       headers={"Content-Type": "application/json"})
                    response = connection.getresponse()
                    self.assertEqual(400, response.status)
                    self.assertEqual({"mock_received": False}, json.loads(response.read()))
                finally:
                    connection.close()
            builder.assert_not_called()

    def test_receiver_and_adapter_keep_exact_response_byte_limit(self):
        limit = transport._MAX_RESPONSE_BYTES
        self.assertEqual(16 * 1024, limit)
        self.assertEqual(limit, dev.receiver._MAX_ESCALATE_RESPONSE_BYTES)
        real_builder = dev.enforcement.build_escalate_adapter_result
        for target in (limit, limit + 1):
            def padded_builder(*, original_call, pd_response):
                pd = copy.deepcopy(pd_response)
                pd["message"]["padding"] = ""
                result = real_builder(original_call=original_call, pd_response=pd)
                base = len(json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8"))
                pd["message"]["padding"] = "x" * (target - base)
                return real_builder(original_call=original_call, pd_response=pd)

            with patch.object(dev.enforcement, "build_escalate_adapter_result", side_effect=padded_builder):
                with self.server() as server:
                    if target == limit:
                        result = transport.send_policy_request(fixture(), port=server.server_port)
                        self.assertEqual(target, len(json.dumps(
                            result, ensure_ascii=False, allow_nan=False).encode("utf-8")))
                    else:
                        with self.assertRaises(transport.PolicyResponseError) as caught:
                            transport.send_policy_request(fixture(), port=server.server_port)
                        self.assertEqual("response_lost", caught.exception.stage)

    def test_consecutive_calls_preserve_independent_ids(self):
        with self.server() as server:
            originals = [fixture(call="call_1", session="session_1"), fixture(call="call_2", session="session_2")]
            results = [transport.send_policy_request(original, port=server.server_port) for original in originals]
        for original, result in zip(originals, results):
            self.assertEqual({key: original[key] for key in IDS}, result["tool_call"])
        for field in ("decision_id", "evaluation_id"):
            self.assertNotEqual(results[0][field], results[1][field])

    def test_resources_close_when_caller_raises(self):
        with self.assertRaisesRegex(RuntimeError, "synthetic stop"):
            with self.server():
                raise RuntimeError("synthetic stop")


class LauncherTests(SafeTests):
    def test_main_reports_only_static_notice_and_endpoint_and_closes_on_ctrl_c(self):
        with patch.object(dev.receiver, "DevelopmentReceiver") as constructor:
            server = constructor.return_value.__enter__.return_value
            server.server_port = 12345
            server.serve_forever.side_effect = KeyboardInterrupt
            output = io.StringIO()
            with redirect_stdout(output):
                dev.main()
        constructor.assert_called_once_with(host="127.0.0.1", processor=dev.process_request)
        server.serve_forever.assert_called_once_with(poll_interval=0.1)
        constructor.return_value.__exit__.assert_called_once()
        self.assertEqual([
            "CONTRULER development fixture: synthetic ESCALATE only; no real PD evaluation.",
            "ESCALATE_GUARD_PORT=12345",
            "ESCALATE_GUARD_URL=http://127.0.0.1:12345" + dev.receiver.PATH,
        ], output.getvalue().splitlines())


if __name__ == "__main__":
    unittest.main()
