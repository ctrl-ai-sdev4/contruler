"""Decision Engine HTTP 계층 (ADR-023). 계약: docs/contract/Decision_API_계약_v0.1.md

    DECISION_API_TOKEN=... uvicorn server:create_app --factory --port 8002

처리는 service.DecisionService가 한다. 여기서는 인증, 본문 크기, JSON 파싱만 본다.
"""

from __future__ import annotations

import hmac
import json
import logging

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from service import DecisionService, Settings, error_body

NO_IDS = {"request_id": None, "evaluation_id": None, "session_id": None, "call_id": None}


class _TooLarge(Exception):
    pass


async def _read_limited(request: Request, limit: int) -> bytes:
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > limit:
        raise _TooLarge
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > limit:
            raise _TooLarge
    return bytes(buf)


def _error(code: str, message: str) -> JSONResponse:
    status, body = error_body(code, message, NO_IDS)
    return JSONResponse(body, status_code=status)


def _authorized(request: Request, token: str) -> bool:
    header = request.headers.get("authorization", "")
    scheme, _, value = header.partition(" ")
    return scheme.lower() == "bearer" and hmac.compare_digest(value.encode(), token.encode())


def create_app(service: DecisionService | None = None) -> FastAPI:
    logging.basicConfig(level=logging.INFO)
    svc = service or DecisionService(Settings.from_env())
    app = FastAPI(title="CTRL+AI Decision Engine", version="0.1")
    app.state.service = svc

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "UP"}

    @app.get("/readyz")
    def readyz() -> JSONResponse:
        # 토큰이 없으면 HTTP 요청을 전부 거부하므로 HTTP 서버로서는 준비 안 됨 (계약 2절)
        ready, body = svc.readiness()
        body["checks"]["auth"] = "OK" if svc.settings.api_token else "MISSING"
        if not svc.settings.api_token:
            ready, body["status"] = False, "NOT_READY"
        return JSONResponse(body, status_code=200 if ready else 503)

    @app.post("/v1/decisions/evaluate")
    async def evaluate(request: Request) -> JSONResponse:
        token = svc.settings.api_token
        if not token:
            # 토큰 없이 받는 모드는 두지 않는다 (계약 2절)
            return _error("DECISION_SERVICE_UNAVAILABLE", "서비스 토큰 미설정")
        if not _authorized(request, token):
            return _error("UNAUTHENTICATED", "인증 실패")
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            return _error("INVALID_EVALUATION_INPUT", "Content-Type은 application/json")
        try:
            raw = await _read_limited(request, svc.settings.max_body_bytes)
        except _TooLarge:
            return _error("REQUEST_TOO_LARGE", f"본문 크기 한도 {svc.settings.max_body_bytes} bytes 초과")
        try:
            body = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            return _error("INVALID_EVALUATION_INPUT", "JSON 파싱 실패")
        outcome = await run_in_threadpool(svc.evaluate, body)
        return JSONResponse(outcome.body, status_code=outcome.status)

    return app
