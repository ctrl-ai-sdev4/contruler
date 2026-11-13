"""The D1 v1.1 request for one evaluation: the SAME PRE's PEI, re-spelled.

WHAT THIS MODULE IS. Two small functions on either side of the result
callback:

  * `capture_d1_context(evaluation, ...)` runs at PRE time, inside the same
    session lock and on the same `evaluate_call()` output that produced the
    stored PEI. It keeps the few PRE-time values a D1 request needs beyond the
    PEI and the record's identifiers: `trajectory_index`, the `reach` block,
    and the trusted C_base. Nothing here is computed later from S(t+1).
  * `build_d1(record)` assembles the request with `runtime.pei_d1.to_d1()`
    from ONLY stored values: the verbatim `pei["fields"]`, the record's
    identifiers, the Profile Server's original `profile_ref`, and the
    captured context. It is deterministic: fetching the same evaluation twice
    -- before or after its result callback -- gives the same body.

WHERE EACH VALUE COMES FROM (no value is invented):

  request_id                 the PRE request's own request_id (record)
  evaluation_id              server-issued at reception (record)
  session_id, call_id        the PRE request (record)
  tool.mcp_server_id/name    the PRE request (record)
  static_profile_ref         the ORIGINAL profile_id / profile_version /
                             profile_digest the Static Profile Server sent,
                             carried as provenance (record.profile_ref)
  evidence_view              pei["fields"], nested by `evidence_view_of()`;
                             every shell byte-for-byte the stored record
  trajectory_index           evaluate_call()["call_index"] -- the index this
                             call takes in state.trajectory numbering
  authorization.boundary_*   null: no trusted configuration states them yet
                             (the keys are required; null is the contract's
                             own "not stated")
  authorization.c_base       Boundary.as_record() at PRE time, ONLY when C_base
                             came from trusted configuration; omitted otherwise
  reach.c_current            the selected candidate's PRE-time projected
  reach.would_add            transition (reach/transition.py), all axes:
  reach.c_projected          `current`, `adds` (= would - current) and
                             `projected` (= current | adds), one record
  reach.unknown_dimensions   that candidate's undetermined axes
  reach.authorization_result that candidate's authorization label, ONLY with a
                             configured C_base (against the unconfigured,
                             constrain-nothing boundary the label would read
                             as a statement nobody configured)
  subject                    OMITTED: no Host-authenticated subject reaches ARSF
  integrity                  OMITTED: no agreed evaluation_digest byte rule

WHAT IT IS NOT. A D1 body is evidence addressed to the Decision Engine. It
holds no decision, verdict, directive or execution permission, and ARSF does
not send it anywhere -- the caller does.
"""

from __future__ import annotations

import json
from typing import Any, Mapping

from runtime.pei_d1 import D1Context, D1ContextError, to_d1

__all__ = ["capture_d1_context", "build_d1", "D1ContextError"]


def _json_copy(value: Any) -> Any:
    """A detached, JSON-safe copy: nothing the session mutates later can
    reach a stored D1 context."""
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


def capture_d1_context(evaluation: Mapping[str, Any], *,
                       cbase_configured: bool) -> dict:
    """The PRE-time D1 values, from the evaluate_call() output that also
    produced the PEI. Called once, at PEI_READY; never again for this call."""
    reach_in = evaluation.get("reach") or {}
    candidate = reach_in.get("candidate") or {}
    transition = candidate.get("transition")
    reach: dict[str, Any] = {}
    if isinstance(transition, Mapping):
        capability = transition.get("capability") or {}
        reach["c_current"] = {axis: list(row["current"])
                              for axis, row in sorted(capability.items())}
        reach["c_projected"] = {axis: list(row["projected"])
                                for axis, row in sorted(capability.items())}
        reach["would_add"] = {axis: list(row["adds"])
                              for axis, row in sorted(capability.items())}
    unknown = (candidate.get("evidence") or {}).get("unknown_dimensions")
    if isinstance(unknown, list):
        reach["unknown_dimensions"] = list(unknown)
    if cbase_configured and isinstance(candidate.get("authorization"), str):
        reach["authorization_result"] = candidate["authorization"]
    c_base = reach_in.get("c_base") if cbase_configured else None
    index = evaluation.get("call_index")
    return _json_copy({
        "trajectory_index": index if isinstance(index, int) else None,
        "reach": reach,
        "c_base": c_base if isinstance(c_base, Mapping) else None,
        "boundary_id": None,
        "boundary_version": None,
    })


def build_d1(record) -> dict:
    """The D1 v1.1 request body for a PEI_READY / RESULT_RECORDED record.

    Raises D1ContextError when a value the contract requires was never
    supplied (no stored PEI, no D1 context, no original profile reference, no
    MCP server id) -- the caller answers that as an error, and nothing is
    filled in to make the body look complete.
    """
    pei = record.pei
    context = record.d1_context
    if not isinstance(pei, Mapping) or not isinstance(pei.get("fields"), list):
        raise D1ContextError("no stored PEI fields for this evaluation")
    if not isinstance(context, Mapping):
        raise D1ContextError("no PRE-time D1 context was captured for this "
                             "evaluation")
    ref = record.profile_ref or {}
    d1_context = D1Context(
        request_id=record.request_id,
        evaluation_id=record.evaluation_id,
        session_id=record.session_id,
        call_id=record.call_id,
        mcp_server_id=record.mcp_server_id,
        tool_origin="built_in" if record.tool_origin == "built_in" else "mcp",
        tool_name=record.tool_name,
        profile_id=ref.get("profile_id"),
        profile_version=ref.get("profile_version"),
        profile_digest=ref.get("profile_digest"),
        trajectory_index=context.get("trajectory_index"),
        boundary_id=context.get("boundary_id"),
        boundary_version=context.get("boundary_version"),
        c_base=context.get("c_base"),
        reach=context.get("reach"),
        # subject / evaluation_digest: deliberately never passed.
    )
    body = _json_copy(to_d1(pei["fields"], d1_context))
    owner = record.request.get("context", {}).get("identity")
    if owner is not None:
        from .owner_identity import validate_identity
        body["policy_evaluation_input"]["identity"] = validate_identity(owner)
    return body
