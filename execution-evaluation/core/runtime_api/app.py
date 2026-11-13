"""The FastAPI application: receipt semantics, evidence reads, no verdicts.

`GET .../{id}/d1` serves the SAME PRE's PEI as the D1 v1.1 request body
(runtime_api/d1.py), under the PEI read token; it is evidence for the caller
to send, never a decision, and this API does not send it.

Error bodies follow the design doc's one error shape (§8):
{"request_id", "evaluation_id"?, "status": "FAILED", "error": {code, message,
retryable}} -- with `evaluation_id` only when one exists. `message` never
carries input values; `error.field`/`error.reason` are safe labels.

A 202 here is a RECEIPT. No `decision`, no `directive`, no permission to
execute is ever present in a PRE/status/PEI/D1/result response.

`GET .../{id}/control` (2026-10-30, runtime_api/control.py) is the ONE place a
control result is served: the Decision for this evaluation's D1 and the
Enforcement directive, computed once per evaluation after PEI_READY, behind its
own token (ARSF_CONTROL_AUTH_TOKEN). With no Decision source configured it is
always FAILED, never an allow; with ARSF_DECISION_SOURCE=pd-inprocess or
pd-inprocess-enforce the Decision comes from the real Policy Decision service
in this process. Since 2026-11-02 the body is the versioned envelope
(control_schema_version "1.0") carrying EN's normal result for all four
Decisions (runtime_api/control.py).
"""

from __future__ import annotations

import hmac
import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from . import docs_views
from . import openapi_docs as docs
from .d1 import D1ContextError, build_d1
from .receipt import build_receipt
from .engine import EvaluationEngine, ResultRejected, engine_from_environment
from .store import (EvaluationStore, IdempotencyConflict, StoreFull,
                    UnknownEvaluation)
from .catalogue_supply import CatalogueSupplier, supplier_from_environment
from .control import ControlCoordinator, control_from_environment
from .supply import ProfileSupplier
from .validation import (MAX_BODY_BYTES, MAX_RESULT_BODY_BYTES, RequestRejected,
                         parse_and_validate, parse_and_validate_result)

#: Trusted internal auth for the PEI read endpoint. The PEI can carry
#: sensitive observations, so without a configured token the endpoint is
#: DISABLED (503), never open. With a token, a request must present it as
#: `Authorization: Bearer <token>`. This is a development guard, not the
#: team's operational auth contract, which does not exist yet.
ENV_PEI_TOKEN = "ARSF_PEI_AUTH_TOKEN"

#: Trusted internal auth for the P3 result callback -- a WRITE of execution
#: facts into session state, so it has its OWN token, separate from (and
#: required to differ from) the PEI read token: a PEI reader must not be able
#: to forge what ran. Unset = endpoint DISABLED (503). A development guard: it
#: authenticates a configured caller, it does not prove the call ran, and it
#: is not the operational Adapter/Enforcement auth contract (none exists yet).
ENV_RESULT_TOKEN = "ARSF_RESULT_AUTH_TOKEN"

#: Trusted internal auth for the CONTROL read (`GET .../{id}/control`): the
#: Adapter's token. It is a THIRD credential on purpose -- the Adapter needs
#: neither the PEI (evidence) nor the right to record execution facts, so it
#: must not hold those tokens; conversely a PEI reader must not read control
#: results. Required to differ from both. Unset = endpoint DISABLED (503).
#: Development guard, not the operational Adapter auth contract.
ENV_CONTROL_TOKEN = "ARSF_CONTROL_AUTH_TOKEN"

#: OpenAPI / Swagger UI. DISABLED by default; enabled only for development or
#: verification with ARSF_API_DOCS=1 (or create_app(enable_docs=True)). The
#: docs describe the API; they never replace the raw-bytes validator.
ENV_API_DOCS = "ARSF_API_DOCS"
_TRUTHY = {"1", "true", "yes", "on"}

logger = logging.getLogger("arsf.runtime_api")

ENDPOINT = "/v1/runtime/evaluations"


async def read_body_limited(request: Request, limit: int = MAX_BODY_BYTES) -> bytes:
    """Read the body WHILE enforcing the bound, never after.

    A declared Content-Length above the bound is refused before any read, and
    the bound is enforced on the bytes actually received as well -- a header
    is a claim, not a measurement. Reading stops at the first chunk that
    would cross the bound; that chunk is never appended to the
    accumulation buffer.
    """
    declared = request.headers.get("content-length")
    if declared is not None:
        # Parse FIRST, decide SECOND: RequestRejected is a ValueError, so a
        # refusal raised inside the int() try block would be swallowed by its
        # own except clause and downgraded to the wrong error.
        try:
            declared_length = int(declared)
        except ValueError:
            raise RequestRejected("INVALID_REQUEST", "content_length",
                                  "not_an_integer") from None
        if declared_length > limit:
            raise RequestRejected("PAYLOAD_TOO_LARGE", "body", "too_large",
                                  http_status=413)
    received = bytearray()
    async for chunk in request.stream():
        # Decide BEFORE appending: a chunk that would carry the total past
        # the bound is refused without ever entering this accumulation
        # buffer. The bound governs what THIS function buffers; the chunk
        # object the network layer already produced is outside it.
        if len(chunk) > limit - len(received):
            raise RequestRejected("PAYLOAD_TOO_LARGE", "body", "too_large",
                                  http_status=413)
        received.extend(chunk)
    return bytes(received)


def _error(status: int, code: str, message: str, *, request_id: str | None = None,
           retryable: bool = False) -> JSONResponse:
    body: dict = {"status": "FAILED",
                  "error": {"code": code, "message": message,
                            "retryable": retryable}}
    if request_id is not None:
        body["request_id"] = request_id
    return JSONResponse(body, status_code=status)


def create_app(store: EvaluationStore | None = None,
               supplier: ProfileSupplier | CatalogueSupplier | None = None,
               engine: EvaluationEngine | None = None,
               *, pei_auth_token: str | None = None,
               result_auth_token: str | None = None,
               control: ControlCoordinator | None = None,
               control_auth_token: str | None = None,
               enable_evaluation: bool = True,
               enable_docs: bool | None = None,
               state_environ=None) -> FastAPI:
    import os
    store = store if store is not None else EvaluationStore()
    # The control coordinator (runtime_api/control.py): Decision source +
    # the real Enforcement module. ARSF_DECISION_SOURCE selects the source
    # (unset = unconfigured -> every control read is FAILED
    # DECISION_SOURCE_UNCONFIGURED, never an allow by default; pd-inprocess =
    # the real Policy Decision service, runtime_api/pd_inprocess.py).
    control = control if control is not None else control_from_environment()
    # ARSF_PROFILE_SUPPLY_MODE selects the supplier; unset = the Catalogue
    # 1.1 CatalogueSupplier (catalogue_supply.py); resolve-1.0 is explicit
    # legacy.
    supplier = supplier if supplier is not None else supplier_from_environment()
    engine = engine if engine is not None else engine_from_environment()
    from .postgres_backend import configure
    store, engine, supplier, control, state_db = configure(
        os.environ if state_environ is None else state_environ,
        store, engine, supplier, control)
    # P1 hands every PROFILE_READY record to P2's engine, unless evaluation is
    # disabled (supply-only mode, used by the P1-layer tests).
    if enable_evaluation:
        supplier.on_profile_ready = engine.on_profile_ready
    if pei_auth_token is None:
        pei_auth_token = (os.environ.get(ENV_PEI_TOKEN) or "").strip() or None
    if result_auth_token is None:
        result_auth_token = (os.environ.get(ENV_RESULT_TOKEN) or "").strip() or None
    if (pei_auth_token is not None and result_auth_token is not None
            and hmac.compare_digest(pei_auth_token, result_auth_token)):
        raise ValueError(
            f"{ENV_PEI_TOKEN} and {ENV_RESULT_TOKEN} must differ: reading a "
            "PEI must not grant the right to record execution facts")
    if control_auth_token is None:
        control_auth_token = (os.environ.get(ENV_CONTROL_TOKEN) or "").strip() or None
    for other_name, other in ((ENV_PEI_TOKEN, pei_auth_token),
                              (ENV_RESULT_TOKEN, result_auth_token)):
        if (control_auth_token is not None and other is not None
                and hmac.compare_digest(control_auth_token, other)):
            raise ValueError(
                f"{ENV_CONTROL_TOKEN} and {other_name} must differ: the control "
                "reader (Adapter) must hold neither the PEI read token nor the "
                "result write token")
    if enable_docs is None:
        enable_docs = (os.environ.get(ENV_API_DOCS) or "").strip().lower() in _TRUTHY
    app = FastAPI(title="ARSF Runtime API (development: reception, profile "
                        "supply, PRE evaluation, PEI/D1 reads, result "
                        "callback; no verdicts)",
                  version="P3-dev",
                  description=docs.API_DESCRIPTION,
                  # /docs is the audience table of contents (docs_views);
                  # the full /openapi.json stays where it always was.
                  docs_url=None,
                  openapi_url="/openapi.json" if enable_docs else None,
                  redoc_url=None)

    _generate_openapi = app.openapi

    def openapi() -> dict:
        if app.openapi_schema is None:
            app.openapi_schema = docs.finalize_openapi(_generate_openapi())
        return app.openapi_schema

    app.openapi = openapi
    if enable_docs:
        docs_views.install(app, openapi)
    app.state.store = store
    app.state.supplier = supplier
    app.state.engine = engine
    app.state.control = control
    app.state.state_db = state_db
    app.state.state_backend = 'postgres' if state_db is not None else 'memory'
    if state_db is not None:
        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def runtime_lifespan(application):
            supplier.start()
            try:
                yield
            finally:
                await run_in_threadpool(supplier.close)

        app.router.lifespan_context = runtime_lifespan
    from .postgres_db import StateUnavailable
    from .state_codec import SnapshotError

    async def state_failure(request, exc):
        return _error(503, 'STATE_STORE_UNAVAILABLE',
                      'Runtime state could not be loaded or committed', retryable=True)

    async def snapshot_failure(request, exc):
        return _error(409, 'STATE_SNAPSHOT_UNSUPPORTED',
                      'Runtime snapshot is not compatible with this server')

    async def session_failure(request, exc):
        return _error(409, exc.code, 'Runtime session state cannot be continued')

    app.add_exception_handler(StateUnavailable, state_failure)
    app.add_exception_handler(SnapshotError, snapshot_failure)
    from .session_lifecycle import SessionStateError
    app.add_exception_handler(SessionStateError, session_failure)

    @app.get("/healthz", response_model=None, **docs.HEALTH_DOC)
    def healthz() -> dict:
        return {"status": "UP"}

    @app.get("/readyz", response_model=None, **docs.READY_DOC)
    def readyz() -> JSONResponse:
        # /readyz answers exactly one question: can a NEW evaluation be
        # received right now? P0's only dependency is the in-memory store,
        # so the answer is its saturation state. A saturated store still
        # answers idempotent replays (same body -> the original
        # evaluation_id) and status reads; only NEW receipts are refused
        # with 503 STATE_STORE_UNAVAILABLE -- and /readyz says so instead
        # of claiming READY.
        # The profile_supply entry is a DIAGNOSTIC: an unconfigured
        # Profile Server does not stop reception (new MCP evaluations are
        # still received -- and then FAIL honestly with
        # PROFILE_SUPPLY_UNCONFIGURED), so it does not flip readiness.
        # decision_source is a diagnostic in the same way: without a ready
        # Decision source every control read is FAILED (no tool runs), but
        # evaluations are still received.
        # session_registry (2026-11-05) is a diagnostic too: DISABLED means
        # a session that existed before a restart of both this server and
        # its caller is not told from a new one (engine.py). The state
        # epoch itself is NOT served here: a caller learns it only from the
        # receipt of the session it started, never by asking the server.
        supply_state = "CONFIGURED" if supplier.configured else "UNCONFIGURED"
        source_state = control.source_state
        registry_state = engine.session_registry.state
        if store.accepting_new():
            return JSONResponse({"status": "READY",
                                 **({'state_backend': 'postgres', 'runtime_schema_version': state_db.MIGRATIONS[-1][0]}
                                    if state_db is not None else {}),
                                 "dependencies": {"evaluation_store": "READY",
                                                  "profile_supply": supply_state,
                                                  "decision_source": source_state,
                                                  "session_registry": registry_state}})
        return JSONResponse(
            {"status": "NOT_READY",
             **({'state_backend': 'postgres', 'runtime_schema_version': state_db.MIGRATIONS[-1][0]}
                if state_db is not None else {}),
             "dependencies": {"evaluation_store": "SATURATED",
                              "profile_supply": supply_state,
                              "decision_source": source_state,
                              "session_registry": registry_state}},
            status_code=503)

    @app.post(ENDPOINT, status_code=202, response_model=None, **docs.POST_DOC)
    async def receive(request: Request) -> JSONResponse:
        try:
            raw = await read_body_limited(request)
            body = parse_and_validate(raw, request.headers.get("content-type"))
        except RequestRejected as exc:
            # The request may be unparsed here, so no request_id is echoed:
            # echoing an unvalidated value would put input into an error body.
            logger.info("rejected PRE request: %s (%s)", exc.code, exc)
            return _error(exc.http_status, exc.code, str(exc))
        try:
            record, created = await run_in_threadpool(store.receive, body)
        except IdempotencyConflict as exc:
            logger.info("idempotency conflict: session/call already received "
                        "with a different body")
            return _error(409, "IDEMPOTENCY_CONFLICT", str(exc),
                          request_id=body["request_id"])
        except StoreFull as exc:
            logger.warning("evaluation store full: new PRE request refused")
            return _error(503, "STATE_STORE_UNAVAILABLE", str(exc),
                          request_id=body["request_id"])
        if created and record.status != 'FAILED':
            # Session continuity (2026-11-05): a declaration that contradicts
            # the state held here is refused NOW -- no supply job, no PEI, no
            # Decision -- and the receipt says why. The same decision is taken
            # again, atomically with session creation, before any evaluation
            # (engine.on_profile_ready), so this is a fast path, not the guard.
            from .owner_identity import session_key
            problem = await run_in_threadpool(engine.continuity_problem,
                session_key(
                    body["session_id"], body["context"].get("identity")),
                body["context"]["continuity"])
            if problem is not None:
                await run_in_threadpool(store.fail_evaluation, record.evaluation_id, problem)
                record = await run_in_threadpool(store.get, record.evaluation_id)
                logger.warning("PRE refused: evaluation %s (FAILED, %s)",
                               record.evaluation_id, problem)
            else:
                # Exactly one supply job per stored record. A replay returns
                # the original record (created=False) and never reaches this.
                supplier.dispatch(store, record)
                record = await run_in_threadpool(store.get, record.evaluation_id)
        # Server-made values only: evaluation_id, status, created/replayed.
        # Tool names, MCP server ids and every other caller-supplied string
        # stay out of the log -- they can carry anything, newlines included.
        logger.info("PRE %s: evaluation %s (%s)",
                    "received" if created else "replayed",
                    record.evaluation_id, record.status)
        receipt = {
            "request_id": record.request_id,
            "evaluation_id": record.evaluation_id,
            "session_id": record.session_id,
            "call_id": record.call_id,
            "status": record.status,
            "status_url": f"{ENDPOINT}/{record.evaluation_id}",
            # The generation that answered. A caller binds a session to it
            # from the receipt of that session's start and declares it on
            # every later PRE; it is never re-fetched or re-bound.
            "state_epoch": await run_in_threadpool(engine.epoch_for, record)
                           if hasattr(engine, 'epoch_for') else engine.state_epoch,
        }
        if record.status == "FAILED" and record.failure is not None:
            # Only a FAILED receipt carries its code (value-free), so the
            # caller can tell a continuity refusal from a supply failure
            # without a second round trip.
            receipt["failure"] = dict(record.failure)
        return JSONResponse(receipt, status_code=202)

    @app.get(ENDPOINT + "/{evaluation_id}", response_model=None,
             **docs.STATUS_DOC)
    def status(evaluation_id: str) -> JSONResponse:
        try:
            record = store.get(evaluation_id)
        except UnknownEvaluation:
            return _error(404, "EVALUATION_NOT_FOUND",
                          "no evaluation with that id")
        return JSONResponse(record.public_view())

    @app.get(ENDPOINT + "/{evaluation_id}/pei", response_model=None,
             **docs.PEI_DOC)
    def pei(evaluation_id: str, request: Request) -> JSONResponse:
        # Auth FIRST, before confirming the evaluation even exists: an
        # unauthenticated caller learns nothing, not even existence.
        if pei_auth_token is None:
            return _error(503, "PEI_ENDPOINT_DISABLED",
                          "the PEI endpoint is not enabled; configure an "
                          "internal auth token to turn it on")
        if not _bearer_ok(request, pei_auth_token):
            return _error(401, "UNAUTHORIZED",
                          "a valid bearer token is required for PEI access")
        try:
            record = store.get(evaluation_id)
        except UnknownEvaluation:
            return _error(404, "EVALUATION_NOT_FOUND",
                          "no evaluation with that id")
        if record.status == "FAILED":
            return _error(409, "EVALUATION_FAILED",
                          "this evaluation failed; no PEI was produced",
                          request_id=record.request_id)
        if record.status not in ("PEI_READY", "RESULT_RECORDED") \
                or record.pei is None:
            # RECEIVED / RESOLVING_PROFILE / PROFILE_READY / EVALUATING: still
            # in flight. A distinct, safe, retryable "not ready".
            return _error(409, "PEI_NOT_READY",
                          "the PEI is not ready yet", request_id=record.request_id,
                          retryable=True)
        body = {"request_id": record.request_id,
                "evaluation_id": record.evaluation_id,
                "session_id": record.session_id,
                "call_id": record.call_id,
                "status": record.status,
                "stage": (record.evaluation_summary or {}).get("stage"),
                # The COMPLETE policy_evaluation_input, verbatim. No verdict,
                # no directive, no execution result is ever added here.
                "policy_evaluation_input": record.pei}
        if record.profile_ref is not None:
            body["profile_ref"] = dict(record.profile_ref)
        return JSONResponse(body)

    @app.get(ENDPOINT + "/{evaluation_id}/d1", response_model=None,
             **docs.D1_DOC)
    def d1(evaluation_id: str, request: Request) -> JSONResponse:
        # The SAME guard as /pei, in the same order: the body carries the
        # same evidence. Auth before lookup, so an unauthenticated caller
        # cannot even learn whether the evaluation exists.
        if pei_auth_token is None:
            return _error(503, "PEI_ENDPOINT_DISABLED",
                          "the PEI endpoint is not enabled; configure an "
                          "internal auth token to turn it on")
        if not _bearer_ok(request, pei_auth_token):
            return _error(401, "UNAUTHORIZED",
                          "a valid bearer token is required for PEI access")
        try:
            record = store.get(evaluation_id)
        except UnknownEvaluation:
            return _error(404, "EVALUATION_NOT_FOUND",
                          "no evaluation with that id")
        if record.status == "FAILED":
            return _error(409, "EVALUATION_FAILED",
                          "this evaluation failed; no PEI was produced",
                          request_id=record.request_id)
        if record.status not in ("PEI_READY", "RESULT_RECORDED") \
                or record.pei is None:
            return _error(409, "PEI_NOT_READY",
                          "the PEI is not ready yet", request_id=record.request_id,
                          retryable=True)
        try:
            body = build_d1(record)
        except D1ContextError:
            # A value the D1 contract requires was never supplied (e.g. no
            # original profile reference). Nothing is filled in; not
            # retryable, because waiting will not supply it.
            return _error(409, "D1_CONTEXT_INCOMPLETE",
                          "a value the D1 request requires was not supplied "
                          "for this evaluation", request_id=record.request_id)
        # The body IS the D1 v1.1 request -- {request_id,
        # policy_evaluation_input} -- sendable as is. No status, no decision,
        # no directive is added around it.
        return JSONResponse(body, headers={"Cache-Control": "no-store"})

    @app.get(ENDPOINT + "/{evaluation_id}/control", response_model=None,
             **docs.CONTROL_DOC)
    async def control_read(evaluation_id: str, request: Request) -> JSONResponse:
        # Auth FIRST, as for /pei: an unauthenticated caller learns nothing.
        if control_auth_token is None:
            return _error(503, "CONTROL_ENDPOINT_DISABLED",
                          "the control endpoint is not enabled; configure an "
                          "internal auth token to turn it on")
        if not _bearer_ok(request, control_auth_token):
            return _error(401, "UNAUTHORIZED",
                          "a valid bearer token is required for control access")
        try:
            # The first read of a PEI_READY evaluation computes the control
            # result (Decision source + Enforcement) synchronously, once, under
            # a per-evaluation lock; every later read returns that result.
            body = await run_in_threadpool(control.read, store, evaluation_id)
        except UnknownEvaluation:
            return _error(404, "EVALUATION_NOT_FOUND",
                          "no evaluation with that id")
        result = body.get("result") or {}
        logger.info("control read: evaluation %s (%s%s)", evaluation_id,
                    body["control_status"],
                    f", {result['decision']}/{result['directive']}" if result else "")
        return JSONResponse(body, headers={"Cache-Control": "no-store"})

    @app.get(ENDPOINT + "/{evaluation_id}/receipt", response_model=None,
             include_in_schema=False)
    def receipt_read(evaluation_id: str, request: Request) -> JSONResponse:
        # 2026-11-12 capability receipt (runtime_api/receipt.py): ids, source,
        # profile, S(t) as the D1 carried it (labels and counts only), PD/EN,
        # settlement. Same token and order as /control (auth before lookup);
        # it never triggers the Decision and carries no argument or result.
        if control_auth_token is None:
            return _error(503, "CONTROL_ENDPOINT_DISABLED",
                          "the control endpoint is not enabled; configure an "
                          "internal auth token to turn it on")
        if not _bearer_ok(request, control_auth_token):
            return _error(401, "UNAUTHORIZED",
                          "a valid bearer token is required for receipt access")
        try:
            record = store.get(evaluation_id)
        except UnknownEvaluation:
            return _error(404, "EVALUATION_NOT_FOUND",
                          "no evaluation with that id")
        return JSONResponse(build_receipt(record, control.get(evaluation_id)),
                            headers={"Cache-Control": "no-store"})

    @app.post(ENDPOINT + "/{evaluation_id}/result", response_model=None,
              **docs.RESULT_DOC)
    async def result(evaluation_id: str, request: Request) -> JSONResponse:
        # Auth FIRST -- before the body is read and before the id is looked
        # up -- so an unauthenticated caller learns neither existence nor
        # pending state, and its payload is never processed.
        if result_auth_token is None:
            return _error(503, "RESULT_ENDPOINT_DISABLED",
                          "the result callback endpoint is not enabled; "
                          "configure an internal auth token to turn it on")
        if not _bearer_ok(request, result_auth_token):
            return _error(401, "UNAUTHORIZED",
                          "a valid bearer token is required for result "
                          "callbacks")
        try:
            raw = await read_body_limited(request, MAX_RESULT_BODY_BYTES)
            callback = parse_and_validate_result(
                raw, request.headers.get("content-type"))
        except RequestRejected as exc:
            logger.info("rejected result callback: %s (%s)", exc.code, exc)
            return _error(exc.http_status, exc.code, str(exc))
        try:
            # Off the event loop: absorbing a result runs the Core's result
            # reader under the session lock and can take seconds on adversarial
            # input (see MAX_RESULT_BODY_BYTES); it must not stall every other
            # request while it does.
            response = await run_in_threadpool(engine.apply_result, store,
                                               evaluation_id, callback)
        except UnknownEvaluation:
            return _error(404, "EVALUATION_NOT_FOUND",
                          "no evaluation with that id")
        except ResultRejected as exc:
            logger.info("refused result callback: evaluation %s (%s)",
                        evaluation_id if evaluation_id.isascii()
                        and evaluation_id.isprintable() and len(evaluation_id) <= 64
                        else "<unprintable>", exc.code)
            return _error(exc.http_status, exc.code, str(exc),
                          request_id=callback["request_id"],
                          retryable=exc.retryable)
        return JSONResponse(response, status_code=200)

    return app


def _bearer_ok(request: Request, token: str) -> bool:
    header = request.headers.get("authorization", "")
    scheme, _, presented = header.partition(" ")
    return scheme.lower() == "bearer" and hmac.compare_digest(
        presented.strip().encode("utf-8"), token.encode("utf-8"))
