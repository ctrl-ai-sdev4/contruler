"""Development-only ARSF PRE intake: send a native-MCP request and record the receipt.

This mode exists to prove the Hermes -> Adapter -> ARSF -> Static Profile Server
path. HTTP 202 is a RECEIPT, and PEI_READY is an evaluation state; neither is an
execution decision, so the Hook ALWAYS blocks the Tool ("not executed for the PRE
intake trial"). It does not say that a Decision Engine denied the call. There is
no result callback, no Decision parsing and no Tool dispatch here.

Address: the ARSF base URL is trusted Plugin configuration, never Hook or Tool
input. Accepted forms are `http://` to a loopback host only, or `https://` to
any host verified against the system CA store (no client auth, token or mTLS
yet). No path, query, fragment or userinfo. The 202 body's `status_url` is never
followed; later lookups use the configured base URL + the validated
`evaluation_id`.

Retry: one logical call is (session_id, call_id). A repeat with the same tool
identity and arguments re-sends the ORIGINAL bytes (same request_id), which ARSF
answers as an idempotent replay with the original evaluation_id. A repeat with a
different input is a local conflict: nothing is sent and nothing is overwritten.
The store is bounded (entries and bytes); when full, the oldest entry is evicted,
after which a repeat of that evicted call would carry a new request_id and be
refused by ARSF (409) -- a documented development-store limit.

Session continuity (2026-11-05, restart protection). ARSF keeps a session's
S(t) in process memory; after an ARSF restart it cannot tell this session from
a new one by itself. So every PRE declares `context.continuity`: the FIRST
call of a session this process knows nothing about declares
{"session_start": true}; the 202 receipt carries ARSF's `state_epoch` (the
generation of its session registry) and the session is BOUND to it here
(`IntakeStore.bindings`); every later PRE of the session declares
{"state_epoch": <bound>}. ARSF refuses, before any evaluation, a declaration
that contradicts what it holds (receipt status FAILED with
SESSION_CONTINUITY_LOST / SESSION_CONTINUITY_REQUIRED). This side then marks
the session LOST: nothing more is sent for it, every later call blocks with
`continuity_lost`, the binding is never refreshed to the server's new epoch,
no new session_id is made, and no record is re-attached. A new session is a
new Hermes session_id. Nothing here recovers state; it refuses to pretend.

Receipt recovery (2026-11-06, E6). When the PRE reached ARSF but its 202
answer did not reach this side (send_failed, response_timeout, response_lost,
response_structure, or an HTTP 500/502/504 from a proxy), the record is marked
`receipt_uncertain`: ARSF may hold an evaluation this side never learned the
id of. The caller (guard_control / guard_loop) may then RE-SEND THE SAME STORED
BYTES (`resend_pre_request`): ARSF's idempotent replay returns the original
evaluation_id, and `_check_receipt` refuses any other id. A `connect_failed`
or an explicit non-202 answer (4xx, 503) never left a stored receipt behind
this side's knowledge, so those are "not received" and are not re-sent.
Nothing here retries by itself; every re-send is driven by a Hook within its
own deadline.
"""

from collections import OrderedDict
import copy
import hashlib
from http.client import HTTPConnection, HTTPException, HTTPSConnection, RemoteDisconnected
import ipaddress
import json
import logging
import math
import re
import ssl
import threading
import time
from urllib.parse import urlsplit

from .hermes_registry import MCPIdentityObservation, observe_registered_mcp_identity
from .request import RequestError, build_request, serialize_request, validate_request


logger = logging.getLogger(__name__)

_PATH = "/v1/runtime/evaluations"
_IDS = ("request_id", "session_id", "call_id")
_RECEIPT_KEYS = frozenset({"request_id", "evaluation_id", "session_id", "call_id",
                           "status", "status_url", "state_epoch"})
#: Only a FAILED receipt may add `failure` {code, retryable} (2026-11-05).
_RECEIPT_FAILURE_KEYS = frozenset({"code", "retryable"})
_MAX_EPOCH_LENGTH = 128
_MAX_BINDINGS = 4096
#: ARSF receipt failure codes that mean "this session's continuity is refused".
CONTINUITY_CODES = frozenset({"SESSION_CONTINUITY_LOST", "SESSION_CONTINUITY_REQUIRED",
                             "SESSION_STATE_MISSING", "SESSION_STATE_INCONSISTENT", "SESSION_CLOSED"})
_MAX_RESPONSE_BYTES = 16 * 1024
_MAX_REQUEST_BYTES = 256 * 1024
_MAX_ENTRIES = 256
_MAX_STORE_BYTES = 8 * 1024 * 1024
_EVALUATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_LOOPBACK_NAMES = ("127.0.0.1", "localhost", "::1")
_DEFAULT_TIMEOUT = 5.0

#: Outcome labels (local diagnostics, not ARSF codes). Only these reach the
#: Hook message; IDs, arguments and server bodies never do.
OUTCOME_ACCEPTED = "accepted"                   # 202, evaluation not FAILED
OUTCOME_EVALUATION_FAILED = "evaluation_failed"  # 202 whose status is FAILED
OUTCOME_REJECTED = "rejected"                   # non-202 HTTP answer
OUTCOME_TRANSPORT_FAILED = "transport_failed"   # connect/send/timeout/bad answer
OUTCOME_CONFLICT = "conflict"                   # same call, different input
OUTCOME_NOT_SENT = "not_sent"                   # identity/request/config refused
#: The session's continuity is not confirmed (2026-11-05): ARSF refused it, the
#: receipt's epoch is not the one this session is bound to, or the session was
#: already marked lost (then nothing is sent). Never cleared; a new session is a
#: new session_id.
OUTCOME_CONTINUITY_LOST = "continuity_lost"
#: Transport stages after which ARSF MAY have stored the request (the answer, not the
#: request, was lost); `connect_failed` is not one of them. A 202 body refused for its
#: structure counts too (the receipt existed; only its reading failed).
UNCERTAIN_STAGES = frozenset({"send_failed", "response_timeout", "response_lost", "response_structure"})
#: Non-202 statuses after which the request may still have been stored upstream of a proxy.
UNCERTAIN_HTTP = frozenset({500, 502, 504})
#: A 202 whose ids / evaluation_id do not match the sent request is not retried: the
#: answering server does not describe this call.
PERMANENT_STAGES = frozenset({"id_mismatch"})

_MESSAGE = ("CTRL+AI PRE intake trial: Tool not executed (ARSF receipt/PEI is not an "
            "execution decision; no Decision Engine verdict was obtained). intake=%s")


def _block(outcome):
    return {"action": "block", "message": _MESSAGE % outcome}


class IntakeConfigError(ValueError):
    """A refused setting; the message names the setting, never its value."""


class IntakeTransportError(RuntimeError):
    """Local transport diagnostics: stage label and optional HTTP status only."""

    def __init__(self, stage, *, http_status=None):
        self.stage = stage
        self.http_status = http_status
        super().__init__(f"pre intake: {stage}")


# -- configuration ------------------------------------------------------------

class ArsfEndpoint:
    """Validated ARSF base address (scheme, host, port) from trusted configuration."""

    __slots__ = ("scheme", "host", "port", "timeout")

    def __init__(self, url, *, timeout=_DEFAULT_TIMEOUT):
        if type(url) is not str or not url or url != url.strip() or len(url) > 512:
            raise IntakeConfigError("ctrlai_arsf_url")
        try:
            url.encode("ascii")
            parts = urlsplit(url)
        except (UnicodeError, ValueError):
            raise IntakeConfigError("ctrlai_arsf_url") from None
        if (parts.scheme not in ("http", "https") or parts.username is not None
                or parts.password is not None or parts.query or parts.fragment
                or parts.path not in ("", "/") or ";" in url):
            raise IntakeConfigError("ctrlai_arsf_url")
        host = parts.hostname
        if not host:
            raise IntakeConfigError("ctrlai_arsf_url")
        try:
            port = parts.port
        except ValueError:
            raise IntakeConfigError("ctrlai_arsf_url") from None
        if port is None:
            port = 443 if parts.scheme == "https" else 80
        if not 1 <= port <= 65535:
            raise IntakeConfigError("ctrlai_arsf_url")
        if parts.scheme == "http" and not _is_loopback(host):
            # Plain HTTP carries session ids and arguments; loopback only.
            raise IntakeConfigError("ctrlai_arsf_url")
        try:
            ok = type(timeout) in (int, float) and type(timeout) is not bool \
                and math.isfinite(timeout) and 0.1 <= timeout <= 60
        except OverflowError:
            ok = False
        if not ok:
            raise IntakeConfigError("ctrlai_arsf_timeout_seconds")
        self.scheme, self.host, self.port, self.timeout = parts.scheme, host, port, float(timeout)

    def connection(self):
        if self.scheme == "https":
            context = ssl.create_default_context()  # system CA; verification cannot be disabled here
            context.check_hostname = True
            context.verify_mode = ssl.CERT_REQUIRED
            connection = HTTPSConnection(self.host, self.port, timeout=self.timeout, context=context)
        else:
            connection = HTTPConnection(self.host, self.port, timeout=self.timeout)
        connection.set_debuglevel(0)
        connection.auto_open = 0
        return connection

    def describe(self):
        """Safe for logs: scheme, host and port only."""
        return f"{self.scheme}://{self.host}:{self.port}"


def _is_loopback(host):
    if host in _LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


# -- bounded receipt store ----------------------------------------------------

class IntakeRecord:
    """One logical call. Mutable status fields are updated only from validated answers."""

    __slots__ = ("session_id", "call_id", "request_id", "payload", "input_hash",
                 "evaluation_id", "status", "failure_code", "outcome", "http_status",
                 "updated_at", "attempts",
                 # 2026-11-06 receipt recovery: the last transport failure stage, and whether
                 # ANY send may have been stored by ARSF without this side seeing the receipt
                 "transport_stage", "receipt_uncertain",
                 # 2026-11-05: what this call declared and what the receipt said
                 "continuity", "receipt_epoch",
                 # guard_control mode only (None in pre_intake): the control result
                 # this Hook acted on, kept for the next stage (PRE<->POST linking,
                 # result callback, approval / revision workflows) -- never logged,
                 # never sent back to Hermes. Since 2026-11-02 (control schema 1.0)
                 # the VALIDATED normal result is kept: decision_id, message /
                 # transform exactly as received; failure code/retryable/stage.
                 "control_status", "control_decision", "control_directive",
                 "control_decision_id", "control_message", "control_transform",
                 "control_failure", "control_schema_version",
                 "control_outcome", "control_checked_at")

    def __init__(self, session_id, call_id, request_id, payload, input_hash):
        self.session_id, self.call_id, self.request_id = session_id, call_id, request_id
        self.payload, self.input_hash = payload, input_hash
        self.evaluation_id = None
        self.status = None
        self.failure_code = None
        self.outcome = None
        self.http_status = None
        self.updated_at = None
        self.attempts = 0
        self.transport_stage = None
        self.receipt_uncertain = False
        self.continuity = None
        self.receipt_epoch = None
        self.control_status = None
        self.control_decision = None
        self.control_directive = None
        self.control_decision_id = None
        self.control_message = None
        self.control_transform = None
        self.control_failure = None
        self.control_schema_version = None
        self.control_outcome = None
        self.control_checked_at = None

    def view(self):
        """Correlation and state only; no arguments and no server bodies."""
        return {"session_id": self.session_id, "call_id": self.call_id,
                "request_id": self.request_id, "evaluation_id": self.evaluation_id,
                "status": self.status, "failure_code": self.failure_code,
                "outcome": self.outcome, "http_status": self.http_status,
                "attempts": self.attempts, "updated_at": self.updated_at,
                "continuity": copy.deepcopy(self.continuity), "receipt_epoch": self.receipt_epoch,
                "transport_stage": self.transport_stage, "receipt_uncertain": self.receipt_uncertain}

    def control_view(self):
        """The control result this record acted on (guard_control mode). message /
        transform are copies of what the server sent (PD wording, unchanged)."""
        return {**self.view(), "control_schema_version": self.control_schema_version,
                "control_status": self.control_status,
                "control_decision": self.control_decision,
                "control_directive": self.control_directive,
                "control_decision_id": self.control_decision_id,
                "control_message": copy.deepcopy(self.control_message),
                "control_transform": copy.deepcopy(self.control_transform),
                "control_failure": copy.deepcopy(self.control_failure),
                "control_outcome": self.control_outcome,
                "control_checked_at": self.control_checked_at}


def _input_hash(request):
    """Hash of the logical input (everything but request_id and the continuity
    declaration), canonical JSON. Continuity is this process's binding state at
    the time of the FIRST send, not part of the call: a repeat of the same call
    re-sends the ORIGINAL bytes with the declaration they carried (2026-11-05)."""
    body = {key: request[key] for key in request if key != "request_id"}
    body["context"] = {key: value for key, value in request["context"].items() if key != "continuity"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


class SessionBindings:
    """session_id -> the ARSF state_epoch the session is bound to, and whether its
    continuity was LOST (2026-11-05). Process-local, bounded (oldest evicted; an
    evicted bound session declares a session start next and is refused by ARSF
    -- fail-closed, counted). A binding is made once, from the first accepted
    receipt of the session's start, and is never refreshed to another epoch."""

    def __init__(self, *, max_entries=_MAX_BINDINGS):
        self._lock = threading.Lock()
        self._entries = OrderedDict()           # session_id -> [epoch, lost]
        self.max_entries = max_entries
        self.evictions = 0
        self.lost_count = 0

    def lookup(self, session_id):
        """(epoch or None, lost reason or None)."""
        with self._lock:
            entry = self._entries.get(session_id)
            return (None, None) if entry is None else (entry[0], entry[1])

    def bind(self, session_id, epoch):
        """Bind once. False when the session is already bound (to anything)."""
        with self._lock:
            if session_id in self._entries:
                return False
            while len(self._entries) >= self.max_entries:
                self._entries.popitem(last=False)
                self.evictions += 1
            self._entries[session_id] = [epoch, None]
            return True

    def mark_lost(self, session_id, reason):
        """Permanent for this process. Keeps the epoch it was bound to (if any)."""
        with self._lock:
            entry = self._entries.get(session_id)
            if entry is None:
                while len(self._entries) >= self.max_entries:
                    self._entries.popitem(last=False)
                    self.evictions += 1
                entry = self._entries[session_id] = [None, None]
            if entry[1] is None:
                entry[1] = reason
                self.lost_count += 1

    def view(self, session_id):
        epoch, lost = self.lookup(session_id)
        return {"session_id": session_id, "state_epoch": epoch, "lost": lost}

    def __len__(self):
        with self._lock:
            return len(self._entries)


class IntakeStore:
    """Bounded in-memory receipts keyed by (session_id, call_id); process-local."""

    def __init__(self, *, max_entries=_MAX_ENTRIES, max_bytes=_MAX_STORE_BYTES, owner_identity=None):
        from .owner_identity import validate_identity
        self.owner_identity = validate_identity(owner_identity) if owner_identity is not None else None
        self._lock = threading.Lock()
        self._records = OrderedDict()
        self._bytes = 0
        self.max_entries = max_entries
        self.max_bytes = max_bytes
        self.evictions = 0
        self.bindings = SessionBindings()

    def reserve(self, request):
        """Return (record, conflict). Reuses the stored record for an identical
        logical input; a different input for the same key is a conflict and
        the stored record is left untouched."""
        key = (request["session_id"], request["call_id"])
        digest = _input_hash(request)
        with self._lock:
            existing = self._records.get(key)
            if existing is not None:
                if existing.input_hash != digest:
                    return existing, True
                self._records.move_to_end(key)
                return existing, False
            payload = serialize_request(request)
            if len(payload) > _MAX_REQUEST_BYTES:
                raise RequestError("request", "too_large")
            while self._records and (len(self._records) >= self.max_entries
                                     or self._bytes + len(payload) > self.max_bytes):
                _, oldest = self._records.popitem(last=False)
                self._bytes -= len(oldest.payload)
                self.evictions += 1
            record = IntakeRecord(request["session_id"], request["call_id"],
                                  request["request_id"], payload, digest)
            self._records[key] = record
            self._bytes += len(payload)
            return record, False

    def lookup(self, session_id, call_id):
        with self._lock:
            record = self._records.get((session_id, call_id))
            return None if record is None else record.view()

    def __len__(self):
        with self._lock:
            return len(self._records)


# -- transport ----------------------------------------------------------------

def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate response key")
        result[key] = value
    return result


def _reject_constant(_value):
    raise ValueError("nonstandard JSON constant")


def _read_body(response):
    if (len(response.headers.get_all("Content-Type", [])) != 1
            or response.headers.get_content_type() != "application/json"
            or response.headers.get_content_charset() not in (None, "utf-8")):
        raise IntakeTransportError("response_structure", http_status=response.status)
    lengths = response.headers.get_all("Content-Length", [])
    if len(lengths) > 1:
        raise IntakeTransportError("response_structure", http_status=response.status)
    expected = None
    if lengths:
        if not (lengths[0].isascii() and lengths[0].isdecimal()):
            raise IntakeTransportError("response_structure", http_status=response.status)
        expected = int(lengths[0])
        if expected > _MAX_RESPONSE_BYTES:
            raise IntakeTransportError("response_structure", http_status=response.status)
    try:
        raw = response.read(_MAX_RESPONSE_BYTES + 1)
    except TimeoutError:
        raise IntakeTransportError("response_timeout", http_status=response.status) from None
    except (OSError, HTTPException):
        raise IntakeTransportError("response_lost", http_status=response.status) from None
    if len(raw) > _MAX_RESPONSE_BYTES or (expected is not None and len(raw) != expected):
        raise IntakeTransportError("response_lost", http_status=response.status)
    try:
        body = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs,
                          parse_constant=_reject_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise IntakeTransportError("response_structure", http_status=response.status) from None
    if type(body) is not dict:
        raise IntakeTransportError("response_structure", http_status=response.status)
    return body


def _exchange(endpoint, method, path, payload=None, *, headers=None, timeout=None):
    """One HTTP exchange; (status, parsed JSON object). No redirects, no retry.

    `headers` are extra request headers (the guard_control mode adds its bearer
    token here); `timeout` overrides the endpoint's socket timeout for this
    exchange only (never larger than the endpoint's own value).
    """
    connection = endpoint.connection()
    if timeout is not None:
        connection.timeout = min(float(timeout), endpoint.timeout)
    response = None
    try:
        try:
            connection.connect()
        except (OSError, ssl.SSLError):
            raise IntakeTransportError("connect_failed") from None
        request_headers = {"Connection": "close"}
        if payload is not None:
            request_headers["Content-Type"] = "application/json"
        if headers:
            request_headers.update(headers)
        headers = request_headers
        try:
            connection.request(method, path, body=payload, headers=headers)
        except (OSError, HTTPException):
            raise IntakeTransportError("send_failed") from None
        try:
            response = connection.getresponse()
        except TimeoutError:
            raise IntakeTransportError("response_timeout") from None
        except (RemoteDisconnected, OSError):
            raise IntakeTransportError("response_lost") from None
        except HTTPException:
            raise IntakeTransportError("response_structure") from None
        return response.status, _read_body(response)
    finally:
        if response is not None:
            response.close()
        connection.close()


def _check_receipt(body, record):
    """The 202 body must echo the sent ids exactly, carry a safe evaluation_id and the
    server's state_epoch; only a FAILED receipt may add `failure` {code, retryable}.
    Returns (evaluation_id, status, state_epoch, failure code or None)."""
    keys = set(body)
    failure_code = None
    if "failure" in keys:
        failure = body["failure"]
        if (body.get("status") != "FAILED" or type(failure) is not dict
                or set(failure) != _RECEIPT_FAILURE_KEYS or type(failure["code"]) is not str
                or not failure["code"].strip() or len(failure["code"]) > 64
                or type(failure["retryable"]) is not bool):
            raise IntakeTransportError("response_structure", http_status=202)
        failure_code = failure["code"]
        keys.discard("failure")
    if keys != _RECEIPT_KEYS:
        raise IntakeTransportError("response_structure", http_status=202)
    for name in _IDS:
        value = body[name]
        if type(value) is not str or value != getattr(record, name):
            raise IntakeTransportError("id_mismatch", http_status=202)
    evaluation_id, status, epoch = body["evaluation_id"], body["status"], body["state_epoch"]
    if type(evaluation_id) is not str or not _EVALUATION_ID.match(evaluation_id):
        raise IntakeTransportError("response_structure", http_status=202)
    if type(status) is not str or not status.strip() or type(body["status_url"]) is not str:
        raise IntakeTransportError("response_structure", http_status=202)
    if (type(epoch) is not str or not epoch or len(epoch) > _MAX_EPOCH_LENGTH or not epoch.isascii()
            or not epoch.isprintable() or any(c.isspace() for c in epoch)):
        raise IntakeTransportError("response_structure", http_status=202)
    if record.evaluation_id is not None and record.evaluation_id != evaluation_id:
        # A replay of the same bytes must keep the original evaluation.
        raise IntakeTransportError("id_mismatch", http_status=202)
    return evaluation_id, status, epoch, failure_code


def send_pre_request(endpoint, record, *, timeout=None):
    """POST the stored bytes once; classify the answer and update the record.

    Returns the outcome label. `status_url` is read for shape only and never
    followed. Any non-202 answer is `rejected` with its HTTP status kept.
    `timeout` caps this exchange's socket timeout (never above the endpoint's).
    A repeat sends exactly `record.payload` again: same request_id, same ids,
    same arguments, same continuity declaration.
    """
    record.attempts += 1
    record.updated_at = time.time()
    record.transport_stage = None
    try:
        status, body = _exchange(endpoint, "POST", _PATH, record.payload,
                                 **({} if timeout is None else {"timeout": timeout}))
    except IntakeTransportError as exc:
        record.outcome, record.http_status = OUTCOME_TRANSPORT_FAILED, exc.http_status
        record.transport_stage = exc.stage
        if exc.stage in UNCERTAIN_STAGES:
            record.receipt_uncertain = True
        logger.info("CTRL+AI PRE intake: transport failed at %s (http=%s)", exc.stage, exc.http_status)
        return record.outcome
    record.http_status = status
    if status != 202:
        record.outcome = OUTCOME_REJECTED
        if status in UNCERTAIN_HTTP:
            record.receipt_uncertain = True
        code = body.get("error", {}).get("code") if type(body.get("error")) is dict else None
        record.failure_code = code if type(code) is str and len(code) <= 64 else None
        logger.info("CTRL+AI PRE intake: ARSF answered HTTP %s (code=%s)", status, record.failure_code)
        return record.outcome
    try:
        evaluation_id, state, epoch, failure_code = _check_receipt(body, record)
    except IntakeTransportError as exc:
        record.outcome = OUTCOME_TRANSPORT_FAILED
        record.transport_stage = exc.stage
        record.receipt_uncertain = True       # a 202 came back: ARSF stored something for this call
        logger.info("CTRL+AI PRE intake: 202 body refused (%s)", exc.stage)
        return record.outcome
    record.evaluation_id, record.status, record.receipt_epoch = evaluation_id, state, epoch
    record.failure_code = failure_code
    record.outcome = OUTCOME_EVALUATION_FAILED if state == "FAILED" else OUTCOME_ACCEPTED
    logger.info("CTRL+AI PRE intake: receipt evaluation=%s status=%s outcome=%s failure=%s",
                evaluation_id, state, record.outcome, failure_code)
    return record.outcome


def receipt_retry_class(record):
    """How the LAST send of this record ended, for a caller deciding whether to re-send:
    "retry"     -- transport failure (incl. a refused 202 body) or an HTTP 500/502/504:
                   the same bytes may be sent again (an idempotent replay at ARSF);
    "permanent" -- the answer named another call / evaluation (id_mismatch) or ARSF
                   answered an explicit HTTP status (4xx, 503 "no new evaluation
                   accepted", ...): never re-sent by this side;
    None        -- the record holds an accepted (or FAILED) receipt: nothing to recover."""
    if record.outcome == OUTCOME_TRANSPORT_FAILED:
        return "permanent" if record.transport_stage in PERMANENT_STAGES else "retry"
    if record.outcome == OUTCOME_REJECTED:
        return "retry" if record.http_status in UNCERTAIN_HTTP else "permanent"
    return None


def resend_pre_request(endpoint, bindings, record, *, timeout=None):
    """Re-send the ORIGINAL bytes of a record whose receipt was never confirmed, then apply the
    session-continuity rules exactly as the first send did (bind once / mark lost; never rebind).
    Returns the outcome label. Nothing is rebuilt: no new request_id, no new declaration."""
    continuity = record.continuity or {}
    bound_epoch = continuity.get("state_epoch") if type(continuity) is dict else None
    if bindings.lookup(record.session_id)[1] is not None:
        record.outcome = OUTCOME_CONTINUITY_LOST      # marked lost meanwhile: send nothing more
        return record.outcome
    outcome = send_pre_request(endpoint, record, timeout=timeout)
    return _apply_continuity(bindings, record.session_id, bound_epoch, record, outcome)


def fetch_evaluation_status(endpoint, store, session_id, call_id):
    """Follow-up GET on the configured base URL + the validated evaluation_id.

    Not called by the Hook; for operators/tests tracking a receipt. Updates the
    record's status and failure code from ARSF's public status view only.
    """
    with store._lock:
        record = store._records.get((session_id, call_id))
    if record is None or record.evaluation_id is None:
        return None
    status, body = _exchange(endpoint, "GET", f"{_PATH}/{record.evaluation_id}")
    if status != 200:
        raise IntakeTransportError("status_rejected", http_status=status)
    if any(body.get(name) != getattr(record, name) for name in _IDS) \
            or body.get("evaluation_id") != record.evaluation_id:
        raise IntakeTransportError("id_mismatch", http_status=200)
    state = body.get("status")
    if type(state) is not str or not state.strip():
        raise IntakeTransportError("response_structure", http_status=200)
    record.status = state
    failure = body.get("failure")
    code = failure.get("code") if type(failure) is dict else None
    record.failure_code = code if type(code) is str and len(code) <= 64 else None
    record.outcome = OUTCOME_EVALUATION_FAILED if state == "FAILED" else OUTCOME_ACCEPTED
    record.updated_at = time.time()
    return record.view()


# -- Hook path ----------------------------------------------------------------

def intake_mcp_call(*, registry_name, session_id, tool_call_id, args, endpoint, store):
    """Identify, build, reserve and send ONE PRE request; return (outcome, record).

    `record` is None when nothing was sent (identity/request/config refused,
    or a same-call-different-input conflict). Shared by the pre_intake Hook
    (which then always blocks) and the guard_control Hook (which goes on to
    read the control result). Never dispatches a Tool.
    """
    if type(registry_name) is not str or not registry_name.strip():
        return OUTCOME_NOT_SENT, None
    registry_name.encode("utf-8")
    identity = observe_registered_mcp_identity(registry_name)
    if (type(identity) is not MCPIdentityObservation
            or identity.matches_at_lookup is not True
            or type(identity.registry_name) is not str
            or identity.registry_name != registry_name):
        return OUTCOME_NOT_SENT, None
    names = (identity.server_name, identity.original_tool_name, identity.scope)
    if any(type(value) is not str or not value.strip() for value in names):
        return OUTCOME_NOT_SENT, None
    for value in names:
        value.encode("utf-8")
    return _send_intake(
        tool={"origin": "mcp", "tool_name": identity.original_tool_name,
              "mcp_server_id": identity.server_name},
        session_id=session_id, tool_call_id=tool_call_id, args=args, endpoint=endpoint, store=store)


def intake_builtin_call(*, tool_name, agent_id, session_id, tool_call_id, args, endpoint, store):
    """Built-in Tool PRE (2026-11-12): the same intake as `intake_mcp_call`.

    The Tool must be one this Adapter observes as a loaded Hermes built-in
    (hermes_registry.observe_registry_builtin_identity: current-scope Registry entry whose
    Handler is a function of a loaded Hermes `tools.*` module -- or this Adapter's
    probe around it -- pinned at first sight). `agent_id` is TRUSTED Plugin configuration (the Agent whose
    built-in Catalogue ARSF must use), never Hook or Tool input. The PRE names
    origin built_in + tool_name + agent_id; same continuity, store, receipt
    checks and idempotent re-send as the MCP path. Never dispatches a Tool.
    """
    if type(tool_name) is not str or not tool_name.strip() or type(agent_id) is not str \
            or not agent_id.strip():
        return OUTCOME_NOT_SENT, None
    from .hermes_registry import BuiltinIdentityObservation, observe_registry_builtin_identity
    identity = observe_registry_builtin_identity(tool_name)
    from .runtime_bridge import RuntimeIdentityObservation, observe_runtime_identity
    if identity.matches_at_lookup is not True:
        identity = observe_runtime_identity(tool_name)
    if (type(identity) not in (BuiltinIdentityObservation, RuntimeIdentityObservation)
            or identity.matches_at_lookup is not True or identity.tool_name != tool_name):
        return OUTCOME_NOT_SENT, None
    if type(identity) is RuntimeIdentityObservation and (identity.session_id, identity.call_id) != (session_id, tool_call_id):
        return OUTCOME_NOT_SENT, None
    return _send_intake(
        tool={"origin": "built_in", "tool_name": tool_name, "agent_id": agent_id},
        session_id=session_id, tool_call_id=tool_call_id, args=args, endpoint=endpoint, store=store)


def _send_intake(*, tool, session_id, tool_call_id, args, endpoint, store):
    """Continuity declaration, request build, reservation and send (shared by both origins)."""
    # Session continuity (module doc): declare a start for a session this process
    # has no binding for, the bound epoch otherwise; send NOTHING for a lost one.
    bindings = store.bindings
    bound_epoch, lost = bindings.lookup(session_id) if type(session_id) is str else (None, None)
    if lost is not None:
        logger.info("CTRL+AI PRE intake: session continuity lost earlier (%s); not sent", lost)
        return OUTCOME_CONTINUITY_LOST, None
    continuity = {"state_epoch": bound_epoch} if bound_epoch is not None else {"session_start": True}
    request = build_request(
        session_id=session_id, call_id=tool_call_id, tool=tool,
        arguments=args, data_source="LIVE", continuity=continuity,
        **({"identity": store.owner_identity} if store.owner_identity is not None else {}),
    )
    validate_request(request)
    record, conflict = store.reserve(request)
    if conflict:
        logger.info("CTRL+AI PRE intake: same session/call with a different input; not sent")
        return OUTCOME_CONFLICT, None
    if record.continuity is None:
        record.continuity = dict(request["context"]["continuity"])   # a repeat keeps the first declaration
    outcome = send_pre_request(endpoint, record)
    return _apply_continuity(bindings, session_id, bound_epoch, record, outcome), record


def _apply_continuity(bindings, session_id, bound_epoch, record, outcome):
    """After the receipt: bind a started session once; mark the session lost when ARSF
    refused its continuity or answered from another generation. Never rebinds."""
    if outcome not in (OUTCOME_ACCEPTED, OUTCOME_EVALUATION_FAILED):
        return outcome                      # nothing was accepted; no binding decision
    if record.status == "FAILED" and record.failure_code in CONTINUITY_CODES:
        bindings.mark_lost(session_id, record.failure_code)
        record.outcome = OUTCOME_CONTINUITY_LOST
        logger.info("CTRL+AI PRE intake: session continuity refused by ARSF (%s) evaluation=%s",
                    record.failure_code, record.evaluation_id)
        return record.outcome
    if bound_epoch is not None:
        if record.receipt_epoch != bound_epoch:
            # Another generation answered a PRE bound to the old one. Even an
            # accepted receipt is not followed: the binding is not refreshed.
            bindings.mark_lost(session_id, "EPOCH_MISMATCH")
            record.outcome = OUTCOME_CONTINUITY_LOST
            logger.info("CTRL+AI PRE intake: receipt epoch differs from the session binding; "
                        "session marked lost evaluation=%s", record.evaluation_id)
            return record.outcome
        return outcome
    if record.status != "FAILED":
        bindings.bind(session_id, record.receipt_epoch)
    return outcome


def run_mcp_intake(*, registry_name, session_id, tool_call_id, args, endpoint, store):
    """Identify, build, send once, record; ALWAYS block. Never dispatches a Tool."""
    try:
        outcome, _ = intake_mcp_call(
            registry_name=registry_name, session_id=session_id, tool_call_id=tool_call_id,
            args=args, endpoint=endpoint, store=store)
        return _block(outcome)
    except (Exception, SystemExit):
        return _block(OUTCOME_NOT_SENT)


def make_intake_router(url, *, timeout=_DEFAULT_TIMEOUT, store=None, g3_disabled=lambda: True):
    """Validate trusted settings once; return a Hook callback or None if refused."""
    try:
        endpoint = ArsfEndpoint(url, timeout=timeout)
    except IntakeConfigError as exc:
        logger.info("CTRL+AI PRE intake: setting refused (%s)", exc)
        return None
    store = IntakeStore() if store is None else store

    def intake_router(**payload):
        try:
            from . import adapter_entry
            adapter_entry(**{key: payload[key] for key in (
                "tool_name", "tool_call_id", "args", "task_id", "session_id",
                "turn_id", "api_request_id") if key in payload})
        except (Exception, SystemExit):
            pass  # Observation failure never turns into continuation.
        try:
            if not g3_disabled():
                return _block(OUTCOME_NOT_SENT)
            tool_name = payload.get("tool_name")
            if type(tool_name) is not str or not tool_name.startswith("mcp__"):
                # Built-in Tools are out of this trial's scope: no HTTP, no execution.
                return _block(OUTCOME_NOT_SENT)
            return run_mcp_intake(
                registry_name=tool_name, session_id=payload.get("session_id"),
                tool_call_id=payload.get("tool_call_id"), args=payload.get("args"),
                endpoint=endpoint, store=store)
        except (Exception, SystemExit):
            return _block(OUTCOME_NOT_SENT)

    intake_router.endpoint = endpoint
    intake_router.store = store
    return intake_router
