"""Build M-0.3 development requests; no transport, hooks or identity inference.

M-0.3 is a provisional Adapter contract, not the final team API. Callers must
supply an explicit tool identity and data source. Accepting LIVE does not prove
that a request came from Hermes. Request IDs are local UUIDs; their spelling is
an implementation choice, not a public API format requirement.
"""

import json
import math
from uuid import UUID, uuid4


_MISSING = object()
_REQUEST_FIELDS = {"request_id", "session_id", "call_id", "tool", "arguments", "context"}


class RequestError(ValueError):
    """Local failure with safe field/reason labels, never input values."""

    def __init__(self, field: str, reason: str) -> None:
        self.field = field
        self.reason = reason
        super().__init__(f"{field}: {reason}")


def _text(value: object, field: str) -> None:
    if value is _MISSING:
        raise RequestError(field, "missing")
    if type(value) is not str:
        raise RequestError(field, "expected_string")
    if not value.strip():
        raise RequestError(field, "empty")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise RequestError(field, "invalid_utf8") from None


def _fields(value: object, expected: set[str], field: str) -> None:
    if type(value) is not dict:
        raise RequestError(field, "expected_object")
    if any(type(key) is not str for key in value) or set(value) != expected:
        raise RequestError(field, "unexpected_or_missing_fields")


def _json_value(value: object, ancestors: set[int]) -> None:
    """Check JSON types before encoding can coerce keys or tuples silently."""
    kind = type(value)
    if value is None or kind in (bool, int):
        return
    if kind is float:
        if not math.isfinite(value):
            raise RequestError("arguments", "non_finite_number")
        return
    if kind is str:
        try:
            value.encode("utf-8")
        except UnicodeError:
            raise RequestError("arguments", "invalid_utf8") from None
        return
    if kind not in (dict, list):
        raise RequestError("arguments", "unsupported_json_type")
    marker = id(value)
    if marker in ancestors:
        raise RequestError("arguments", "circular_reference")
    ancestors.add(marker)
    try:
        if kind is dict:
            for key, item in value.items():
                if type(key) is not str:
                    raise RequestError("arguments", "non_string_key")
                _json_value(key, ancestors)
                _json_value(item, ancestors)
        else:
            for item in value:
                _json_value(item, ancestors)
    finally:
        ancestors.remove(marker)


def _payload(request: dict) -> None:
    _text(request["session_id"], "session_id")
    _text(request["call_id"], "call_id")
    tool = request["tool"]
    if type(tool) is not dict:
        raise RequestError("tool", "expected_object")
    origin = tool.get("origin")
    if type(origin) is not str or origin not in ("built_in", "mcp"):
        raise RequestError("tool.origin", "unsupported_origin")
    expected = {"origin", "tool_name"}
    if origin == "mcp":
        expected.add("mcp_server_id")
    elif "agent_id" in tool:
        # 2026-11-11: a built-in Tool may name the Agent whose
        # built-in Catalogue it belongs to (ARSF pei-1.1 `agent_id`). Optional: absent = as before.
        expected.add("agent_id")
    _fields(tool, expected, "tool")
    _text(tool["tool_name"], "tool.tool_name")
    if origin == "mcp":
        _text(tool["mcp_server_id"], "tool.mcp_server_id")
    elif "agent_id" in tool:
        _text(tool["agent_id"], "tool.agent_id")
    context = request["context"]
    owner_fields = {"identity"} if type(context) is dict and "identity" in context else set()
    if owner_fields:
        from .owner_identity import validate_identity
        try:
            validate_identity(context["identity"])
        except (ValueError, UnicodeError):
            raise RequestError("context.identity", "invalid_identity") from None
    if type(context) is dict and "continuity" in context:
        # ARSF session continuity (2026-11-05): present only on the ARSF intake
        # path (pre_intake). The legacy receiver contract has no such field.
        _fields(context, {"data_source", "continuity"} | owner_fields, "context")
        _continuity(context["continuity"])
    else:
        _fields(context, {"data_source"} | owner_fields, "context")
    source = context["data_source"]
    if type(source) is not str or source not in ("LIVE", "SYNTHETIC"):
        raise RequestError("context.data_source", "unsupported_source")
    if type(request["arguments"]) is not dict:
        raise RequestError("arguments", "expected_object")
    try:
        _json_value(request["arguments"], set())
    except RecursionError:
        raise RequestError("arguments", "nesting_not_supported") from None


def _continuity(value: object) -> None:
    """Exactly {"session_start": True} or {"state_epoch": <non-blank printable ASCII <= 128>}."""
    field = "context.continuity"
    if type(value) is not dict or any(type(key) is not str for key in value):
        raise RequestError(field, "expected_object")
    if set(value) == {"session_start"}:
        if value["session_start"] is not True:
            raise RequestError(field + ".session_start", "expected_true")
        return
    if set(value) == {"state_epoch"}:
        epoch = value["state_epoch"]
        if (type(epoch) is not str or not epoch or len(epoch) > 128 or not epoch.isascii()
                or not epoch.isprintable() or any(c.isspace() for c in epoch)):
            raise RequestError(field + ".state_epoch", "invalid_epoch")
        return
    raise RequestError(field, "unexpected_or_missing_fields")


def validate_request(request: object) -> None:
    """Validate an entire M-0.3 object without changing it or logging values."""
    _fields(request, _REQUEST_FIELDS, "request")
    _text(request["request_id"], "request_id")
    _payload(request)


def _encode(request: dict) -> bytes:
    try:
        return json.dumps(request, ensure_ascii=False, allow_nan=False,
                          separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, OverflowError, RecursionError, UnicodeError):
        raise RequestError("request", "serialization_failed") from None


def serialize_request(request: object) -> bytes:
    """Return validated UTF-8 JSON bytes; perform no I/O."""
    validate_request(request)
    return _encode(request)


def build_request(*, session_id: object = _MISSING, call_id: object = _MISSING,
                  tool: object = _MISSING, arguments: object = _MISSING,
                  data_source: object = _MISSING, continuity: object = _MISSING,
                  identity: object = _MISSING) -> dict:
    """Build a detached request from explicit inputs and a newly generated ID.

    No Hermes api_request_id is accepted. Source IDs are validated and retained
    verbatim, including surrounding whitespace on otherwise nonempty strings.
    There is no retry, call-history store or trusted-registration lookup here.
    `continuity` (2026-11-05) is the ARSF session continuity declaration,
    {"session_start": True} or {"state_epoch": <epoch>}; omitted = the legacy
    receiver contract (context carries only data_source).
    """
    context = {"data_source": data_source}
    if identity is not _MISSING:
        context["identity"] = identity
    if continuity is not _MISSING:
        context["continuity"] = continuity
    request = {"session_id": session_id, "call_id": call_id, "tool": tool,
               "arguments": arguments, "context": context}
    _payload(request)
    try:
        generated = uuid4()
        if type(generated) is not UUID:
            raise ValueError
        request["request_id"] = str(generated)
    except Exception:
        raise RequestError("request_id", "generation_failed") from None
    # JSON round-trip makes a snapshot without retaining mutable source objects.
    return json.loads(_encode(request))
