"""Isolated terminal/pwd/LIVE receipt harness; no Adapter or synthetic Mock imports.

LIVE in a body is a claim, not Hermes authentication or execution evidence.
No Tool, Policy, Enforcement, persistence or automatic startup is provided.
Only count and last validated ID tuple are retained in process; IDs are cleared
on context exit. A receipt records validation, not successful ACK delivery.
HTTP errors and resource limits here are test rules, not an operating API.
"""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import math
from socketserver import TCPServer
import threading


PATH = "/v1/runtime/evaluations"
_IDS = ("request_id", "session_id", "call_id")
_MAX_BODY_BYTES = 64 * 1024
_SOCKET_TIMEOUT = 2.0  # Inactivity only, not an end-to-end deadline.


class LiveRequestError(ValueError):
    def __init__(self):
        super().__init__("invalid LIVE terminal mock request")


def _object(value, keys):
    if (type(value) is not dict or any(type(key) is not str for key in value)
            or set(value) != keys):
        raise LiveRequestError()


def validate_live_request(body):
    """Independently enforce the narrow test shape; do not retain or repair it."""
    try:
        _object(body, {*_IDS, "tool", "arguments", "context"})
        for name in _IDS:
            value = body[name]
            if type(value) is not str or not value.strip():
                raise LiveRequestError()
            value.encode("utf-8")
        for name, expected in (
            ("tool", {"origin": "built_in", "tool_name": "terminal"}),
            ("arguments", {"command": "pwd"}),
            ("context", {"data_source": "LIVE"}),
        ):
            _object(body[name], set(expected))
            if any(type(body[name][key]) is not str or body[name][key] != value
                   for key, value in expected.items()):
                raise LiveRequestError()
    except (UnicodeError, RecursionError):
        raise LiveRequestError() from None


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise LiveRequestError()
        result[key] = value
    return result


def _reject_constant(_value):
    raise LiveRequestError()


def _finite_float(text):
    value = float(text)
    if not math.isfinite(value):
        raise LiveRequestError()
    return value


def _decode(raw):
    try:
        body = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs,
                          parse_constant=_reject_constant, parse_float=_finite_float)
        validate_live_request(body)
        return body
    except (ValueError, UnicodeError, RecursionError):
        raise LiveRequestError() from None


class _LiveHandler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(_SOCKET_TIMEOUT)

    def log_message(self, format, *args):
        pass  # Suppress access/error logs, including request paths and headers.

    def _reply(self, status, body):
        raw = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.close_connection = True
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(raw)
        except OSError:
            pass

    def send_error(self, code, message=None, explain=None):
        self._reply(code, {"mock_received": False})

    def _wrong_method(self):
        self.send_error(405)

    do_GET = do_PUT = do_PATCH = do_DELETE = _wrong_method
    do_HEAD = do_OPTIONS = do_TRACE = do_CONNECT = _wrong_method

    def do_POST(self):
        if self.path != PATH:
            self.send_error(404)
            return
        charset = self.headers.get_content_charset()
        if (len(self.headers.get_all("Content-Type", [])) != 1
                or self.headers.get_content_type() != "application/json"
                or charset not in (None, "utf-8")):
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
                raise LiveRequestError()
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise LiveRequestError()
            body = _decode(raw)
        except (ValueError, OSError, RecursionError):
            self.send_error(400)
            return
        ids = tuple(body[name] for name in _IDS)
        self.server.record_receipt(ids)
        self._reply(200, {"mock_received": True, **dict(zip(_IDS, ids))})


def _binding(host, port):
    if type(host) is not str or host != "127.0.0.1" or type(port) is not int or port != 0:
        raise ValueError("LIVE mock requires 127.0.0.1 and port 0")


class _LiveHTTPServer(HTTPServer):
    def __init__(self, address, handler):
        if type(address) is not tuple or len(address) != 2:
            raise ValueError("invalid LIVE mock bind configuration")
        _binding(*address)  # Reject external/fixed binds before socket creation.
        self._receipt_lock = threading.Lock()
        self._accepted_count = 0
        self._last_received_ids = None
        self.error_count = 0
        super().__init__(address, handler)

    def server_bind(self):
        _binding(*self.server_address)
        TCPServer.server_bind(self)  # Avoid HTTPServer's getfqdn lookup.
        self.server_name, self.server_port = self.server_address

    def record_receipt(self, ids):
        with self._receipt_lock:
            self._accepted_count += 1
            self._last_received_ids = ids

    def receipt_snapshot(self):
        """Return (count, last ID tuple or None); no body, arguments or history."""
        with self._receipt_lock:
            return self._accepted_count, self._last_received_ids

    @property
    def accepted_count(self):
        return self.receipt_snapshot()[0]

    def clear_receipt(self):
        with self._receipt_lock:
            self._last_received_ids = None

    def handle_error(self, request, client_address):
        self.error_count += 1  # Never print the request or exception details.


@contextmanager
def live_mock_receiver(*, host="127.0.0.1", port=0):
    """Explicit test lifetime only: numeric loopback, OS port, joined thread.

    No CLI, environment setup or Hook connection. The caller compares receipt
    IDs in process and must not interpret them as Hermes source authentication.
    """
    _binding(host, port)
    with _LiveHTTPServer((host, port), _LiveHandler) as server:
        thread = threading.Thread(target=server.serve_forever,
                                  kwargs={"poll_interval": 0.01},
                                  name="g3-live-mock", daemon=False)
        server.serving_thread = thread
        started = False
        try:
            thread.start()
            started = True
            yield server
        finally:
            try:
                if started:
                    server.shutdown()
                    thread.join(timeout=_SOCKET_TIMEOUT + 1)
                    if thread.is_alive():
                        raise RuntimeError("LIVE mock thread did not stop")
            finally:
                server.clear_receipt()
