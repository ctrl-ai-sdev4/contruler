"""M-0.3 request validation, from raw bytes up. Independent on purpose.

This mirrors the CURRENT Adapter contract (adapter/.../request.py) and the
development receiver's checks (guard_api/receiver.py) without importing
either: the Adapter builds requests, this side refuses what the contract
does not say, and neither vouches for the other.

Everything is checked from the RAW BODY because several of the checks do not
survive a default json.loads: duplicate keys silently collapse, NaN/Infinity
silently parse, and a wrong charset silently mojibakes. Error labels name
the field and the reason, NEVER the value -- tool arguments, addresses and
bodies must not appear in errors or logs.

`context.data_source == "LIVE"` is accepted as SYNTAX. It is not treated as
provenance: nothing here authenticates that a request came from Hermes, and
nothing downstream may read LIVE as an execution fact.
"""

from __future__ import annotations

import json
import math
from typing import Any

MAX_BODY_BYTES = 256 * 1024  # a development bound, not production policy
MAX_NESTING = 64

_REQUEST_FIELDS = frozenset(
    {"request_id", "session_id", "call_id", "tool", "arguments", "context"})
_ORIGINS = ("built_in", "mcp")
_DATA_SOURCES = ("LIVE", "SYNTHETIC")


class RequestRejected(ValueError):
    """A refusal with a machine code and a value-free message."""

    def __init__(self, code: str, field: str, reason: str,
                 http_status: int = 400) -> None:
        self.code = code
        self.field = field
        self.reason = reason
        self.http_status = http_status
        super().__init__(f"{field}: {reason}")


def _invalid(field: str, reason: str) -> RequestRejected:
    return RequestRejected("INVALID_REQUEST", field, reason)


def _utf8(value: str, field: str) -> None:
    """Reject strings UTF-8 cannot carry (escaped lone surrogates survive
    json.loads as Python str and would explode later, inside hashing -- a
    500 where a 400 belongs)."""
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise _invalid(field, "invalid_utf8") from None


def _text(value: object, field: str) -> None:
    if type(value) is not str:
        raise _invalid(field, "expected_string")
    if not value.strip():
        raise _invalid(field, "empty")
    _utf8(value, field)


def _exact_fields(value: object, expected: frozenset[str] | set[str],
                  field: str) -> None:
    if type(value) is not dict:
        raise _invalid(field, "expected_object")
    if set(value) != set(expected):
        raise _invalid(field, "unexpected_or_missing_fields")


def _json_value(value: object, depth: int) -> None:
    if depth > MAX_NESTING:
        raise _invalid("arguments", "nesting_too_deep")
    kind = type(value)
    if value is None or kind in (bool, int):
        return
    if kind is str:
        _utf8(value, "arguments")
        return
    if kind is float:
        if not math.isfinite(value):
            raise _invalid("arguments", "non_finite_number")
        return
    if kind is dict:
        for key, item in value.items():
            _utf8(key, "arguments")
            _json_value(item, depth + 1)
        return
    if kind is list:
        for item in value:
            _json_value(item, depth + 1)
        return
    raise _invalid("arguments", "unsupported_json_type")


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise _invalid("body", "duplicate_json_key")
        out[key] = value
    return out


def _reject_constant(_text: str) -> None:
    raise _invalid("body", "non_standard_number")


def parse_and_validate(raw: bytes, content_type: str | None) -> dict:
    """Raw HTTP body -> validated M-0.3 request dict, or RequestRejected."""
    if len(raw) > MAX_BODY_BYTES:
        raise RequestRejected("PAYLOAD_TOO_LARGE", "body", "too_large",
                              http_status=413)
    declared = (content_type or "").split(";", 1)[0].strip().lower()
    if declared != "application/json":
        raise _invalid("content_type", "expected_application_json")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise _invalid("body", "invalid_utf8") from None
    try:
        body = json.loads(text, object_pairs_hook=_reject_duplicate_keys,
                          parse_constant=_reject_constant)
    except RequestRejected:
        raise
    except (json.JSONDecodeError, RecursionError):
        raise _invalid("body", "invalid_json") from None

    _exact_fields(body, _REQUEST_FIELDS, "request")
    for name in ("request_id", "session_id", "call_id"):
        _text(body[name], name)

    tool = body["tool"]
    if type(tool) is not dict:
        raise _invalid("tool", "expected_object")
    origin = tool.get("origin")
    if type(origin) is not str or origin not in _ORIGINS:
        raise _invalid("tool.origin", "unsupported_origin")
    expected = {"origin", "tool_name"}
    if origin == "mcp":
        expected.add("mcp_server_id")
    _exact_fields(tool, expected, "tool")
    _text(tool["tool_name"], "tool.tool_name")
    if origin == "mcp":
        _text(tool["mcp_server_id"], "tool.mcp_server_id")

    if type(body["arguments"]) is not dict:
        raise _invalid("arguments", "expected_object")
    # Tool-specific argument keys pass through UNTOUCHED: shape and type
    # checks only, no renaming, no dropping, no normalising.
    _json_value(body["arguments"], 0)

    _exact_fields(body["context"], {"data_source"}, "context")
    source = body["context"]["data_source"]
    if type(source) is not str or source not in _DATA_SOURCES:
        raise _invalid("context.data_source", "unsupported_source")
    return body
