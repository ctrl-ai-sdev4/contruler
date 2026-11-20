"""OpenAPI documentation for the Runtime API -- DOCUMENTATION ONLY.

Nothing in this module parses or validates a request. The POST body is still
read as raw bytes and checked by `validation.parse_and_validate` (duplicate
JSON keys, NaN/Infinity, UTF-8 incl. lone surrogates, exact field sets, the
256 KiB stream-enforced bound, nesting depth). The schemas below DESCRIBE
that behaviour for Swagger readers; tests assert the description and the
real validator agree. Some raw-bytes rules (duplicate keys, lone surrogates,
the byte bound) cannot be expressed in JSON Schema and are stated in prose.

Examples use only reserved, non-routable placeholders (`example.invalid`,
all-zero ids). No real mail address, message body or token appears here.
"""

from __future__ import annotations

import copy

from .validation import MAX_BODY_BYTES, MAX_NESTING, MAX_RESULT_BODY_BYTES

NOT_PERMISSION = (
    "**Not an execution permission.** `202`, `RECEIVED`, `PROFILE_READY`, "
    "`PEI_READY` and `RESULT_RECORDED` are receipt and progress states of an "
    "evaluation. None of them authorizes running the tool; this API never "
    "returns a decision, verdict or directive. Execution authority belongs to "
    "Enforcement, which is not part of this API.")

API_DESCRIPTION = f"""
ARSF Runtime API, development stages P0-P3: reception, Static Profile supply,
PRE-execution evaluation, and folding a CONFIRMED execution status back into
the session state. It produces evidence (the Policy Evaluation Input, PEI) and
state; it makes no policy decision. `/d1` returns the same PRE's PEI as a
D1 v1.1 request body for the caller to send; this API sends nothing. There is
no Decision Engine and no Enforcement here.

{NOT_PERMISSION}

Docs are disabled by default; they are turned on by `docs_enabled` in
`config/runtime_api.local.json`, `ARSF_API_DOCS=1` or `--docs`
(development/verification). `/docs` is a table of contents with one page per
caller. Storage is in-process memory, single worker, loopback by default.
"""

# ----------------------------------------------------------- shared shapes

_NON_BLANK = {"type": "string", "minLength": 1, "pattern": r"\S"}
_EVAL_ID = {"type": "string", "pattern": "^eval-",
            "examples": ["eval-00000000-0000-0000-0000-000000000000"]}

STATUSES = ["RECEIVED", "RESOLVING_PROFILE", "PROFILE_READY", "EVALUATING",
            "PEI_READY", "RESULT_RECORDED", "FAILED"]
EXECUTIONS = ["EXECUTED", "NOT_EXECUTED", "EXECUTION_UNKNOWN"]

FAILURE_CODES = [
    "UNSUPPORTED_TOOL_ORIGIN", "METADATA_UNAVAILABLE", "TOOL_NOT_IN_METADATA",
    "PROFILE_SUPPLY_UNCONFIGURED", "SUPPLY_OVERLOADED",
    "PROFILE_SERVER_UNAVAILABLE", "PROFILE_BINDING_MISMATCH",
    "PROFILE_INTEGRITY_MISMATCH", "PROFILE_EXPIRED",
    "PROFILE_CATALOGUE_INCOMPLETE", "PROFILE_RESPONSE_INVALID",
    "PROFILE_SUPPLY_ERROR", "SESSION_BUSY", "SESSION_CAPACITY",
    "SESSION_CONTEXT_MISMATCH", "SESSION_TRAJECTORY_LIMIT",
    "EVALUATION_ERROR",
    # Session continuity (2026-11-05, restart protection): refused before any
    # PEI / Decision. LOST: bound to a state generation this server does not
    # hold (server restarted, or the session existed before a restart);
    # REQUIRED: a session start declared for a session this server holds.
    "SESSION_CONTINUITY_LOST", "SESSION_CONTINUITY_REQUIRED",
    "SESSION_REGISTRY_UNAVAILABLE",
    # Catalogue / Profile Schema 1.1 mode only (ARSF_PROFILE_SUPPLY_MODE).
    "CATALOGUE_UNAVAILABLE", "CATALOGUE_BINDING_MISMATCH",
    "SESSION_CATALOGUE_CHANGED"]

_TOOL_MCP = {
    "type": "object", "additionalProperties": False,
    "required": ["origin", "mcp_server_id", "tool_name"],
    "properties": {"origin": {"const": "mcp"},
                   "mcp_server_id": _NON_BLANK, "tool_name": _NON_BLANK}}
_TOOL_BUILT_IN = {
    "type": "object", "additionalProperties": False,
    "required": ["origin", "tool_name"],
    "properties": {"origin": {"const": "built_in"},
                   "tool_name": _NON_BLANK}}

_CONTINUITY = {
    "description": "Exactly one of the two forms (2026-11-05).",
    "oneOf": [
        {"type": "object", "additionalProperties": False,
         "required": ["session_start"],
         "properties": {"session_start": {"const": True}}},
        {"type": "object", "additionalProperties": False,
         "required": ["state_epoch"],
         "properties": {"state_epoch": {"type": "string", "minLength": 1,
                                        "maxLength": 128,
                                        "pattern": "^[!-~]+$"}}}]}

REQUEST_SCHEMA = {
    "title": "M03PreRequest",
    "description": (
        "Exactly six top-level fields (M-0.3). Validated from the RAW BYTES, "
        "not by automatic model parsing. Additionally enforced but not "
        f"expressible here: body <= {MAX_BODY_BYTES} bytes (enforced on the "
        "received stream; 413), no duplicate JSON object keys, no "
        "NaN/Infinity literals, valid UTF-8 without lone surrogates, "
        f"`arguments` nesting depth <= {MAX_NESTING}. Content-Type must be "
        "`application/json` (otherwise 400; a 415 proposal is unsettled). "
        "`arguments` keys pass through untouched. "
        "`context.data_source=LIVE` is accepted syntactically only and is not "
        "treated as proof of provenance or execution. `context.continuity` "
        "(required) declares the session's continuity: `{\"session_start\": "
        "true}` for a session the caller knows no state for, or "
        "`{\"state_epoch\": E}` with the `state_epoch` the caller received in "
        "the receipt of that session's start. A declaration that contradicts "
        "the state this server holds is FAILED at receipt "
        "(SESSION_CONTINUITY_LOST / SESSION_CONTINUITY_REQUIRED), never "
        "evaluated as a new session."),
    "type": "object", "additionalProperties": False,
    "required": ["request_id", "session_id", "call_id", "tool", "arguments",
                 "context"],
    "properties": {
        "request_id": _NON_BLANK,
        "session_id": {**_NON_BLANK,
                       "description": "Idempotency key part 1 (with call_id)."},
        "call_id": {**_NON_BLANK,
                    "description": "Idempotency key part 2 (with session_id)."},
        "tool": {"oneOf": [_TOOL_MCP, _TOOL_BUILT_IN],
                 "description": "`mcp` requires `mcp_server_id`; `built_in` "
                                "must not carry it. `built_in` is received but "
                                "fails P1 with UNSUPPORTED_TOOL_ORIGIN."},
        "arguments": {"type": "object",
                      "description": "Tool arguments, any JSON object. Never "
                                     "echoed in responses or logs."},
        "context": {"type": "object", "additionalProperties": False,
                    "required": ["data_source", "continuity"],
                    "properties": {"data_source": {"enum": ["LIVE",
                                                            "SYNTHETIC"]},
                                   "continuity": _CONTINUITY,
                                   "identity": {
                                       "type": "object", "additionalProperties": False,
                                       "required": ["company_id", "user_id", "device_id"],
                                       "properties": {name: {"type": "string", "minLength": 1, "maxLength": 128}
                                                      for name in ("company_id", "user_id", "device_id")},
                                       "description": "Owner context shared with Metadata Push. Required when ARSF_REQUIRE_IDENTITY=true; never an authentication proof."}}},
    },
}

REQUEST_EXAMPLES = {
    "mcp_synthetic": {
        "summary": "MCP tool call (synthetic placeholders only)",
        "value": {
            "request_id": "req-example-1",
            "session_id": "sess-example-1",
            "call_id": "call-example-1",
            "tool": {"origin": "mcp", "mcp_server_id": "google_workspace",
                     "tool_name": "send_gmail_message"},
            "arguments": {"to": "recipient@example.invalid",
                          "subject": "SYNTHETIC subject",
                          "body": "SYNTHETIC body"},
            "context": {"data_source": "SYNTHETIC",
                        "continuity": {"session_start": True}}}},
    "built_in_synthetic": {
        "summary": "built_in tool (received, then FAILED UNSUPPORTED_TOOL_ORIGIN)",
        "value": {
            "request_id": "req-example-2",
            "session_id": "sess-example-2",
            "call_id": "call-example-2",
            "tool": {"origin": "built_in", "tool_name": "terminal"},
            "arguments": {"command": "pwd"},
            "context": {"data_source": "SYNTHETIC",
                        "continuity": {"session_start": True}}}},
}

ERROR_SCHEMA = {
    "title": "ErrorResponse",
    "type": "object", "additionalProperties": False,
    "required": ["status", "error"],
    "properties": {
        "status": {"const": "FAILED"},
        "request_id": {"type": "string",
                       "description": "Present only when the request was "
                                      "parsed and validated."},
        "error": {"type": "object", "additionalProperties": False,
                  "required": ["code", "message", "retryable"],
                  "properties": {"code": {"type": "string"},
                                 "message": {"type": "string",
                                             "description": "Value-free; "
                                             "never carries input values."},
                                 "retryable": {"type": "boolean"}}}},
}


def _err(code: str, message: str, retryable: bool = False,
         request_id: str | None = None) -> dict:
    body = {"status": "FAILED",
            "error": {"code": code, "message": message, "retryable": retryable}}
    if request_id is not None:
        body["request_id"] = request_id
    return body


def _error_response(description: str, examples: dict) -> dict:
    return {"description": description,
            "content": {"application/json": {
                "schema": ERROR_SCHEMA,
                "examples": {k: {"value": v} for k, v in examples.items()}}}}


RECEIPT_SCHEMA = {
    "title": "EvaluationReceipt",
    "type": "object", "additionalProperties": False,
    "required": ["request_id", "evaluation_id", "session_id", "call_id",
                 "status", "status_url", "state_epoch"],
    "properties": {
        "request_id": {"type": "string"},
        "evaluation_id": _EVAL_ID,
        "session_id": {"type": "string"},
        "call_id": {"type": "string"},
        "status": {"enum": STATUSES,
                   "description": "State at the moment of the response; with "
                                  "a synchronous/cached supply it may already "
                                  "be PEI_READY or FAILED. Never a decision."},
        "status_url": {"type": "string"},
        "state_epoch": {"type": "string",
                        "description": "The state generation of the server "
                                       "that answered (2026-11-05). A caller "
                                       "binds a session to the epoch in the "
                                       "receipt of that session's start and "
                                       "declares it in `context.continuity` "
                                       "on every later PRE of the session."},
        "failure": {"type": "object", "additionalProperties": False,
                    "required": ["code", "retryable"],
                    "properties": {"code": {"enum": FAILURE_CODES},
                                   "retryable": {"type": "boolean"}},
                    "description": "Present only when `status` is FAILED "
                                   "already at receipt."}},
}

STATUS_SCHEMA = {
    "title": "EvaluationStatus",
    "type": "object", "additionalProperties": False,
    "required": ["request_id", "evaluation_id", "session_id", "call_id",
                 "status", "received_at"],
    "properties": {
        "request_id": {"type": "string"},
        "evaluation_id": _EVAL_ID,
        "session_id": {"type": "string"},
        "call_id": {"type": "string"},
        "status": {"enum": STATUSES},
        "received_at": {"type": "string"},
        "failure": {"type": "object", "additionalProperties": False,
                    "required": ["code", "retryable"],
                    "properties": {"code": {"enum": FAILURE_CODES},
                                   "retryable": {"type": "boolean"}},
                    "description": "FAILED only. `retryable` means a NEW "
                                   "request may succeed; replaying the same "
                                   "(session_id, call_id) returns this record."},
        "profile_supply": {
            "type": "object",
            "required": ["catalogue_size", "metadata_hash", "verified_at"],
            "properties": {"catalogue_size": {"type": "integer"},
                           "metadata_hash": {"type": "string"},
                           "verified_at": {"type": "string",
                                           "description": "Same instant as accepted_at, under "
                                                          "its pre-2026-10-30 name. NOT an "
                                                          "independent verification time of "
                                                          "the static content."},
                           "accepted_at": {"type": "string",
                                           "description": "When this evaluation's supply job "
                                                          "accepted the server's catalogue for "
                                                          "use (set per evaluation, also on a "
                                                          "cache hit, which is marked reused)."},
                           "reused": {"type": "boolean"},
                           # Catalogue / Profile Schema 1.1 mode only.
                           "supply_mode": {"const": "catalogue-1.1"},
                           "profile_schema_version": {"const": "1.1"},
                           "catalogue_id": {"type": "string"},
                           "snapshot_id": {"type": "string"}},
            "description": "Safe summary once the supplied catalogue was held. "
                           "In Catalogue 1.1 mode it also names the pinned "
                           "catalogue_id / snapshot_id, and accepted_at (the "
                           "moment ARSF accepted the server's catalogue for "
                           "use; verified_at is the same instant under its "
                           "older name -- ARSF does not verify static content)."},
        "evaluation": {
            "type": "object", "additionalProperties": False,
            "required": ["stage", "pei_fields", "pei_undetermined"],
            "properties": {"stage": {"const": "PRE_EXECUTION"},
                           "pei_fields": {"type": "integer"},
                           "pei_undetermined": {"type": "integer"}},
            "description": "PEI_READY only: counts, never the PEI itself."},
        "result": {
            "type": "object", "additionalProperties": False,
            "required": ["execution", "call_index", "next_state_index"],
            "properties": {"execution": {"enum": EXECUTIONS},
                           "call_index": {"type": "integer"},
                           "next_state_index": {"type": "integer"}},
            "description": "RESULT_RECORDED only: the recorded execution "
                           "status and state indices. Never the result."}},
    "description": "Correlation ids, state and safe diagnostics only. Never "
                   "tool arguments, profiles or the PEI.",
}

_ZERO = "0" * 64
PEI_SCHEMA = {
    "title": "PeiResponse",
    "type": "object", "additionalProperties": False,
    "required": ["request_id", "evaluation_id", "session_id", "call_id",
                 "status", "stage", "policy_evaluation_input"],
    "properties": {
        "request_id": {"type": "string"},
        "evaluation_id": _EVAL_ID,
        "session_id": {"type": "string"},
        "call_id": {"type": "string"},
        "status": {"enum": ["PEI_READY", "RESULT_RECORDED"],
                   "description": "RESULT_RECORDED once the call's result "
                                  "callback was applied; the PEI itself is "
                                  "still the PRE evidence for this call."},
        "stage": {"const": "PRE_EXECUTION"},
        "profile_ref": {
            "type": "object", "additionalProperties": False,
            "required": ["profile_id", "profile_version", "profile_digest"],
            "properties": {"profile_id": {"type": "string"},
                           "profile_version": {"type": "string"},
                           "profile_digest": {"type": "string"},
                           # Catalogue / Profile Schema 1.1 mode only.
                           "profile_schema_version": {"const": "1.1"},
                           "catalogue_id": {"type": "string"},
                           "snapshot_id": {"type": "string"}},
            "description": "The ORIGINAL identifiers the Static Profile "
                           "Server sent, carried as provenance; never "
                           "re-derived or re-checked by ARSF. Catalogue 1.1 "
                           "mode adds the catalogue and snapshot the profile "
                           "belongs to."},
        "policy_evaluation_input": {
            "type": "object",
            "required": ["fields", "namespaces", "undetermined"],
            "properties": {"fields": {"type": "array",
                                      "items": {"type": "object"}},
                           "namespaces": {"type": "array"},
                           "undetermined": {"type": "array",
                                            "items": {"type": "object"}},
                           "source": {"type": "string"},
                           "read": {"type": "string"}},
            "description": "The COMPLETE policy_evaluation_input, verbatim "
                           "from Evaluator.evaluate_call(). It reflects the "
                           "session's state BEFORE this call; it contains no "
                           "result of this call and no verdict."}},
}

PEI_EXAMPLE = {
    "request_id": "req-example-1",
    "evaluation_id": "eval-00000000-0000-0000-0000-000000000000",
    "session_id": "sess-example-1",
    "call_id": "call-example-1",
    "status": "PEI_READY",
    "stage": "PRE_EXECUTION",
    "profile_ref": {"profile_id": "cap-" + _ZERO,
                    "profile_version": "sha256:" + _ZERO,
                    "profile_digest": "sha256:" + _ZERO},
    "policy_evaluation_input": {
        "fields": [], "namespaces": [], "undetermined": [],
        "source": "FORMAT EXAMPLE ONLY -- empty arrays are not a real PEI",
        "read": "FORMAT EXAMPLE ONLY"},
}

HEALTH_SCHEMA = {"type": "object", "additionalProperties": False,
                 "required": ["status"],
                 "properties": {"status": {"const": "UP"}}}

READY_SCHEMA = {
    "title": "Readiness",
    "type": "object", "additionalProperties": False,
    "required": ["status", "dependencies"],
    "properties": {
        "status": {"enum": ["READY", "NOT_READY"]},
        "dependencies": {
            "type": "object", "additionalProperties": False,
            "required": ["evaluation_store", "profile_supply", "decision_source",
                         "session_registry"],
            "properties": {
                "evaluation_store": {"enum": ["READY", "SATURATED"]},
                "profile_supply": {"enum": ["CONFIGURED", "UNCONFIGURED"],
                                   "description": "Diagnostic only; does not "
                                                  "decide readiness."},
                "decision_source": {"enum": ["UNCONFIGURED", "READY", "NOT_READY"],
                                    "description": "Diagnostic only; does not "
                                                   "decide readiness. Without a "
                                                   "READY source every control "
                                                   "read is FAILED."},
                "session_registry": {"enum": ["ENABLED", "DISABLED"],
                                     "description": "Diagnostic only. DISABLED: "
                                                    "ARSF_SESSION_REGISTRY_PATH "
                                                    "is unset, so a session that "
                                                    "existed before a restart of "
                                                    "both this server and its "
                                                    "caller is not told from a "
                                                    "new one (2026-11-05)."}}}},
    "description": "Means exactly: can a NEW evaluation be received now.",
}


def _json(schema: dict, description: str, example=None, examples=None) -> dict:
    content = {"schema": schema}
    if example is not None:
        content["example"] = example
    if examples is not None:
        content["examples"] = {k: {"value": v} for k, v in examples.items()}
    return {"description": description,
            "content": {"application/json": content}}


_RECEIPT_EX = {"request_id": "req-example-1",
               "evaluation_id": "eval-00000000-0000-0000-0000-000000000000",
               "session_id": "sess-example-1", "call_id": "call-example-1",
               "status": "RESOLVING_PROFILE",
               "status_url": "/v1/runtime/evaluations/"
                             "eval-00000000-0000-0000-0000-000000000000",
               "state_epoch": "00000000000000000000000000000000"}

POST_DOC = {
    "summary": "Receive one PRE-execution tool call (M-0.3)",
    "description": (
        "Validates the raw request bytes, stores the request under a "
        "server-issued `evaluation_id`, and for a NEW MCP record starts "
        "profile supply (P1) and PRE evaluation (P2). Same "
        "`(session_id, call_id)` with the same body returns the original "
        "evaluation (idempotent); a different body is 409.\n\n" + NOT_PERMISSION),
    "openapi_extra": {"requestBody": {
        "required": True,
        "content": {"application/json": {"schema": REQUEST_SCHEMA,
                                         "examples": REQUEST_EXAMPLES}}}},
    "responses": {
        202: _json(RECEIPT_SCHEMA, "Received (a RECEIPT, not a permission).",
                   example=_RECEIPT_EX),
        400: _error_response("Request rejected by raw-bytes validation.", {
            "invalid_field": _err("INVALID_REQUEST",
                                  "request: unexpected_or_missing_fields"),
            "duplicate_key": _err("INVALID_REQUEST", "body: duplicate_json_key"),
            "content_type": _err("INVALID_REQUEST",
                                 "content_type: expected_application_json")}),
        409: _error_response("Same (session_id, call_id), different body.", {
            "conflict": _err("IDEMPOTENCY_CONFLICT",
                             "the same (session_id, call_id) was already "
                             "received with a different body; a retry may "
                             "not replace the request it retries",
                             request_id="req-example-1")}),
        413: _error_response(f"Body larger than {MAX_BODY_BYTES} bytes.", {
            "too_large": _err("PAYLOAD_TOO_LARGE", "body: too_large")}),
        503: _error_response("Store saturated (record count or byte budget); "
                             "replays of stored requests still answer.", {
            "store_full": _err("STATE_STORE_UNAVAILABLE",
                               "the development evaluation store is full; no "
                               "stored receipt is evicted and no new "
                               "evaluation is accepted",
                               request_id="req-example-1")}),
    },
}

STATUS_DOC = {
    "summary": "Evaluation state and safe diagnostics",
    "description": "IDs, state, failure code and counts only. Never arguments, "
                   "profiles or the PEI.\n\n" + NOT_PERMISSION,
    "responses": {
        200: _json(STATUS_SCHEMA, "Current state.", examples={
            "pei_ready": {"request_id": "req-example-1",
                          "evaluation_id": "eval-00000000-0000-0000-0000-000000000000",
                          "session_id": "sess-example-1",
                          "call_id": "call-example-1", "status": "PEI_READY",
                          "received_at": "2026-01-01T00:00:00Z",
                          # Default catalogue-1.1 mode. accepted_at and
                          # verified_at are the same instant (see schema).
                          "profile_supply": {"supply_mode": "catalogue-1.1",
                                             "profile_schema_version": "1.1",
                                             "catalogue_id": "cat-" + _ZERO,
                                             "snapshot_id": "snap-" + _ZERO,
                                             "metadata_hash": "sha256:" + _ZERO,
                                             "catalogue_size": 123,
                                             "accepted_at": "2026-01-01T00:00:01Z",
                                             "verified_at": "2026-01-01T00:00:01Z"},
                          "evaluation": {"stage": "PRE_EXECUTION",
                                         "pei_fields": 61,
                                         "pei_undetermined": 32}},
            "failed": {"request_id": "req-example-2",
                       "evaluation_id": "eval-00000000-0000-0000-0000-000000000001",
                       "session_id": "sess-example-2",
                       "call_id": "call-example-2", "status": "FAILED",
                       "received_at": "2026-01-01T00:00:00Z",
                       "failure": {"code": "UNSUPPORTED_TOOL_ORIGIN",
                                   "retryable": False}}}),
        404: _error_response("No evaluation with that id.", {
            "not_found": _err("EVALUATION_NOT_FOUND",
                              "no evaluation with that id")}),
    },
}

PEI_DOC = {
    "summary": "Read the PEI (internal, authenticated)",
    "description": (
        "Returns the COMPLETE policy_evaluation_input once the evaluation is "
        "PEI_READY (and still after RESULT_RECORDED: it remains the PRE "
        "evidence for that call). "
        "**Authentication required:** `Authorization: Bearer <token>` where the "
        "token is the server's configured `ARSF_PEI_AUTH_TOKEN`. Without a "
        "configured token the endpoint is DISABLED (503). Authentication is "
        "checked before the id is looked up, so an unauthenticated caller "
        "cannot learn whether an evaluation exists. This is a development "
        "guard, not the team's operational auth contract (none exists yet).\n\n"
        + NOT_PERMISSION),
    "openapi_extra": {"security": [{"PEIBearerToken": []}]},
    "responses": {
        200: _json(PEI_SCHEMA, "PEI_READY: the verbatim PEI.",
                   example=PEI_EXAMPLE),
        401: _error_response("Missing or wrong bearer token.", {
            "unauthorized": _err("UNAUTHORIZED",
                                 "a valid bearer token is required for PEI "
                                 "access")}),
        404: _error_response("Authenticated, but no evaluation with that id.", {
            "not_found": _err("EVALUATION_NOT_FOUND",
                              "no evaluation with that id")}),
        409: _error_response("No PEI: still in flight (retryable) or failed.", {
            "not_ready": _err("PEI_NOT_READY", "the PEI is not ready yet",
                              retryable=True, request_id="req-example-1"),
            "failed": _err("EVALUATION_FAILED",
                           "this evaluation failed; no PEI was produced",
                           request_id="req-example-2")}),
        503: _error_response("PEI endpoint disabled (no token configured).", {
            "disabled": _err("PEI_ENDPOINT_DISABLED",
                             "the PEI endpoint is not enabled; configure an "
                             "internal auth token to turn it on")}),
    },
}

# ------------------------------------------------------- D1 v1.1 request

_AXES = {"type": "object",
         "additionalProperties": {"type": "array", "items": {"type": "string"}}}
_SHELL = {"type": "object", "required": ["value", "state"],
          "additionalProperties": False,
          "properties": {"value": {}, "state": {"type": "string"},
                         "source": {"type": "string"}, "read": {"type": "string"},
                         "why": {"type": "string"}}}
D1_SCHEMA = {
    "title": "D1Request",
    "description": (
        "The D1 v1.1 request body itself (Evidence Contract v1.1 section 3), "
        "sendable as is. Never contains `subject` (no Host-authenticated "
        "subject reaches ARSF) or `integrity` (no agreed evaluation_digest "
        "rule)."),
    "type": "object", "additionalProperties": False,
    "required": ["request_id", "policy_evaluation_input"],
    "properties": {
        "request_id": {"type": "string", "minLength": 1,
                       "description": "The PRE request's own request_id."},
        "policy_evaluation_input": {
            "type": "object", "additionalProperties": False,
            "required": ["schema_version", "evaluation_id", "session_id",
                         "call_id", "tool", "static_profile_ref",
                         "evidence_view", "authorization", "reach"],
            "properties": {
                "schema_version": {"const": "1.1"},
                "evaluation_id": _EVAL_ID,
                "session_id": {"type": "string", "minLength": 1},
                "call_id": {"type": "string", "minLength": 1},
                "trajectory_index": {
                    "type": "integer", "minimum": 0,
                    "description": "This call's index in state.trajectory "
                                   "numbering, taken at PRE time."},
                "tool": {"type": "object", "additionalProperties": False,
                         "required": ["mcp_server_id", "tool_name"],
                         "properties": {
                             "mcp_server_id": {"type": "string", "minLength": 1},
                             "tool_name": {"type": "string", "minLength": 1}}},
                "static_profile_ref": {
                    "type": "object", "additionalProperties": False,
                    "required": ["profile_id", "profile_version"],
                    "properties": {"profile_id": {"type": "string"},
                                   "profile_version": {"type": "string"},
                                   "profile_digest": {"type": "string"}},
                    "description": "The ORIGINAL identifiers the Static "
                                   "Profile Server sent, carried as provenance "
                                   "(not re-checked by ARSF)."},
                "evidence_view": {
                    "type": "object",
                    "propertyNames": {"enum": [
                        "observed", "schema", "side_effect", "containment",
                        "edge", "invariant", "provenance", "state"]},
                    "additionalProperties": {
                        "type": "object", "additionalProperties": _SHELL},
                    "description": "Every PEI field, nested by its dotted "
                                   "path; each shell byte-for-byte the "
                                   "/pei record minus its `field` key."},
                "authorization": {
                    "type": "object", "additionalProperties": False,
                    "required": ["boundary_id", "boundary_version"],
                    "properties": {
                        "boundary_id": {"type": ["string", "null"]},
                        "boundary_version": {"type": ["string", "null"]},
                        "c_base": {"type": "object",
                                   "description": "Present only when C_base "
                                                  "came from trusted "
                                                  "configuration."}},
                    "description": "boundary_id / boundary_version are null: "
                                   "no trusted configuration states them."},
                "reach": {
                    "type": "object", "additionalProperties": False,
                    "properties": {
                        "c_current": _AXES, "c_projected": _AXES,
                        "would_add": _AXES,
                        "authorization_result": {"type": ["string", "null"]},
                        "unknown_dimensions": {"type": "array",
                                               "items": {"type": "string"}}},
                    "description": "The selected candidate's PRE-time "
                                   "projected transition: would_add = what "
                                   "this call adds to c_current; c_projected "
                                   "= c_current | would_add. Description, "
                                   "not a verdict."}}}},
}

D1_EXAMPLE = {
    "request_id": "req-example-1",
    "policy_evaluation_input": {
        "schema_version": "1.1",
        "evaluation_id": "eval-00000000-0000-0000-0000-000000000000",
        "session_id": "sess-example-1",
        "call_id": "call-example-1",
        "tool": {"mcp_server_id": "example_server",
                 "tool_name": "example_tool"},
        "static_profile_ref": {"profile_id": "cap-" + _ZERO,
                               "profile_version": "sha256:" + _ZERO,
                               "profile_digest": "sha256:" + _ZERO},
        "evidence_view": {"state": {"trajectory": {
            "value": [], "state": "OBSERVED", "source": "SYNTHETIC"}}},
        "authorization": {"boundary_id": None, "boundary_version": None},
        "reach": {"c_current": {"action": []},
                  "c_projected": {"action": ["READ"]},
                  "would_add": {"action": ["READ"]},
                  "unknown_dimensions": ["data"]},
        "trajectory_index": 0},
}

D1_DOC = {
    "summary": "Read the D1 v1.1 request (internal, authenticated)",
    "description": (
        "Returns the D1 v1.1 request body built from THIS evaluation's PRE "
        "evidence: the 200 body is `{request_id, policy_evaluation_input}` "
        "itself, ready to send to the Decision Engine unchanged -- not a "
        "lookup envelope. Available once the evaluation is PEI_READY and "
        "still after RESULT_RECORDED, with the same bytes: it is built only "
        "from values stored at PRE time, never recomputed from the state "
        "after the result. `subject` and `integrity` are omitted.\n\n"
        "**Authentication required:** the same `Authorization: Bearer "
        "<token>` (`ARSF_PEI_AUTH_TOKEN`) as `/pei`, checked before the id "
        "is looked up. ARSF does not send this request anywhere.\n\n"
        + NOT_PERMISSION),
    "openapi_extra": {"security": [{"PEIBearerToken": []}]},
    "responses": {
        200: _json(D1_SCHEMA, "The D1 v1.1 request body.",
                   example=D1_EXAMPLE),
        401: _error_response("Missing or wrong bearer token.", {
            "unauthorized": _err("UNAUTHORIZED",
                                 "a valid bearer token is required for PEI "
                                 "access")}),
        404: _error_response("Authenticated, but no evaluation with that id.", {
            "not_found": _err("EVALUATION_NOT_FOUND",
                              "no evaluation with that id")}),
        409: _error_response(
            "No D1: still in flight (retryable), failed, or a value the D1 "
            "request requires was never supplied.", {
                "not_ready": _err("PEI_NOT_READY", "the PEI is not ready yet",
                                  retryable=True, request_id="req-example-1"),
                "failed": _err("EVALUATION_FAILED",
                               "this evaluation failed; no PEI was produced",
                               request_id="req-example-2"),
                "incomplete": _err("D1_CONTEXT_INCOMPLETE",
                                   "a value the D1 request requires was not "
                                   "supplied for this evaluation",
                                   request_id="req-example-3")}),
        503: _error_response("Endpoint disabled (no PEI token configured).", {
            "disabled": _err("PEI_ENDPOINT_DISABLED",
                             "the PEI endpoint is not enabled; configure an "
                             "internal auth token to turn it on")}),
    },
}

HEALTH_DOC = {"summary": "Process liveness",
              "responses": {200: _json(HEALTH_SCHEMA, "Process is up.",
                                       example={"status": "UP"})}}

READY_DOC = {
    "summary": "Can a NEW evaluation be received now?",
    "description": "Saturation of the store decides it. `profile_supply` and "
                   "`decision_source` are diagnostics and do not decide readiness.",
    "responses": {
        200: _json(READY_SCHEMA, "Ready to receive.", example={
            "status": "READY",
            "dependencies": {"evaluation_store": "READY",
                             "profile_supply": "CONFIGURED",
                             "decision_source": "READY",
                             "session_registry": "ENABLED"}}),
        503: _json(READY_SCHEMA, "Saturated; replays still answer.", example={
            "status": "NOT_READY",
            "dependencies": {"evaluation_store": "SATURATED",
                             "profile_supply": "CONFIGURED",
                             "decision_source": "UNCONFIGURED",
                             "session_registry": "DISABLED"}}),
    },
}

SECURITY_SCHEMES = {
    "PEIBearerToken": {
        "type": "http", "scheme": "bearer",
        "description": "Internal development token (ARSF_PEI_AUTH_TOKEN). "
                       "Not an operational auth contract."},
    "ResultCallbackBearerToken": {
        "type": "http", "scheme": "bearer",
        "description": "Internal development token (ARSF_RESULT_AUTH_TOKEN), "
                       "separate from and required to differ from the PEI "
                       "token. Authenticates a configured caller; it does "
                       "NOT prove that a tool ran, and it is not the "
                       "operational Adapter/Enforcement auth contract."},
    "ControlReadBearerToken": {
        "type": "http", "scheme": "bearer",
        "description": "Internal development token (ARSF_CONTROL_AUTH_TOKEN) "
                       "for the Adapter's control read. Required to differ "
                       "from BOTH the PEI token and the result token: the "
                       "control reader holds neither evidence nor the right "
                       "to record execution facts. Not the operational "
                       "Adapter auth contract."}}

# ------------------------------------------------------- control result

CONTROL_STATUSES = ["PENDING", "READY", "FAILED"]
CONTROL_FAILURE_CODES = [
    "DECISION_SOURCE_UNCONFIGURED", "DECISION_SOURCE_ERROR", "DECISION_TIMEOUT",
    "DECISION_UNAVAILABLE", "DECISION_RESPONSE_INVALID",
    "DECISION_CORRELATION_MISMATCH", "DECISION_LINK_ERROR",
    "ENFORCEMENT_UNAVAILABLE", "ENFORCEMENT_ERROR", "ENFORCEMENT_RESULT_INVALID",
    "ENFORCEMENT_CONFLICT",   # 2026-11-01: another module is loaded as ctrlai_enforcement
    "D1_CONTEXT_INCOMPLETE",
    # ARSF_DECISION_SOURCE=pd-inprocess (runtime_api/pd_inprocess.py)
    "DECISION_SOURCE_NOT_READY", "DECISION_ENGINE_ERROR", "DECISION_INPUT_MUTATED",
    "DECISION_SOURCE_CLOSED",
    # Policy Decision's own error codes, passed through unchanged (stage decision)
    "DECISION_SERVICE_UNAVAILABLE", "INVALID_EVALUATION_INPUT",
    "EVALUATION_VERSION_MISMATCH", "EVALUATION_DIGEST_MISMATCH",
    "UNSUPPORTED_POLICY_INPUT",   # (PD's DECISION_TIMEOUT has the same name as EV's, above)
    # schema 1.0 (2026-11-02): a normal result that is not valid for this call / too large
    "EV_CONTROL_RESULT_INVALID", "EV_CONTROL_RESULT_TOO_LARGE",
    # ARSF_DECISION_SOURCE=pd-inprocess-enforce (2026-11-01; EV-internal codes of the
    # decide_and_enforce boundary). Stage 4: when PD reports why it produced no
    # Decision (enforce.DecisionUnavailable) the failure carries PD's own code above
    # and its retryable; EV_PD_DECISION_UNAVAILABLE only when PD gave no code.
    "EV_DECISION_SOURCE_NOT_READY", "EV_DECISION_SOURCE_CLOSED", "EV_PD_DECISION_UNAVAILABLE",
    "EV_DECISION_INPUT_MUTATED", "EV_EN_LINK_ERROR", "EV_EN_UNSUPPORTED_DECISION",
    "EV_PD_ENFORCE_RETURN_INVALID", "EV_EN_RESULT_INVALID", "EV_PD_RESULT_MISMATCH",
    "EV_PD_ENFORCE_CONFLICT", "EV_PD_ENFORCE_IMPORT_ERROR", "EV_PD_ENFORCE_ERROR"]
_CONTROL_TOOL_CALL = {
    "type": "object", "additionalProperties": False,
    "required": ["request_id", "session_id", "call_id"],
    "properties": {"request_id": _NON_BLANK, "session_id": _NON_BLANK, "call_id": _NON_BLANK},
    "description": "The three ids of the Adapter's ORIGINAL call (its PRE). Not "
                   "the tool or its arguments."}
_COUNT = {"type": "integer", "minimum": 0,
          "description": "A JSON integer >= 0 (a float without fraction such as 50.0 "
                         "is accepted and kept as sent; booleans are not)."}
CONTROL_MESSAGE_SCHEMA = {
    "title": "EscalateMessage",
    "description": (
        "ESCALATE only. PD's wording for the user, passed on unchanged (EV and "
        "the Adapter never rewrite it). `risks` and `unchecked` must not both be "
        "empty. Extra fields are kept as sent."),
    "type": "object", "additionalProperties": True,
    "required": ["title", "risks", "unchecked"],
    "properties": {"title": {"type": "string", "minLength": 1},
                   "risks": {"type": "array", "items": {"type": "string", "minLength": 1}},
                   "unchecked": {"type": "array", "items": {"type": "string", "minLength": 1}}}}
CONTROL_TRANSFORM_SCHEMA = {
    "title": "TransformRequest",
    "description": (
        "TRANSFORM only. PD's revision data for the agent: which argument to "
        "reduce (`target`, null when PD could not name one), the limit and the "
        "current count (optional) and an instruction text. Nobody applies it to "
        "the original arguments; the agent would have to send a NEW call. Extra "
        "fields are kept as sent."),
    "type": "object", "additionalProperties": True,
    "required": ["operation", "target", "max", "instruction"],
    "properties": {"operation": {"enum": ["TARGETS_REDUCE"]},
                   "target": {"type": ["string", "null"]},
                   "max": _COUNT,
                   "current": {**_COUNT, "type": ["integer", "null"]},
                   "instruction": {"type": "string", "minLength": 1}}}


def _normal_result(decision: str, directive: str, extra: str | None, schema: dict | None) -> dict:
    required = ["tool_call", "decision_id", "evaluation_id", "decision", "directive"]
    properties = {"tool_call": _CONTROL_TOOL_CALL, "decision_id": _NON_BLANK,
                  "evaluation_id": _EVAL_ID, "decision": {"const": decision},
                  "directive": {"const": directive}}
    if extra:
        required.append(extra)
        properties[extra] = schema
    return {"title": f"{decision}Result", "type": "object", "additionalProperties": False,
            "required": required, "properties": properties}


CONTROL_RESULT_SCHEMA = {
    "title": "ControlNormalResult",
    "description": (
        "Enforcement's NORMAL control result for this call (EN->Adapter contract "
        "v0.2 as implemented by EN): five common fields + `message` (ESCALATE) "
        "or `transform` (TRANSFORM), never both, no other key. "
        "ALLOW/CONTINUE: continue the original call. DENY/BLOCK: do not run it. "
        "ESCALATE/REQUEST_USER_DECISION: do not run it now; the user would "
        "have to decide (no approval workflow exists yet). "
        "TRANSFORM/REQUEST_REVISION: do not run it; the agent would have to "
        "send a revised NEW call (no revision workflow exists yet). "
        "`decision_id` / `evaluation_id` are trace ids, not an authorization."),
    "oneOf": [_normal_result("ALLOW", "CONTINUE", None, None),
              _normal_result("DENY", "BLOCK", None, None),
              _normal_result("ESCALATE", "REQUEST_USER_DECISION", "message", CONTROL_MESSAGE_SCHEMA),
              _normal_result("TRANSFORM", "REQUEST_REVISION", "transform", CONTROL_TRANSFORM_SCHEMA)]}
CONTROL_FAILURE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["code", "retryable", "stage"],
    "properties": {"code": {"type": "string"},
                   "retryable": {"type": "boolean"},
                   "stage": {"enum": ["evaluation", "decision", "enforcement"]}}}
CONTROL_SCHEMA = {
    "title": "ControlResult",
    "description": (
        "Control envelope, `control_schema_version` \"1.0\" (2026-11-02). "
        "INCOMPATIBLE with the earlier 9-key body (request_id, evaluation_id, "
        "session_id, call_id, control_status, decision, directive, block_reason, "
        "failure), which is no longer served; a client must check the version "
        "and refuse any other. Computed ONCE per evaluation (first read after "
        "PEI_READY, under a per-evaluation lock; memory only, single process) "
        "and then returned unchanged. PENDING: in flight, `result` and "
        "`failure` null -- poll again. READY: `result` is the normal control "
        "result, `failure` null. FAILED: `failure` says which stage failed "
        "(evaluation, decision, enforcement), `result` null -- never an allow. "
        "`evaluation_id` equals the path id and `result.evaluation_id`."),
    "type": "object", "additionalProperties": False,
    "required": ["control_schema_version", "evaluation_id", "control_status", "result", "failure"],
    "properties": {
        "control_schema_version": {"const": "1.0"},
        "evaluation_id": _EVAL_ID,
        "control_status": {"enum": CONTROL_STATUSES},
        "result": {"oneOf": [{"type": "null"}, CONTROL_RESULT_SCHEMA]},
        "failure": {"oneOf": [{"type": "null"}, CONTROL_FAILURE_SCHEMA]}},
    "allOf": [
        {"if": {"properties": {"control_status": {"const": "PENDING"}}},
         "then": {"properties": {"result": {"type": "null"}, "failure": {"type": "null"}}}},
        {"if": {"properties": {"control_status": {"const": "READY"}}},
         "then": {"properties": {"result": {"type": "object"}, "failure": {"type": "null"}}}},
        {"if": {"properties": {"control_status": {"const": "FAILED"}}},
         "then": {"properties": {"result": {"type": "null"}, "failure": {"type": "object"}}}}]}

_CONTROL_EID = "eval-00000000-0000-0000-0000-000000000000"
_CONTROL_CALL = {"request_id": "req-example-1", "session_id": "sess-example-1",
                 "call_id": "call-example-1"}


def _ready(decision: str, directive: str, **extra) -> dict:
    return {"control_schema_version": "1.0", "evaluation_id": _CONTROL_EID,
            "control_status": "READY",
            "result": {"tool_call": dict(_CONTROL_CALL), "decision_id": "dec-example-1",
                       "evaluation_id": _CONTROL_EID, "decision": decision,
                       "directive": directive, **extra},
            "failure": None}


def _not_ready(status: str, failure: dict | None = None) -> dict:
    return {"control_schema_version": "1.0", "evaluation_id": _CONTROL_EID,
            "control_status": status, "result": None, "failure": failure}


CONTROL_EXAMPLES = {
    "pending": _not_ready("PENDING"),
    "allow": _ready("ALLOW", "CONTINUE"),
    "deny": _ready("DENY", "BLOCK"),
    "escalate": _ready("ESCALATE", "REQUEST_USER_DECISION", message={
        "title": "Confirmation is needed before the agent continues.",
        "risks": ["Information opened earlier could be sent to another place."],
        "unchecked": ["Whether an earlier approval exists"]}),
    "transform": _ready("TRANSFORM", "REQUEST_REVISION", transform={
        "operation": "TARGETS_REDUCE", "target": "message_ids", "max": 50, "current": 150,
        "instruction": "This request targets 150 items, but at most 50 are allowed per "
                       "request. Reduce message_ids to 50 or fewer and send the request again."}),
    "unconfigured": _not_ready("FAILED", {"code": "DECISION_SOURCE_UNCONFIGURED",
                                          "retryable": False, "stage": "decision"}),
    "pd_unavailable": _not_ready("FAILED", {"code": "DECISION_SERVICE_UNAVAILABLE",
                                            "retryable": True, "stage": "decision"}),
    "evaluation_failed": _not_ready("FAILED", {"code": "SESSION_BUSY", "retryable": True,
                                               "stage": "evaluation"}),
}
CONTROL_DOC = {
    "summary": "Final control result for one evaluation (Adapter, authenticated)",
    "description": (
        "For the Adapter: after the PRE was received (202) and the "
        "evaluation reached PEI_READY, this read returns the control result "
        "the Contruler side computed for it -- Decision source + the real "
        "Enforcement module -- once per evaluation, and the same body on "
        "every later read. PENDING while the evaluation is in flight.\n\n"
        "**Body: `control_schema_version` \"1.0\" (2026-11-02).** This is an "
        "INCOMPATIBLE change: the earlier 9-key body (decision / directive / "
        "block_reason at the top level, ESCALATE and TRANSFORM answered as "
        "BLOCK) is no longer served. A client that does not know version 1.0 "
        "must refuse the body; the Adapter's guard_control mode was changed "
        "with it and refuses any other version. READY carries Enforcement's "
        "normal result in `result`: ALLOW/CONTINUE, DENY/BLOCK, "
        "ESCALATE/REQUEST_USER_DECISION + `message`, TRANSFORM/REQUEST_REVISION "
        "+ `transform`, each with `tool_call` (the original call's three ids), "
        "`decision_id` and `evaluation_id`. ESCALATE and TRANSFORM are not "
        "rewritten as DENY or BLOCK. Only ALLOW/CONTINUE means 'continue the "
        "original call'; REQUEST_USER_DECISION and REQUEST_REVISION are "
        "instructions -- no approval or revision workflow exists in this "
        "system yet, so a client must not run the original call for them. "
        "For ALLOW/DENY, whose Enforcement result has no trace ids today, the "
        "two ids are the ones of the SAME call's Policy Decision result, after "
        "the ids of both results were matched.\n\n"
        "With NO Decision source configured (the default, ARSF_DECISION_SOURCE "
        "unset) every result is FAILED (DECISION_SOURCE_UNCONFIGURED): "
        "nothing is allowed by default. With ARSF_DECISION_SOURCE=pd-inprocess "
        "or pd-inprocess-enforce the Decision comes from the real Policy "
        "Decision service in this process. When PD produced no Decision the "
        "failure carries PD's own error code (e.g. DECISION_SERVICE_UNAVAILABLE, "
        "DECISION_TIMEOUT, INVALID_EVALUATION_INPUT) and retryable true only when "
        "PD said true; other failures carry EV codes. PD's audit result "
        "(reason, rules, policy version) is kept server-side and is not part of "
        "this body. A normal result that would make the body larger than "
        "16 KiB is FAILED (EV_CONTROL_RESULT_TOO_LARGE), never cut.\n\n"
        "**Authentication required:** `Authorization: Bearer <token>` with "
        "the server's `ARSF_CONTROL_AUTH_TOKEN` (distinct from the PEI and "
        "result tokens). Without a configured token the endpoint is DISABLED "
        "(503). Authentication is checked before the id is looked up. "
        "Development guard only; not the operational Adapter auth "
        "contract.\n\n"
        "This result is a control INSTRUCTION, not an execution fact: the "
        "result callback (`POST .../result`) still has to report what "
        "happened, and no callback is produced by this stage."),
    "openapi_extra": {"security": [{"ControlReadBearerToken": []}]},
    "responses": {
        200: _json(CONTROL_SCHEMA, "The control view (PENDING, READY or FAILED), schema 1.0.",
                   examples=CONTROL_EXAMPLES),
        401: _error_response("Missing or wrong bearer token.", {
            "unauthorized": _err("UNAUTHORIZED",
                                 "a valid bearer token is required for control access")}),
        404: _error_response("Authenticated, but no evaluation with that id.", {
            "not_found": _err("EVALUATION_NOT_FOUND", "no evaluation with that id")}),
        503: _error_response("Endpoint disabled (no control token configured).", {
            "disabled": _err("CONTROL_ENDPOINT_DISABLED",
                             "the control endpoint is not enabled; configure an "
                             "internal auth token to turn it on")}),
    },
}

# ------------------------------------------------------------- P3 result

RESULT_REQUEST_SCHEMA = {
    "title": "ResultCallback",
    "description": (
        "Five required fields and optional user_decision, a DIFFERENT contract from the PRE request. "
        "`execution` is REQUIRED and is never inferred from `result`. "
        "`result` may be any JSON value, including null (`EXECUTED` + null is "
        "valid). Validated from the RAW BYTES: body <= "
        f"{MAX_RESULT_BODY_BYTES} bytes (413), no duplicate JSON object keys, "
        "no NaN/Infinity literals, valid UTF-8 without lone surrogates, "
        f"`result` nesting depth <= {MAX_NESTING}, Content-Type "
        "`application/json`. The result content is never echoed in "
        "responses or logs. Only an `EXECUTED` call's result is read as "
        "execution-result evidence. A result attached to "
        "`NOT_EXECUTED`/`EXECUTION_UNKNOWN` is accepted (it enters the "
        "duplicate-detection fingerprint) but never read: it adds no held "
        "identity, capability or exclusion entry and no result-derived "
        "evidence to later PEIs. Oversized results are refused, never "
        "truncated; `result: null` records only the execution fact. "
        "Identifiers are read from LABELLED text (`Message ID:`, `Thread ID:`, "
        "...). Text-bearing forms read as their text: a string, "
        "`{\"result\": \"<text>\"}`, the google_workspace thread-with-analysis "
        "object `{\"content\", \"analysis\"}` (also wrapped in `result` or as "
        "its JSON string), and a list of MCP text blocks. A bare JSON "
        "`{\"id\": ...}` is not read as an identifier."),
    "type": "object", "additionalProperties": False,
    "required": ["request_id", "session_id", "call_id", "execution", "result"],
    "properties": {
        "user_decision": {"enum": ["ALLOW", "DENY"], "description": "Explicit Adapter-reported human choice for this call."},
        "request_id": _NON_BLANK,
        "session_id": {**_NON_BLANK,
                       "description": "Must equal the PRE request's."},
        "call_id": {**_NON_BLANK, "description": "Must equal the PRE request's."},
        "execution": {"enum": EXECUTIONS},
        "result": {"description": "Any JSON value, or null."}},
}

RESULT_REQUEST_EXAMPLES = {
    "executed": {
        "summary": "EXECUTED with a (synthetic) send_gmail_message result, "
                   "in its structuredContent form",
        "value": {"request_id": "req-result-example-1",
                  "session_id": "sess-example-1", "call_id": "call-example-1",
                  "execution": "EXECUTED",
                  "result": {"result": "Email sent! Message ID: "
                                        "message-example-1"}}},
    "executed_null": {
        "summary": "EXECUTED, nothing returned",
        "value": {"request_id": "req-result-example-2",
                  "session_id": "sess-example-1", "call_id": "call-example-1",
                  "execution": "EXECUTED", "result": None}},
    "not_executed": {
        "summary": "NOT_EXECUTED (attempt evidence only)",
        "value": {"request_id": "req-result-example-3",
                  "session_id": "sess-example-1", "call_id": "call-example-1",
                  "execution": "NOT_EXECUTED", "result": None}},
}

RESULT_RESPONSE_SCHEMA = {
    "title": "ResultRecorded",
    "type": "object", "additionalProperties": False,
    "required": ["request_id", "evaluation_id", "session_id", "call_id",
                 "status", "execution", "call_index", "next_state_index",
                 "result_summary"],
    "properties": {
        "request_id": {"type": "string"},
        "evaluation_id": _EVAL_ID,
        "session_id": {"type": "string"},
        "call_id": {"type": "string"},
        "status": {"const": "RESULT_RECORDED"},
        "execution": {"enum": EXECUTIONS},
        "call_index": {"type": "integer",
                       "description": "This call's position, i.e. S(t)'s index."},
        "next_state_index": {"type": "integer",
                             "description": "The index of S(t+1); the "
                                            "session's next call reads it."},
        "result_summary": {
            "type": "object", "additionalProperties": False,
            "required": ["state_advanced_as_executed_fact", "result_present",
                         "result_used_as_evidence", "newly_held_count"],
            "properties": {
                "state_advanced_as_executed_fact": {"type": "boolean"},
                "user_decision": {"enum": ["ALLOW", "DENY"]},
                "result_present": {
                    "type": "boolean",
                    "description": "The callback's `result` field was non-null. "
                                   "A fact about the callback, not about use."},
                "result_used_as_evidence": {
                    "type": "boolean",
                    "description": "The result was read as execution-result "
                                   "evidence: true only for EXECUTED with a "
                                   "non-null result."},
                "newly_held_count": {"type": "integer"}},
            "description": "Counts and flags only; never result content."}},
    "description": "An identical retransmission returns this same body and "
                   "does not advance the state again.",
}

RESULT_DOC = {
    "summary": "Record a CONFIRMED execution status (internal, authenticated)",
    "description": (
        "For the trusted component that actually knows whether the call ran. "
        "Folds the status (and result) into the session state exactly once "
        "via `absorb_result()`: S(t) -> S(t+1); the session's next call is "
        "evaluated against S(t+1). Accepted only when the evaluation is "
        "PEI_READY and is the session's pending call, and `session_id`/"
        "`call_id` match the PRE request. An identical retransmission returns "
        "the same 200 body without advancing the state; a different body for "
        "a recorded evaluation is 409 STATE_CONFLICT.\n\n"
        "**Authentication required:** `Authorization: Bearer <token>` with "
        "the server's `ARSF_RESULT_AUTH_TOKEN` (distinct from the PEI token). "
        "Without a configured token the endpoint is DISABLED (503). "
        "Authentication is checked before the body is read and before the id "
        "is looked up. Development guard only: it does not prove execution "
        "and is not the operational auth contract.\n\n" + NOT_PERMISSION),
    "openapi_extra": {
        "security": [{"ResultCallbackBearerToken": []}],
        "requestBody": {"required": True, "content": {"application/json": {
            "schema": RESULT_REQUEST_SCHEMA,
            "examples": RESULT_REQUEST_EXAMPLES}}}},
    "responses": {
        200: _json(RESULT_RESPONSE_SCHEMA, "Recorded (or identical replay).",
                   example={"request_id": "req-result-example-1",
                            "evaluation_id": "eval-00000000-0000-0000-0000-000000000000",
                            "session_id": "sess-example-1",
                            "call_id": "call-example-1",
                            "status": "RESULT_RECORDED",
                            "execution": "EXECUTED", "call_index": 0,
                            "next_state_index": 1,
                            "result_summary": {
                                "state_advanced_as_executed_fact": True,
                                "result_present": True,
                                "result_used_as_evidence": True,
                                "newly_held_count": 1}}),
        400: _error_response("Callback rejected by raw-bytes validation.", {
            "missing_execution": _err("INVALID_REQUEST",
                                      "result_callback: "
                                      "unexpected_or_missing_fields"),
            "bad_execution": _err("INVALID_REQUEST",
                                  "execution: unsupported_execution"),
            "duplicate_key": _err("INVALID_REQUEST", "body: duplicate_json_key")}),
        401: _error_response("Missing or wrong bearer token.", {
            "unauthorized": _err("UNAUTHORIZED",
                                 "a valid bearer token is required for "
                                 "result callbacks")}),
        404: _error_response("Authenticated, but no evaluation with that id.", {
            "not_found": _err("EVALUATION_NOT_FOUND",
                              "no evaluation with that id")}),
        409: _error_response("State unchanged: early, failed, mismatched, "
                             "not pending, or conflicting.", {
            "early": _err("PEI_NOT_READY", "the PRE evaluation is not complete",
                          retryable=True, request_id="req-result-example-1"),
            "failed": _err("EVALUATION_FAILED",
                           "this evaluation failed; there is no evaluated "
                           "call to resolve", request_id="req-result-example-1"),
            "identity": _err("IDENTITY_MISMATCH",
                             "session_id/call_id do not match this "
                             "evaluation's PRE request",
                             request_id="req-result-example-1"),
            "conflict": _err("STATE_CONFLICT",
                             "a different result was already recorded for "
                             "this evaluation",
                             request_id="req-result-example-1")}),
        413: _error_response(f"Body larger than {MAX_RESULT_BODY_BYTES} bytes.", {
            "too_large": _err("PAYLOAD_TOO_LARGE", "body: too_large")}),
        503: _error_response("Result endpoint disabled (no token configured).", {
            "disabled": _err("RESULT_ENDPOINT_DISABLED",
                             "the result callback endpoint is not enabled; "
                             "configure an internal auth token to turn it on")}),
    },
}


def finalize_openapi(schema: dict) -> dict:
    """Post-process FastAPI's generated document so it says only true things.

    FastAPI adds a 422 'Validation Error' response to any route with a path
    parameter. This API never returns 422 (request errors are 400 from the
    raw-bytes validator; an unknown id is 404), so those entries and their
    component schemas are removed. The PEI bearer scheme is registered.
    """
    for methods in schema.get("paths", {}).values():
        for operation in methods.values():
            operation.get("responses", {}).pop("422", None)
    # FastAPI renders the document with exclude_none, which silently deletes
    # `"result": null` from the P3 examples -- the very case they exist to
    # show. Put the request examples back verbatim.
    for path, examples in (
            ("/v1/runtime/evaluations", REQUEST_EXAMPLES),
            ("/v1/runtime/evaluations/{evaluation_id}/result",
             RESULT_REQUEST_EXAMPLES)):
        operation = schema.get("paths", {}).get(path, {}).get("post")
        if operation is not None:
            operation["requestBody"]["content"]["application/json"][
                "examples"] = copy.deepcopy(examples)
    # Same exclude_none problem for the D1 example's required null keys
    # (authorization.boundary_id / boundary_version).
    operation = schema.get("paths", {}).get(
        "/v1/runtime/evaluations/{evaluation_id}/d1", {}).get("get")
    if operation is not None:
        operation["responses"]["200"]["content"]["application/json"][
            "example"] = copy.deepcopy(D1_EXAMPLE)
    components = schema.setdefault("components", {})
    schemas = components.get("schemas", {})
    for name in ("HTTPValidationError", "ValidationError"):
        schemas.pop(name, None)
    if not schemas:
        components.pop("schemas", None)
    components["securitySchemes"] = SECURITY_SCHEMES
    return schema
