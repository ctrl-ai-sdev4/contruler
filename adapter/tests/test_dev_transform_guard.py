"""Synthetic processor and loopback tests; no Host, model, Tool or MCP RPC."""

from contextlib import contextmanager, redirect_stdout
import copy
from email.message import Message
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

import dev_transform_guard as dev


sys.path.insert(0, str(dev.ROOT / "adapter/hermes_plugin"))
transport = importlib.import_module("ctrlai_adapter.policy_transport")
requests = importlib.import_module("ctrlai_adapter.request")
IDS = ("request_id", "session_id", "call_id")


def fixture(*, revision=False, call=None, session=" session_fixture ", source="SYNTHETIC"):
    arguments = {"path": str(dev.READ_FILE_PATH)}
    if revision:
        arguments["offset"] = 1
    return requests.build_request(
        session_id=session, call_id=call or (" revised_call " if revision else " original_call "),
        tool={"origin": "built_in", "tool_name": "read_file"},
        arguments=arguments, data_source=source)


class SafeTests(unittest.TestCase):
    def setUp(self):
        self.output = io.StringIO()
        self.enterContext(redirect_stdout(self.output))
        self.execution = Mock(side_effect=AssertionError("Tool/MCP execution forbidden"))
        self.process = self.enterContext(patch(
            "subprocess.Popen", side_effect=AssertionError("external process forbidden")))
        self.enterContext(patch.dict(sys.modules, {
            "model_tools": SimpleNamespace(handle_function_call=self.execution),
            "tools.registry": SimpleNamespace(registry=SimpleNamespace(dispatch=self.execution)),
            "tools.file_tools": SimpleNamespace(_handle_read_file=self.execution),
            "tools.mcp_tool_handlers": SimpleNamespace(_call_tool_racing_stdio_death=self.execution),
        }))
        self.violations = []
        violations = self.violations

        class NoRuntimeImports(importlib.abc.MetaPathFinder):
            def find_spec(self, fullname, path=None, target=None):
                if fullname.split(".")[0] in {"hermes_cli", "cli", "run_agent", "agent", "tools"}:
                    violations.append("runtime import")
                    raise AssertionError("Hermes/runtime import forbidden")

        guard = NoRuntimeImports()
        sys.meta_path.insert(0, guard)
        self.addCleanup(sys.meta_path.remove, guard)
        connect = socket.create_connection

        def loopback_only(address, *args, **kwargs):
            if address[0] != "127.0.0.1":
                violations.append("non-loopback connection")
                raise AssertionError("non-loopback connection forbidden")
            return connect(address, *args, **kwargs)

        self.enterContext(patch("socket.create_connection", side_effect=loopback_only))

    def tearDown(self):
        self.execution.assert_not_called()
        self.process.assert_not_called()
        self.assertEqual([], self.violations)


class ProcessorTests(SafeTests):
    def setUp(self):
        super().setUp()
        self.sockets = self.enterContext(patch(
            "socket.socket", side_effect=AssertionError("processor socket forbidden")))
        self.trial = dev.TransformTrial()

    def test_import_is_inert(self):
        with patch.object(dev.receiver, "DevelopmentReceiver") as constructor:
            runpy.run_path(str(Path(dev.__file__)), run_name="transform_guard_import_only")
        constructor.assert_not_called()
        self.sockets.assert_not_called()

    def test_original_uses_real_en_six_fields_and_preserves_ids_and_arguments(self):
        for source in ("SYNTHETIC", "LIVE"):
            original = fixture(source=source)
            before = copy.deepcopy(original)
            with patch.object(dev.enforcement, "build_transform_adapter_result",
                              wraps=dev.enforcement.build_transform_adapter_result) as builder:
                result = dev.TransformTrial()(original)
            builder.assert_called_once()
            self.assertEqual(before, original)
            self.assertEqual({"tool_call", "decision_id", "evaluation_id", "decision", "directive", "transform"},
                             set(result))
            self.assertEqual({key: original[key] for key in IDS}, result["tool_call"])
            self.assertEqual(("TRANSFORM", "REQUEST_REVISION"), (result["decision"], result["directive"]))
            self.assertEqual({"operation": "TARGETS_REDUCE", "target": None, "max": 1,
                              "instruction": dev.INSTRUCTION}, result["transform"])
            self.assertIn('"offset": 1', dev.INSTRUCTION)
            self.assertIn("synthetic interface test", dev.INSTRUCTION)
            self.assertEqual(result["transform"], builder.call_args.kwargs["pd_response"]["transform"])
            for field in ("decision_id", "evaluation_id"):
                self.assertTrue(result[field].startswith("dev-transform-"))
            dev.receiver._validate_control_result(result, tuple(original[key] for key in IDS))
            self.assertEqual(result, transport._parse_policy_response(
                json.dumps(result).encode(), expected_ids=tuple(original[key] for key in IDS)))

    def test_exact_new_call_revision_uses_real_deny_builder(self):
        original, revised = fixture(), fixture(revision=True)
        self.trial(original)
        before = copy.deepcopy(revised)
        with patch.object(dev, "uuid4", side_effect=[SimpleNamespace(hex="1" * 32),
                                                    SimpleNamespace(hex="2" * 32)]), \
             patch.object(dev.enforcement, "build_adapter_result",
                          wraps=dev.enforcement.build_adapter_result) as builder:
            result = self.trial(revised)
        decision_id = "dev-transform-deny-decision-" + "1" * 32
        evaluation_id = "dev-transform-deny-evaluation-" + "2" * 32
        builder.assert_called_once_with(original_call=revised,
            pd_response={**{key: revised[key] for key in IDS}, "decision": "DENY",
                         "decision_id": decision_id, "evaluation_id": evaluation_id})
        self.assertEqual(before, revised)
        self.assertEqual({"tool_call": {key: revised[key] for key in IDS},
                          "decision_id": decision_id, "evaluation_id": evaluation_id,
                          "decision": "DENY", "directive": "BLOCK"}, result)
        self.assertEqual({"tool_call", "decision_id", "evaluation_id", "decision", "directive"}, set(result))
        for field in ("request_id", "call_id"):
            self.assertNotEqual(original[field], result["tool_call"][field])
        dev.receiver._validate_control_result(result, tuple(revised[key] for key in IDS))
        self.assertEqual(result, transport._parse_policy_response(
            json.dumps(result).encode(), expected_ids=tuple(revised[key] for key in IDS)))

    def test_legacy_and_invalid_deny_results_fail_receiver_and_transport_validation(self):
        original, revised = fixture(), fixture(revision=True)
        self.trial(original)
        result = self.trial(revised)
        ids = tuple(revised[key] for key in IDS)
        legacy = dev.enforcement.build_allow_deny_result(
            original_call=revised, pd_response={**dict(zip(IDS, ids)), "decision": "DENY"})
        cases = [legacy]
        for field in result:
            cases.append({key: value for key, value in result.items() if key != field})
        for field in ("decision_id", "evaluation_id"):
            for value in (None, True, 1, 1.5, [], {}, "", " \t\n", "\ud800"):
                cases.append({**result, field: value})
        for field in ("extra", "message", "transform"):
            cases.append({**result, field: None})
        cases.append({**result, "directive": "CONTINUE"})
        for index, invalid in enumerate(cases):
            before = copy.deepcopy(invalid)
            with self.subTest(case=index):
                with self.assertRaises(ValueError):
                    dev.receiver._validate_control_result(invalid, ids)
                with self.assertRaises(transport.PolicyResponseError) as caught:
                    transport._parse_policy_response(json.dumps(invalid).encode(), expected_ids=ids)
                self.assertEqual("response_structure", caught.exception.stage)
                self.assertTrue(caught.exception.processing_unknown)
                self.assertEqual(before, invalid)

    def test_receiver_response_bytes_preserve_transform_and_followup_deny(self):
        original, revised = fixture(), fixture(revision=True)
        for request, decision, fields in ((original, "TRANSFORM", 6), (revised, "DENY", 5)):
            with self.subTest(decision=decision):
                raw = requests.serialize_request(request)
                handler = object.__new__(dev.receiver._Handler)
                handler.command = "POST"
                handler.path = dev.receiver.PATH
                handler.headers = Message()
                handler.headers["Content-Type"] = "application/json"
                handler.headers["Content-Length"] = str(len(raw))
                handler.rfile, handler.wfile = io.BytesIO(raw), io.BytesIO()
                handler.server = SimpleNamespace(processor=self.trial, record_receipt=Mock())
                handler.send_response = Mock()
                headers = Message()
                handler.send_header = lambda name, value: headers.__setitem__(name, value)
                handler.end_headers = Mock()
                dev.receiver._Handler.do_POST(handler)
                handler.send_response.assert_called_once_with(200)
                handler.server.record_receipt.assert_called_once_with(tuple(request[key] for key in IDS))
                wire = handler.wfile.getvalue()
                result = transport._read_response(
                    SimpleNamespace(status=200, headers=headers, read=io.BytesIO(wire).read),
                    tuple(request[key] for key in IDS))
                self.assertEqual(decision, result["decision"])
                self.assertEqual(fields, len(result))
                self.assertEqual({key: request[key] for key in IDS}, result["tool_call"])
                self.assertEqual(json.loads(wire), result)
                if decision == "TRANSFORM":
                    self.assertEqual(dev.INSTRUCTION, result["transform"]["instruction"])
                else:
                    self.assertEqual("BLOCK", result["directive"])
                    self.assertEqual({"tool_call", "decision_id", "evaluation_id", "decision", "directive"},
                                     set(result))

    def test_followup_requires_original_same_session_and_both_new_ids(self):
        with self.assertRaises(ValueError):
            self.trial(fixture(revision=True))
        original = fixture()
        self.trial(original)
        for field in ("request_id", "call_id", "session_id"):
            revised = fixture(revision=True)
            revised[field] = "other-session" if field == "session_id" else original[field]
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.trial(revised)
        self.assertEqual(1, len(self.trial.records))
        self.assertEqual("DENY", self.trial(fixture(revision=True))["decision"])

    def test_repeats_never_produce_unbounded_transform_or_more_records(self):
        original, revised = fixture(), fixture(revision=True)
        self.trial(original)
        for request in (original, fixture(call="another-original"), fixture(session="another-session")):
            with self.assertRaises(ValueError):
                self.trial(request)
        self.trial(revised)
        for request in (original, revised, fixture(revision=True, call="third")):
            with self.assertRaises(ValueError):
                self.trial(request)
        self.assertEqual(["TRANSFORM", "DENY"], [record["decision"] for record in self.trial.records])

    def test_other_tools_paths_and_extra_or_wrong_arguments_fail_before_en(self):
        cases = []
        for tool in ({"origin": "built_in", "tool_name": "terminal"},
                     {"origin": "mcp", "tool_name": "read_file", "mcp_server_id": "synthetic"}):
            cases.append({**fixture(), "tool": tool})
        for arguments in ({"path": "other"}, {"path": str(dev.READ_FILE_PATH.parent / "." / "other.txt")},
                          {"path": str(dev.READ_FILE_PATH), "limit": 1},
                          {"path": str(dev.READ_FILE_PATH), "offset": 1, "extra": True},
                          {"path": str(dev.READ_FILE_PATH.parent) + "/./" + dev.READ_FILE_PATH.name}, {}):
            cases.append({**fixture(), "arguments": arguments})
        for offset in (True, 1.0, "1", None, 0, -1, 2):
            cases.append({**fixture(), "arguments": {"path": str(dev.READ_FILE_PATH), "offset": offset}})
        with patch.object(dev.enforcement, "build_transform_adapter_result") as transform, \
             patch.object(dev.enforcement, "build_adapter_result") as deny:
            for index, request in enumerate(cases):
                with self.subTest(case=index), self.assertRaises(ValueError):
                    self.trial(request)
        transform.assert_not_called()
        deny.assert_not_called()
        self.trial(fixture())
        # Check offset types after a real original (bool/float compare equal to 1).
        with patch.object(dev.enforcement, "build_adapter_result") as deny:
            for offset in (True, 1.0, "1", None, 0, -1, 2):
                request = fixture(revision=True)
                request["arguments"]["offset"] = offset
                with self.subTest(offset=repr(offset)), self.assertRaises(ValueError):
                    self.trial(request)
        deny.assert_not_called()

    def test_malformed_ids_and_requests_fail_before_en(self):
        cases = []
        for field in IDS:
            original = fixture()
            del original[field]
            cases.append(original)
            for value in (None, True, 1, "", " \t", "\ud800"):
                cases.append({**fixture(), field: value})
        cases += [None, [], {**fixture(), "extra": True}, {**fixture(), "arguments": []},
                  {**fixture(), "context": {"data_source": "UNKNOWN"}}]
        with patch.object(dev.enforcement, "build_transform_adapter_result") as builder:
            for index, original in enumerate(cases):
                with self.subTest(case=index), self.assertRaises(dev.receiver.InvalidRequest):
                    self.trial(original)
        builder.assert_not_called()
        self.assertEqual([], self.trial.records)

    def test_events_are_bounded_detached_generated_response_records(self):
        original, revised = fixture(), fixture(revision=True)
        self.trial(original)
        self.trial(revised)
        events = [json.loads(line.split("=", 1)[1]) for line in self.output.getvalue().splitlines()]
        self.assertEqual(self.trial.records, events)
        self.assertEqual(2, len(events))
        for request, record in zip((original, revised), events):
            self.assertEqual({"tool_name", "tool_call", "arguments", "decision"}, set(record))
            self.assertEqual("read_file", record["tool_name"])
            self.assertEqual({key: request[key] for key in IDS}, record["tool_call"])
            self.assertEqual(request["arguments"], record["arguments"])
        original["arguments"]["path"] = "changed"
        original["session_id"] = "changed"
        self.assertEqual(events, self.trial.records)

    def test_builder_failure_does_not_consume_trial_or_generate_deny(self):
        with patch.object(dev.enforcement, "build_transform_adapter_result",
                          side_effect=RuntimeError("synthetic builder failure")), \
             patch.object(dev.enforcement, "build_adapter_result") as deny:
            with self.assertRaises(RuntimeError):
                self.trial(fixture())
        self.assertIsNone(self.trial.original_ids)
        self.assertEqual([], self.trial.records)
        self.assertEqual("", self.output.getvalue())
        deny.assert_not_called()

    def test_separate_trials_have_fresh_synthetic_trace_ids(self):
        results = []
        for _ in range(2):
            trial = dev.TransformTrial()
            results.extend((trial(fixture()), trial(fixture(revision=True))))
        for field in ("decision_id", "evaluation_id"):
            self.assertEqual(4, len({result[field] for result in results}))


class HTTPTests(SafeTests):
    @contextmanager
    def server(self, trial=None):
        trial = dev.TransformTrial() if trial is None else trial
        with dev.receiver.running_receiver(processor=trial) as server:
            self.assertEqual("127.0.0.1", server.server_address[0])
            self.assertTrue(1 <= server.server_port <= 65535)
            yield server
        self.assertFalse(server.serving_thread.is_alive())
        self.assertEqual(-1, server.fileno())
        self.assertEqual(0, server.error_count)

    def test_real_en_receiver_transport_original_and_revision_round_trip(self):
        trial = dev.TransformTrial()
        with patch.object(dev.enforcement, "build_transform_adapter_result",
                          wraps=dev.enforcement.build_transform_adapter_result) as transform, \
             patch.object(dev.enforcement, "build_adapter_result",
                          wraps=dev.enforcement.build_adapter_result) as deny:
            with self.server(trial) as server:
                for request, decision in ((fixture(), "TRANSFORM"), (fixture(revision=True), "DENY")):
                    before = copy.deepcopy(request)
                    result = transport.send_policy_request(request, port=server.server_port)
                    self.assertEqual(decision, result["decision"])
                    expected_fields = {"tool_call", "decision_id", "evaluation_id", "decision", "directive"}
                    if decision == "TRANSFORM":
                        expected_fields.add("transform")
                        self.assertEqual(dev.INSTRUCTION, result["transform"]["instruction"])
                    else:
                        self.assertEqual("BLOCK", result["directive"])
                    self.assertEqual(expected_fields, set(result))
                    for field in ("decision_id", "evaluation_id"):
                        self.assertTrue(result[field].startswith("dev-transform-"))
                    self.assertEqual({key: request[key] for key in IDS}, result["tool_call"])
                    self.assertEqual(before, request)
                self.assertEqual(2, server.receipt_snapshot()[0])
        transform.assert_called_once()
        deny.assert_called_once()

    def test_out_of_scope_or_exhausted_trial_closes_without_normal_decision(self):
        trial = dev.TransformTrial()
        bad = [fixture(revision=True), {**fixture(), "arguments": {"path": "other"}},
               {**fixture(), "tool": {"origin": "built_in", "tool_name": "terminal"}},
               {**fixture(), "tool": {"origin": "mcp", "tool_name": "read_file", "mcp_server_id": "synthetic"}}]
        with self.server(trial) as server:
            for request in bad:
                with self.assertRaises(transport.PolicyResponseError) as caught:
                    transport.send_policy_request(request, port=server.server_port)
                self.assertEqual("response_lost", caught.exception.stage)
                self.assertTrue(caught.exception.processing_unknown)
                self.assertIsNone(caught.exception.http_status)
            self.assertEqual([], trial.records)
            original, revised = fixture(), fixture(revision=True)
            self.assertEqual("TRANSFORM", transport.send_policy_request(original, port=server.server_port)["decision"])
            self.assertEqual("DENY", transport.send_policy_request(revised, port=server.server_port)["decision"])
            for request in (original, revised):
                with self.assertRaises(transport.PolicyResponseError) as caught:
                    transport.send_policy_request(request, port=server.server_port)
                self.assertEqual("response_lost", caught.exception.stage)
        self.assertEqual(2, len(trial.records))

    def test_bad_json_ids_framing_and_http_conditions_never_reach_processor(self):
        good = json.dumps(fixture()).encode()
        bad_id = fixture()
        bad_id["call_id"] = ""
        cases = [(b"{", "POST", dev.receiver.PATH, "application/json", 400),
                 (b"\xff", "POST", dev.receiver.PATH, "application/json", 400),
                 (b'{"request_id":"a","request_id":"b"}', "POST", dev.receiver.PATH, "application/json", 400),
                 (json.dumps(bad_id).encode(), "POST", dev.receiver.PATH, "application/json", 400),
                 (b"x" * (dev.receiver._MAX_BODY_BYTES + 1), "POST", dev.receiver.PATH, "application/json", 400),
                 (good, "POST", "/wrong", "application/json", 404),
                 (good, "GET", dev.receiver.PATH, "application/json", 405),
                 (good, "POST", dev.receiver.PATH, "text/plain", 415)]
        trial = Mock(side_effect=AssertionError("processor forbidden"))
        with self.server(trial) as server:
            for payload, method, path, content_type, status in cases:
                connection = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
                try:
                    connection.request(method, path, body=payload, headers={"Content-Type": content_type})
                    response = connection.getresponse()
                    self.assertEqual(status, response.status)
                    self.assertEqual({"mock_received": False}, json.loads(response.read()))
                finally:
                    connection.close()
        trial.assert_not_called()

    def test_response_byte_limit_uses_existing_receiver_and_transport(self):
        limit = transport._MAX_RESPONSE_BYTES
        self.assertEqual(16 * 1024, limit)
        self.assertEqual(limit, dev.receiver._MAX_CONTROL_RESPONSE_BYTES)
        builder = dev.enforcement.build_transform_adapter_result
        for size in (limit, limit + 1):
            def padded(*, original_call, pd_response):
                pd = copy.deepcopy(pd_response)
                pd["transform"]["padding"] = ""
                result = builder(original_call=original_call, pd_response=pd)
                base = len(json.dumps(result, ensure_ascii=False, allow_nan=False).encode())
                remaining = size - base
                pd["transform"]["padding"] = "가" * (remaining // 3) + "x" * (remaining % 3)
                return builder(original_call=original_call, pd_response=pd)

            with patch.object(dev.enforcement, "build_transform_adapter_result", side_effect=padded):
                with self.server() as server:
                    if size == limit:
                        result = transport.send_policy_request(fixture(), port=server.server_port)
                        self.assertEqual(size, len(json.dumps(result, ensure_ascii=False).encode()))
                    else:
                        with self.assertRaises(transport.PolicyResponseError) as caught:
                            transport.send_policy_request(fixture(), port=server.server_port)
                        self.assertEqual("response_lost", caught.exception.stage)

    def test_builder_failure_closes_silently_without_a_policy_deny(self):
        trial = dev.TransformTrial()
        with patch.object(dev.enforcement, "build_transform_adapter_result",
                          side_effect=RuntimeError("SYNTHETIC_PRIVATE_ERROR")), self.assertNoLogs():
            with self.server(trial) as server:
                with self.assertRaises(transport.PolicyResponseError) as caught:
                    transport.send_policy_request(fixture(), port=server.server_port)
        self.assertEqual("response_lost", caught.exception.stage)
        self.assertEqual([], trial.records)
        self.assertEqual("", self.output.getvalue())
        self.assertNotIn("SYNTHETIC_PRIVATE_ERROR", str(caught.exception))


class LauncherTests(SafeTests):
    def test_main_prints_real_os_assigned_loopback_port_and_closes(self):
        constructor = dev.receiver.DevelopmentReceiver
        servers = []

        def create(**kwargs):
            server = constructor(**kwargs)
            server.serve_forever = Mock(side_effect=KeyboardInterrupt)
            servers.append(server)
            return server

        with patch.object(dev.receiver, "DevelopmentReceiver", side_effect=create) as factory:
            dev.main()  # Bind in this test only; serve_forever never actually runs.
        factory.assert_called_once()
        self.assertEqual("127.0.0.1", factory.call_args.kwargs["host"])
        self.assertIsInstance(factory.call_args.kwargs["processor"], dev.TransformTrial)
        server = servers[0]
        self.assertEqual("127.0.0.1", server.server_address[0])
        self.assertTrue(1 <= server.server_port <= 65535)
        server.serve_forever.assert_called_once_with(poll_interval=0.1)
        self.assertEqual(-1, server.fileno())
        self.assertEqual([
            "CONTRULER synthetic TRANSFORM -> DENY fixture; no real PD or Tool execution.",
            f"TRANSFORM_GUARD_PORT={server.server_port}",
            f"TRANSFORM_GUARD_URL=http://127.0.0.1:{server.server_port}{dev.receiver.PATH}",
        ], self.output.getvalue().splitlines())


if __name__ == "__main__":
    unittest.main()
