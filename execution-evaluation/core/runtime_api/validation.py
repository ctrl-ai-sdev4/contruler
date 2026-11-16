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

import os

import json
import math
from typing import Any

MAX_BODY_BYTES = 256 * 1024  # a development bound, not production policy
#: Result callbacks carry tool output. Their own development bound, chosen
#: from MEASUREMENT (fresh process per case, hard 20-30 s cap):
#:   * The Core result reader's `address_in_text` search used to backtrack
#:     quadratically over long runs of local-part characters (64 KiB ~4 s,
#:     128 KiB ~16 s, 256 KiB > 20 s). The pattern is now left-anchored
#:     (config/taxonomy/runtime.json) and measures ~3 ms at 256 KiB, with
#:     identical match results.
#:   * Whole callback path (validation + fingerprint + absorb_result) at
#:     256 KiB: <= 0.02 s and <= 2.4 MB RSS growth for hex, mail-list and
#:     deep/wide JSON results.
#:   * The plural `Message IDs: a, b, c, ...` reader (profiler/result.py
#:     `_tail`) re-sliced the remaining text and was ~3.7x per doubling; it now
#:     walks the text by position (512 KiB list 0.54 s -> 0.08 s, 2 MiB < 0.4 s).
#:   * With CPU linear, what bounds this is MEMORY RETAINED in session state:
#:     every identifier an EXECUTED result teaches is held for the session's
#:     life, with no per-session cap. Measured over HTTP (uvicorn, one
#:     worker), 16 concurrent callbacks: 256 KiB Gmail-search text +53 MB
#:     retained, 1 MiB +197 MB; 256 KiB plural ID list +265 MB, 1 MiB
#:     +987 MB and 9.4 s wall (callbacks serialize on the GIL). Raising this
#:     bound needs a per-session held-identity budget first.
#: Beyond the bound a callback is refused (413) and the state is not touched.
#: Nothing is truncated. `result: null` records only the execution fact and
#: loses all output evidence; it is not a way to analyse a large result.
MAX_RESULT_BODY_BYTES = 256 * 1024
MAX_NESTING = 64

_REQUEST_FIELDS = frozenset(
    {"request_id", "session_id", "call_id", "tool", "arguments", "context"})
_ORIGINS = ("built_in", "mcp")
_DATA_SOURCES = ("LIVE", "SYNTHETIC")
#: Session continuity (2026-11-05, restart protection). `context.continuity`
#: is REQUIRED and is exactly one of
#:   {"session_start": true}        -- the caller knows no state for this
#:                                     session_id: it is starting the session
#:   {"state_epoch": "<epoch>"}     -- the session is bound to the server state
#:                                     generation the caller received at its start
#: The engine compares the declaration with the state it holds BEFORE any
#: evaluation (engine.py). A request without it is refused here: a caller that
#: does not declare continuity is an old Adapter, and an old Adapter must fail
#: loudly rather than have an existing session evaluated at S(0).
CONTINUITY_FIELD = "continuity"
CONTINUITY_SESSION_START = "session_start"
CONTINUITY_STATE_EPOCH = "state_epoch"
MAX_EPOCH_LENGTH = 128
#: The result callback contract (P3) -- deliberately separate from the PRE
#: contract: five fields, an explicit three-valued `execution`, and a
#: `result` that may be any JSON value including null.
_RESULT_FIELDS = frozenset(
    {"request_id", "session_id", "call_id", "execution", "result"})
EXECUTION_VALUES = ("EXECUTED", "NOT_EXECUTED", "EXECUTION_UNKNOWN")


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


def _json_value(value: object, depth: int, field: str = "arguments") -> None:
    if depth > MAX_NESTING:
        raise _invalid(field, "nesting_too_deep")
    kind = type(value)
    if value is None or kind in (bool, int):
        return
    if kind is str:
        _utf8(value, field)
        return
    if kind is float:
        if not math.isfinite(value):
            raise _invalid(field, "non_finite_number")
        return
    if kind is dict:
        for key, item in value.items():
            _utf8(key, field)
            _json_value(item, depth + 1, field)
        return
    if kind is list:
        for item in value:
            _json_value(item, depth + 1, field)
        return
    raise _invalid(field, "unsupported_json_type")


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise _invalid("body", "duplicate_json_key")
        out[key] = value
    return out


def _reject_constant(_text: str) -> None:
    raise _invalid("body", "non_standard_number")


def _parse_json_bytes(raw: bytes, content_type: str | None,
                      limit: int) -> Any:
    """The raw-bytes rules shared by every JSON body this API accepts:
    size, Content-Type, UTF-8, duplicate keys, NaN/Infinity."""
    if len(raw) > limit:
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
        return json.loads(text, object_pairs_hook=_reject_duplicate_keys,
                          parse_constant=_reject_constant)
    except RequestRejected:
        raise
    except (json.JSONDecodeError, RecursionError):
        raise _invalid("body", "invalid_json") from None


def parse_and_validate_result(raw: bytes, content_type: str | None) -> dict:
    """Raw HTTP body -> validated P3 result callback, or RequestRejected.

    A DIFFERENT contract from the PRE request: optional user_decision in addition to request_id,
    session_id, call_id, execution and result. `execution` is REQUIRED and
    never inferred from whether `result` is present; `result` may be any
    JSON value, null included. The result content is checked for shape
    (UTF-8, no lone surrogates, finite numbers, nesting) but never echoed.
    """
    body = _parse_json_bytes(raw, content_type, MAX_RESULT_BODY_BYTES)
    fields = _RESULT_FIELDS
    if isinstance(body, dict) and "user_decision" in body:
        fields = fields | {"user_decision"}
        if body["user_decision"] not in ("ALLOW", "DENY"):
            raise _invalid("user_decision", "unsupported_user_decision")
    _exact_fields(body, fields, "result_callback")
    for name in ("request_id", "session_id", "call_id"):
        _text(body[name], name)
    execution = body["execution"]
    if type(execution) is not str or execution not in EXECUTION_VALUES:
        raise _invalid("execution", "unsupported_execution")
    _json_value(body["result"], 0, "result")
    return body


def parse_and_validate(raw: bytes, content_type: str | None) -> dict:
    """Raw HTTP body -> validated M-0.3 request dict, or RequestRejected."""
    body = _parse_json_bytes(raw, content_type, MAX_BODY_BYTES)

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
    elif "agent_id" in tool:
        # 2026-11-11 (overlay E3): a built-in tool MAY name the agent whose
        # built-in source it belongs to (SPS HERMES_BUILTIN agent_id). Nothing
        # else is accepted: mcp_server_id stays forbidden for built_in.
        expected.add("agent_id")
    _exact_fields(tool, expected, "tool")
    _text(tool["tool_name"], "tool.tool_name")
    if origin == "mcp":
        _text(tool["mcp_server_id"], "tool.mcp_server_id")
    elif "agent_id" in tool:
        _text(tool["agent_id"], "tool.agent_id")

    if type(body["arguments"]) is not dict:
        raise _invalid("arguments", "expected_object")
    # Tool-specific argument keys pass through UNTOUCHED: shape and type
    # checks only, no renaming, no dropping, no normalising.
    _json_value(body["arguments"], 0)

    owner_fields = {"identity"} if isinstance(body["context"], dict) and "identity" in body["context"] else set()
    _exact_fields(body["context"], {"data_source", CONTINUITY_FIELD} | owner_fields, "context")
    if owner_fields:
        from .owner_identity import validate_identity
        try:
            validate_identity(body["context"]["identity"])
        except (ValueError, UnicodeError):
            raise _invalid("context.identity", "invalid_identity") from None
    elif os.environ.get("ARSF_REQUIRE_IDENTITY", "").lower() in ("1", "true"):
        raise _invalid("context.identity", "required")
    source = body["context"]["data_source"]
    if type(source) is not str or source not in _DATA_SOURCES:
        raise _invalid("context.data_source", "unsupported_source")
    _continuity(body["context"][CONTINUITY_FIELD])
    return body


def _continuity(value: object) -> None:
    """Exactly one of {"session_start": true} / {"state_epoch": "<text>"}."""
    field = "context." + CONTINUITY_FIELD
    if type(value) is not dict:
        raise _invalid(field, "expected_object")
    if len(value) != 1:
        raise _invalid(field, "unexpected_or_missing_fields")
    if CONTINUITY_SESSION_START in value:
        if value[CONTINUITY_SESSION_START] is not True:
            raise _invalid(field + "." + CONTINUITY_SESSION_START, "expected_true")
        return
    if CONTINUITY_STATE_EPOCH in value:
        epoch = value[CONTINUITY_STATE_EPOCH]
        if (type(epoch) is not str or not epoch or len(epoch) > MAX_EPOCH_LENGTH
                or not epoch.isascii() or not epoch.isprintable()
                or any(c.isspace() for c in epoch)):
            raise _invalid(field + "." + CONTINUITY_STATE_EPOCH, "invalid_epoch")
        return
    raise _invalid(field, "unexpected_or_missing_fields")
