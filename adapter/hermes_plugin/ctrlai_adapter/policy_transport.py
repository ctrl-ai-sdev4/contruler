"""Development-only EN response transport; separate from the M-0.3 Mock ACK.

Accept legacy ALLOW/DENY and provisional six-field ESCALATE/TRANSFORM results.
These are development formats, not a final team API contract. HTTP 200, the loopback
destination, 16 KiB response limit and 2-second socket inactivity default are
local test rules, not an operating API contract or an end-to-end deadline.
No redirect, proxy, retry, Hook integration or Tool execution is performed.
Failure bodies are rejected without defining their pending external schema.
"""

from http.client import HTTPConnection, HTTPException, RemoteDisconnected
import json
import math

from .request import RequestError, serialize_request, validate_request


_PATH = "/v1/runtime/evaluations"
_IDS = ("request_id", "session_id", "call_id")
_MAX_RESPONSE_BYTES = 16 * 1024


class PolicyResponseError(RuntimeError):
    """Local diagnostics only; no response bodies, input values or Decisions.

    processing_unknown means a send was attempted without a validated matching
    normal result. It asserts neither receipt nor execution. stage/field are
    local diagnostic labels, not Guard Failure codes.
    """

    def __init__(self, stage, *, processing_unknown=False, http_status=None, field=None):
        self.stage = stage
        self.processing_unknown = processing_unknown
        self.http_status = http_status
        self.field = field
        super().__init__(f"policy response: {stage}")


def _configuration(host, port, timeout):
    if type(host) is not str or host != "127.0.0.1":
        raise PolicyResponseError("destination")
    if type(port) is not int or not 1 <= port <= 65535:
        raise PolicyResponseError("destination")
    try:
        valid_timeout = type(timeout) in (int, float) and math.isfinite(timeout) and timeout > 0
    except OverflowError:
        valid_timeout = False
    if not valid_timeout:
        raise PolicyResponseError("configuration")


def _prepare(request):
    try:
        payload = serialize_request(request)
        snapshot = json.loads(payload)
        # Also reject mutation between the request builder's validation and
        # encoding. These exact bytes, not the caller's dict, are sent below.
        validate_request(snapshot)
    except (RequestError, ValueError, TypeError, RecursionError, UnicodeError):
        raise PolicyResponseError("request") from None
    return payload, tuple(snapshot[name] for name in _IDS)


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate response key")
        result[key] = value
    return result


def _reject_constant(_value):
    raise ValueError("nonstandard JSON constant")


def _finite_float(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("non-finite JSON number")
    return value


def _validate_escalate_message(message):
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
    # JSON escapes can decode to lone surrogates. Check all message text,
    # including nested extras and keys, without replacing the parsed object.
    json.dumps(message, ensure_ascii=False, allow_nan=False).encode("utf-8")


def _validate_transform(transform):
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
    # Include escaped surrogate text in nested extras/keys without rewriting it.
    json.dumps(transform, ensure_ascii=False, allow_nan=False).encode("utf-8")


def _parse_policy_response(raw, *, expected_ids):
    try:
        if type(raw) is not bytes or len(raw) > _MAX_RESPONSE_BYTES:
            raise ValueError
        if type(expected_ids) is not tuple or len(expected_ids) != len(_IDS):
            raise ValueError
        result = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs,
                            parse_constant=_reject_constant, parse_float=_finite_float)
        if (type(result) is not dict
                or type(result.get("decision")) is not str
                or type(result.get("directive")) is not str):
            raise ValueError
        pair = (result["decision"], result["directive"])
        fields = {"tool_call", "decision", "directive"}
        if pair == ("ESCALATE", "REQUEST_USER_DECISION"):
            fields.update(("decision_id", "evaluation_id", "message"))
        elif pair == ("TRANSFORM", "REQUEST_REVISION"):
            fields.update(("decision_id", "evaluation_id", "transform"))
        elif pair not in (("ALLOW", "CONTINUE"), ("DENY", "BLOCK")):
            raise ValueError
        if set(result) != fields:
            raise ValueError
        call = result["tool_call"]
        if type(call) is not dict or set(call) != set(_IDS):
            raise ValueError
        for name, expected in zip(_IDS, expected_ids):
            for value in (call[name], expected):
                if type(value) is not str or not value.strip():
                    raise ValueError
                value.encode("utf-8")
        if pair in (("ESCALATE", "REQUEST_USER_DECISION"), ("TRANSFORM", "REQUEST_REVISION")):
            for field in ("decision_id", "evaluation_id"):
                value = result[field]
                if type(value) is not str or not value.strip():
                    raise ValueError
                value.encode("utf-8")
            if pair == ("ESCALATE", "REQUEST_USER_DECISION"):
                _validate_escalate_message(result["message"])
            else:
                _validate_transform(result["transform"])
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise PolicyResponseError("response_structure", processing_unknown=True) from None
    for name, expected in zip(_IDS, expected_ids):
        if call[name] != expected:
            raise PolicyResponseError("id_mismatch", processing_unknown=True, field=name)
    return result


def _read_response(response, expected_ids):
    if response.status != 200:
        # 202 is receipt only. Do not follow redirects or expose error bodies.
        raise PolicyResponseError("http_rejected", processing_unknown=True,
                                  http_status=response.status)
    if (len(response.headers.get_all("Content-Type", [])) != 1
            or response.headers.get_content_type() != "application/json"
            or response.headers.get_content_charset() not in (None, "utf-8")):
        raise PolicyResponseError("response_structure", processing_unknown=True)
    lengths = response.headers.get_all("Content-Length", [])
    transfers = response.headers.get_all("Transfer-Encoding", [])
    if (len(lengths) > 1 or len(transfers) > 1 or (lengths and transfers)
            or (transfers and transfers[0].lower() != "chunked")):
        raise PolicyResponseError("response_structure", processing_unknown=True)
    expected_length = None
    if lengths:
        try:
            if not lengths[0].isascii() or not lengths[0].isdecimal():
                raise ValueError
            expected_length = int(lengths[0])
        except ValueError:
            raise PolicyResponseError("response_structure", processing_unknown=True) from None
        if expected_length > _MAX_RESPONSE_BYTES:
            raise PolicyResponseError("response_structure", processing_unknown=True)
    try:
        raw = response.read(_MAX_RESPONSE_BYTES + 1)
    except TimeoutError:
        raise PolicyResponseError("response_timeout", processing_unknown=True) from None
    except (OSError, HTTPException):
        raise PolicyResponseError("response_lost", processing_unknown=True) from None
    if expected_length is not None and len(raw) != expected_length:
        raise PolicyResponseError("response_lost", processing_unknown=True)
    return _parse_policy_response(raw, expected_ids=expected_ids)


def send_policy_request(request: object, *, port: int, host: str = "127.0.0.1",
                        timeout: float = 2.0) -> dict:
    """Send once; return an ID-matched ALLOW/DENY, ESCALATE or TRANSFORM.

    The expected IDs come from the very bytes sent. A normal result describes
    a control instruction; it never executes or authorizes a Tool here.
    Socket inactivity timeout is not an overall deadline. No IDs are generated,
    normalized or replaced; failures never become a normal Decision.
    ESCALATE/TRANSFORM trace IDs are validated as text; there is no independent
    request evaluation_id to compare. Returning a result does not request
    approval, suspend/resume execution, revise arguments or contact an agent.
    """
    _configuration(host, port, timeout)
    payload, expected_ids = _prepare(request)
    connection = HTTPConnection("127.0.0.1", port, timeout=timeout)
    connection.set_debuglevel(0)
    connection.auto_open = 0
    response = None
    try:
        try:
            connection.connect()
        except OSError:
            raise PolicyResponseError("connect_failed") from None
        try:
            connection.request("POST", _PATH, body=payload,
                               headers={"Content-Type": "application/json", "Connection": "close"})
        except (OSError, HTTPException):
            raise PolicyResponseError("send_failed", processing_unknown=True) from None
        try:
            response = connection.getresponse()
        except TimeoutError:
            raise PolicyResponseError("response_timeout", processing_unknown=True) from None
        except (RemoteDisconnected, OSError):
            raise PolicyResponseError("response_lost", processing_unknown=True) from None
        except HTTPException:
            raise PolicyResponseError("response_structure", processing_unknown=True) from None
        return _read_response(response, expected_ids)
    finally:
        if response is not None:
            response.close()
        connection.close()
