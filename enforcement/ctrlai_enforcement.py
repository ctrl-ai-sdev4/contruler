"""Provisional E1-1 linking and E1-2 directives; no HTTP or Tool execution.

Assumption: the PD response request_id equals the Adapter's original request_id.
This identity is NOT a confirmed team contract. The function/return shape below
is a local interface for the 2026-10-20 prototype, not a final external API.
"""

from collections.abc import Mapping
from copy import deepcopy
from typing import Any


_IDS = ("request_id", "session_id", "call_id")
_DECISIONS = ("ALLOW", "DENY", "ESCALATE", "TRANSFORM")


class DecisionLinkError(ValueError):
    """Malformed input or a response that cannot be linked to the original Call."""


def _identifier(value: Any, field: str) -> str:
    if type(value) is not str or not value.strip():
        raise DecisionLinkError(f"invalid {field}")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise DecisionLinkError(f"invalid {field}") from None
    return value


def link_decision(*, original_call: Mapping[str, Any],
                  pd_response: Mapping[str, Any]) -> dict[str, Any]:
    """Validate correlation and return independent Call IDs plus the PD response.

    request_id identity with the Adapter original is an UNCONFIRMED assumption.
    All original IDs are required and preserved verbatim. Only the original Call
    supplies session_id/call_id; PD metadata never replaces them.

    kind="decision" denotes one of the four policy decisions, not execution
    permission. kind="pd_error" denotes decision=None with a nonempty error
    object, not a DENY. Invalid/mismatched inputs raise DecisionLinkError.
    Optional PD metadata is copied without flattening or inventing fields.
    """
    if not isinstance(original_call, Mapping):
        raise DecisionLinkError("original_call must be a mapping")
    call_ids = {
        field: _identifier(original_call.get(field), f"original_call.{field}")
        for field in _IDS
    }
    if not isinstance(pd_response, Mapping):
        raise DecisionLinkError("pd_response must be a mapping")
    response_id = _identifier(pd_response.get("request_id"), "pd_response.request_id")
    if response_id != call_ids["request_id"]:
        raise DecisionLinkError("request_id mismatch")
    if "decision" not in pd_response:
        raise DecisionLinkError("pd_response.decision is missing")

    decision = pd_response["decision"]
    if decision is None:
        error = pd_response.get("error")
        if not isinstance(error, Mapping) or not error:
            raise DecisionLinkError("PD failure requires a nonempty error object")
        kind = "pd_error"
    elif type(decision) is str and decision in _DECISIONS:
        if "error" in pd_response:
            raise DecisionLinkError("normal Decision must not contain error")
        kind = "decision"
    else:
        raise DecisionLinkError("unsupported Decision")

    # Validate containers when provided, without imposing new required fields or
    # claiming to implement a full PD response schema.
    for field in ("reason", "policy"):
        if field in pd_response and not isinstance(pd_response[field], Mapping):
            raise DecisionLinkError(f"pd_response.{field} must be an object")
    if ("evaluation_digest" in pd_response
            and pd_response["evaluation_digest"] is not None
            and type(pd_response["evaluation_digest"]) is not str):
        raise DecisionLinkError("pd_response.evaluation_digest must be text or None")

    try:
        snapshot = deepcopy(dict(pd_response))
    except (TypeError, ValueError, RecursionError):
        raise DecisionLinkError("PD response cannot be copied") from None
    return {"kind": kind, "tool_call": call_ids, "pd_response": snapshot}


class PDDecisionError(RuntimeError):
    """PD could not produce a policy decision; this is not a normal DENY."""


class UnsupportedEnforcementDecision(RuntimeError):
    """A valid policy decision whose enforcement is outside E1-2."""

    def __init__(self, decision: str) -> None:
        self.decision = decision
        super().__init__(f"E1-2 does not enforce {decision}")


def build_allow_deny_result(*, original_call: Mapping[str, Any],
                           pd_response: Mapping[str, Any]) -> dict[str, Any]:
    """Build a provisional internal directive after E1-1 validation/linking.

    CONTINUE/BLOCK direct later execution control; neither confirms execution
    success or completed blocking. This is not an external HTTP response.
    DecisionLinkError propagates unchanged. PD failures and valid decisions
    outside ALLOW/DENY raise distinct exceptions without creating a directive.
    """
    linked = link_decision(original_call=original_call, pd_response=pd_response)
    if linked["kind"] == "pd_error":
        raise PDDecisionError("PD could not produce a policy decision")
    if linked["kind"] != "decision":
        raise RuntimeError("unexpected linked result kind")

    decision = linked["pd_response"]["decision"]
    if decision == "ALLOW":
        directive = "CONTINUE"
    elif decision == "DENY":
        directive = "BLOCK"
    elif decision in ("ESCALATE", "TRANSFORM"):
        raise UnsupportedEnforcementDecision(decision)
    else:
        raise RuntimeError("unexpected linked Decision")

    return {"tool_call": linked["tool_call"],
            "decision": decision, "directive": directive}
