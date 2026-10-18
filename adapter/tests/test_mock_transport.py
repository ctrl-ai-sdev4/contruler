"""Synthetic M-0.3 client tests against the unchanged loopback receiver."""

from contextlib import contextmanager, redirect_stdout, redirect_stderr
import copy
from http.client import HTTPConnection
import importlib
import io
import json
import logging
import os
from pathlib import Path
import socket
import sys
import threading
import traceback
import unittest
from unittest.mock import patch

from mock_guard_receiver import _Handler, mock_guard_receiver

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes_plugin"))
transport = importlib.import_module("ctrlai_adapter.mock_transport")
requests = importlib.import_module("ctrlai_adapter.request")
_REPLY = _Handler._reply


def make_request(origin="built_in", *, call="call_transport_fixture", session="session_transport_fixture"):
    tool = {"origin": "built_in", "tool_name": "terminal_fixture"}
    if origin == "mcp":
        tool = {"origin": "mcp", "tool_name": "fixture_tool_alpha",
                "mcp_server_id": "mcp_server_fixture_A"}
    return requests.build_request(session_id=session, call_id=call, tool=tool,
                                  arguments={}, data_source="SYNTHETIC")


def write_response(handler, raw, *, status=200, length=None, extra_headers=()):
    handler.close_connection = True
    try:
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(raw) if length is None else length))
        handler.send_header("Connection", "close")
        for key, value in extra_headers:
            handler.send_header(key, value)
        handler.end_headers()
        handler.wfile.write(raw)
    except OSError:
        pass


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.connections = []
        owner = self
        class TrackedConnection(HTTPConnection):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.responses = []
                owner.connections.append(self)

            def getresponse(self):
                response = super().getresponse()
                self.responses.append(response)
                return response
        connection_patch = patch.object(transport, "HTTPConnection", TrackedConnection)
        connection_patch.start()
        self.addCleanup(connection_patch.stop)
        self.addCleanup(self.check_connections_closed)

    def check_connections_closed(self):
        for connection in self.connections:
            self.assertIsNone(connection.sock)
            for response in connection.responses:
                self.assertTrue(response.isclosed())

    @contextmanager
    def receiver(self, reply=None):
        def unchanged(handler, status, body):
            _REPLY(handler, status, body)
        with patch.object(_Handler, "_reply", reply or unchanged):
            with mock_guard_receiver() as server:
                try:
                    yield server
                finally:
                    self.assertEqual(0, server.error_count)
            self.assertFalse(server.serving_thread.is_alive())
            self.assertEqual(-1, server.fileno())

    def failure(self, stage, request, server, *, unknown=True, **kwargs):
        with self.assertRaises(transport.MockTransportError) as caught:
            transport.send_mock_request(request, port=server.server_port, **kwargs)
        self.assertEqual(stage, caught.exception.stage)
        self.assertIs(unknown, caught.exception.processing_unknown)
        return caught.exception

    def test_builtin_and_mcp_round_trip(self):
        with self.receiver() as server:
            for origin in ("built_in", "mcp"):
                request = make_request(origin, call=f"call_{origin}_fixture")
                ack = transport.send_mock_request(request, port=server.server_port)
                self.assertEqual({"mock_received": True,
                                  "request_id": request["request_id"],
                                  "session_id": "session_transport_fixture",
                                  "call_id": f"call_{origin}_fixture"}, ack)
            self.assertEqual(2, server.accepted_count)

    def test_wire_structure_values_headers_and_original_input_are_preserved(self):
        observed = []
        original_post = _Handler.do_POST
        def inspect_post(handler):
            raw = handler.rfile.read(int(handler.headers["Content-Length"]))
            observed.append((handler.command, handler.path,
                             handler.headers["Content-Type"], raw))
            handler.rfile = io.BytesIO(raw)
            original_post(handler)
        request = make_request("mcp")
        request["arguments"] = {"nested": [None, True, False, 0, -2, 1.5,
                                "합성", {"empty": {}, "list": [], "text": ""}]}
        expected = copy.deepcopy(request)
        # rfile replacement is test-local and restored before handler finish.
        def inspect_safely(handler):
            old_stream = handler.rfile
            try:
                inspect_post(handler)
            finally:
                handler.rfile.close()
                handler.rfile = old_stream
        with self.receiver() as server, patch.object(_Handler, "do_POST", inspect_safely):
            ack = transport.send_mock_request(request, port=server.server_port)
            self.assertEqual(request["request_id"], ack["request_id"])
        self.assertEqual(expected, request)
        self.assertEqual(1, len(observed))
        method, path, media_type, raw = observed[0]
        self.assertEqual(("POST", "/v1/runtime/evaluations", "application/json"),
                         (method, path, media_type))
        self.assertIn("합성".encode("utf-8"), raw)
        self.assertEqual(expected, json.loads(raw.decode("utf-8")))

    def test_ids_with_surrounding_spaces_are_preserved(self):
        request = make_request(call=" call_fixture ", session=" session_fixture ")
        request["request_id"] = " request_fixture "
        with self.receiver() as server:
            ack = transport.send_mock_request(request, port=server.server_port)
        for field in ("request_id", "session_id", "call_id"):
            self.assertEqual(request[field], ack[field])

    def test_each_mismatching_ack_id_is_rejected(self):
        for field in ("request_id", "session_id", "call_id"):
            def wrong_id(handler, status, body):
                _REPLY(handler, status, {**body, field: "other_fixture"})
            with self.subTest(field=field), self.receiver(wrong_id) as server:
                error = self.failure("ack_mismatch", make_request(), server)
                self.assertEqual(field, error.field)
                self.assertEqual(1, server.accepted_count)

    def test_ack_required_fields_types_and_exact_shape(self):
        changes = []
        for field in ("mock_received", "request_id", "session_id", "call_id"):
            changes.append(lambda body, field=field: {k: v for k, v in body.items() if k != field})
        for value in (False, 1, "true", None, [], {}):
            changes.append(lambda body, value=value: {**body, "mock_received": value})
        for field in ("request_id", "session_id", "call_id"):
            for value in (None, 1, False, "", " ", [], {}, "\ud800"):
                changes.append(lambda body, field=field, value=value: {**body, field: value})
        for extra in ("decision", "evaluation_id", "unexpected"):
            changes.append(lambda body, extra=extra: {**body, extra: "fixture"})
        changes.extend((lambda body: [], lambda body: None, lambda body: "ACK"))
        for change in changes:
            def changed(handler, status, body):
                write_response(handler, json.dumps(change(body)).encode("utf-8"))
            with self.receiver(changed) as server:
                self.failure("response_structure", make_request(), server)

    def test_invalid_json_nonfinite_values_duplicate_keys_and_encoding(self):
        variants = (b"", b"{", b"not-json", b"\xff", b"{\"mock_received\":NaN}",
                    b"{\"mock_received\":Infinity}",
                    b"{\"mock_received\":true,\"mock_received\":false}")
        for raw in variants:
            def invalid(handler, status, body):
                write_response(handler, raw)
            with self.receiver(invalid) as server:
                self.failure("response_structure", make_request(), server)

    def test_http_errors_are_not_success_even_with_valid_ack_body(self):
        for code in (400, 404, 422, 500, 503):
            def error_reply(handler, status, body):
                _REPLY(handler, code, body)
            with self.receiver(error_reply) as server:
                error = self.failure("http_rejected", make_request(), server)
                self.assertEqual(code, error.http_status)

    def test_redirect_is_rejected_without_following_location(self):
        def redirect(handler, status, body):
            write_response(handler, b"", status=307,
                           extra_headers=(("Location", "http://192.0.2.1/never-connect"),))
        with self.receiver(redirect) as server:
            error = self.failure("http_rejected", make_request(), server)
            self.assertEqual(307, error.http_status)
            self.assertEqual(1, server.accepted_count)
        self.assertEqual(1, len(self.connections))

    def test_connection_failure_is_distinct_and_not_retried(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reserved:
            reserved.bind(("127.0.0.1", 0))
            # Hold the ephemeral port without listening, so no other test owns it.
            port = reserved.getsockname()[1]
            with self.assertRaises(transport.MockTransportError) as caught:
                transport.send_mock_request(make_request(), port=port)
        self.assertEqual("connect_failed", caught.exception.stage)
        self.assertFalse(caught.exception.processing_unknown)
        self.assertEqual(1, len(self.connections))

    def test_connect_timeout_is_a_pre_send_failure(self):
        with self.receiver() as server, patch.object(HTTPConnection, "connect", side_effect=TimeoutError()):
            self.failure("connect_failed", make_request(), server, unknown=False)
            self.assertEqual(0, server.accepted_count)
        self.assertEqual(1, len(self.connections))

    def test_send_failure_reports_unknown_and_no_retry(self):
        with self.receiver() as server, patch.object(HTTPConnection, "request", side_effect=OSError()):
            self.failure("send_failed", make_request(), server)
            self.assertEqual(0, server.accepted_count)
        self.assertEqual(1, len(self.connections))

    def test_disconnect_without_response_is_unknown_and_not_retried(self):
        def disconnect(handler, status, body):
            handler.close_connection = True
            handler.connection.shutdown(socket.SHUT_RDWR)
        with self.receiver(disconnect) as server:
            self.failure("response_lost", make_request(), server)
            self.assertEqual(1, server.accepted_count)
        self.assertEqual(1, len(self.connections))

    def test_timeout_before_response_is_unknown_and_not_retried(self):
        entered, release = threading.Event(), threading.Event()
        def delayed(handler, status, body):
            entered.set()
            release.wait(2)
            _REPLY(handler, status, body)
        with self.receiver(delayed) as server:
            try:
                self.failure("response_timeout", make_request(), server, timeout=0.05)
                self.assertTrue(entered.is_set())
                self.assertEqual(1, server.accepted_count)
            finally:
                release.set()
        self.assertEqual(1, len(self.connections))

    def test_timeout_while_reading_response_body(self):
        release = threading.Event()
        def delayed_body(handler, status, body):
            handler.close_connection = True
            handler.send_response(200)
            handler.send_header("Content-Length", "100")
            handler.end_headers()
            handler.wfile.flush()
            release.wait(2)
        with self.receiver(delayed_body) as server:
            try:
                self.failure("response_timeout", make_request(), server, timeout=0.05)
                self.assertEqual(1, server.accepted_count)
            finally:
                release.set()

    def test_truncated_body_is_rejected_even_if_prefix_is_a_valid_ack(self):
        def truncated(handler, status, body):
            raw = json.dumps(body).encode("utf-8")
            write_response(handler, raw, length=len(raw) + 10)
        with self.receiver(truncated) as server:
            self.failure("response_lost", make_request(), server)

    def test_malformed_http_status_is_safe_response_structure_failure(self):
        def malformed(handler, status, body):
            handler.close_connection = True
            handler.wfile.write(b"not-an-http-status\r\n\r\n")
        with self.receiver(malformed) as server:
            self.failure("response_structure", make_request(), server)

    def test_oversized_response_is_rejected_with_or_without_declared_length(self):
        for with_length in (True, False):
            def oversized(handler, status, body):
                raw = b"x" * (16 * 1024 + 1)
                if with_length:
                    write_response(handler, raw)
                else:
                    handler.close_connection = True
                    handler.send_response(200)
                    handler.send_header("Connection", "close")
                    handler.end_headers()
                    handler.wfile.write(raw)
            with self.receiver(oversized) as server:
                self.failure("response_structure", make_request(), server)

    def test_missing_and_conflicting_length_headers(self):
        # A complete close-delimited ACK is valid; ambiguous framing is not.
        def no_length(handler, status, body):
            handler.close_connection = True
            handler.send_response(200)
            handler.send_header("Connection", "close")
            handler.end_headers()
            handler.wfile.write(json.dumps(body).encode("utf-8"))
        with self.receiver(no_length) as server:
            self.assertTrue(transport.send_mock_request(make_request(), port=server.server_port)["mock_received"])
        for extra in ((("Content-Length", "2"),), (("Transfer-Encoding", "chunked"),)):
            def conflict(handler, status, body):
                write_response(handler, json.dumps(body).encode("utf-8"), extra_headers=extra)
            with self.receiver(conflict) as server:
                self.failure("response_structure", make_request(), server)

    def test_local_validation_and_serialization_fail_before_connection(self):
        bad = make_request()
        bad["session_id"] = ""
        with patch.object(transport, "HTTPConnection") as connect:
            with self.assertRaises(transport.MockTransportError) as caught:
                transport.send_mock_request(bad, port=12345)
            self.assertEqual("local_validation", caught.exception.stage)
            self.assertFalse(caught.exception.processing_unknown)
            connect.assert_not_called()
        with patch.object(transport, "serialize_request", side_effect=requests.RequestError("request", "serialization_failed")):
            with patch.object(transport, "HTTPConnection") as connect:
                with self.assertRaises(transport.MockTransportError) as caught:
                    transport.send_mock_request(make_request(), port=12345)
                self.assertEqual("serialization", caught.exception.stage)
                self.assertFalse(caught.exception.processing_unknown)
                connect.assert_not_called()

    def test_destination_and_configuration_are_checked_before_connect(self):
        for host in ("localhost", "0.0.0.0", "::1", "127.0.0.2", "192.0.2.1",
                     "127.0.0.1.example.test", "http://127.0.0.1", None):
            with patch.object(transport, "HTTPConnection") as connect:
                with self.assertRaises(transport.MockTransportError) as caught:
                    transport.send_mock_request(make_request(), host=host, port=12345)
                self.assertEqual("destination", caught.exception.stage)
                connect.assert_not_called()
        for port in (0, -1, 65536, True, "12345", None):
            with patch.object(transport, "HTTPConnection") as connect:
                with self.assertRaises(transport.MockTransportError):
                    transport.send_mock_request(make_request(), port=port)
                connect.assert_not_called()
        for timeout in (0, -1, float("inf"), float("nan"), True, "2", None):
            with patch.object(transport, "HTTPConnection") as connect:
                with self.assertRaises(transport.MockTransportError):
                    transport.send_mock_request(make_request(), port=12345, timeout=timeout)
                connect.assert_not_called()

    def test_proxy_environment_and_tool_urls_cannot_change_destination(self):
        request = make_request()
        request["arguments"] = {"url": "http://192.0.2.1/never-connect", "port": 1}
        real_connect = socket.create_connection
        with self.receiver() as server:
            with patch.dict(os.environ, {"HTTP_PROXY": "http://192.0.2.1:9", "http_proxy": "http://192.0.2.1:9",
                                         "HTTPS_PROXY": "http://192.0.2.1:9", "ALL_PROXY": "http://192.0.2.1:9", "NO_PROXY": ""}):
                with patch("socket.create_connection", wraps=real_connect) as connect:
                    ack = transport.send_mock_request(request, port=server.server_port)
                    self.assertTrue(ack["mock_received"])
                    self.assertEqual(1, connect.call_count)
                    self.assertEqual(("127.0.0.1", server.server_port), connect.call_args.args[0])

    def test_other_call_and_other_session_responses_cannot_be_reused(self):
        previous = []
        def stale(handler, status, body):
            previous.append(body)
            _REPLY(handler, status, previous[0])
        with self.receiver(stale) as server:
            first = make_request(call="call_A")
            transport.send_mock_request(first, port=server.server_port)
            for call, session in (("call_B", "session_transport_fixture"), ("call_A", "another_session")):
                error = self.failure("ack_mismatch", make_request(call=call, session=session), server)
                self.assertEqual("request_id", error.field)
            self.assertEqual(3, server.accepted_count)

    def test_ack_uses_serialized_ids_even_if_caller_changes_after_send(self):
        request = make_request()
        old_call = request["call_id"]
        def mutate_caller(handler, status, body):
            request["call_id"] = "changed_after_serialization"
            _REPLY(handler, status, body)
        with self.receiver(mutate_caller) as server:
            ack = transport.send_mock_request(request, port=server.server_port)
        self.assertEqual(old_call, ack["call_id"])

    def test_errors_tracebacks_and_logs_do_not_expose_synthetic_values(self):
        secret = "SYNTHETIC-TRANSPORT-DO-NOT-LOG-41"
        output = io.StringIO()
        handler = logging.StreamHandler(output)
        root = logging.getLogger()
        root.addHandler(handler)
        def capture(operation):
            try:
                operation()
            except transport.MockTransportError as error:
                output.write(str(error))
                output.write(repr(error))
                output.write("".join(traceback.format_exception(error)))
            else:
                self.fail("expected a safe transport failure")
        try:
            with redirect_stdout(output), redirect_stderr(output):
                request = make_request()
                request["arguments"] = {"token": secret}
                with self.receiver() as server:
                    transport.send_mock_request(request, port=server.server_port)
                    request["arguments"]["unsupported"] = object()
                    capture(lambda: transport.send_mock_request(request, port=server.server_port))
                with self.receiver() as server, patch.object(HTTPConnection, "connect", side_effect=OSError(secret)):
                    capture(lambda: transport.send_mock_request(make_request(), port=server.server_port))
                def bad_ack(handler, status, body):
                    _REPLY(handler, 200, {**body, "call_id": secret})
                with self.receiver(bad_ack) as server:
                    capture(lambda: transport.send_mock_request(make_request(), port=server.server_port))
                def bad_status(handler, status, body):
                    handler.close_connection = True
                    handler.wfile.write(secret.encode("ascii") + b"\r\n\r\n")
                with self.receiver(bad_status) as server:
                    capture(lambda: transport.send_mock_request(make_request(), port=server.server_port))
        finally:
            root.removeHandler(handler)
        self.assertNotIn(secret, output.getvalue())


class ImportTests(unittest.TestCase):
    def test_import_does_not_open_a_socket(self):
        with patch("socket.socket", side_effect=AssertionError("network on import")):
            importlib.reload(transport)


if __name__ == "__main__":
    unittest.main()
