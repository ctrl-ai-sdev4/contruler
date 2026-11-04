"""Development-only HTTP entry point; M-0.3 receipt checks remain the default.

guard_api/ is a proposed integration location, not an agreed physical module.
An explicitly injected test processor can return an EN result using synthetic
PD responses. No real policy evaluation, authorization, tool execution or Runtime
State updates occur here. LIVE syntax is not authenticated Hermes provenance.
Without a processor, ACKs retain the existing Mock contract for compatibility.
There are no Adapter/Core imports, persistent payloads or import-time sockets.
Processor errors close the connection without a response: no final Failure
schema or HTTP error status mapping is defined by this test seam.
Normal results require five common fields; ESCALATE adds message and TRANSFORM
adds transform. They use a 16 KiB wire budget as a local development compatibility
limit, not an operating API or message-size policy.

Run explicitly: python -B guard_api/receiver.py
The printed loopback port is allocated by the OS. Ctrl-C stops the receiver.
"""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import math
from socketserver import TCPServer
import threading


PATH = "/v1/runtime/evaluations"
_IDS = ("request_id", "session_id", "call_id")
_MAX_BODY_BYTES = 64 * 1024  # Development safety limits, not production policy.
_MAX_CONTROL_RESPONSE_BYTES = 16 * 1024  # Match the current development Adapter.
_SOCKET_TIMEOUT = 2.0


class InvalidRequest(ValueError):
    def __init__(self):
        super().__init__("invalid M-0.3 development request")


def _object(value, fields):
    if (type(value) is not dict or any(type(key) is not str for key in value)
            or set(value) != fields):
        raise InvalidRequest()


def _identifier(value):
    if type(value) is not str or not value.strip():
        raise InvalidRequest()
    value.encode("utf-8")


def _json_value(value, ancestors):
    kind = type(value)
    if value is None or kind in (bool, int):
        return
    if kind is float and math.isfinite(value):
        return
    if kind is str:
        value.encode("utf-8")
        return
    if kind not in (dict, list) or id(value) in ancestors:
        raise InvalidRequest()
    ancestors.add(id(value))
    try:
        if kind is dict:
            for key, item in value.items():
                if type(key) is not str:
                    raise InvalidRequest()
                key.encode("utf-8")
                _json_value(item, ancestors)
        else:
            for item in value:
                _json_value(item, ancestors)
    finally:
        ancestors.remove(id(value))


def validate_request(body):
    """Validate M-0.3 independently; do not coerce or authenticate identities."""
    try:
        _object(body, {*_IDS, "tool", "arguments", "context"})
        for name in _IDS:
            _identifier(body[name])
        tool = body["tool"]
        if type(tool) is not dict:
            raise InvalidRequest()
        origin = tool.get("origin")
        if type(origin) is not str or origin not in ("built_in", "mcp"):
            raise InvalidRequest()
        fields = {"origin", "tool_name"}
        if origin == "mcp":
            fields.add("mcp_server_id")
        _object(tool, fields)
        _identifier(tool["tool_name"])
        if origin == "mcp":
            _identifier(tool["mcp_server_id"])
        if type(body["arguments"]) is not dict:
            raise InvalidRequest()
        _json_value(body["arguments"], set())
        _object(body["context"], {"data_source"})
        source = body["context"]["data_source"]
        if type(source) is not str or source not in ("LIVE", "SYNTHETIC"):
            raise InvalidRequest()
    except (UnicodeError, RecursionError):
        raise InvalidRequest() from None


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidRequest()
        result[key] = value
    return result


def _reject_constant(_value):
    raise InvalidRequest()


def _finite_float(text):
    value = float(text)
    if not math.isfinite(value):
        raise InvalidRequest()
    return value


def decode_request(raw):
    """Strict UTF-8 JSON, including duplicate keys and non-finite numbers."""
    try:
        body = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs,
                          parse_constant=_reject_constant, parse_float=_finite_float)
        validate_request(body)
        return body
    except (ValueError, UnicodeError, RecursionError):
        raise InvalidRequest() from None


def _validate_escalate_payload(result):
    """Validate without rewriting; trace IDs do not prove evaluation identity."""
    try:
        for field in ("decision_id", "evaluation_id"):
            _identifier(result[field])
        message = result["message"]
        if type(message) is not dict:
            raise ValueError
        title = message.get("title")
        if type(title) is not str or len(title) < 1:
            raise ValueError
        for field in ("risks", "unchecked"):
            items = message.get(field)
            if (type(items) is not list
                    or any(type(item) is not str or len(item) < 1 for item in items)):
                raise ValueError
        if not message["risks"] and not message["unchecked"]:
            raise ValueError
        # Reuse strict native JSON-value checks: dumps alone would coerce tuple
        # values and non-string keys. Include nested extras, cycles and UTF-8.
        _json_value(result, set())
        # Use exactly _reply's encoding so the complete response, not just the
        # message or character count, fits the existing Adapter wire limit.
        raw = json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if len(raw) > _MAX_CONTROL_RESPONSE_BYTES:
            raise ValueError
    except (ValueError, TypeError, RecursionError):
        raise ValueError("invalid control result") from None


def _validate_transform_payload(result):
    """Match the EN transform subset, retaining the Receiver's JSON/wire checks."""
    try:
        for field in ("decision_id", "evaluation_id"):
            _identifier(result[field])
        transform = result["transform"]
        if type(transform) is not dict:
            raise ValueError
        operation = transform.get("operation")
        if type(operation) is not str or operation != "TARGETS_REDUCE":
            raise ValueError
        if "target" not in transform:
            raise ValueError
        if transform["target"] is not None and type(transform["target"]) is not str:
            raise ValueError
        for field in ("max", "current"):
            if field == "current" and transform.get(field) is None:
                continue
            value = transform.get(field)
            # JSON Schema integer includes 1.0, but not bool or fractions.
            if not ((type(value) is int
                     or (type(value) is float and value.is_integer())) and value >= 0):
                raise ValueError
        instruction = transform.get("instruction")
        if type(instruction) is not str or len(instruction) < 1:
            raise ValueError
        _json_value(result, set())
        raw = json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if len(raw) > _MAX_CONTROL_RESPONSE_BYTES:
            raise ValueError
    except (ValueError, TypeError, RecursionError):
        raise ValueError("invalid control result") from None


def _validate_control_result(result, ids):
    """Accept five-field ALLOW/DENY and six-field ESCALATE/TRANSFORM results.

    Trace IDs must be valid, but no independent evaluation ID is available here.
    Never manufacture IDs or fall back to the internal three-field contract.
    """
    if (type(result) is not dict
            or type(result.get("decision")) is not str
            or type(result.get("directive")) is not str):
        raise ValueError("invalid control result")
    pair = (result["decision"], result["directive"])
    fields = {"tool_call", "decision_id", "evaluation_id", "decision", "directive"}
    if pair == ("ESCALATE", "REQUEST_USER_DECISION"):
        fields.add("message")
    elif pair == ("TRANSFORM", "REQUEST_REVISION"):
        fields.add("transform")
    elif pair not in (("ALLOW", "CONTINUE"), ("DENY", "BLOCK")):
        raise ValueError("invalid control result")
    if set(result) != fields:
        raise ValueError("invalid control result")
    call = result["tool_call"]
    if (type(call) is not dict or set(call) != set(_IDS)
            or any(type(call[name]) is not str or call[name] != expected
                   for name, expected in zip(_IDS, ids))):
        raise ValueError("invalid control result")
    if pair == ("ESCALATE", "REQUEST_USER_DECISION"):
        _validate_escalate_payload(result)
    elif pair == ("TRANSFORM", "REQUEST_REVISION"):
        _validate_transform_payload(result)
    else:
        try:
            for field in ("decision_id", "evaluation_id"):
                _identifier(result[field])
            _json_value(result, set())
            raw = json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
            if len(raw) > _MAX_CONTROL_RESPONSE_BYTES:
                raise ValueError
        except (ValueError, TypeError, RecursionError):
            raise ValueError("invalid control result") from None


class _Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(_SOCKET_TIMEOUT)

    def log_message(self, format, *args):
        pass  # Never print paths, headers, body or input-derived errors.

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
            pass  # Receipt does not establish that the client received its ACK.

    def send_error(self, code, message=None, explain=None):
        # Status/error body are development rules, not an operating Guard API.
        self._reply(code, {"mock_received": False})

    def _wrong_method(self):
        self.send_error(405)

    do_GET = do_PUT = do_PATCH = do_DELETE = _wrong_method
    do_HEAD = do_OPTIONS = do_TRACE = do_CONNECT = _wrong_method

    def do_POST(self):
        if self.path != PATH:
            self.send_error(404)
            return
        if (len(self.headers.get_all("Content-Type", [])) != 1
                or self.headers.get_content_type() != "application/json"
                or self.headers.get_content_charset() not in (None, "utf-8")):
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
                raise InvalidRequest()
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise InvalidRequest()
            body = decode_request(raw)
        except (ValueError, OSError, RecursionError):
            self.send_error(400)
            return
        ids = tuple(body[name] for name in _IDS)
        self.server.record_receipt(ids)
        if self.server.processor is None:
            self._reply(200, {"mock_received": True, **dict(zip(_IDS, ids))})
            return
        try:
            result = self.server.processor(body)
            _validate_control_result(result, ids)
            self._reply(200, result)
        except Exception:
            # Test-only failure signal. Never emit an ACK, invented Decision,
            # input-derived exception or traceback after processing fails.
            self.close_connection = True


class DevelopmentReceiver(HTTPServer):
    """Loopback/ephemeral only; retain count and last IDs, never request bodies."""

    def __init__(self, *, host="127.0.0.1", processor=None):
        if type(host) is not str or host != "127.0.0.1":
            raise ValueError("development receiver requires 127.0.0.1")
        if processor is not None and not callable(processor):
            raise ValueError("test processor must be callable")
        self.processor = processor
        self._receipt_lock = threading.Lock()
        self._count = 0
        self._last_ids = None
        self.error_count = 0
        super().__init__((host, 0), _Handler)

    def server_bind(self):
        if self.server_address != ("127.0.0.1", 0):
            raise ValueError("development receiver requires loopback port 0")
        TCPServer.server_bind(self)  # Avoid HTTPServer's getfqdn lookup.
        self.server_name, self.server_port = self.server_address

    def record_receipt(self, ids):
        with self._receipt_lock:
            self._count += 1
            self._last_ids = ids

    def receipt_snapshot(self):
        with self._receipt_lock:
            return self._count, self._last_ids

    def handle_error(self, request, client_address):
        self.error_count += 1  # No traceback or raw request output.

    def server_close(self):
        try:
            super().server_close()
        finally:
            with self._receipt_lock:
                self._last_ids = None


@contextmanager
def running_receiver(*, host="127.0.0.1", processor=None):
    """Local test lifetime; optional processor is trusted test configuration only."""
    with DevelopmentReceiver(host=host, processor=processor) as server:
        thread = threading.Thread(target=server.serve_forever,
                                  kwargs={"poll_interval": 0.01},
                                  name="guard-development-receiver", daemon=False)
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
                    raise RuntimeError("development receiver thread did not stop")


def main():
    with DevelopmentReceiver() as server:
        print(f"Development receipt only: http://127.0.0.1:{server.server_port}{PATH}",
              flush=True)
        try:
            server.serve_forever(poll_interval=0.1)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
