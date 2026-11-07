"""Provisional linking, ALLOW/DENY directives and internal ESCALATE results.

No HTTP or Tool execution is performed.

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
    Explicit PD session_id/call_id must be valid and match the original;
    omission remains accepted by this internal three-field contract.
    """
    linked = link_decision(original_call=original_call, pd_response=pd_response)
    if linked["kind"] == "pd_error":
        raise PDDecisionError("PD could not produce a policy decision")
    if linked["kind"] != "decision":
        raise RuntimeError("unexpected linked result kind")

    response = linked["pd_response"]
    decision = response["decision"]
    if decision == "ALLOW":
        directive = "CONTINUE"
    elif decision == "DENY":
        directive = "BLOCK"
    elif decision in ("ESCALATE", "TRANSFORM"):
        raise UnsupportedEnforcementDecision(decision)
    else:
        raise RuntimeError("unexpected linked Decision")

    for field in ("session_id", "call_id"):
        if field in response:
            value = _identifier(response[field], f"pd_response.{field}")
            if value != linked["tool_call"][field]:
                raise DecisionLinkError(f"{field} mismatch")

    return {"tool_call": linked["tool_call"],
            "decision": decision, "directive": directive}


def build_allow_deny_adapter_result(*, original_call: Mapping[str, Any],
                                   pd_response: Mapping[str, Any]) -> dict[str, Any]:
    """Build a five-field ALLOW/DENY control response without executing a Tool.

    Snapshot original IDs and the PD response together, then reuse the internal
    builder's linking, Decision and directive handling. Only this ALLOW/DENY
    response builder requires PD session_id/call_id and decision_id/evaluation_id.
    All IDs are preserved verbatim; no mapping, generation or cache lookup occurs.

    Run the internal builder before the added required-ID checks so a linked PD
    failure remains PDDecisionError, even without PD session/call or trace IDs.
    Original IDs and matching PD request_id remain required by the linker.
    Invalid IDs raise DecisionLinkError; valid ESCALATE/TRANSFORM retain
    UnsupportedEnforcementDecision. No fallback ALLOW or DENY is generated.

    Only supplied original/PD IDs can be compared here. There is no independent
    Adapter record or D1 evaluation_id to verify. This function does not perform
    HTTP transport, approval, resumption, policy evaluation or state commits.
    """
    if not isinstance(original_call, Mapping):
        raise DecisionLinkError("original_call must be a mapping")
    if not isinstance(pd_response, Mapping):
        raise DecisionLinkError("pd_response must be a mapping")
    try:
        call_snapshot, response_snapshot = deepcopy((
            {field: original_call.get(field) for field in _IDS},
            dict(pd_response),
        ))
    except (TypeError, ValueError, RecursionError):
        raise DecisionLinkError("ALLOW/DENY inputs cannot be copied") from None

    internal = build_allow_deny_result(
        original_call=call_snapshot, pd_response=response_snapshot)
    # The internal builder checks provided values and equality; require them here.
    for field in ("session_id", "call_id"):
        _identifier(response_snapshot.get(field), f"pd_response.{field}")
    decision_id = _identifier(response_snapshot.get("decision_id"),
                              "pd_response.decision_id")
    evaluation_id = _identifier(response_snapshot.get("evaluation_id"),
                                "pd_response.evaluation_id")
    return {"tool_call": internal["tool_call"],
            "decision_id": decision_id, "evaluation_id": evaluation_id,
            "decision": internal["decision"], "directive": internal["directive"]}


def _validate_escalate_message(message: Any) -> None:
    if not isinstance(message, Mapping):
        raise DecisionLinkError("pd_response.message must be an object")
    title = message.get("title")
    if type(title) is not str or len(title) < 1:
        raise DecisionLinkError("pd_response.message.title must be nonempty text")
    for field in ("risks", "unchecked"):
        items = message.get(field)
        if (type(items) is not list
                or any(type(item) is not str or len(item) < 1 for item in items)):
            raise DecisionLinkError(f"pd_response.message.{field} must be an array of nonempty text")
    if not message["risks"] and not message["unchecked"]:
        raise DecisionLinkError("pd_response.message requires risks or unchecked items")


def build_escalate_result(*, original_call: Mapping[str, Any],
                          pd_response: Mapping[str, Any]) -> dict[str, Any]:
    """Build an internal user-decision requirement, never execution permission.

    A returned ESCALATE means the original Call must not proceed before the
    user's allow/deny decision. This function neither stores nor executes the
    Call, makes an approval decision, re-evaluates PD, nor implements resumption.
    The three-field result is not an EN-to-Adapter HTTP contract; no external
    directive or new common trace-ID requirements are introduced here.

    Reuse link_decision's provisional request_id identity assumption. Like the
    internal TRANSFORM builder, reject explicitly supplied PD session_id/call_id
    that do not match the original; omitted PD IDs leave the original IDs unchanged.
    There is no trusted mapping here. This conservative check is not a final team
    ID-mapping contract or a full DecisionResult validator.

    Validate message using minLength=1 (whitespace is preserved), accepting
    additional fields. Return the linker's independent snapshot unchanged.
    Malformed input raises DecisionLinkError; no PD decision raises
    PDDecisionError. Neither failure becomes a normal ESCALATE or DENY.
    """
    linked = link_decision(original_call=original_call, pd_response=pd_response)
    if linked["kind"] == "pd_error":
        raise PDDecisionError("PD could not produce a policy decision")
    if linked["kind"] != "decision":
        raise RuntimeError("unexpected linked result kind")

    response = linked["pd_response"]
    if response["decision"] != "ESCALATE":
        raise DecisionLinkError("ESCALATE result requires an ESCALATE Decision")
    for field in ("session_id", "call_id"):
        if field in response:
            value = _identifier(response[field], f"pd_response.{field}")
            if value != linked["tool_call"][field]:
                raise DecisionLinkError(f"{field} mismatch")

    _validate_escalate_message(response.get("message"))
    return {"tool_call": linked["tool_call"], "decision": "ESCALATE",
            "message": response["message"]}


def build_escalate_adapter_result(*, original_call: Mapping[str, Any],
                                  pd_response: Mapping[str, Any]) -> dict[str, Any]:
    """Build the ESCALATE control response for this implementation stage.

    This is not a final team contract. REQUEST_USER_DECISION requires the
    original Call to wait for user judgment; returning it does not perform
    execution suspension, approval handling, Tool execution or HTTP transport.

    Capture original IDs and the PD response once, then use that snapshot for
    both internal validation and PD trace IDs. Reuse build_escalate_result's
    correlation, Decision and message checks without changing its contract.
    The provisional request_id identity restriction still applies; no mapping
    between different Adapter and PD request IDs is implemented here.

    Only this response builder requires decision_id/evaluation_id and rejects
    a top-level transform key. Invalid inputs raise DecisionLinkError; missing
    PD decisions retain PDDecisionError. No fallback Decision is generated.
    """
    if not isinstance(original_call, Mapping):
        raise DecisionLinkError("original_call must be a mapping")
    if not isinstance(pd_response, Mapping):
        raise DecisionLinkError("pd_response must be a mapping")
    try:
        call_snapshot, response_snapshot = deepcopy((
            {field: original_call.get(field) for field in _IDS},
            dict(pd_response),
        ))
    except (TypeError, ValueError, RecursionError):
        raise DecisionLinkError("ESCALATE inputs cannot be copied") from None

    internal = build_escalate_result(
        original_call=call_snapshot, pd_response=response_snapshot)
    if "transform" in response_snapshot:
        raise DecisionLinkError("ESCALATE must not contain transform")
    decision_id = _identifier(response_snapshot.get("decision_id"),
                              "pd_response.decision_id")
    evaluation_id = _identifier(response_snapshot.get("evaluation_id"),
                                "pd_response.evaluation_id")
    return {"tool_call": internal["tool_call"],
            "decision_id": decision_id, "evaluation_id": evaluation_id,
            "decision": internal["decision"],
            "directive": "REQUEST_USER_DECISION", "message": internal["message"]}


def _is_nonnegative_json_integer(value: Any) -> bool:
    # JSON Schema integer includes 1.0, but not bool, fractions or infinity.
    return ((type(value) is int
             or (type(value) is float and value.is_integer())) and value >= 0)


def _validate_transform(transform: Any) -> None:
    if not isinstance(transform, Mapping):
        raise DecisionLinkError("pd_response.transform must be an object")
    operation = transform.get("operation")
    if type(operation) is not str or operation != "TARGETS_REDUCE":
        raise DecisionLinkError("pd_response.transform.operation must be TARGETS_REDUCE")
    if "target" not in transform:
        raise DecisionLinkError("pd_response.transform.target is missing")
    if transform["target"] is not None and type(transform["target"]) is not str:
        raise DecisionLinkError("pd_response.transform.target must be text or None")
    if not _is_nonnegative_json_integer(transform.get("max")):
        raise DecisionLinkError("pd_response.transform.max must be a nonnegative integer")
    if ("current" in transform and transform["current"] is not None
            and not _is_nonnegative_json_integer(transform["current"])):
        raise DecisionLinkError("pd_response.transform.current must be a nonnegative integer or None")
    instruction = transform.get("instruction")
    if type(instruction) is not str or len(instruction) < 1:
        raise DecisionLinkError("pd_response.transform.instruction must be nonempty text")


def build_transform_result(*, original_call: Mapping[str, Any],
                           pd_response: Mapping[str, Any]) -> dict[str, Any]:
    """Build an internal revision requirement: the original Call must not run.

    Returning this result does not block actual execution, edit arguments,
    create another Call, contact an agent, or re-evaluate policy. The exact
    three-field result is not an EN-to-Adapter response contract.

    Reuse link_decision's provisional request_id identity assumption. Explicit
    PD session_id/call_id must match the original; omission is accepted only
    by this internal contract, not a relaxation of the PD DecisionResult schema.
    No trace IDs or external directive are required or generated here.

    Validate the transform subset of the current PD schema, preserving empty
    target text, whitespace instructions, integral floats and additional fields.
    Do not compare current with max or reinterpret reason/policy/detail.
    Return the linker's independent transform snapshot without normalization.
    Invalid input raises DecisionLinkError; no PD Decision raises PDDecisionError.
    Neither failure is converted to ALLOW or a normal DENY.
    """
    linked = link_decision(original_call=original_call, pd_response=pd_response)
    if linked["kind"] == "pd_error":
        raise PDDecisionError("PD could not produce a policy decision")
    if linked["kind"] != "decision":
        raise RuntimeError("unexpected linked result kind")

    response = linked["pd_response"]
    if response["decision"] != "TRANSFORM":
        raise DecisionLinkError("TRANSFORM result requires a TRANSFORM Decision")
    for field in ("session_id", "call_id"):
        if field in response:
            value = _identifier(response[field], f"pd_response.{field}")
            if value != linked["tool_call"][field]:
                raise DecisionLinkError(f"{field} mismatch")
    if "message" in response:
        raise DecisionLinkError("TRANSFORM must not contain message")

    _validate_transform(response.get("transform"))
    return {"tool_call": linked["tool_call"], "decision": "TRANSFORM",
            "transform": response["transform"]}


def build_transform_adapter_result(*, original_call: Mapping[str, Any],
                                   pd_response: Mapping[str, Any]) -> dict[str, Any]:
    """Build a TRANSFORM result using the proposed EN-to-Adapter response shape.

    REQUEST_REVISION means the original Call must not execute unchanged. This
    proposal is not a final team-approved interface. Returning it does not send
    HTTP, block actual execution, edit arguments, or contact an agent.

    Capture original IDs and the PD response together, then reuse the internal
    TRANSFORM builder for correlation, Decision, message and transform checks.
    Read PD trace IDs from the same snapshot; never generate or normalize IDs.
    The linker's request_id identity assumption remains provisional, and the
    internal builder's optional PD session_id/call_id checks remain unchanged.

    Only this TRANSFORM response builder requires decision_id/evaluation_id;
    it does not change the internal three-field result contract. Invalid input
    raises DecisionLinkError; missing PD Decisions retain PDDecisionError.
    Neither failure becomes a normal ALLOW or DENY. No HTTP Failure is defined.
    """
    if not isinstance(original_call, Mapping):
        raise DecisionLinkError("original_call must be a mapping")
    if not isinstance(pd_response, Mapping):
        raise DecisionLinkError("pd_response must be a mapping")
    try:
        call_snapshot, response_snapshot = deepcopy((
            {field: original_call.get(field) for field in _IDS},
            dict(pd_response),
        ))
    except (TypeError, ValueError, RecursionError):
        raise DecisionLinkError("TRANSFORM inputs cannot be copied") from None

    internal = build_transform_result(
        original_call=call_snapshot, pd_response=response_snapshot)
    decision_id = _identifier(response_snapshot.get("decision_id"),
                              "pd_response.decision_id")
    evaluation_id = _identifier(response_snapshot.get("evaluation_id"),
                                "pd_response.evaluation_id")
    return {"tool_call": internal["tool_call"],
            "decision_id": decision_id, "evaluation_id": evaluation_id,
            "decision": internal["decision"],
            "directive": "REQUEST_REVISION", "transform": internal["transform"]}


def build_adapter_result(*, original_call: Mapping[str, Any],
                         pd_response: Mapping[str, Any]) -> dict[str, Any]:
    """Build one of the four Adapter control responses using existing builders.

    Capture inputs once. Use that snapshot for linking, required normal-result
    IDs, dispatch and the selected builder's payload validation. Normal results
    require all three PD Call IDs to match the original, plus PD trace IDs.
    Preserve valid IDs and message/transform verbatim without exposing audit data.

    Unknown Decision strings raise UnsupportedEnforcementDecision; malformed
    Decisions or IDs raise DecisionLinkError. Let the linker distinguish a PD
    failure before checking normal-result session/call or trace IDs, then raise
    PDDecisionError. Its original-ID/request_id checks still precede PD failure;
    this function does not implement the PD layer's DecisionUnavailable contract.

    evaluation_id is checked for validity only: no independent D1 evaluation ID
    or Adapter record is supplied. No ID mapping, generation, cache, policy
    evaluation, Tool execution, HTTP, approval/resumption, argument revision,
    Runtime State commit or persistent audit storage is performed here.
    """
    if not isinstance(original_call, Mapping):
        raise DecisionLinkError("original_call must be a mapping")
    if not isinstance(pd_response, Mapping):
        raise DecisionLinkError("pd_response must be a mapping")
    try:
        call_snapshot, response_snapshot = deepcopy((
            {field: original_call.get(field) for field in _IDS},
            dict(pd_response),
        ))
    except (TypeError, ValueError, RecursionError):
        raise DecisionLinkError("Adapter inputs cannot be copied") from None

    decision = response_snapshot.get("decision")
    # The linker rejects unknown strings as malformed; distinguish them here
    # without changing its contract for existing direct callers.
    if type(decision) is str and decision not in _DECISIONS:
        raise UnsupportedEnforcementDecision(decision)
    linked = link_decision(original_call=call_snapshot, pd_response=response_snapshot)
    if linked["kind"] == "pd_error":
        raise PDDecisionError("PD could not produce a policy decision")
    if linked["kind"] != "decision":
        raise RuntimeError("unexpected linked result kind")

    response = linked["pd_response"]
    for field in ("session_id", "call_id"):
        value = _identifier(response.get(field), f"pd_response.{field}")
        if value != linked["tool_call"][field]:
            raise DecisionLinkError(f"{field} mismatch")
    for field in ("decision_id", "evaluation_id"):
        _identifier(response.get(field), f"pd_response.{field}")

    builders = {
        "ALLOW": build_allow_deny_adapter_result,
        "DENY": build_allow_deny_adapter_result,
        "ESCALATE": build_escalate_adapter_result,
        "TRANSFORM": build_transform_adapter_result,
    }
    return builders[response["decision"]](
        original_call=linked["tool_call"], pd_response=response)
