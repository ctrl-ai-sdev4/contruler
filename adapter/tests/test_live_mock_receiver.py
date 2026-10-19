"""Synthetic LIVE-labelled fixtures over loopback; no real Hermes/T19 evidence."""

from contextlib import redirect_stderr, redirect_stdout
import copy
from http.client import HTTPConnection
import importlib
import io
import json
import logging
from pathlib import Path
import socket
import sys
import threading
import unittest
from unittest.mock import patch

import live_mock_receiver as live
import mock_guard_receiver as synthetic


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes_plugin"))
transport = importlib.import_module("ctrlai_adapter.mock_transport")
requests = importlib.import_module("ctrlai_adapter.request")


def fixture():
    return {"request_id": "req_live_fixture", "session_id": "session_live_fixture",
            "call_id": "call_live_fixture", "tool": {"origin": "built_in", "tool_name": "terminal"},
            "arguments": {"command": "pwd"}, "context": {"data_source": "LIVE"}}


def exchange(server, raw, *, method="POST", path=live.PATH, headers=None):
    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
    try:
        connection.request(method, path, body=raw, headers=headers if headers is not None
                           else {"Content-Type": "application/json"})
        response = connection.getresponse()
        try:
            return response.status, response.read(), response.getheader("Content-Type")
        finally:
            response.close()
    finally:
        connection.close()
        if connection.sock is not None:
            raise AssertionError("test connection did not close")


def send(server, body, **kwargs):
    return exchange(server, json.dumps(body, ensure_ascii=True).encode("utf-8"), **kwargs)


def raw_exchange(server, headers, body=b"{}", *, shutdown=True):
    with socket.create_connection(("127.0.0.1", server.server_port), timeout=3) as client:
        client.sendall(b"POST " + live.PATH.encode("ascii") + b" HTTP/1.0\r\n"
                       b"Content-Type: application/json\r\n" + headers + b"\r\n" + body)
        if shutdown:
            client.shutdown(socket.SHUT_WR)
        response = bytearray()
        while chunk := client.recv(4096):
            response.extend(chunk)
    return bytes(response)


class LiveReceiverTests(unittest.TestCase):
    def setUp(self):
        context = live.live_mock_receiver()
        self.server = context.__enter__()
        self.addCleanup(self.stop, context)

    def stop(self, context):
        context.__exit__(None, None, None)
        self.assertFalse(self.server.serving_thread.is_alive())
        self.assertEqual(-1, self.server.fileno())
        self.assertEqual(0, self.server.error_count)
        self.assertIsNone(self.server.receipt_snapshot()[1])

    def assert_rejected(self, body):
        before = self.server.receipt_snapshot()
        status, raw, _ = send(self.server, body)
        self.assertEqual(400, status)
        self.assertEqual({"mock_received": False}, json.loads(raw))
        self.assertEqual(before, self.server.receipt_snapshot())

    def test_exact_request_has_only_contract_ack(self):
        body = fixture()
        before = copy.deepcopy(body)
        status, raw, content_type = send(self.server, body)
        self.assertEqual(200, status)
        self.assertEqual("application/json; charset=utf-8", content_type)
        self.assertEqual({"mock_received": True, "request_id": "req_live_fixture",
                          "session_id": "session_live_fixture", "call_id": "call_live_fixture"}, json.loads(raw))
        self.assertEqual(before, body)
        self.assertEqual((1, (body["request_id"], body["session_id"], body["call_id"])),
                         self.server.receipt_snapshot())

    def test_ids_are_preserved_including_unicode_and_surrounding_spaces(self):
        body = fixture()
        body.update(request_id=" 요청_fixture ", session_id=" session_fixture ", call_id=" call_fixture ")
        status, raw, _ = exchange(self.server, json.dumps(body, ensure_ascii=False).encode("utf-8"))
        self.assertEqual(200, status)
        for name in ("request_id", "session_id", "call_id"):
            self.assertEqual(body[name], json.loads(raw)[name])

    def test_different_calls_and_sessions_have_distinct_receipts(self):
        for index, (session, call) in enumerate((("s1", "c1"), ("s1", "c2"), ("s2", "c1")), 1):
            body = fixture()
            body.update(request_id=f"req_{index}", session_id=session, call_id=call)
            status, raw, _ = send(self.server, body)
            self.assertEqual(200, status)
            self.assertEqual((index, (f"req_{index}", session, call)), self.server.receipt_snapshot())
            self.assertEqual(call, json.loads(raw)["call_id"])
            self.assertEqual(session, json.loads(raw)["session_id"])

    def test_wrong_tool_name_origin_and_mcp_are_rejected(self):
        for field, values in (("tool_name", ("terminal_fixture", "Terminal", "mcp__server__terminal", None, 1)),
                              ("origin", ("mcp", "unknown", None, True))):
            for value in values:
                body = fixture()
                body["tool"][field] = value
                self.assert_rejected(body)
        body = fixture()
        body["tool"]["mcp_server_id"] = "synthetic_server"
        self.assert_rejected(body)

    def test_only_exact_pwd_arguments_are_accepted(self):
        for args in ({}, None, [], "pwd", {"command": "pwd "}, {"command": "pwd\n"},
                     {"command": "synthetic_other"}, {"command": 1}, {"command": True},
                     {"command": "pwd", "workdir": "/synthetic"}):
            body = fixture()
            body["arguments"] = args
            self.assert_rejected(body)

    def test_only_live_context_is_accepted(self):
        for context in ({}, None, [], {"data_source": "SYNTHETIC"}, {"data_source": "OBSERVED"},
                        {"data_source": True}, {"data_source": "LIVE", "extra": "synthetic"}):
            body = fixture()
            body["context"] = context
            self.assert_rejected(body)

    def test_missing_root_fields_and_nonobjects_are_rejected(self):
        for field in fixture():
            body = fixture()
            del body[field]
            self.assert_rejected(body)
        for body in (None, [], "{}", True, 1):
            self.assert_rejected(body)

    def test_missing_nested_and_extra_fields_are_rejected(self):
        for area in ("tool", "arguments", "context"):
            for field in fixture()[area]:
                body = fixture()
                del body[area][field]
                self.assert_rejected(body)
        for area in (None, "tool", "arguments", "context"):
            body = fixture()
            (body if area is None else body[area])["extra"] = "synthetic_extra"
            self.assert_rejected(body)

    def test_invalid_ids_and_object_types_are_rejected(self):
        for name in ("request_id", "session_id", "call_id"):
            for value in (None, "", " ", "\t\n", 1, False, [], {}, "\ud800"):
                body = fixture()
                body[name] = value
                self.assert_rejected(body)
        for name in ("tool", "arguments", "context"):
            for value in (False, 1, "{}", []):
                body = fixture()
                body[name] = value
                self.assert_rejected(body)

    def test_bad_json_and_utf8_are_rejected(self):
        valid = json.dumps(fixture()).encode("utf-8")
        for raw in (b"", b"{", b"not JSON", b"\xff", valid + b" trailing",
                    valid.replace(b'"pwd"', b'"\xff"')):
            status, response, _ = exchange(self.server, raw)
            self.assertEqual(400, status)
            self.assertEqual({"mock_received": False}, json.loads(response))
        self.assertEqual(0, self.server.accepted_count)

    def test_duplicate_json_keys_at_each_level_are_rejected(self):
        raw = json.dumps(fixture()).encode("utf-8")
        for before, after in ((b'"request_id": "req_live_fixture"', b'"request_id":"a","request_id":"b"'),
                              (b'"origin": "built_in"', b'"origin":"built_in","origin":"built_in"'),
                              (b'"command": "pwd"', b'"command":"pwd","command":"pwd"'),
                              (b'"data_source": "LIVE"', b'"data_source":"LIVE","data_source":"LIVE"')):
            status, response, _ = exchange(self.server, raw.replace(before, after))
            self.assertEqual(400, status)
            self.assertEqual({"mock_received": False}, json.loads(response))

    def test_nonfinite_numbers_are_rejected(self):
        raw = json.dumps(fixture()).encode("utf-8")
        for number in (b"NaN", b"Infinity", b"-Infinity", b"1e9999"):
            status, response, _ = exchange(self.server, raw.replace(b'"pwd"', number))
            self.assertEqual(400, status)
            self.assertEqual({"mock_received": False}, json.loads(response))

    def test_content_type_and_charset_are_checked(self):
        for headers in ({}, {"Content-Type": "text/plain"},
                        {"Content-Type": "application/json; charset=iso-8859-1"}):
            status, raw, _ = send(self.server, fixture(), headers=headers)
            self.assertEqual(415, status)
            self.assertEqual({"mock_received": False}, json.loads(raw))
        self.assertEqual(200, send(self.server, fixture(), headers={
            "Content-Type": "application/json; charset=UTF-8"})[0])

    def test_wrong_paths_and_methods_never_acknowledge(self):
        for path in ("/", live.PATH + "/", live.PATH + "?q=synthetic", "/v1/decisions/evaluate"):
            self.assertEqual(404, send(self.server, fixture(), path=path)[0])
        for method in ("GET", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD", "TRACE", "CONNECT", "UNSUPPORTED"):
            status, raw, _ = send(self.server, fixture(), method=method)
            self.assertEqual(501 if method == "UNSUPPORTED" else 405, status)
            self.assertEqual(b"" if method == "HEAD" else b'{"mock_received": false}', raw)
        self.assertEqual(0, self.server.accepted_count)

    def test_bad_http_framing_and_duplicate_content_type_are_rejected(self):
        for headers in (b"", b"Content-Length: -1\r\n", b"Content-Length: invalid\r\n",
                        b"Content-Length: 2\r\nContent-Length: 2\r\n",
                        b"Content-Length: 2\r\nTransfer-Encoding: chunked\r\n",
                        b"Transfer-Encoding: chunked\r\n"):
            response = raw_exchange(self.server, headers)
            self.assertTrue(response.startswith(b"HTTP/1.0 400 "))
            self.assertEqual({"mock_received": False}, json.loads(response.split(b"\r\n\r\n", 1)[1]))
        response = raw_exchange(self.server, b"Content-Type: application/json\r\nContent-Length: 2\r\n")
        self.assertTrue(response.startswith(b"HTTP/1.0 415 "))
        self.assertEqual(0, self.server.accepted_count)

    def test_request_size_limit_and_truncation_are_rejected(self):
        self.assertEqual(400, exchange(self.server, b"x" * (64 * 1024 + 1))[0])
        raw = json.dumps(fixture()).encode("utf-8")
        response = raw_exchange(self.server, f"Content-Length: {len(raw) + 1}\r\n".encode("ascii"), raw)
        self.assertTrue(response.startswith(b"HTTP/1.0 400 "))
        self.assertEqual(0, self.server.accepted_count)

    def test_incomplete_body_times_out_without_receipt(self):
        with patch.object(live, "_SOCKET_TIMEOUT", 0.1):
            response = raw_exchange(self.server, b"Content-Length: 1\r\n", b"", shutdown=False)
        self.assertTrue(response.startswith(b"HTTP/1.0 400 "))
        self.assertEqual(0, self.server.accepted_count)

    def test_sensitive_body_headers_paths_and_errors_are_not_logged(self):
        secret = "SYNTHETIC-LIVE-RECEIVER-DO-NOT-LOG"
        output = io.StringIO()
        handler = logging.StreamHandler(output)
        root = logging.getLogger()
        root.addHandler(handler)
        responses = []
        try:
            with redirect_stdout(output), redirect_stderr(output):
                body = fixture()
                body["arguments"] = {"command": secret}
                responses.append(send(self.server, body, headers={"Content-Type": "application/json", "Authorization": secret})[1])
                responses.append(exchange(self.server, secret.encode("utf-8"))[1])
                responses.append(send(self.server, fixture(), path="/" + secret)[1])
                responses.append(send(self.server, fixture(), method=secret)[1])
        finally:
            root.removeHandler(handler)
        self.assertEqual("", output.getvalue())
        self.assertNotIn(secret.encode("utf-8"), b"".join(responses))
        self.assertEqual((0, None), self.server.receipt_snapshot())

    def test_only_last_ids_and_count_are_retained(self):
        for index in range(2):
            body = fixture()
            body["request_id"] = f"req_{index}"
            self.assertEqual(200, send(self.server, body)[0])
        self.assertEqual((2, ("req_1", "session_live_fixture", "call_live_fixture")), self.server.receipt_snapshot())
        for name in ("requests", "payloads", "arguments", "history"):
            self.assertFalse(hasattr(self.server, name))
        self.assert_rejected({**fixture(), "extra": "synthetic"})

    def test_existing_mock_transport_real_http_round_trip(self):
        request = requests.build_request(session_id="transport_session", call_id="transport_call",
            tool={"origin": "built_in", "tool_name": "terminal"}, arguments={"command": "pwd"}, data_source="LIVE")
        expected = {"mock_received": True, **{name: request[name] for name in ("request_id", "session_id", "call_id")}}
        self.assertEqual(expected, transport.send_mock_request(request, port=self.server.server_port))
        self.assertEqual((1, (request["request_id"], "transport_session", "transport_call")), self.server.receipt_snapshot())

    def test_synthetic_receiver_rules_remain_separate(self):
        self.assertEqual(frozenset({("built_in", "terminal_fixture", None),
            ("mcp", "fixture_tool_alpha", "mcp_server_fixture_A")}), synthetic._ALLOWED_TOOLS)
        old = fixture()
        old["tool"]["tool_name"] = "terminal_fixture"
        old["arguments"] = {}
        old["context"]["data_source"] = "SYNTHETIC"
        self.assert_rejected(old)
        with synthetic.mock_guard_receiver() as server:
            self.assertEqual(200, send(server, old)[0])
            self.assertEqual(400, send(server, fixture())[0])
            self.assertEqual(1, server.accepted_count)


class LiveReceiverLifecycleTests(unittest.TestCase):
    def test_numeric_loopback_ephemeral_bind_without_dns(self):
        with patch("socket.getfqdn", side_effect=AssertionError("DNS forbidden")):
            with live.live_mock_receiver() as server:
                self.assertEqual("127.0.0.1", server.server_address[0])
                self.assertGreater(server.server_port, 0)
                self.assertEqual(server.socket.getsockname(), server.server_address)
                self.assertFalse(server.serving_thread.daemon)
        self.assertEqual(-1, server.fileno())
        self.assertFalse(server.serving_thread.is_alive())

    def test_bad_host_or_fixed_port_rejected_before_socket_creation(self):
        for host in ("0.0.0.0", "localhost", "::1", "127.0.0.2", "192.0.2.1", None):
            with patch("live_mock_receiver._LiveHTTPServer") as create:
                with self.assertRaises(ValueError):
                    with live.live_mock_receiver(host=host):
                        self.fail("invalid host accepted")
                create.assert_not_called()
        for port in (1, 8080, -1, False, "0", None):
            with patch("live_mock_receiver._LiveHTTPServer") as create:
                with self.assertRaises(ValueError):
                    with live.live_mock_receiver(port=port):
                        self.fail("fixed/invalid port accepted")
                create.assert_not_called()

    def test_internal_server_rejects_bad_bind_before_socket_creation(self):
        with patch("socket.socket", side_effect=AssertionError("socket must not be created")):
            for address in (("0.0.0.0", 0), ("127.0.0.1", 8080), ("127.0.0.1", False), None):
                with self.assertRaises(ValueError):
                    live._LiveHTTPServer(address, live._LiveHandler)

    def test_cleanup_on_body_exception_closes_socket_and_clears_ids(self):
        with self.assertRaisesRegex(RuntimeError, "synthetic body failure"):
            with live.live_mock_receiver() as server:
                self.assertEqual(200, send(server, fixture())[0])
                raise RuntimeError("synthetic body failure")
        self.assertEqual(-1, server.fileno())
        self.assertFalse(server.serving_thread.is_alive())
        self.assertEqual((1, None), server.receipt_snapshot())

    def test_thread_start_failure_closes_server(self):
        created = []
        actual = live._LiveHTTPServer
        def create(*args, **kwargs):
            server = actual(*args, **kwargs)
            created.append(server)
            return server
        with patch.object(live, "_LiveHTTPServer", side_effect=create), \
             patch.object(threading.Thread, "start", side_effect=RuntimeError("synthetic start failure")):
            with self.assertRaisesRegex(RuntimeError, "synthetic start failure"):
                with live.live_mock_receiver():
                    self.fail("startup should fail")
        self.assertEqual(1, len(created))
        self.assertEqual(-1, created[0].fileno())
        self.assertIsNone(created[0].receipt_snapshot()[1])

    def test_import_never_opens_socket_or_starts_thread(self):
        with patch("socket.socket", side_effect=AssertionError("socket on import")), \
             patch.object(threading.Thread, "start", side_effect=AssertionError("thread on import")):
            importlib.reload(live)


if __name__ == "__main__":
    unittest.main()
