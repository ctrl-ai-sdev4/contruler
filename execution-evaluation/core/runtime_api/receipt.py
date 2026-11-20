"""Per-call capability receipt (2026-11-12): `GET /v1/runtime/evaluations/{id}/receipt`.

One read-only view that links, for ONE evaluation, what is otherwise spread over the
status view, the PEI / D1 (internal token), the control record (Decision source + EN)
and the result callback:

    ids  ->  tool and source  ->  SPS profile  ->  S(t) before the call (as the D1 carried it)
         ->  PD decision and matched rules  ->  EN directive  ->  settlement (execution, ACK indices)

What it deliberately does NOT carry (it is served with the CONTROL token, which an
Adapter holds): the call's arguments, the result content, observation values,
destination addresses, held identifier values. Earlier calls appear only as
`state.trajectory[]` rows reduced to index / source / tool / execution and the
returned SENSITIVITY / CARDINALITY readings (labels and counts, never content);
held identities appear as a count.

S(t+1) of THIS call is not in its own receipt: the engine records it inside the
session. It becomes visible as `state_before.trajectory[call_index]` of the next
evaluation in the same session -- the session receipt is built from that.

Never computes anything: a control result that was not read yet is reported as
`not_read` (the receipt read does not trigger the Decision). In PostgreSQL mode both evaluation and control are read from the durable store;
reading a receipt never recalculates a Decision.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping

RECEIPT_SCHEMA_VERSION = "1.0"

#: trajectory row keys a receipt may show (labels, counts, status -- no content)
TRAJECTORY_KEYS = ("index", "server", "tool", "execution", "returned_sensitivity",
                   "returned_sensitivity_why", "returned_cardinality")
#: PD audit keys a receipt may show (ids, decision, rule ids, policy version)
PD_KEYS = ("decision", "decision_id", "reason_code", "matched_rule_ids", "policy_version",
           "decided_at", "error")
#: EN result keys a receipt may show (the served control result minus message/transform bodies)
EN_KEYS = ("decision", "directive", "decision_id")


def _canonical_sha(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                     allow_nan=False, default=str)
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _fields(pei: Mapping[str, Any] | None) -> dict[str, Mapping[str, Any]]:
    if not isinstance(pei, Mapping) or not isinstance(pei.get("fields"), list):
        return {}
    return {f["field"]: f for f in pei["fields"]
            if isinstance(f, Mapping) and isinstance(f.get("field"), str)}


def _state_before(record) -> dict | None:
    fields = _fields(record.pei)
    if not fields:
        return None
    out: dict[str, Any] = {"trajectory_index": (record.d1_context or {}).get("trajectory_index")}
    trajectory = fields.get("state.trajectory") or {}
    rows = trajectory.get("value") if isinstance(trajectory.get("value"), list) else []
    out["trajectory"] = [{k: row.get(k) for k in TRAJECTORY_KEYS if k in row}
                         for row in rows if isinstance(row, Mapping)]
    held = fields.get("state.held_identities") or {}
    held_value = held.get("value")
    out["held_identities"] = {"count": len(held_value) if isinstance(held_value, (list, dict)) else None,
                              "state": held.get("state")}
    capability = fields.get("state.capability") or {}
    out["capability"] = capability.get("value") if isinstance(capability.get("value"), Mapping) else None
    # which state.* fields the D1 carried, with their evidence state (no values)
    out["d1_state_fields"] = {path: f.get("state") for path, f in sorted(fields.items())
                              if path.startswith("state.")}
    return out


_SIDE_EFFECT_DIMENSIONS = ("state_change", "access_change", "config_change",
                           "execution_effect", "automation_effect", "reversibility")


def _call_evidence(record) -> dict | None:
    """What the D1 said about THIS call's action and side effects (2026-11-19).

    Vocabulary values and evidence states only -- action categories, side-effect
    candidates, the contract that read them. No argument value, no address: the
    destination is reported as a state and a count.
    """
    fields = _fields(record.pei)
    if not fields:
        return None

    def shell(path: str) -> dict:
        f = fields.get(path) or {}
        return {"value": f.get("value"), "state": f.get("state")}

    destination = fields.get("observed.destination") or {}
    targets = fields.get("observed.destination_targets") or {}
    side_effect = {}
    for dimension in _SIDE_EFFECT_DIMENSIONS:
        side_effect[dimension] = {"tool_candidates": shell(f"side_effect.{dimension}_candidates"),
                                  "call_candidates": shell(f"side_effect.call_{dimension}_candidates")}
    return {"actual_action": shell("observed.actual_action"),
            "action_basis": shell("observed.action_basis"),
            "static_action": shell("schema.static_action"),
            "static_action_possible": shell("schema.static_action_possible"),
            "side_effect": side_effect,
            "side_effect_call_basis": shell("side_effect.call_basis"),
            "destination": {"state": destination.get("state"),
                            "domain_count": len(destination["value"]) if isinstance(destination.get("value"), list) else None,
                            "target_count": len(targets["value"]) if isinstance(targets.get("value"), list) else None}}


def _d1_digest(record) -> str | None:
    try:
        from .d1 import build_d1
        return _canonical_sha(build_d1(record))
    except Exception:
        return None


def _tool(record) -> dict:
    tool = dict((record.request or {}).get("tool") or {})
    out = {"origin": record.tool_origin, "tool_name": record.tool_name}
    if record.tool_origin == "mcp":
        out["mcp_server_id"] = record.mcp_server_id
    elif "agent_id" in tool:
        out["agent_id"] = tool.get("agent_id")
    return out


def _decision(control) -> dict:
    if control is None:
        return {"control_status": "not_read"}
    out: dict[str, Any] = {"control_status": control.status, "stage": control.stage}
    if control.failure:
        out["failure"] = {k: control.failure.get(k) for k in ("code", "retryable", "stage")
                          if k in control.failure}
    pd = control.pd if isinstance(control.pd, Mapping) else None
    out["pd"] = {k: pd.get(k) for k in PD_KEYS if k in pd} if pd is not None else None
    result = control.result if isinstance(control.result, Mapping) else None
    out["en"] = {k: result.get(k) for k in EN_KEYS if k in result} if result is not None else None
    return out


def _settlement(record) -> dict | None:
    response = record.result_response
    if not isinstance(response, Mapping):
        return None
    out = {k: response.get(k) for k in ("execution", "call_index", "next_state_index")}
    summary = response.get("result_summary")
    if isinstance(summary, Mapping):
        out["result_summary"] = {k: summary.get(k) for k in (
            "state_advanced_as_executed_fact", "result_present", "result_used_as_evidence",
            "newly_held_count")}
    out["recorded"] = True
    return out


def build_receipt(record, control) -> dict:
    """The receipt body for one evaluation record and its control record (or None)."""
    body = {"receipt_schema_version": RECEIPT_SCHEMA_VERSION,
            "evaluation_id": record.evaluation_id,
            "request_id": record.request_id,
            "session_id": record.session_id,
            "call_id": record.call_id,
            "received_at": record.received_at,
            "status": record.status,
            "identity": dict(record.request.get("context", {}).get("identity") or {}),
            "tool": _tool(record),
            "profile": dict(record.profile_ref) if isinstance(record.profile_ref, Mapping) else None,
            "state_before": _state_before(record),
            "call_evidence": _call_evidence(record),
            "d1_sha256": _d1_digest(record) if record.pei is not None else None,
            "decision": _decision(control),
            "settlement": _settlement(record)}
    if record.failure is not None:
        body["failure"] = {k: record.failure.get(k) for k in ("code", "retryable")}
    return body
