"""Synthetic HTTP tests; optional real EN calls, no EV/PD policy or Hermes execution."""

from contextlib import redirect_stderr, redirect_stdout
import copy
from http.client import HTTPConnection, RemoteDisconnected
import importlib.util
import io
import json
import logging
from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import Mock, patch

import receiver

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter/hermes_plugin"))
from ctrlai_adapter.request import build_request
from ctrlai_adapter.mock_transport import send_mock_request


# Load the unique EN module by file, avoiding EV's enforcement package and
# additional sys.path changes. The implementation itself is not replaced.
_EN_SPEC = importlib.util.spec_from_file_location(
    "ctrlai_enforcement", Path(__file__).resolve().parents[1] / "enforcement/ctrlai_enforcement.py")
enforcement = importlib.util.module_from_spec(_EN_SPEC)
_EN_SPEC.loader.exec_module(enforcement)


def fixture():
    return {
        "request_id": "request_fixture",
        "session_id": "session_fixture",
        "call_id": "call_fixture",
        "tool": {"origin": "built_in", "tool_name": "builtin_fixture"},
        "arguments": {},
        "context": {"data_source": "SYNTHETIC"},
    }


def encode(body):
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


def exchange(server, raw, *, method="POST", path=receiver.PATH, headers=None):
    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
    try:
        connection.request(method, path, body=raw,
                           headers=headers if headers is not None else
                           {"Content-Type": "application/json"})
        response = connection.getresponse()
        try:
            return response.status, response.read()
        finally:
            response.close()
    finally:
        connection.close()


class ValidationTests(unittest.TestCase):
    def test_builtin_mcp_and_sources_preserve_values(self):
        for origin in ("built_in", "mcp"):
            for source in ("SYNTHETIC", "LIVE"):
                body = fixture()
                if origin == "mcp":
                    body["tool"] = {"origin": "mcp", "tool_name": "original_fixture",
                                    "mcp_server_id": "server_fixture"}
                body["context"]["data_source"] = source
                body["arguments"] = {"nested": [None, True, 0, 1.5, {"text": "합성"}]}
                before = copy.deepcopy(body)
                self.assertEqual(before, receiver.decode_request(encode(body)))
                self.assertEqual(before, body)
        receiver.validate_request(fixture())  # Empty arguments are valid.

    def test_missing_extra_fields_and_bad_ids_are_rejected(self):
        for field in fixture():
            body = fixture()
            del body[field]
            with self.subTest(missing=field), self.assertRaises(receiver.InvalidRequest):
                receiver.validate_request(body)
        for field in ("request_id", "session_id", "call_id"):
            for value in (None, "", " \t", 1, False, [], {}):
                body = fixture()
                body[field] = value
                with self.subTest(field=field), self.assertRaises(receiver.InvalidRequest):
                    receiver.validate_request(body)
        for value in (None, [], 1, True):
            with self.assertRaises(receiver.InvalidRequest):
                receiver.validate_request(value)
        for field in ("tool", "arguments", "context"):
            body = fixture()
            body[field] = []
            with self.assertRaises(receiver.InvalidRequest):
                receiver.validate_request(body)
        for field in (None, "tool", "context"):
            body = fixture()
            (body if field is None else body[field])["extra_fixture"] = True
            with self.assertRaises(receiver.InvalidRequest):
                receiver.validate_request(body)

    def test_invalid_tool_identity_and_context_are_rejected(self):
        tools = (
            {}, {"origin": "unknown", "tool_name": "fixture"},
            {"origin": "built_in", "tool_name": " "},
            {"origin": "built_in", "tool_name": 1},
            {"origin": "built_in", "tool_name": "fixture", "mcp_server_id": "server"},
            {"origin": "mcp", "tool_name": "fixture"},
            {"origin": "mcp", "tool_name": "fixture", "mcp_server_id": ""},
            {"origin": "mcp", "tool_name": "fixture", "mcp_server_id": 1},
        )
        for tool in tools:
            body = fixture()
            body["tool"] = tool
            with self.assertRaises(receiver.InvalidRequest):
                receiver.validate_request(body)
        for context in ({}, {"data_source": "OBSERVED"}, {"data_source": True}):
            body = fixture()
            body["context"] = context
            with self.assertRaises(receiver.InvalidRequest):
                receiver.validate_request(body)

    def test_malformed_utf8_duplicate_keys_and_nonfinite_json_are_rejected(self):
        valid = encode(fixture())
        bad = (
            b"", b"{", b"null", b"[]", b"\xff", valid + b" trailing",
            valid.replace(b'"request_fixture"', b'"a","request_id":"b"'),
            valid.replace(b'"arguments": {}', b'"arguments": {"x":1,"x":2}'),
            valid.replace(b'"arguments": {}', b'"arguments": {"x":"\\ud800"}'),
        )
        for raw in bad:
            with self.assertRaises(receiver.InvalidRequest):
                receiver.decode_request(raw)
        for number in (b"NaN", b"Infinity", b"-Infinity", b"1e999"):
            raw = valid.replace(b'"arguments": {}', b'"arguments": {"x":' + number + b"}")
            with self.assertRaises(receiver.InvalidRequest):
                receiver.decode_request(raw)

    def test_nonjson_argument_values_are_rejected_without_leaking(self):
        secret = "SYNTHETIC_SECRET_DO_NOT_LOG"
        cycle = {}
        cycle["self"] = cycle
        for arguments in ({1: secret}, {"x": (secret,)}, {"x": float("nan")},
                          {"x": float("inf")}, cycle):
            body = fixture()
            body["arguments"] = arguments
            with self.assertRaises(receiver.InvalidRequest) as caught:
                receiver.validate_request(body)
            self.assertNotIn(secret, str(caught.exception))


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.context = receiver.running_receiver()
        self.server = self.context.__enter__()
        self.addCleanup(self.stop)

    def stop(self):
        self.context.__exit__(None, None, None)
        self.assertFalse(self.server.serving_thread.is_alive())
        self.assertEqual(-1, self.server.fileno())
        self.assertIsNone(self.server.receipt_snapshot()[1])
        self.assertEqual(0, self.server.error_count)

    def test_adapter_round_trip_matches_request_ack_and_receiver_ids(self):
        request = build_request(
            session_id=" session_fixture ", call_id=" 호출_fixture ",
            tool={"origin": "built_in", "tool_name": "builtin_fixture"},
            arguments={"nested": [None, True, {"text": "합성"}]},
            data_source="SYNTHETIC",
        )
        before = copy.deepcopy(request)
        ack = send_mock_request(request, port=self.server.server_port)
        ids = tuple(request[key] for key in ("request_id", "session_id", "call_id"))
        self.assertEqual({"mock_received": True, **dict(zip(
            ("request_id", "session_id", "call_id"), ids))}, ack)
        self.assertEqual((1, ids), self.server.receipt_snapshot())
        self.assertEqual(before, request)
        self.assertFalse(hasattr(self.server, "payloads"))
        self.assertFalse(hasattr(self.server, "requests"))

    def test_invalid_http_payload_is_not_acked_and_is_not_logged(self):
        secret = "SYNTHETIC_SECRET_DO_NOT_LOG"
        body = fixture()
        body["arguments"] = {"token_fixture": secret}
        body["unexpected_fixture"] = secret
        output = io.StringIO()
        log_stream = io.StringIO()
        handler = logging.StreamHandler(log_stream)
        logger = logging.getLogger()
        logger.addHandler(handler)
        try:
            with redirect_stdout(output), redirect_stderr(output):
                status, raw = exchange(self.server, encode(body))
        finally:
            logger.removeHandler(handler)
        self.assertEqual(400, status)
        self.assertEqual({"mock_received": False}, json.loads(raw))
        self.assertEqual((0, None), self.server.receipt_snapshot())
        self.assertEqual("", output.getvalue())
        self.assertNotIn(secret, log_stream.getvalue())
        self.assertNotIn(secret, raw.decode("utf-8"))

    def test_http_path_method_media_and_framing_are_rejected(self):
        cases = (
            ({"method": "GET"}, 405),
            ({"path": "/not-the-endpoint"}, 404),
            ({"headers": {"Content-Type": "text/plain"}}, 415),
            ({"headers": {"Content-Type": "application/json; charset=latin-1"}}, 415),
            ({"headers": {"Content-Type": "application/json",
                          "Transfer-Encoding": "chunked"}}, 400),
            ({"headers": {"Content-Type": "application/json",
                          "Content-Length": str(receiver._MAX_BODY_BYTES + 1)}}, 400),
        )
        for options, expected in cases:
            status, raw = exchange(self.server, b"{}", **options)
            self.assertEqual(expected, status)
            self.assertEqual({"mock_received": False}, json.loads(raw))
        self.assertEqual((0, None), self.server.receipt_snapshot())

    def test_malformed_json_is_rejected_over_http(self):
        for raw in (b"{", b"\xff", b'{"request_id":"a","request_id":"b"}'):
            status, body = exchange(self.server, raw)
            self.assertEqual(400, status)
            self.assertEqual({"mock_received": False}, json.loads(body))
        self.assertEqual((0, None), self.server.receipt_snapshot())


class EnforcementHTTPTests(unittest.TestCase):
    def assert_no_control_reply(self, processor, body):
        output, log_stream = io.StringIO(), io.StringIO()
        handler = logging.StreamHandler(log_stream)
        logger = logging.getLogger()
        logger.addHandler(handler)
        try:
            with redirect_stdout(output), redirect_stderr(output):
                with receiver.running_receiver(processor=processor) as server:
                    with self.assertRaises(RemoteDisconnected):
                        exchange(server, encode(body))
                    ids = tuple(body[name] for name in receiver._IDS)
                    self.assertEqual((1, ids), server.receipt_snapshot())
                self.assertEqual(0, server.error_count)
                self.assertFalse(server.serving_thread.is_alive())
        finally:
            logger.removeHandler(handler)
        self.assertEqual("", output.getvalue())
        self.assertEqual("", log_stream.getvalue())

    def test_allow_and_deny_return_actual_en_result_with_original_ids(self):
        for decision, directive in (("ALLOW", "CONTINUE"), ("DENY", "BLOCK")):
            with self.subTest(decision=decision):
                body = build_request(
                    session_id=" session_fixture ", call_id=" 호출_fixture ",
                    tool=fixture()["tool"], arguments=fixture()["arguments"],
                    data_source="SYNTHETIC")
                body["request_id"] = " request_fixture_" + decision + " "
                before = copy.deepcopy(body)
                pd_response = {"request_id": body["request_id"], "decision": decision}
                produced = []

                def processor(original):
                    result = enforcement.build_allow_deny_result(
                        original_call=original, pd_response=pd_response)
                    produced.append(copy.deepcopy(result))
                    return result

                with patch.object(enforcement, "build_allow_deny_result",
                                  wraps=enforcement.build_allow_deny_result) as actual_en:
                    with receiver.running_receiver(processor=processor) as server:
                        status, raw = exchange(server, encode(body))
                        self.assertEqual(200, status)
                        result = json.loads(raw)
                        self.assertEqual(produced[0], result)
                        self.assertEqual({"tool_call", "decision", "directive"}, set(result))
                        self.assertEqual((decision, directive),
                                         (result["decision"], result["directive"]))
                        self.assertEqual({name: body[name] for name in receiver._IDS}, result["tool_call"])
                    actual_en.assert_called_once_with(original_call=before, pd_response=pd_response)
                self.assertEqual(before, body)
                self.assertEqual(0, server.error_count)

    def test_consecutive_calls_keep_separate_ids_and_decisions(self):
        decisions = iter(("ALLOW", "DENY"))

        def processor(original):
            return enforcement.build_allow_deny_result(
                original_call=original,
                pd_response={"request_id": original["request_id"], "decision": next(decisions)})

        with receiver.running_receiver(processor=processor) as server:
            for index, decision in enumerate(("ALLOW", "DENY")):
                body = fixture()
                for name in receiver._IDS:
                    body[name] += str(index)
                status, raw = exchange(server, encode(body))
                self.assertEqual(200, status)
                result = json.loads(raw)
                self.assertEqual(decision, result["decision"])
                self.assertEqual({name: body[name] for name in receiver._IDS}, result["tool_call"])

    def test_en_failures_close_without_ack_control_result_or_traceback(self):
        body = fixture()
        cases = (
            ({"request_id": body["request_id"], "decision": None,
              "error": {"code": "SYNTHETIC_PD_FAILURE"}}, enforcement.PDDecisionError),
            ({"request_id": "different_fixture", "decision": "ALLOW"}, enforcement.DecisionLinkError),
            ({"request_id": body["request_id"], "decision": "ESCALATE"},
             enforcement.UnsupportedEnforcementDecision),
        )
        for pd_response, expected_error in cases:
            with self.subTest(error=expected_error.__name__):
                raised = []

                def processor(original):
                    try:
                        return enforcement.build_allow_deny_result(
                            original_call=original, pd_response=pd_response)
                    except Exception as error:
                        raised.append(type(error))
                        raise

                self.assert_no_control_reply(processor, body)
                self.assertEqual([expected_error], raised)

    def test_unexpected_processor_error_has_no_reply_or_output(self):
        def processor(original):
            raise RuntimeError("SYNTHETIC_EXCEPTION_MUST_NOT_ESCAPE")

        self.assert_no_control_reply(processor, fixture())

    def test_invalid_processor_results_never_become_normal_responses(self):
        changes = (
            lambda result: None,
            lambda result: {"mock_received": True, **result["tool_call"]},
            lambda result: {**result, "directive": "BLOCK"},
            lambda result: {**result, "failure": {}},
            lambda result: {**result, "tool_call": {**result["tool_call"], "call_id": "other_fixture"}},
        )
        for index, change in enumerate(changes):
            with self.subTest(case=index):
                def processor(original):
                    result = enforcement.build_allow_deny_result(
                        original_call=original,
                        pd_response={"request_id": original["request_id"], "decision": "ALLOW"})
                    return change(result)

                self.assert_no_control_reply(processor, fixture())

    def test_invalid_request_is_rejected_before_processor(self):
        processor = Mock(side_effect=AssertionError("processor must not run"))
        with receiver.running_receiver(processor=processor) as server:
            for change in ({"decision": "ALLOW"}, {"call_id": " "}):
                status, raw = exchange(server, encode({**fixture(), **change}))
                self.assertEqual(400, status)
                self.assertEqual({"mock_received": False}, json.loads(raw))
            self.assertEqual((0, None), server.receipt_snapshot())
        processor.assert_not_called()

    def test_noncallable_processor_rejected_before_socket_creation(self):
        with patch.object(socket, "socket", side_effect=AssertionError("socket opened")):
            with self.assertRaises(ValueError):
                receiver.DevelopmentReceiver(processor=True)


class BindingTests(unittest.TestCase):
    def test_external_hosts_are_rejected_before_socket_creation(self):
        for host in ("0.0.0.0", "localhost", "::1", "192.0.2.1", "", None):
            with patch.object(socket, "socket", side_effect=AssertionError("socket opened")):
                with self.assertRaises(ValueError):
                    receiver.DevelopmentReceiver(host=host)


if __name__ == "__main__":
    unittest.main()
