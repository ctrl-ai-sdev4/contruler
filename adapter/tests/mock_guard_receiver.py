"""Test-only M-0.3 receiver; no Adapter/Core imports or persistent payloads.

Only explicit synthetic tool fixtures are recognized. ACKs prove receipt and
shape validation, never evaluation, authorization or execution. HTTP errors,
body size and socket wait limits below are harness rules, not the Guard API.
"""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import math
from socketserver import TCPServer
import threading


PATH = "/v1/runtime/evaluations"
_ALLOWED_TOOLS = frozenset({
    ("built_in", "terminal_fixture", None),
    ("mcp", "fixture_tool_alpha", "mcp_server_fixture_A"),
})
# Bound this small local test harness; these are not production API limits.
_MAX_BODY_BYTES = 64 * 1024
_SOCKET_TIMEOUT = 2.0


class MockRequestError(ValueError):
    """Static error text: never include a key, value, path or parser message."""

    def __init__(self):
        super().__init__("invalid M-0.3 mock request")


def _object(value, keys):
    if type(value) is not dict or set(value) != keys:
        raise MockRequestError()


def _identifier(value):
    if type(value) is not str or not value.strip():
        raise MockRequestError()
    value.encode("utf-8")


def _json_tree(value, ancestors):
    kind = type(value)
    if value is None or kind in (bool, int):
        return
    if kind is float and math.isfinite(value):
        return
    if kind is str:
        value.encode("utf-8")
        return
    if kind not in (dict, list) or id(value) in ancestors:
        raise MockRequestError()
    ancestors.add(id(value))
    try:
        if kind is dict:
            for key, item in value.items():
                if type(key) is not str:
                    raise MockRequestError()
                key.encode("utf-8")
                _json_tree(item, ancestors)
        else:
            for item in value:
                _json_tree(item, ancestors)
    finally:
        ancestors.remove(id(value))


def validate_mock_request(body):
    """Independently inspect decoded fields and the harness fixture allowlist."""
    try:
        _object(body, {"request_id", "session_id", "call_id", "tool", "arguments", "context"})
        for name in ("request_id", "session_id", "call_id"):
            _identifier(body[name])
        tool = body["tool"]
        if type(tool) is not dict:
            raise MockRequestError()
        origin = tool.get("origin")
        if type(origin) is not str or origin not in ("built_in", "mcp"):
            raise MockRequestError()
        keys = {"origin", "tool_name"}
        if origin == "mcp":
            keys.add("mcp_server_id")
        _object(tool, keys)
        _identifier(tool["tool_name"])
        if origin == "mcp":
            _identifier(tool["mcp_server_id"])
        if (origin, tool["tool_name"], tool.get("mcp_server_id")) not in _ALLOWED_TOOLS:
            raise MockRequestError()
        if type(body["arguments"]) is not dict:
            raise MockRequestError()
        _json_tree(body["arguments"], set())
        _object(body["context"], {"data_source"})
        source = body["context"]["data_source"]
        if type(source) is not str or source not in ("LIVE", "SYNTHETIC"):
            raise MockRequestError()
    except (UnicodeError, RecursionError):
        raise MockRequestError() from None


def _pairs_without_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise MockRequestError()
        result[key] = value
    return result


def _reject_constant(_value):
    raise MockRequestError()


def _decode(raw):
    try:
        body = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant,
                          object_pairs_hook=_pairs_without_duplicates)
        validate_mock_request(body)
        return body
    except (ValueError, UnicodeError, RecursionError):
        raise MockRequestError() from None


class _Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(_SOCKET_TIMEOUT)

    def log_message(self, format, *args):
        # Base access/error logs can contain paths or header-derived input.
        pass

    def _reply(self, status, body):
        encoded = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.close_connection = True
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(encoded)
        except OSError:
            # A disconnected test client cannot cause raw-input tracebacks.
            pass

    def send_error(self, code, message=None, explain=None):
        # Also suppress BaseHTTPRequestHandler's input-derived HTML errors.
        self._reply(code, {"mock_received": False})

    def _wrong_method(self):
        self.send_error(405)

    do_GET = do_PUT = do_PATCH = do_DELETE = _wrong_method
    do_HEAD = do_OPTIONS = do_TRACE = do_CONNECT = _wrong_method

    def do_POST(self):
        if self.path != PATH:
            self.send_error(404)
            return
        if self.headers.get_content_type() != "application/json":
            self.send_error(415)
            return
        lengths = self.headers.get_all("Content-Length", [])
        if (self.headers.get("Transfer-Encoding") is not None or len(lengths) != 1
                or not lengths[0].isascii() or not lengths[0].isdecimal()):
            self.send_error(400)
            return
        try:
            length = int(lengths[0])
            if not 0 < length <= _MAX_BODY_BYTES:
                raise MockRequestError()
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise MockRequestError()
            body = _decode(raw)
        except (ValueError, OSError, RecursionError):
            self.send_error(400)
            return
        self.server.accepted_count += 1
        self._reply(200, {"mock_received": True,
                          "request_id": body["request_id"],
                          "session_id": body["session_id"],
                          "call_id": body["call_id"]})


class _MockHTTPServer(HTTPServer):
    def server_bind(self):
        # Check before bind, including direct use of this internal server class.
        if self.server_address != ("127.0.0.1", 0):
            raise ValueError("mock receiver requires 127.0.0.1 and an ephemeral port")
        # HTTPServer.server_bind performs getfqdn; keep this harness DNS-free.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address

    def handle_error(self, request, client_address):
        self.error_count += 1
        # Do not print exception details or any input-derived request data.


@contextmanager
def mock_guard_receiver(*, host="127.0.0.1"):
    """Serve only on IPv4 loopback port 0; always stop and close on exit.

    No CLI or automatic startup is provided. Counters retain no request payload.
    LIVE is only a permitted syntax value, never a source-authentication claim.
    """
    if type(host) is not str or host != "127.0.0.1":
        raise ValueError("mock receiver requires 127.0.0.1")
    with _MockHTTPServer((host, 0), _Handler) as server:
        server.accepted_count = 0
        server.error_count = 0
        thread = threading.Thread(target=server.serve_forever,
                                  kwargs={"poll_interval": 0.01},
                                  name="m03-mock-guard", daemon=False)
        server.serving_thread = thread
        started = False
        try:
            thread.start()
            started = True
            yield server
        finally:
            if started:
                server.shutdown()
                thread.join(timeout=_SOCKET_TIMEOUT + 1)
                if thread.is_alive():
                    raise RuntimeError("mock receiver thread did not stop")
