"""Synthetic terminal fixtures -> M-0.3; no Hermes identity verification or I/O.

The explicit origin/name checks restrict fixture scope only. They do not prove
which handler Hermes will execute. This helper must not be wired to a live Hook.
LIVE support needs a separately verified runtime identity and source boundary.
"""

from .request import RequestError, build_request, validate_request


_MISSING = object()


def build_synthetic_terminal_request(*, tool_name: object = _MISSING,
                                     origin: object = _MISSING,
                                     session_id: object = _MISSING,
                                     tool_call_id: object = _MISSING,
                                     args: object = _MISSING) -> dict:
    """Convert explicitly declared synthetic built-in terminal inputs only.

    No registry lookup, Tool execution, transport or logging occurs. Source is
    always SYNTHETIC; input values cannot select LIVE. IDs/arguments are handed
    to the existing builder unchanged, which validates and snapshots them.
    The snapshot describes supplied inputs, not final Hermes execution args.
    """
    if type(origin) is not str or origin != "built_in":
        raise RequestError("tool.origin", "unsupported_synthetic_tool")
    if type(tool_name) is not str or tool_name != "terminal":
        raise RequestError("tool.tool_name", "unsupported_synthetic_tool")
    request = build_request(
        session_id=session_id, call_id=tool_call_id,
        tool={"origin": origin, "tool_name": tool_name},
        arguments=args, data_source="SYNTHETIC",
    )
    validate_request(request)
    return request
