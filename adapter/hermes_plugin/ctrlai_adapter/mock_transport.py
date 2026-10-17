"""M-0.3 loopback HTTP client: a Mock ACK is receipt, never a Decision.

The explicit host/port come from trusted test configuration, never arguments.
No proxy, redirect, retry, Hook integration or network activity at import.
Socket inactivity and response size limits are test safeguards, not API limits.
"""

from http.client import HTTPConnection, HTTPException, RemoteDisconnected
import json
import math

from .request import RequestError, serialize_request, validate_request


_PATH = "/v1/runtime/evaluations"
_IDS = ("request_id", "session_id", "call_id")
_MAX_RESPONSE_BYTES = 16 * 1024


class MockTransportError(RuntimeError):
    """Local diagnostics only; no payloads, underlying messages or Decisions.

    processing_unknown is true after an HTTP send attempt without a validated
    matching ACK. It does not claim that the receiver did or did not process it.
    """

    def __init__(self, stage: str, *, processing_unknown: bool = False,
                 http_status: int | None = None, field: str | None = None) -> None:
        self.stage = stage
        self.processing_unknown = processing_unknown
        self.http_status = http_status
        self.field = field
        super().__init__(f"mock transport: {stage}")


def _configuration(host, port, timeout):
    if type(host) is not str or host != "127.0.0.1":
        raise MockTransportError("destination")
    if type(port) is not int or not 1 <= port <= 65535:
        raise MockTransportError("destination")
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise MockTransportError("configuration")


def _prepare(request):
    try:
        validate_request(request)
    except RequestError:
        raise MockTransportError("local_validation") from None
    try:
        payload = serialize_request(request)
        # Correlate against the actual serialized snapshot, not a mutable caller.
        snapshot = json.loads(payload)
        return payload, tuple(snapshot[name] for name in _IDS)
    except (RequestError, ValueError, TypeError, RecursionError, UnicodeError):
        raise MockTransportError("serialization") from None


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate response key")
        result[key] = value
    return result


def _reject_constant(_value):
    raise ValueError("nonstandard JSON constant")


def _parse_ack(raw, expected_ids):
    try:
        ack = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs,
                         parse_constant=_reject_constant)
        if type(ack) is not dict or set(ack) != {"mock_received", *_IDS}:
            raise ValueError
        if ack["mock_received"] is not True:
            raise ValueError
        for name in _IDS:
            value = ack[name]
            if type(value) is not str or not value.strip():
                raise ValueError
            value.encode("utf-8")
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise MockTransportError("response_structure", processing_unknown=True) from None
    for name, expected in zip(_IDS, expected_ids):
        if ack[name] != expected:
            raise MockTransportError("ack_mismatch", processing_unknown=True, field=name)
    return ack


def _read_ack(response, expected_ids):
    if not 200 <= response.status < 300:
        # Never follow Location or read/echo an HTTP error body.
        raise MockTransportError("http_rejected", processing_unknown=True,
                                 http_status=response.status)
    lengths = response.headers.get_all("Content-Length", [])
    transfer = response.headers.get("Transfer-Encoding")
    if (len(lengths) > 1 or (lengths and transfer is not None)
            or (transfer is not None and transfer.lower() != "chunked")):
        raise MockTransportError("response_structure", processing_unknown=True)
    expected_length = None
    if lengths:
        try:
            if not lengths[0].isascii() or not lengths[0].isdecimal():
                raise ValueError
            expected_length = int(lengths[0])
        except ValueError:
            raise MockTransportError("response_structure", processing_unknown=True) from None
        if expected_length > _MAX_RESPONSE_BYTES:
            raise MockTransportError("response_structure", processing_unknown=True)
    try:
        raw = response.read(_MAX_RESPONSE_BYTES + 1)
    except TimeoutError:
        raise MockTransportError("response_timeout", processing_unknown=True) from None
    except (OSError, HTTPException):
        raise MockTransportError("response_lost", processing_unknown=True) from None
    if expected_length is not None and len(raw) != expected_length:
        raise MockTransportError("response_lost", processing_unknown=True)
    if len(raw) > _MAX_RESPONSE_BYTES:
        raise MockTransportError("response_structure", processing_unknown=True)
    return _parse_ack(raw, expected_ids)


def send_mock_request(request: object, *, port: int, host: str = "127.0.0.1",
                      timeout: float = 2.0) -> dict:
    """Send one existing request once and return only a matching M-0.3 ACK.

    timeout is a socket inactivity limit in seconds, not an end-to-end deadline.
    All failures after the send attempt retain processing_unknown=True, even if
    an HTTP status or invalid ACK arrived. Only a matching ACK confirms receipt.
    No request IDs are generated or replaced here.
    """
    _configuration(host, port, timeout)
    payload, expected_ids = _prepare(request)
    connection = HTTPConnection("127.0.0.1", port, timeout=timeout)
    connection.set_debuglevel(0)
    connection.auto_open = 0  # Explicit connect only; prohibit implicit reopening.
    response = None
    try:
        try:
            connection.connect()
        except OSError:
            raise MockTransportError("connect_failed") from None
        try:
            connection.request("POST", _PATH, body=payload,
                               headers={"Content-Type": "application/json",
                                        "Connection": "close"})
        except (OSError, HTTPException):
            raise MockTransportError("send_failed", processing_unknown=True) from None
        try:
            response = connection.getresponse()
        except TimeoutError:
            raise MockTransportError("response_timeout", processing_unknown=True) from None
        except (RemoteDisconnected, OSError):
            raise MockTransportError("response_lost", processing_unknown=True) from None
        except HTTPException:
            raise MockTransportError("response_structure", processing_unknown=True) from None
        return _read_ack(response, expected_ids)
    finally:
        if response is not None:
            response.close()
        connection.close()
