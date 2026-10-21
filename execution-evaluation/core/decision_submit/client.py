"""Submit one ARSF D1 request to the Decision Engine's HTTP API, and check the ACK.

WHAT THIS IS. A small, separate HTTP client for the Decision Engine's
`POST /v1/decisions/evaluate` (Decision API contract v0.1). It exists so an
INTEGRATION CHECK can show that the D1 body ARSF serves at `GET .../{id}/d1`
reaches a real Decision HTTP server unchanged and is accepted. It is kept out
of the Runtime API on purpose:

  * The Decision side's own contract (10.1) makes the Guard Orchestrator's
    in-process call the first-stage integration and the HTTP server a
    stand-alone test path. Who owns the production call is not settled, so
    nothing here is wired into the PRE path, the result callback or any
    Runtime API endpoint. A future Guard coordination layer may reuse
    `submit_d1()`; that is a decision for that layer.
  * The input is the D1 body's BYTES as `/d1` returned them. Nothing is
    re-serialized and nothing is added: no new `request_id`, no `subject`,
    no `integrity`, no boundary value. The bytes are only PARSED, to learn
    the four correlation ids the ACK must echo.

WHAT A SUCCESS MEANS. `ACCEPTED` = HTTP 202, `status: "ACCEPTED"`, and the
four ids (`request_id`, `evaluation_id`, `session_id`, `call_id`) equal to the
submitted D1's. Per the Decision contract (5.0, 6.2) that means the request
was received and a DecisionResult was stored on the Decision side. It does
NOT carry the Decision, it is NOT an ALLOW, and it is NOT permission to run
the tool: the Decision goes to Enforcement, never back to ARSF. An ACK that
does carry a decision-like key is refused as malformed rather than read.

FAILURE IS REPORTED, NEVER PAPERED OVER. Authentication, input rejection,
conflicts, size, service unavailability, Decision-side timeout, transport
failure and a malformed ACK are distinct outcomes. No fake Decision and no
substitute PEI is ever produced. There is NO automatic retry: a caller that
retries must resend the SAME bytes (same `evaluation_id`), which the Decision
server answers idempotently (contract 3.2 / 7.3).

WHAT IS NEVER WRITTEN ANYWHERE. Tokens, the D1 body, tool arguments and the
Decision server's free-text `error.message` (it can quote input) never reach
a log line or a `SubmissionResult`. Only fixed outcome labels, HTTP status,
the Decision's `error.code` (when it is one the contract defines), the four
correlation ids, and the sent body's size and SHA-256.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Mapping
from urllib.parse import quote, urlsplit

import httpx

__all__ = [
    "ACCEPTED", "AUTH_REJECTED", "INPUT_REJECTED", "CONFLICT", "TOO_LARGE",
    "SERVICE_UNAVAILABLE", "DECISION_TIMEOUT", "TRANSPORT_TIMEOUT",
    "CONNECTION_FAILED", "INVALID_ACK", "CORRELATION_MISMATCH",
    "LOCAL_INPUT_INVALID", "SubmissionResult", "D1Fetch", "Timeouts",
    "submit_d1", "fetch_d1", "check_base_url", "SUBMIT_PATH",
    "NOT_PERMISSION",
]

logger = logging.getLogger("arsf.decision_submit")

SUBMIT_PATH = "/v1/decisions/evaluate"
D1_PATH = "/v1/runtime/evaluations/{evaluation_id}/d1"

NOT_PERMISSION = (
    "ACCEPTED is the Decision server's receipt (HTTP 202). It carries no "
    "Decision, is not an ALLOW and is not permission to run the tool.")

# ---- outcomes (fixed labels; the only thing a caller should branch on) ----
ACCEPTED = "ACCEPTED"
AUTH_REJECTED = "AUTH_REJECTED"              # 401
INPUT_REJECTED = "INPUT_REJECTED"            # 400 / 422
CONFLICT = "CONFLICT"                        # 409 (version / same id, other body)
TOO_LARGE = "TOO_LARGE"                      # 413
SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"  # 503, or any other non-contract reply
DECISION_TIMEOUT = "DECISION_TIMEOUT"        # 504 from the Decision server
TRANSPORT_TIMEOUT = "TRANSPORT_TIMEOUT"      # our read/write timed out: outcome unknown
CONNECTION_FAILED = "CONNECTION_FAILED"      # never connected: nothing was received
INVALID_ACK = "INVALID_ACK"                  # 2xx that is not the contract's ACK
CORRELATION_MISMATCH = "CORRELATION_MISMATCH"  # 202 ACK for some other request
LOCAL_INPUT_INVALID = "LOCAL_INPUT_INVALID"  # not a D1 body; nothing was sent

_BY_STATUS = {401: AUTH_REJECTED, 400: INPUT_REJECTED, 422: INPUT_REJECTED,
              409: CONFLICT, 413: TOO_LARGE, 503: SERVICE_UNAVAILABLE,
              504: DECISION_TIMEOUT}
#: The contract's error codes per HTTP status (Decision API v0.1 6.1).
_CODES = {400: {"INVALID_EVALUATION_INPUT"}, 401: {"UNAUTHENTICATED"},
          409: {"EVALUATION_VERSION_MISMATCH", "EVALUATION_DIGEST_MISMATCH"},
          413: {"REQUEST_TOO_LARGE"}, 422: {"UNSUPPORTED_POLICY_INPUT"},
          503: {"DECISION_SERVICE_UNAVAILABLE"}, 504: {"DECISION_TIMEOUT"}}
CORRELATION_KEYS = ("request_id", "evaluation_id", "session_id", "call_id")
#: Keys whose presence in an ACK would mean the Decision came back to ARSF,
#: which the contract says it never does (5.0, 9.2-6).
_DECISION_KEYS = frozenset({"decision", "decision_id", "verdict", "directive",
                            "reason", "reason_code", "detail", "policy"})
#: An ACK is a few hundred bytes; anything far larger is not one.
MAX_ACK_BYTES = 64 * 1024
#: A D1 body fetched from ARSF; the Decision server's own default cap is
#: 1 MiB, and it answers 413 above its configured limit.
MAX_D1_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True)
class Timeouts:
    """Connect / read / write limits in seconds. The Decision contract (8)
    recommends a caller timeout above the server's (1 s queue + 2 s OPA):
    5 s read by default."""
    connect: float = 2.0
    read: float = 5.0
    write: float = 5.0

    def as_httpx(self) -> httpx.Timeout:
        return httpx.Timeout(connect=self.connect, read=self.read,
                             write=self.write, pool=self.connect)


@dataclass(frozen=True)
class SubmissionResult:
    """What one submission established. Never holds a Decision, a token,
    the D1 body or the server's free-text message."""
    outcome: str
    http_status: int | None
    #: The Decision server's `error.code`, only when it is one the contract
    #: defines for that status; otherwise None.
    error_code: str | None = None
    #: The Decision server's `retryable` for an error reply; for a
    #: transport timeout True (resend the SAME bytes); else None/False.
    retryable: bool | None = None
    #: The submitted D1's correlation ids (ids only, no evidence).
    correlation: Mapping[str, str] = field(default_factory=dict)
    #: For CORRELATION_MISMATCH / INVALID_ACK: which check failed (names
    #: only, never values).
    problem: str | None = None
    body_bytes: int = 0
    body_sha256: str | None = None

    @property
    def accepted(self) -> bool:
        return self.outcome == ACCEPTED

    def as_dict(self) -> dict:
        return {"outcome": self.outcome, "http_status": self.http_status,
                "error_code": self.error_code, "retryable": self.retryable,
                "correlation": dict(self.correlation), "problem": self.problem,
                "body_bytes": self.body_bytes, "body_sha256": self.body_sha256,
                "note": NOT_PERMISSION if self.accepted else None}


def check_base_url(url: str, *, allow_insecure_http: bool = False) -> str:
    """A base URL a bearer token may be sent to: https, or http only to a
    loopback host (or when the operator explicitly allows it)."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("base URL must be http(s)://host[:port]")
    if parts.query or parts.fragment or parts.username or parts.password:
        raise ValueError("base URL must not carry credentials, query or fragment")
    if parts.scheme == "http" and not allow_insecure_http:
        host = parts.hostname
        loopback = host == "localhost"
        try:
            loopback = loopback or ipaddress.ip_address(host).is_loopback
        except ValueError:
            pass
        if not loopback:
            raise ValueError("plain http is allowed only to a loopback host; "
                             "a bearer token must not cross a network in clear")
    return url.rstrip("/")


def _correlation_of(d1_bytes: bytes) -> dict[str, str]:
    """The four ids the ACK must echo, read from the D1 bytes. Raises
    ValueError if the bytes are not a D1 body carrying them -- they are
    never filled in."""
    try:
        body = json.loads(d1_bytes)
    except (ValueError, UnicodeDecodeError):
        raise ValueError("D1 bytes are not JSON") from None
    if not isinstance(body, dict):
        raise ValueError("D1 body is not a JSON object")
    pei = body.get("policy_evaluation_input")
    if not isinstance(pei, dict):
        raise ValueError("D1 body has no policy_evaluation_input")
    ids = {"request_id": body.get("request_id"),
           **{k: pei.get(k) for k in CORRELATION_KEYS[1:]}}
    missing = [k for k, v in ids.items() if not isinstance(v, str) or not v]
    if missing:
        raise ValueError(f"D1 body lacks correlation ids: {missing}")
    return ids


def _read_capped(response: httpx.Response, limit: int) -> bytes | None:
    buf = bytearray()
    for chunk in response.iter_bytes():
        buf += chunk
        if len(buf) > limit:
            return None
    return bytes(buf)


def _error_code(status: int, payload: Any) -> tuple[str | None, bool | None]:
    error = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(error, dict):
        return None, None
    code = error.get("code")
    retryable = error.get("retryable")
    code = code if isinstance(code, str) and code in _CODES.get(status, ()) else None
    return code, retryable if isinstance(retryable, bool) else None


def _log(result: SubmissionResult) -> SubmissionResult:
    # ids and labels only; never the body, the token or a server message
    logger.info("decision submit: evaluation %s -> %s (http %s%s)",
                result.correlation.get("evaluation_id", "?"), result.outcome,
                result.http_status,
                f", {result.error_code}" if result.error_code else "")
    return result


def submit_d1(client: httpx.Client, base_url: str, d1_bytes: bytes, *,
              token: str, timeouts: Timeouts = Timeouts()) -> SubmissionResult:
    """POST `d1_bytes` verbatim to `{base_url}/v1/decisions/evaluate` once,
    and classify the reply. No retry."""
    if not isinstance(d1_bytes, (bytes, bytearray)):
        raise TypeError("submit_d1 takes the D1 body's bytes as /d1 returned "
                        "them; a re-serialized object is not accepted")
    if not token:
        raise ValueError("a Decision service token is required")
    d1_bytes = bytes(d1_bytes)
    digest = hashlib.sha256(d1_bytes).hexdigest()
    try:
        ids = _correlation_of(d1_bytes)
    except ValueError as exc:
        return _log(SubmissionResult(LOCAL_INPUT_INVALID, None,
                                     problem=str(exc), body_bytes=len(d1_bytes),
                                     body_sha256=digest))
    base = dict(correlation=ids, body_bytes=len(d1_bytes), body_sha256=digest)
    request = client.build_request(
        "POST", base_url.rstrip("/") + SUBMIT_PATH, content=d1_bytes,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {token}"},
        timeout=timeouts.as_httpx())
    try:
        response = client.send(request, stream=True)
    except (httpx.ConnectError, httpx.ConnectTimeout):
        # Never connected: the server received nothing.
        return _log(SubmissionResult(CONNECTION_FAILED, None, retryable=True,
                                     **base))
    except httpx.TimeoutException:
        # Sent (at least partly) but no complete reply: the Decision side
        # may or may not have evaluated it. Resend the SAME bytes only.
        return _log(SubmissionResult(TRANSPORT_TIMEOUT, None, retryable=True,
                                     **base))
    except httpx.TransportError:
        return _log(SubmissionResult(CONNECTION_FAILED, None, retryable=True,
                                     problem="transport error", **base))
    try:
        try:
            raw = _read_capped(response, MAX_ACK_BYTES)
        except httpx.TimeoutException:
            return _log(SubmissionResult(TRANSPORT_TIMEOUT, response.status_code,
                                         retryable=True, **base))
        except httpx.TransportError:
            return _log(SubmissionResult(CONNECTION_FAILED, response.status_code,
                                         retryable=True,
                                         problem="reply interrupted", **base))
    finally:
        response.close()
    status = response.status_code
    payload: Any = None
    if raw is not None:
        try:
            payload = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            payload = None

    if 200 <= status < 300:
        if status != 202:
            return _log(SubmissionResult(INVALID_ACK, status,
                                         problem="2xx other than 202", **base))
        if not isinstance(payload, dict):
            return _log(SubmissionResult(
                INVALID_ACK, status,
                problem="reply too large" if raw is None else "ACK is not a JSON object",
                **base))
        if _DECISION_KEYS & set(payload):
            # The contract's HTTP ACK carries no Decision. Do not read one.
            return _log(SubmissionResult(INVALID_ACK, status,
                                         problem="ACK carries decision fields",
                                         **base))
        if payload.get("status") != "ACCEPTED":
            return _log(SubmissionResult(INVALID_ACK, status,
                                         problem="status is not ACCEPTED", **base))
        wrong = [k for k in CORRELATION_KEYS if payload.get(k) != ids[k]]
        if wrong:
            return _log(SubmissionResult(CORRELATION_MISMATCH, status,
                                         problem="ids differ: " + ",".join(wrong),
                                         **base))
        return _log(SubmissionResult(ACCEPTED, status, **base))

    code, retryable = _error_code(status, payload)
    outcome = _BY_STATUS.get(status)
    if outcome is None:
        # Contract 6.1: a non-2xx reply outside the table is handled like
        # DECISION_SERVICE_UNAVAILABLE.
        return _log(SubmissionResult(SERVICE_UNAVAILABLE, status, retryable=None,
                                     problem="status outside the contract",
                                     **base))
    problem = None if code is not None else "error body not in contract form"
    return _log(SubmissionResult(outcome, status, error_code=code,
                                 retryable=retryable, problem=problem, **base))


# ------------------------------------------------- reading /d1 from ARSF

@dataclass(frozen=True)
class D1Fetch:
    """ARSF's answer to GET /d1. `body` is the exact bytes (None unless
    200); `error_code` is ARSF's fixed code otherwise."""
    http_status: int | None
    body: bytes | None = field(default=None, repr=False)
    error_code: str | None = None
    problem: str | None = None

    @property
    def ok(self) -> bool:
        return self.http_status == 200 and self.body is not None

    def summary(self) -> dict:
        return {"http_status": self.http_status, "error_code": self.error_code,
                "problem": self.problem,
                "bytes": None if self.body is None else len(self.body),
                "sha256": None if self.body is None
                else hashlib.sha256(self.body).hexdigest()}


_EVAL_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def fetch_d1(client: httpx.Client, base_url: str, evaluation_id: str, *,
             token: str, timeouts: Timeouts = Timeouts()) -> D1Fetch:
    """GET ARSF's `/d1` for one evaluation with the PEI READ token and keep
    the reply's bytes untouched."""
    if not _EVAL_ID.match(evaluation_id or ""):
        raise ValueError("evaluation_id must be 1-128 of [A-Za-z0-9._-]")
    if not token:
        raise ValueError("an ARSF PEI read token is required")
    url = base_url.rstrip("/") + D1_PATH.format(
        evaluation_id=quote(evaluation_id, safe=""))
    try:
        with client.stream("GET", url, headers={"Authorization": f"Bearer {token}"},
                           timeout=timeouts.as_httpx()) as response:
            raw = _read_capped(response, MAX_D1_BYTES)
            status = response.status_code
    except (httpx.ConnectError, httpx.ConnectTimeout):
        return D1Fetch(None, problem="connection failed")
    except httpx.TimeoutException:
        return D1Fetch(None, problem="timeout")
    except httpx.TransportError:
        return D1Fetch(None, problem="transport error")
    if raw is None:
        return D1Fetch(status, problem="reply too large")
    if status == 200:
        return D1Fetch(200, body=raw)
    code = None
    try:
        payload = json.loads(raw)
        error = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(error, dict) and isinstance(error.get("code"), str) \
                and re.fullmatch(r"[A-Z_]{1,64}", error["code"]):
            code = error["code"]
    except (ValueError, UnicodeDecodeError):
        pass
    return D1Fetch(status, error_code=code)
