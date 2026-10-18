"""Synthetic HTTP receiver tests; all client connections use numeric loopback.

Fixtures and JSON encoding are independent of the Adapter request builder.
The HTTP client below is a test helper, not an Adapter transport implementation.
"""

import contextlib
import copy
from http.client import HTTPConnection
from socketserver import TCPServer
import io
import json
import logging
import socket
import unittest
from unittest.mock import patch

from mock_guard_receiver import PATH, _Handler, _MockHTTPServer, mock_guard_receiver


def fixture(origin="built_in"):
    tool = {"origin": "built_in", "tool_name": "terminal_fixture"}
    if origin == "mcp":
        tool = {"origin": "mcp", "tool_name": "fixture_tool_alpha",
                "mcp_server_id": "mcp_server_fixture_A"}
    return {"request_id": "req_receiver_fixture", "session_id": "session_receiver_fixture",
            "call_id": "call_receiver_fixture", "tool": tool,
            "arguments": {}, "context": {"data_source": "SYNTHETIC"}}


def exchange(server, raw, *, method="POST", path=PATH, headers=None):
    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
    try:
        connection.request(method, path, body=raw,
                           headers=headers if headers is not None else {"Content-Type": "application/json"})
        response = connection.getresponse()
        return response.status, response.read(), response.getheader("Content-Type")
    finally:
        connection.close()


def send(server, body, **kwargs):
    return exchange(server, json.dumps(body, ensure_ascii=True).encode("utf-8"), **kwargs)


class MockReceiverTests(unittest.TestCase):
    def setUp(self):
        self.context = mock_guard_receiver()
        self.server = self.context.__enter__()
        self.addCleanup(self._stop)

    def _stop(self):
        self.context.__exit__(None, None, None)
        self.assertFalse(self.server.serving_thread.is_alive())
        self.assertEqual(-1, self.server.fileno())
        self.assertEqual(0, self.server.error_count)

    def assert_rejected(self, body):
        before = self.server.accepted_count
        status, raw, _ = send(self.server, body)
        self.assertEqual(400, status)
        self.assertEqual({"mock_received": False}, json.loads(raw))
        self.assertEqual(before, self.server.accepted_count)

    def test_builtin_request_receives_only_contract_ack(self):
        status, raw, content_type = send(self.server, fixture())
        self.assertEqual(200, status)
        self.assertEqual("application/json; charset=utf-8", content_type)
        self.assertEqual({"mock_received": True, "request_id": "req_receiver_fixture",
                          "session_id": "session_receiver_fixture", "call_id": "call_receiver_fixture"},
                         json.loads(raw))
        self.assertEqual(1, self.server.accepted_count)

    def test_mcp_request_receives_only_contract_ack(self):
        status, raw, _ = send(self.server, fixture("mcp"))
        self.assertEqual(200, status)
        self.assertEqual({"mock_received": True, "request_id": "req_receiver_fixture",
                          "session_id": "session_receiver_fixture", "call_id": "call_receiver_fixture"},
                         json.loads(raw))

    def test_each_identifier_is_echoed_without_normalization(self):
        body = fixture()
        body.update(request_id=" 요청_fixture ", session_id=" session_fixture ", call_id=" call_fixture ")
        status, raw, _ = send(self.server, body)
        self.assertEqual(200, status)
        ack = json.loads(raw)
        for field in ("request_id", "session_id", "call_id"):
            self.assertEqual(body[field], ack[field])

    def test_independent_requests_keep_their_own_ids(self):
        for index in range(2):
            body = fixture()
            body.update(request_id=f"req_fixture_{index}", call_id=f"call_fixture_{index}")
            status, raw, _ = send(self.server, body)
            self.assertEqual(200, status)
            self.assertEqual({"mock_received": True, "request_id": f"req_fixture_{index}",
                              "session_id": "session_receiver_fixture", "call_id": f"call_fixture_{index}"},
                             json.loads(raw))
        self.assertEqual(2, self.server.accepted_count)

    def test_missing_root_fields_and_nonobjects_are_rejected(self):
        for field in fixture():
            body = fixture()
            del body[field]
            self.assert_rejected(body)
        for body in (None, [], "{}", 1, True):
            self.assert_rejected(body)

    def test_wrong_types_and_blank_identifiers_are_rejected(self):
        for field in ("request_id", "session_id", "call_id"):
            for value in (None, "", " ", "\t\n", 1, False, [], {}):
                body = fixture()
                body[field] = value
                self.assert_rejected(body)
        for field in ("tool", "arguments", "context"):
            for value in (None, [], "{}", 1, False):
                body = fixture()
                body[field] = value
                self.assert_rejected(body)

    def test_tool_identity_rules_and_fixture_allowlist_are_enforced(self):
        for origin in ("built_in", "mcp"):
            valid = fixture(origin)["tool"]
            for field in valid:
                body = fixture(origin)
                del body["tool"][field]
                self.assert_rejected(body)
                for value in (None, "", " ", 1, False, [], {}):
                    body = fixture(origin)
                    body["tool"][field] = value
                    self.assert_rejected(body)
        body = fixture()
        body["tool"]["mcp_server_id"] = "fake_server"
        self.assert_rejected(body)
        body = fixture()
        body["tool"]["tool_name"] = "unlisted_fixture"
        self.assert_rejected(body)
        body = fixture("mcp")
        body["tool"]["mcp_server_id"] = "another_server"
        self.assert_rejected(body)
        body = fixture()
        body["tool"]["origin"] = "unknown_origin"
        self.assert_rejected(body)

    def test_extra_root_tool_and_context_fields_are_rejected(self):
        for area, names in ((None, ("schema_version", "evaluation_id", "api_request_id", "metadata")),
                            ("tool", ("registered_name", "mcp_server_version", "tool_schema_hash")),
                            ("context", ("requested_at", "unexpected"))):
            for field in names:
                body = fixture()
                target = body if area is None else body[area]
                target[field] = "synthetic_extra"
                self.assert_rejected(body)

    def test_source_is_required_and_must_use_external_enum(self):
        body = fixture()
        body["context"] = {}
        self.assert_rejected(body)
        for value in (None, "", "OBSERVED", "REPLAY", "synthetic", 1, [], {}):
            body = fixture()
            body["context"]["data_source"] = value
            self.assert_rejected(body)

    def test_empty_and_nested_arguments_are_accepted_without_retention(self):
        for arguments in ({}, {"nested": [None, True, False, 0, -2, 1.5, "합성", {"a": []}]}):
            body = fixture()
            body["arguments"] = arguments
            before = copy.deepcopy(body)
            status, raw, _ = send(self.server, body)
            self.assertEqual(200, status)
            self.assertEqual(before, body)
            self.assertEqual({"mock_received", "request_id", "session_id", "call_id"}, set(json.loads(raw)))
        self.assertFalse(hasattr(self.server, "requests"))
        self.assertFalse(hasattr(self.server, "payloads"))

    def test_malformed_json_utf8_and_duplicate_keys_are_rejected(self):
        valid = json.dumps(fixture()).encode("utf-8")
        for raw in (b"", b"{", b"not json", b"\xff", valid + b" trailing",
                    valid.replace(b'"req_receiver_fixture"', b'"first", "request_id": "second"'),
                    valid.replace(b'"arguments": {}', b'"arguments": {"x":1,"x":2}'),
                    valid.replace(b'"arguments": {}', b'"arguments": {"text":"\\ud800"}')):
            status, response, _ = exchange(self.server, raw)
            self.assertEqual(400, status)
            self.assertEqual({"mock_received": False}, json.loads(response))
        self.assertEqual(0, self.server.accepted_count)

    def test_nonfinite_json_numbers_are_rejected(self):
        raw = json.dumps(fixture()).encode("utf-8")
        for number in (b"NaN", b"Infinity", b"-Infinity", b"1e9999"):
            bad = raw.replace(b'"arguments": {}', b'"arguments": {"number": ' + number + b'}')
            status, response, _ = exchange(self.server, bad)
            self.assertEqual(400, status)
            self.assertEqual({"mock_received": False}, json.loads(response))
        self.assertEqual(0, self.server.accepted_count)

    def test_wrong_paths_and_methods_never_acknowledge(self):
        for path in ("/", PATH + "/", PATH + "?query=fixture", "/v1/decisions/evaluate"):
            status, raw, _ = send(self.server, fixture(), path=path)
            self.assertEqual(404, status)
            self.assertEqual({"mock_received": False}, json.loads(raw))
        for method in ("GET", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD", "TRACE", "CONNECT"):
            status, raw, _ = send(self.server, fixture(), method=method)
            self.assertEqual(405, status)
            if method == "HEAD":
                self.assertEqual(b"", raw)
            else:
                self.assertEqual({"mock_received": False}, json.loads(raw))
        status, raw, _ = send(self.server, fixture(), method="UNSUPPORTED")
        self.assertEqual(501, status)
        self.assertEqual({"mock_received": False}, json.loads(raw))
        self.assertEqual(0, self.server.accepted_count)

    def test_content_type_and_mock_resource_limit_are_checked(self):
        for headers in ({}, {"Content-Type": "text/plain"}):
            status, raw, _ = send(self.server, fixture(), headers=headers)
            self.assertEqual(415, status)
            self.assertEqual({"mock_received": False}, json.loads(raw))
        status, raw, _ = exchange(self.server, b"x" * (64 * 1024 + 1))
        self.assertEqual(400, status)
        self.assertEqual({"mock_received": False}, json.loads(raw))

    def test_invalid_http_framing_is_rejected(self):
        for extra in (b"", b"Content-Length: -1\r\n", b"Content-Length: invalid\r\n",
                      b"Content-Length: 2\r\nContent-Length: 2\r\n",
                      b"Content-Length: 2\r\nTransfer-Encoding: chunked\r\n"):
            with socket.create_connection(("127.0.0.1", self.server.server_port), timeout=3) as client:
                client.sendall(b"POST " + PATH.encode("ascii") + b" HTTP/1.0\r\n"
                               b"Content-Type: application/json\r\n" + extra + b"\r\n{}")
                client.shutdown(socket.SHUT_WR)
                response = bytearray()
                while chunk := client.recv(4096):
                    response.extend(chunk)
            self.assertTrue(response.startswith(b"HTTP/1.0 400 "))
            self.assertEqual({"mock_received": False}, json.loads(response.split(b"\r\n\r\n", 1)[1]))
        self.assertEqual(0, self.server.accepted_count)

    def test_raw_input_paths_headers_and_errors_are_not_logged(self):
        secret = "SYNTHETIC-RECEIVER-DO-NOT-LOG-41"
        output = io.StringIO()
        handler = logging.StreamHandler(output)
        root = logging.getLogger()
        root.addHandler(handler)
        replies = []
        try:
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                body = fixture()
                body["arguments"] = {"token": secret}
                replies.append(send(self.server, body, headers={"Content-Type": "application/json", "Authorization": secret})[1])
                body["tool"][secret] = secret
                replies.append(send(self.server, body)[1])
                replies.append(exchange(self.server, secret.encode("utf-8"))[1])
                replies.append(send(self.server, fixture(), path="/" + secret)[1])
                replies.append(send(self.server, fixture(), method=secret)[1])
        finally:
            root.removeHandler(handler)
        self.assertEqual("", output.getvalue())
        self.assertNotIn(secret.encode("utf-8"), b"".join(replies))

    def test_binding_is_numeric_loopback_on_an_ephemeral_port(self):
        self.assertEqual("127.0.0.1", self.server.server_address[0])
        self.assertGreater(self.server.server_port, 0)
        self.assertEqual(self.server.server_address, self.server.socket.getsockname())


class MockLifecycleTests(unittest.TestCase):
    def test_disallowed_hosts_fail_before_socket_creation(self):
        for host in ("0.0.0.0", "", "localhost", "::1", "127.0.0.2", "192.0.2.1", None):
            with patch("mock_guard_receiver._MockHTTPServer") as create:
                with self.assertRaises(ValueError):
                    with mock_guard_receiver(host=host):
                        self.fail("disallowed bind was accepted")
                create.assert_not_called()

    def test_server_rejects_external_bind_and_fixed_port_before_bind(self):
        for address in (("0.0.0.0", 0), ("127.0.0.1", 8080)):
            with patch.object(TCPServer, "server_bind") as bind:
                with self.assertRaises(ValueError):
                    _MockHTTPServer(address, _Handler)
                bind.assert_not_called()

    def test_server_startup_does_not_resolve_hostnames(self):
        with patch("socket.getfqdn", side_effect=AssertionError("name lookup forbidden")):
            with mock_guard_receiver() as server:
                self.assertEqual("127.0.0.1", server.server_name)
                status, raw, _ = send(server, fixture())
                self.assertEqual(200, status)
                self.assertTrue(json.loads(raw)["mock_received"])
        self.assertFalse(server.serving_thread.is_alive())
        self.assertEqual(-1, server.fileno())

    def test_cleanup_runs_even_when_test_body_raises(self):
        with self.assertRaisesRegex(RuntimeError, "fixture failure"):
            with mock_guard_receiver() as server:
                thread = server.serving_thread
                self.assertTrue(thread.is_alive())
                raise RuntimeError("fixture failure")
        self.assertFalse(thread.is_alive())
        self.assertEqual(-1, server.fileno())


if __name__ == "__main__":
    unittest.main()
