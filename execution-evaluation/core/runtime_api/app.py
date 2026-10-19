"""The FastAPI application: four endpoints, receipt semantics, no verdicts.

Error bodies follow the design doc's one error shape (§8):
{"request_id", "evaluation_id"?, "status": "FAILED", "error": {code, message,
retryable}} -- with `evaluation_id` only when one exists. `message` never
carries input values; `error.field`/`error.reason` are safe labels.

A 202 here is a RECEIPT. No `decision`, no `directive`, no permission to
execute is ever present in a response, and the only statuses this stage can
truthfully report are RECEIVED (stored) and FAILED (inside an error body).
"""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .store import (EvaluationStore, IdempotencyConflict, StoreFull,
                    UnknownEvaluation)
from .validation import MAX_BODY_BYTES, RequestRejected, parse_and_validate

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


def create_app(store: EvaluationStore | None = None) -> FastAPI:
    store = store if store is not None else EvaluationStore()
    app = FastAPI(title="ARSF Runtime API (stage P0: reception only)",
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store = store

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "UP"}

    @app.get("/readyz")
    def readyz() -> JSONResponse:
        # /readyz answers exactly one question: can a NEW evaluation be
        # received right now? P0's only dependency is the in-memory store,
        # so the answer is its saturation state. A saturated store still
        # answers idempotent replays (same body -> the original
        # evaluation_id) and status reads; only NEW receipts are refused
        # with 503 STATE_STORE_UNAVAILABLE -- and /readyz says so instead
        # of claiming READY.
        if store.accepting_new():
            return JSONResponse({"status": "READY",
                                 "dependencies": {"evaluation_store": "READY"}})
        return JSONResponse(
            {"status": "NOT_READY",
             "dependencies": {"evaluation_store": "SATURATED"}},
            status_code=503)

    @app.post(ENDPOINT, status_code=202)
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
            record, created = store.receive(body)
        except IdempotencyConflict as exc:
            logger.info("idempotency conflict: session/call already received "
                        "with a different body")
            return _error(409, "IDEMPOTENCY_CONFLICT", str(exc),
                          request_id=body["request_id"])
        except StoreFull as exc:
            logger.warning("evaluation store full: new PRE request refused")
            return _error(503, "STATE_STORE_UNAVAILABLE", str(exc),
                          request_id=body["request_id"])
        # Server-made values only: evaluation_id, status, created/replayed.
        # Tool names, MCP server ids and every other caller-supplied string
        # stay out of the log -- they can carry anything, newlines included.
        logger.info("PRE %s: evaluation %s (%s)",
                    "received" if created else "replayed",
                    record.evaluation_id, record.status)
        return JSONResponse({
            "request_id": record.request_id,
            "evaluation_id": record.evaluation_id,
            "session_id": record.session_id,
            "call_id": record.call_id,
            "status": record.status,
            "status_url": f"{ENDPOINT}/{record.evaluation_id}",
        }, status_code=202)

    @app.get(ENDPOINT + "/{evaluation_id}")
    def status(evaluation_id: str) -> JSONResponse:
        try:
            record = store.get(evaluation_id)
        except UnknownEvaluation:
            return _error(404, "EVALUATION_NOT_FOUND",
                          "no evaluation with that id")
        return JSONResponse(record.public_view())

    return app
