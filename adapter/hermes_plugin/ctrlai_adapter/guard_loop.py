"""Guard loop (2026-11-03): PRE <-> execution observation <-> result callback, per call.

guard_control (stage 2) decides whether ONE call may continue. This module
closes the loop for the same call:

  1. ordering -- in one session the next PRE is only sent to ARSF after the
     previous call's result callback was ACKed (or was not required). The wait
     is bounded by the PRE Hook's own deadline; a waiting PRE holds no lock
     that the POST Hook, the Handler probe or a callback sender needs.
  2. linking -- one LinkRecord per (session_id, call_id), created when the
     PRE is admitted and found again ONLY by those exact ids: never by tool
     name, never by POST arrival order, never "the most recent PRE".
  3. execution status from evidence:
       EXECUTED          the Handler probe (hermes_registry.HandlerProbe) saw
                         this call enter AND leave the Handler.
       NOT_EXECUTED      this Adapter's PRE Hook blocked the call (Hermes then
                         returns before dispatch: model_tools._pre_dispatch_guards,
                         agent/tool_executor._dispatch_authorized_once), OR Hermes
                         reported POST status "blocked" and the probe saw no entry.
       EXECUTION_UNKNOWN anything else that has stopped moving: a POST ok/error
                         without a probe observation, a POST timeout/cancelled
                         without an entry after the settle window. A Handler that
                         entered and has not left is NEVER closed early.
     Policy ALLOW, EN CONTINUE and a POST status are not execution evidence.
  4. result -- only an EXECUTED call carries one: the raw POST `result` exactly
     as Hermes passed it (str or dict), JSON-encoded once. `""` is a real empty
     result. null means "not delivered" and the reason is kept locally
     (POST missing, a Hermes-synthesized timeout text, not JSON-serializable,
     too deep, over the 256 KiB callback body).
  5. callback -- ARSF's existing /result contract (5 fields), a separate result
     write token, the same bytes and the same callback request_id on every
     resend, ACK checked field by field. Bounded attempts and waits.

Callback retry policy (2026-11-06, A2b). A callback that fails transiently
(connection refused / reset, timeout, lost answer, 408, 429, 5xx, 409
PEI_NOT_READY) stays RETRYABLE with its frozen bytes and a `next_retry_at`
(backoff 0.2 s doubling to 10 s, monotonic clock, no jitter). A drive -- the
POST Hook with `callback_deadline`, or the session's next PRE Hook with its
remaining deadline -- sends only when `next_retry_at` has come, inside its own
budget, and returns WITHOUT failing the callback when the budget ends: the
budget is a wait window, not the callback's life. Only real HTTP sends count;
the overall bounds are `max_attempts` sends and `callback_lifetime` seconds
from the moment the body was built, neither reset by a later PRE. Explicit
refusals (401/403, 400 and other 4xx, 404 EVALUATION_NOT_FOUND, 409 conflicts,
a 200 whose ACK is not the contracted one) fail the callback at once and block
the session. One sender at a time per record (`sending`); a result of an older
send never overwrites a settled record. No background worker: without a POST
or a later PRE nothing is re-sent, and unload drops the record.

Execution gate (2026-11-07, X1/X1_B). Hermes' pre_tool_call dispatch fails
OPEN when the dispatcher itself raises (model_tools._pre_dispatch_guards,
agent/tool_executor._pre_tool_block): the Adapter's block is not consulted and
the Handler runs anyway. The Handler probe (hermes_registry.HandlerProbe) is
therefore also the execution gate: it calls `authorize_entry` BEFORE the
original Handler. A verified ALLOW/CONTINUE issues ONE permit on the call's
record (`permitted(..., gate=...)`), bound to the exact (session_id, call_id),
request_id / evaluation_id, the verified registry entry's wrapper, the
arguments ARSF evaluated (the stored PRE bytes) and the session's state_epoch.
`authorize_entry` consumes it atomically under the table lock -- once: only if
the record is still open (no execution decided, no Handler entry, no POST yet,
callback not built), the session is not blocked or continuity-lost and the
Handler's arguments equal the evaluated ones exactly. Every other entry is
refused WITHOUT calling the Handler (no record, a blocked call, a consumed or
revoked permit, another Tool, other arguments, unknown ids, unloaded), the
permit is revoked and the session is blocked: Hermes dispatched something this
Adapter did not permit. A permitted call whose dispatch was refused is settled
NOT_EXECUTED (the refused dispatch did not enter the Handler); a blocked call
whose dispatch was refused keeps its NOT_EXECUTED and is delivered normally
(no longer withheld as a contradiction). A permit is never issued after this
Hook's deadline, after a POST for the call, or once the record was decided.

Nothing here runs, re-runs or retries a Tool, and nothing is sent to the LLM:
Hermes still passes the result to the model on its own path.

Memory: records live in this process only. Unsettled records are never
evicted; at `max_open` a new PRE is refused (explicit block). Settled records
drop their result bytes and are pruned oldest-first beyond `max_records`.
Unload clears everything: unsent results are lost (counted), ARSF keeps that
evaluation pending, and the session's next PRE meets SESSION_BUSY there.

Receipt recovery (2026-11-06, E6). A PRE that ARSF may have stored while its
202 answer was lost (pre_intake `receipt_uncertain`) leaves the call blocked
by this Adapter (NOT_EXECUTED) but WITHOUT an evaluation_id to settle it
against, and ARSF keeps the session's pending call. Such a record is held as
RECEIPT_UNRESOLVED (the session stays open) instead of NOT_REQUIRED. It is
recovered ONLY when something drives it: the SAME Hook's remaining deadline
(guard_control) or the session's NEXT PRE Hook waiting in `admit()` -- there
is no background work. Recovery re-sends the ORIGINAL stored bytes (same
request_id / ids / arguments / continuity; `resend_pre_request`), so ARSF
replays the one evaluation it holds; the recovered evaluation is then settled
with the execution status this Adapter already decided (NOT_EXECUTED, or
withheld when the probe saw the Handler enter) through the ordinary result
callback. Recovery never reads /control, never re-decides a blocked Hook and
never runs a Tool: a late ALLOW has nothing to act on. Bounded: per drive by
the driving Hook's deadline, overall by `max_attempts`; an explicit refusal
(4xx), another call's ids or a continuity refusal blocks the session instead
of retrying.

Cancellation (2026-11-08). Hermes cancels a running call in two observable
ways, both used here, neither invented: (a) AIAgent.interrupt() raises the
per-thread stop bit on the Tool worker (tools.interrupt.is_interrupted(), the
check Hermes' own Tools use), and (b) when the sequential executor abandons
the worker it emits the terminal POST `cancelled` (a deadline abandonment
emits `timeout`; the two stay distinct in every record). An abandoned worker
keeps running: it may still reach this Adapter's PRE Hook, receive an ALLOW
and dispatch the Handler -- the late execution after a cancellation (c12).
Rules, all keyed by the exact (session_id, call_id), never by Tool name or
order, never across sessions:
  * a POST `cancelled`/`timeout` for a call this table has no record of yet
    (the worker is still before / inside an earlier Hook, or waiting for its
    session's order) leaves a bounded ABANDONED mark; the call's PRE is then
    refused in `admit` ("cancelled_before_pre"): nothing is sent to ARSF, no
    evaluation_id or callback is created;
  * the stop bit seen on the call's own thread before the PRE is sent, while
    /control is PENDING, or when the permit would be issued, blocks the call
    (NOT_EXECUTED, basis ADAPTER_PRE_BLOCK_CANCELLED:<reason>); an ALLOW that
    arrives after that is never used;
  * the execution gate decides the race with ONE linearization point: the
    permit is consumed under the table lock only if the thread's stop bit is
    not set at that moment. Stop first -> the Handler is not called
    (NOT_EXECUTED, CANCELLED_BEFORE_ENTRY); entry first -> the Handler runs and
    is recorded from the probe like any other call (never "not executed");
  * a POST `cancelled`/`timeout` that revokes an ISSUED, never consumed permit
    settles the call NOT_EXECUTED at once (PERMIT_REVOKED_UNCONSUMED_AT_POST_*):
    no later dispatch can consume a revoked permit. The abandoned worker's late
    dispatch is then refused WITHOUT blocking the session (it is Hermes'
    expected leftover, not an unauthorized dispatch) and the NOT_EXECUTED
    callback is delivered (by that POST, or by the session's next PRE);
  * a POST `cancelled`/`timeout` for a call this Adapter already blocked is not a
    contradiction (Hermes abandoned it before learning the block).
A Handler that already entered is never called "not executed": its record
follows the probe (EXECUTED once it left; a cancelled POST only means its result
was not delivered). Nothing here runs, stops or retries a Tool.
"""
import json
import logging
import sys
import threading
import time
import uuid
from collections import OrderedDict

from .hermes_registry import AsyncBuiltinProbe, canonical_arguments, current_call_ids
from .runtime_bridge import RuntimeExecutionGate
from .pre_intake import (IntakeTransportError, OUTCOME_ACCEPTED, OUTCOME_CONTINUITY_LOST,
                         OUTCOME_EVALUATION_FAILED, _PATH, _exchange, receipt_retry_class,
                         resend_pre_request)

logger = logging.getLogger(__name__)

EXECUTED, NOT_EXECUTED, EXECUTION_UNKNOWN = "EXECUTED", "NOT_EXECUTED", "EXECUTION_UNKNOWN"

# callback states
CB_UNDECIDED = "UNDECIDED"        # execution not decided yet
CB_READY = "READY"                # body built, not yet ACKed
CB_RETRY = "RETRYABLE"            # last attempt failed transiently (may already be applied); next_retry_at set
CB_ACKED = "ACKED"                # valid 200 RESULT_RECORDED for exactly this body
CB_NOT_REQUIRED = "NOT_REQUIRED"  # ARSF holds no pending evaluation for this call
CB_FAILED = "FAILED"              # permanent: auth/format/conflict/exhausted -> session blocked
#: 2026-11-06: execution decided (NOT_EXECUTED) but ARSF may hold an evaluation whose receipt
#: this side never saw; the session stays open until a re-send of the original PRE settles it.
CB_UNRESOLVED = "RECEIPT_UNRESOLVED"
_SETTLED = (CB_ACKED, CB_NOT_REQUIRED)

MAX_CALLBACK_BODY_BYTES = 256 * 1024     # ARSF validation.MAX_RESULT_BODY_BYTES
#: 2026-11-06 callback retry policy (A2b): pause before the next send after a transient failure
#: (doubling from the initial value up to the cap; no jitter: one process, reproducible), and the
#: number of send-log entries kept per record (evidence only; no result bytes, no token).
RETRY_INITIAL_SECONDS = 0.2
RETRY_MAX_SECONDS = 10.0
SEND_LOG_ENTRIES = 32
#: /result statuses after which the SAME bytes are sent again later (the answer, not the request,
#: is in doubt, or ARSF asked for patience). 503 is NOT one of them: ARSF answers 503
#: RESULT_ENDPOINT_DISABLED when the result endpoint is not configured (a setting, not a moment).
#: Everything else that is not a 200 ACK is final.
RETRYABLE_HTTP = frozenset({408, 429, 500, 502, 504})
#: 2026-11-06 receipt recovery: re-sends per driving Hook (each inside that Hook's deadline); the
#: overall bound per call is LoopSettings.max_receipt_resends, after which the session is blocked.
RECEIPT_RESENDS_PER_DRIVE = 3
_MAX_RESULT_DEPTH = 60                   # ARSF MAX_NESTING is 64 (incl. the envelope)
_ACK_KEYS = frozenset({"request_id", "evaluation_id", "session_id", "call_id", "status",
                       "execution", "call_index", "next_state_index", "result_summary"})
_MAX_ANOMALIES = 8
#: 2026-11-07 execution permit states (one permit per record, at most)
PERMIT_ISSUED, PERMIT_CONSUMED, PERMIT_REVOKED = "ISSUED", "CONSUMED", "REVOKED"
#: 2026-11-08 cancellation: POST statuses with which Hermes ABANDONS a call (user stop / deadline; kept apart),
#: and the bound of remembered abandoned-before-PRE calls
_ABANDON_STATUSES = ("cancelled", "timeout")
MAX_ABANDONED_MARKS = 4096


def hermes_thread_stop_requested():
    """Hermes' own stop request for the CURRENT thread: tools.interrupt.is_interrupted(), the bit
    AIAgent.interrupt() raises on the Tool worker running a call (and the check Hermes' Tools use).
    True / False, or None when Hermes has not loaded it (then only POST evidence is used). The module is
    taken from sys.modules ONLY (Hermes' run_agent imports it at start): nothing is imported, no file is
    read on the Tool path."""
    module = sys.modules.get("tools.interrupt")
    check = getattr(module, "is_interrupted", None) if module is not None else None
    if not callable(check):
        return None
    try:
        return bool(check())
    except Exception:
        return None


class PermitRefused(Exception):
    """permitted() could not issue the execution permit; carries a reason code only."""

    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


class LoopConfigError(ValueError):
    """A refused loop setting; names the setting, never its value."""


def _number(value, low, high, setting):
    ok = type(value) in (int, float) and type(value) is not bool and low <= value <= high
    if not ok:
        raise LoopConfigError(setting)
    return float(value)


class LoopSettings:
    __slots__ = ("token", "callback_deadline", "settle", "max_attempts", "max_open",
                 "max_records", "poll", "max_receipt_resends", "callback_lifetime")

    def __init__(self, token, *, control_token, callback_deadline=5.0, settle=30.0,
                 max_attempts=48, max_open=128, max_records=512, poll=0.05, max_receipt_resends=12,
                 callback_lifetime=600.0):
        if (type(token) is not str or not token or token != token.strip() or len(token) > 512
                or not token.isascii() or not token.isprintable()
                or any(c.isspace() for c in token)):
            raise LoopConfigError("ctrlai_result_token")
        if token == control_token:
            # the write token must not be the control-read token (nor vice versa)
            raise LoopConfigError("ctrlai_result_token")
        self.token = token
        self.callback_deadline = _number(callback_deadline, 0.5, 20.0,
                                         "ctrlai_result_deadline_seconds")
        self.settle = _number(settle, 1.0, 600.0, "ctrlai_unknown_settle_seconds")
        for name, value in (("max_attempts", max_attempts), ("max_open", max_open),
                            ("max_records", max_records), ("max_receipt_resends", max_receipt_resends)):
            if type(value) is not int or not 1 <= value <= 100_000:
                raise LoopConfigError(name)
        if max_records < max_open:
            raise LoopConfigError("max_records")
        self.max_attempts, self.max_open, self.max_records = max_attempts, max_open, max_records
        #: 2026-11-06: overall bound of PRE re-sends per call across all driving Hooks (receipt recovery)
        self.max_receipt_resends = max_receipt_resends
        #: 2026-11-06 (A2b): how long a callback may stay RETRYABLE, measured from the moment its
        #: body was built (monotonic). `max_attempts` is the overall number of real sends.
        self.callback_lifetime = _number(callback_lifetime, 10.0, 3600.0, "ctrlai_result_lifetime_seconds")
        self.poll = _number(poll, 0.01, 1.0, "poll")

    def describe(self):
        return (f"callback_deadline={self.callback_deadline}s settle={self.settle}s "
                f"attempts={self.max_attempts} lifetime={self.callback_lifetime}s open={self.max_open} "
                f"records={self.max_records} receipt_resends={self.max_receipt_resends}")


class LinkRecord:
    """One logical call. Mutated only under LinkTable's lock."""

    __slots__ = ("session_id", "call_id", "registry_name", "request_id", "evaluation_id",
                 "intake_outcome", "receipt_status", "control_outcome", "permitted",
                 "admitted_at", "entries", "exits", "exit_kind", "exited_at",
                 "post_received", "post_status", "post_error_type", "post_at",
                 "post_result_json", "post_result_loss",
                 "execution", "execution_basis", "result_delivered", "result_loss",
                 "callback_state", "callback_reason", "callback_request_id", "callback_body",
                 "callback_attempts", "sending", "ack", "settled_at", "anomalies",
                 "watch_late_entry",
                 # 2026-11-06 receipt recovery: the IntakeRecord (original bytes) and the
                 # re-send count; `receipt_uncertain` mirrors the intake record
                 "intake", "receipt_uncertain", "receipt_attempts",
                 # 2026-11-06 callback retry policy (A2b): when the body was built, when the next
                 # send may happen, the last send's window / outcome, a bounded send log, and the
                 # sequence number of the send whose outcome is being applied
                 "ready_at", "next_retry_at", "last_send_started_at", "last_send_ended_at",
                 "last_error", "send_log", "send_seq",
                 # 2026-11-07 execution gate: the one-time permit (state / reason / times / the
                 # epoch it is bound to) and the refused dispatches; `permit_gate` (the wrapper)
                 # and `permit_args` (canonical evaluated arguments) never leave the process
                 "permit_state", "permit_reason", "permit_issued_at", "permit_consumed_at",
                 "permit_epoch", "permit_gate", "permit_args", "gate_refusals", "gate_last_reason",
                 # 2026-11-08 cancellation: why / when this call was found cancelled before its Handler
                 "cancel_reason", "cancel_at",
                 "user_decision", "approval_binding", "permit_deadline_at", "permit_binding", "async_call", "async_handoff")

    def __init__(self, session_id, call_id, registry_name, now):
        self.session_id, self.call_id, self.registry_name = session_id, call_id, registry_name
        self.request_id = self.evaluation_id = None
        self.intake_outcome = self.receipt_status = self.control_outcome = None
        self.permitted = None
        self.admitted_at = now
        self.entries = self.exits = 0
        self.exit_kind = self.exited_at = None
        self.post_received = False
        self.post_status = self.post_error_type = self.post_at = None
        self.post_result_json = self.post_result_loss = None
        self.execution = self.execution_basis = None
        self.result_delivered = None
        self.result_loss = None
        self.callback_state = CB_UNDECIDED
        self.callback_reason = None
        self.callback_request_id = None
        self.callback_body = None
        self.callback_attempts = 0
        self.sending = False
        self.ack = None
        self.settled_at = None
        self.anomalies = []
        self.watch_late_entry = False
        self.intake = None
        self.receipt_uncertain = False
        self.receipt_attempts = 0
        self.ready_at = None
        self.next_retry_at = None
        self.last_send_started_at = self.last_send_ended_at = None
        self.last_error = None
        self.send_log = []
        self.send_seq = 0
        self.permit_state = self.permit_reason = None
        self.permit_issued_at = self.permit_consumed_at = None
        self.permit_epoch = self.permit_gate = self.permit_args = self.permit_binding = None
        self.async_call = self.async_handoff = None
        self.gate_refusals = 0
        self.gate_last_reason = None
        self.cancel_reason = self.cancel_at = None
        self.user_decision = self.approval_binding = self.permit_deadline_at = None

    def view(self):
        """Ids and states only: no arguments, no result, no token."""
        return {name: (list(getattr(self, name)) if name in ("anomalies", "send_log") else getattr(self, name))
                for name in self.__slots__
                if name not in ("callback_body", "post_result_json", "sending", "intake",
                                "permit_gate", "permit_args", "approval_binding", "permit_binding", "async_call", "async_handoff")}


def _serialize_result(payload):
    """(json_bytes, None) for a deliverable POST result, or (None, loss_reason)."""
    if "result" not in payload:
        return None, "RESULT_NOT_PROVIDED"
    value = payload["result"]
    if type(value) is str:
        if len(value) > MAX_CALLBACK_BODY_BYTES:
            return None, "RESULT_TOO_LARGE"
    elif type(value) is dict:
        if not _depth_ok(value):
            return None, "RESULT_TOO_DEEP"
    else:
        # Hermes' POST contract is str | dict; anything else is not stringified.
        return None, "RESULT_UNSUPPORTED_TYPE"
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False,
                             separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, OverflowError, RecursionError, UnicodeError):
        return None, "RESULT_NOT_SERIALIZABLE"
    if len(encoded) > MAX_CALLBACK_BODY_BYTES:
        return None, "RESULT_TOO_LARGE"
    return encoded, None


def _depth_ok(value):
    stack = [(value, 1)]
    nodes = 0
    while stack:
        item, depth = stack.pop()
        nodes += 1
        if depth > _MAX_RESULT_DEPTH or nodes > 200_000:
            return False
        if type(item) is dict:
            stack.extend((v, depth + 1) for v in item.values())
        elif type(item) is list:
            stack.extend((v, depth + 1) for v in item)
    return True


def _text(value):
    return type(value) is str and bool(value.strip())


class LinkTable:
    """Per-process link records, per-session ordering and the result callback sender."""

    def __init__(self, endpoint, settings, *, clock=time.monotonic, sleep=time.sleep, bindings=None,
                 stop_requested=hermes_thread_stop_requested, receipt_sink=None):
        self.endpoint = endpoint
        #: 2026-11-12: callable(LinkRecord) for every settled call (receipts.ReceiptLog.submit_record,
        #: called under this table's lock: it copies the ids/states and only enqueues). None: no receipts.
        self.receipt_sink = receipt_sink
        self.receipt_log = None                 # the owner of receipt_sink, closed by the Plugin unload
        #: 2026-11-08: callable -> True/False/None, Hermes' stop request for the calling thread
        self.stop_requested = stop_requested
        self.settings = settings
        #: pre_intake.SessionBindings of the IntakeStore this table serves (receipt recovery applies
        #: the same bind-once / mark-lost rules as a first send). None: recovery is not driven.
        self.bindings = bindings
        self._clock, self._sleep = clock, sleep
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._records = OrderedDict()           # (session_id, call_id) -> LinkRecord
        self._open = {}                         # session_id -> key of its unsettled record
        self._blocked = {}                      # session_id -> reason (permanent until unload)
        self._abandoned = OrderedDict()         # (session_id, call_id) -> reason: abandoned before any record
        self._closed = False
        self.counts = dict.fromkeys((
            "admitted", "refused", "post_linked", "post_unlinked", "post_duplicate",
            "probe_linked", "probe_unlinked", "callbacks_sent", "callback_attempts",
            "acked", "not_required", "failed", "pruned", "unsent_at_unload",
            "receipt_unresolved", "receipt_resends", "receipt_recovered",
            "retry_waits", "lifetime_exhausted",
            "permits_issued", "permits_consumed", "permits_revoked", "gate_refused", "probe_refused",
            "post_before_pre", "cancelled_before_pre", "cancelled_before_entry",
            "late_dispatch_after_abandon"), 0)

    # ----------------------------------------------------------------- helpers
    def _count(self, name, amount=1):
        self.counts[name] = self.counts.get(name, 0) + amount

    def _anomaly(self, record, code, *, block=False):
        if len(record.anomalies) < _MAX_ANOMALIES:
            record.anomalies.append(code)
        if block:
            self._blocked.setdefault(record.session_id, code)
        logger.info("CTRL+AI guard loop: anomaly %s (evaluation=%s)", code, record.evaluation_id)

    def lookup(self, session_id, call_id):
        with self._lock:
            record = self._records.get((session_id, call_id))
            return None if record is None else record.view()

    def session_blocked(self, session_id):
        with self._lock:
            return self._blocked.get(session_id)

    # ------------------------------------------------------- cancellation (2026-11-08)
    def _stop_now(self):
        """Hermes' stop bit for the CALLING thread (True only when Hermes says so)."""
        try:
            return self.stop_requested() is True
        except Exception:
            return False

    def _mark_abandoned(self, key, reason):
        """Under the lock: remember a call Hermes abandoned before this table had a record of it."""
        self._abandoned[key] = reason
        self._abandoned.move_to_end(key)
        while len(self._abandoned) > MAX_ABANDONED_MARKS:
            self._abandoned.popitem(last=False)

    def cancel_view(self, session_id):
        """Evidence only: the abandoned-before-PRE marks of one session (call_id -> reason)."""
        with self._lock:
            return {k[1]: v for k, v in self._abandoned.items() if k[0] == session_id}

    def cancellation(self, record):
        """Called on the call's OWN thread by the PRE Hook (before the PRE is sent and while /control is
        read): the reason this call is cancelled, or None. Sources: Hermes' terminal POST
        cancelled/timeout for this call, or Hermes' stop bit on this thread. Records the first reason."""
        with self._lock:
            if record.cancel_reason is None:
                if record.post_received and record.post_status in _ABANDON_STATUSES:
                    record.cancel_reason = "POST_" + record.post_status.upper()
                elif self._stop_now():
                    record.cancel_reason = "THREAD_STOP_REQUESTED"
                if record.cancel_reason is not None:
                    record.cancel_at = self._clock()
            return record.cancel_reason

    def open_count(self):
        with self._lock:
            return len(self._open)

    def __len__(self):
        with self._lock:
            return len(self._records)

    def _prune(self):
        excess = len(self._records) - self.settings.max_records
        if excess <= 0:
            return
        for key in list(self._records):
            if excess <= 0:
                break
            record = self._records[key]
            if record.callback_state in _SETTLED and self._open.get(key[0]) != key:
                del self._records[key]
                excess -= 1
                self._count("pruned")

    def _revoke(self, record, reason):
        """Under the lock: an ISSUED permit can no longer be consumed (never re-issued)."""
        if record.permit_state == PERMIT_ISSUED:
            record.permit_state, record.permit_reason = PERMIT_REVOKED, reason
            record.permit_gate = record.permit_args = record.permit_binding = None
            record.async_call = record.async_handoff = None
            self._count("permits_revoked")

    def _settle(self, record, state, reason):
        self._revoke(record, "SETTLED")
        record.callback_state, record.callback_reason = state, reason
        if state in _SETTLED or state == CB_FAILED:
            record.callback_body = None             # release result bytes
            record.post_result_json = None
            record.approval_binding = None          # release approval payload/probe references
            record.settled_at = self._clock()
        if state in _SETTLED:
            key = (record.session_id, record.call_id)
            if self._open.get(record.session_id) == key:
                del self._open[record.session_id]
            self._count("acked" if state == CB_ACKED else "not_required")
        elif state == CB_FAILED:
            self._blocked.setdefault(record.session_id, "CALLBACK_" + reason)
            self._count("failed")
        if self.receipt_sink is not None and (state in _SETTLED or state == CB_FAILED):
            try:
                self.receipt_sink(record)               # receipts.ReceiptLog.submit_record: no I/O here
            except Exception:
                self._count("receipt_errors")
        self._cond.notify_all()

    # --------------------------------------------------------------- ordering
    def admit(self, session_id, call_id, registry_name, deadline_at):
        """Reserve the session for this call. Returns (record, None) or (None, reason).

        Waits (bounded) while the session's previous call is unsettled, driving
        its callback when one is ready. Never waits while holding the lock.
        """
        if not _text(session_id) or not _text(call_id):
            return None, "invalid_ids"
        key = (session_id, call_id)
        recovery_driven = False
        while True:
            drive = None
            with self._lock:
                if self._closed:
                    return None, "unloaded"
                # 2026-11-08: Hermes abandoned this exact call before it got here (POST cancelled/timeout
                # without a record), or stops the thread now: nothing is sent, no record, no evaluation
                if key not in self._records and key not in self._abandoned and self._stop_now():
                    self._mark_abandoned(key, "THREAD_STOP_REQUESTED")
                if key in self._abandoned and key not in self._records:
                    self._count("refused")
                    self._count("cancelled_before_pre")
                    logger.info("CTRL+AI guard loop: PRE not sent, call cancelled before its PRE (%s)",
                                self._abandoned[key])
                    return None, "cancelled_before_pre"
                if key in self._records:
                    self._count("refused")
                    return None, "duplicate_call"
                if session_id in self._blocked:
                    self._count("refused")
                    return None, "session_blocked"
                other_key = self._open.get(session_id)
                if other_key is None:
                    if len(self._open) >= self.settings.max_open:
                        self._count("refused")
                        return None, "link_capacity"
                    record = LinkRecord(session_id, call_id, registry_name, self._clock())
                    self._records[key] = record
                    self._open[session_id] = key
                    self._count("admitted")
                    self._prune()
                    return record, None
                other = self._records[other_key]
                self._decide(other)
                if session_id in self._blocked:
                    self._count("refused")
                    return None, "session_blocked"
                if other.callback_state in _SETTLED:
                    continue
                remaining = deadline_at - self._clock()
                if remaining <= 0:
                    self._count("refused")
                    if other.callback_state == CB_UNRESOLVED:
                        # the previous call's receipt is still unrecovered: ARSF may hold it pending
                        return None, "session_unresolved"
                    return None, "session_order_timeout"
                if (other.callback_state == CB_RETRY and not other.sending and other.next_retry_at is not None
                        and other.next_retry_at > deadline_at - 0.05):
                    # the previous callback may be sent again only after this Hook's budget: nothing
                    # this Hook can do -- refuse now (the callback stays RETRYABLE, nothing reset)
                    self._count("refused")
                    return None, "session_order_timeout"
                if other.callback_state in (CB_READY, CB_RETRY) and not other.sending:
                    drive = other
                elif other.callback_state == CB_UNRESOLVED and not other.sending:
                    if recovery_driven or self.bindings is None or other.intake is None:
                        # This Hook already spent its re-sends (or recovery is not wired): the previous
                        # call is still unrecovered -> this call is refused now, not after the deadline.
                        self._count("refused")
                        return None, "session_unresolved"
                    drive = other
                else:
                    self._cond.wait(min(remaining, self.settings.poll))
                    continue
            if drive.callback_state == CB_UNRESOLVED:
                recovery_driven = True
                self.recover(drive, deadline_at)
            else:
                self.drive(drive, deadline_at)

    # ------------------------------------------------------------ PRE results
    def bind_intake(self, record, intake):
        with self._lock:
            # Approval pins the original settlement ids as well as execution:
            # a changed intake must be refused, never rebound to a different evaluation.
            if intake is not None and record.approval_binding is None:
                record.request_id = intake.request_id
                record.evaluation_id = intake.evaluation_id
                record.intake_outcome = intake.outcome
                record.receipt_status = intake.status
                record.receipt_uncertain = getattr(intake, "receipt_uncertain", False) is True
                record.intake = intake

    def control_blocked(self, record, outcome, intake=None, *, user_decision=None):
        """This Adapter's PRE Hook is returning a block for this call: NOT_EXECUTED."""
        self.bind_intake(record, intake)
        with self._lock:
            record.control_outcome = outcome
            if record.user_decision == "pending":
                record.user_decision = user_decision or "failed"
            record.permitted = False
            if record.entries:
                self._anomaly(record, "HANDLER_ENTERED_BEFORE_BLOCK", block=True)
            self._decide(record)
            if record.entries:
                self._withhold(record, "EXECUTION_CONTRADICTED_BY_HANDLER_ENTRY")
            ready = record.post_received and record.callback_state in (CB_READY, CB_RETRY)
        if ready:
            # Hermes may abandon the worker while the human prompt is open.
            # That POST arrived before we could decide NOT_EXECUTED; settle it
            # now through the normal sender, without needing a second POST.
            self.drive(record, self._clock() + self.settings.callback_deadline)

    def _permit_check(self, record, intake, gate, deadline_at):
        """Under the table lock: the same checks before prompting and issuing a permit."""
        bound, lost = (None, None) if self.bindings is None else self.bindings.lookup(record.session_id)
        if self._closed:
            reason = "UNLOADED"
        elif deadline_at is not None and self._clock() >= deadline_at:
            reason = "DEADLINE_PASSED"
        elif record.session_id in self._blocked:
            reason = "SESSION_BLOCKED"
        elif lost is not None:
            reason = "CONTINUITY_LOST"
        elif (record.permitted is not None or record.execution is not None or record.post_received
              or record.entries or record.callback_state != CB_UNDECIDED or record.permit_state is not None):
            reason = "RECORD_NOT_OPEN"
        elif record.cancel_reason is not None or self._stop_now():
            if record.cancel_reason is None:
                record.cancel_reason, record.cancel_at = "THREAD_STOP_REQUESTED", self._clock()
            reason = "CANCELLED"
        elif (intake is None or intake.session_id != record.session_id or intake.call_id != record.call_id
              or record.evaluation_id is None or getattr(gate, "registry_name", None) != record.registry_name):
            reason = "IDS_MISMATCH"
        elif self.bindings is not None and (bound is None or bound != getattr(intake, "receipt_epoch", None)):
            reason = "EPOCH_MISMATCH"
        else:
            reason = None
        if reason is not None:
            raise PermitRefused(reason)
        return bound

    @staticmethod
    def _approval_context(record, intake, gate):
        """Immutable call/evaluation snapshot; no approval can migrate to another record."""
        return (record.session_id, record.call_id, record.registry_name, record.request_id,
                record.evaluation_id, intake.session_id, intake.call_id, intake.request_id,
                intake.evaluation_id, intake.payload, intake.receipt_epoch,
                intake.control_schema_version, intake.control_status, intake.control_decision,
                intake.control_directive, intake.control_decision_id,
                json.dumps(intake.control_message, ensure_ascii=False, allow_nan=False, sort_keys=True), gate)

    def await_user_decision(self, record, intake, *, gate, deadline_at, scope, frame):
        """Bind a validated ESCALATE before input. No permit and no execution decision yet."""
        self.bind_intake(record, intake)
        with self._lock:
            self._permit_check(record, intake, gate, deadline_at)
            if (record.user_decision is not None or gate is None
                    or not scope.active(frame)
                    or intake.control_decision != "ESCALATE"
                    or intake.control_directive != "REQUEST_USER_DECISION"):
                raise PermitRefused("APPROVAL_NOT_OPEN")
            record.approval_binding = (scope, frame, self._approval_context(record, intake, gate))
            record.user_decision = "pending"
            record.control_outcome = "escalate"
            return record.approval_binding

    def permitted(self, record, intake, *, gate=None, deadline_at=None, approval=None, execution_frame=None):
        """The PRE Hook returns None (continue) for this call; execution is not assumed.

        With `gate` (the verified entry's HandlerProbe; 2026-11-07) the call's ONE execution
        permit is issued here, bound to the ids, the evaluated arguments (the stored PRE
        bytes), `gate` and the session's state_epoch -- or PermitRefused is raised and the
        record is left for the caller to block: after this Hook's deadline, after a POST for
        the call, a blocked / continuity-lost session, a record already decided, mismatched
        ids, unreadable arguments. Without `gate` (internal tests) nothing is issued and the
        Handler cannot be entered through a probe.
        """
        self.bind_intake(record, intake)
        # Async preparation keeps the existing permit ISSUED. Its actual coroutine
        # entry consumes it under this table's lock, with the original Host frame.
        args = None
        if gate is not None:
            try:
                arguments = json.loads(intake.payload)["arguments"]
            except Exception:
                arguments = None
            checked = canonical_arguments(arguments)
            if checked is None:
                raise PermitRefused("ARGS_UNSUPPORTED")
            args = checked[1]
        with self._lock:
            if gate is not None:
                bound = self._permit_check(record, intake, gate, deadline_at)
            if approval is not None or record.user_decision is not None:
                if (approval is None or approval is not record.approval_binding
                        or record.user_decision != "pending" or gate is None or deadline_at is None
                        or not approval[0].active(approval[1])
                        or self._approval_context(record, intake, gate) != approval[2]):
                    raise PermitRefused("APPROVAL_MISMATCH")
                record.user_decision = "once"
                # Carry the remaining control budget across the human wait, never a new fixed TTL.
                record.permit_deadline_at = deadline_at
            elif getattr(intake, "control_decision", None) == "ESCALATE":
                raise PermitRefused("APPROVAL_REQUIRED")
            if gate is not None:
                if type(gate) in (AsyncBuiltinProbe, RuntimeExecutionGate):
                    binding = approval[:2] if approval is not None else execution_frame
                    if (deadline_at is None or binding is None or not binding[0].active(binding[1])
                            or binding[1][1] != record.registry_name
                            or binding[1][2][1:3] != (record.session_id, record.call_id)
                            or binding[1][3][2] is not gate):
                        raise PermitRefused("RUNTIME_FRAME_REQUIRED" if type(gate) is RuntimeExecutionGate
                                            else "ASYNC_FRAME_REQUIRED")
                    # Bind ALLOW as well as ESCALATE to the original pre-PRE target.
                    # This is execution metadata on the same one-time permit.
                    record.permit_binding = binding
                    record.permit_deadline_at = deadline_at
                record.permit_state, record.permit_reason = PERMIT_ISSUED, None
                record.permit_issued_at = self._clock()
                record.permit_epoch, record.permit_gate, record.permit_args = bound, gate, args
                self._count("permits_issued")
            record.control_outcome = "escalate" if approval is not None else "allow"
            record.permitted = True
            self._decide(record)

    def prepare_async_call(self, ids, gate, args, context, coroutine):
        """Associate the first prepared coroutine with the existing permit; never consume it.

        The Host later receives only a coroutine. This association avoids treating
        a copied ContextVar or an unrelated awaitable as that approved request.
        Same-thread entry still uses the established execution gate.
        """
        with self._lock:
            record = self._records.get(ids)
            if (not self._closed and record is not None and record.permit_gate is gate
                    and type(gate) is AsyncBuiltinProbe and record.permit_state == PERMIT_ISSUED
                    and record.async_call is None):
                record.async_call = (coroutine, gate, args, context)

    def _async_pending_reason(self, record):
        if self._closed:
            return "UNLOADED"
        if record.permit_state != PERMIT_ISSUED:
            return "PERMIT_NOT_ISSUED"
        if record.permit_deadline_at is None or self._clock() >= record.permit_deadline_at:
            return "DEADLINE_PASSED"
        if (record.post_received or record.execution is not None or record.entries
                or record.callback_state != CB_UNDECIDED or record.session_id in self._blocked):
            return "RECORD_NOT_OPEN"
        if record.cancel_reason is not None or self._stop_now():
            return "CANCELLED"
        if self.bindings is not None:
            bound, lost = self.bindings.lookup(record.session_id)
            if lost is not None or bound != record.permit_epoch:
                return "EPOCH_MISMATCH"
        return None

    def _refuse_async_handoff(self, record, reason):
        # Memory only, under the same lock as permit consumption. A consumed
        # permit is never rewritten: entry/exit observations retain execution.
        if record.permit_state == PERMIT_ISSUED:
            record.gate_refusals += 1
            record.gate_last_reason = "ASYNC_HANDOFF_" + reason
            self._count("gate_refused")
            self._revoke(record, record.gate_last_reason)
            self._decide(record)
            self._cond.notify_all()

    def prepare_async_handoff(self, job):
        """Host parent callback before submission: validate without consuming.

        These checks cannot be postponed to the worker: active() deliberately
        authenticates the original thread, not a copy of its context.
        """
        ids = current_call_ids()
        with self._lock:
            record = self._records.get(ids)
            if record is None or type(record.permit_gate) is not AsyncBuiltinProbe:
                return None
            call, binding = record.async_call, record.permit_binding
            reason = self._async_pending_reason(record)
            if reason is None:
                if (call is None or call[0] is not job.coroutine or job.parent is not threading.current_thread()
                        or record.async_handoff is not None or call[3][1] != ids):
                    reason = "COROUTINE_MISMATCH"
                elif binding is None or not binding[0].active(binding[1]):
                    reason = "FRAME_MISMATCH"
                elif record.approval_binding is not None and self._approval_context(
                        record, record.intake, call[1]) != record.approval_binding[2]:
                    reason = "APPROVAL_MISMATCH"
                else:
                    checked = canonical_arguments(call[2])
                    reason = call[1].entry_refusal(ids, call[3], binding)
                    if reason is None and (checked is None or checked[1] != record.permit_args):
                        reason = "ARGS_MISMATCH"
            if reason is not None:
                self._refuse_async_handoff(record, reason)
                raise PermitRefused("ASYNC_HANDOFF_" + reason)
            record.async_handoff = (job, None)
            return record

    @staticmethod
    def _host_worker(job):
        host = sys.modules.get("model_tools")
        lookup = getattr(host, "current_async_handoff", None)
        return callable(lookup) and lookup(job.coroutine) is job

    @staticmethod
    def _parent_stop(job):
        check = getattr(sys.modules.get("tools.interrupt"), "is_thread_interrupted", None)
        # Cross-thread support requires an observable parent stop bit. Missing
        # Host functionality is refused, never converted to permission.
        return None if not callable(check) else bool(check(job.parent.ident))

    def bind_async_handoff(self, job, record):
        """Only the Host's actual worker can bind this existing call's job."""
        with self._lock:
            reason = self._async_pending_reason(record)
            if reason is None and (record.async_handoff is None or record.async_handoff[0] is not job
                    or record.async_handoff[1] is not None or not self._host_worker(job)):
                reason = "WORKER_MISMATCH"
            if reason is None and self._parent_stop(job) is not False:
                reason = "PARENT_CANCELLED_OR_UNAVAILABLE"
            if reason is None:
                call = record.async_call
                reason = call[1].entry_refusal((record.session_id, record.call_id), call[3],
                                               record.permit_binding, handoff=job)
            if reason is not None:
                self._refuse_async_handoff(record, reason)
                raise PermitRefused("ASYNC_HANDOFF_" + reason)
            record.async_handoff = (job, threading.current_thread())

    def finish_async_handoff(self, job, record, reason):
        if record is None:
            return
        with self._lock:
            if record.async_handoff is not None and record.async_handoff[0] is job:
                self._refuse_async_handoff(record, reason.upper())
                record.async_call = record.async_handoff = None

    def close_async_frame(self, scope, frame):
        with self._lock:
            record = self._records.get(frame[2][1:3])
            if (record is not None and record.permit_binding is not None
                    and record.permit_binding[0] is scope and record.permit_binding[1] is frame):
                self._refuse_async_handoff(record, "FRAME_CLOSED")

    def _checked_async_handoff(self, record, gate, context):
        if record.async_handoff is None:
            return None, None
        import asyncio
        job, worker = record.async_handoff
        call = record.async_call
        if (call is None or call[1] is not gate or call[3] is not context
                or call[0] is not job.coroutine or job.authority is not self or job.attachment is not record
                or worker is not threading.current_thread() or not self._host_worker(job)
                or asyncio.current_task() is not job.task or job.task.get_coro() is not call[0]):
            return None, "ASYNC_HOST_MISMATCH"
        if self._parent_stop(job) is not False or job.task.cancelling() or record.cancel_reason is not None:
            return None, "CANCELLED_BEFORE_ENTRY"
        return job, None

    def close_runtime_target(self, call):
        """A Host frame ended without entry: its existing permit cannot outlive it."""
        with self._lock:
            record = self._records.get(call.ids[1:3])
            if (record is not None and record.permit_state == PERMIT_ISSUED
                    and type(record.permit_gate) is RuntimeExecutionGate and record.permit_gate.call is call):
                record.gate_refusals += 1
                record.gate_last_reason = "RUNTIME_SCOPE_CLOSED"
                self._count("gate_refused")
                self._revoke(record, record.gate_last_reason)
                self._decide(record)
                self._cond.notify_all()

    def authorize_entry(self, ids, gate, args, *, async_context=None):
        """Execution gate (HandlerProbe, Tool thread; memory only): consume the call's permit.

        Returns (detached checked arguments, None) -- the ONLY case in which the probe calls the
        original Handler -- or (None, reason). A refusal revokes the permit, blocks the session
        and, for a permitted call, settles it NOT_EXECUTED: the refused dispatch never entered.
        """
        checked = canonical_arguments(args)                      # outside the lock
        with self._lock:
            if self._closed:
                return None, "UNLOADED"
            if ids is None:
                self._count("gate_refused")
                return None, "CALL_IDS_UNAVAILABLE"
            record = self._records.get(ids)
            handoff, host_reason = (self._checked_async_handoff(record, gate, async_context)
                                    if record is not None and type(gate) is AsyncBuiltinProbe else (None, None))
            reason = None
            if record is None:
                reason = "NO_PERMIT_FOR_CALL"
            elif record.permit_state is None:
                reason = "CALL_BLOCKED_BY_ADAPTER" if record.permitted is False else "NO_PERMIT_FOR_CALL"
            elif (record.permit_state == PERMIT_REVOKED and record.permit_reason == "POST_BEFORE_ENTRY"
                  and record.post_status in _ABANDON_STATUSES and not record.entries):
                # 2026-11-08: Hermes abandoned this call (POST cancelled/timeout) before the permit was
                # used; this is its abandoned worker arriving late -- expected, refused, not an attack
                reason = "LATE_DISPATCH_AFTER_ABANDON"
            elif (type(gate) is AsyncBuiltinProbe and record.permit_state == PERMIT_REVOKED
                  and str(record.permit_reason).startswith("ASYNC_HANDOFF_")):
                reason = "LATE_DISPATCH_AFTER_ABANDON"
            elif record.permit_state != PERMIT_ISSUED:
                reason = "PERMIT_" + record.permit_state
            elif host_reason is not None:
                reason = host_reason
            elif record.permit_deadline_at is not None and self._clock() >= record.permit_deadline_at:
                reason = "APPROVAL_EXPIRED"
            elif (record.approval_binding is not None
                  and (not (record.approval_binding[0].execution_active(record.approval_binding[1], handoff)
                            if type(gate) is AsyncBuiltinProbe else
                            record.approval_binding[0].active(record.approval_binding[1]))
                       or self._approval_context(record, record.intake, gate) != record.approval_binding[2])):
                reason = "APPROVAL_MISMATCH"
            elif record.permit_gate is not gate or gate.registry_name != record.registry_name:
                reason = "TOOL_MISMATCH"
            elif (type(gate) is AsyncBuiltinProbe
                  and (async_reason := gate.entry_refusal(ids, async_context, record.permit_binding, handoff=handoff)) is not None):
                reason = async_reason
            elif (type(gate) is RuntimeExecutionGate
                  and (runtime_reason := gate.entry_refusal(ids, record.permit_binding)) is not None):
                reason = runtime_reason
            elif ids[0] in self._blocked:
                reason = "SESSION_BLOCKED"
            elif (record.execution is not None or record.entries or record.post_received
                  or record.watch_late_entry or record.callback_state != CB_UNDECIDED):
                reason = "RECORD_NOT_OPEN"
            else:
                bound, lost = (None, None) if self.bindings is None else self.bindings.lookup(ids[0])
                if lost is not None:
                    reason = "CONTINUITY_LOST"
                elif self.bindings is not None and bound != record.permit_epoch:
                    reason = "EPOCH_MISMATCH"
                elif checked is None:
                    reason = "ARGS_UNSUPPORTED"
                elif checked[1] != record.permit_args:
                    reason = "ARGS_MISMATCH"
                elif self._stop_now():
                    # 2026-11-08: THE linearization point -- the stop bit is read under the same lock the
                    # permit is consumed under: stop first -> no entry; otherwise the entry wins
                    reason = "CANCELLED_BEFORE_ENTRY"
                    if record.cancel_reason is None:
                        record.cancel_reason, record.cancel_at = "THREAD_STOP_REQUESTED", self._clock()
            if reason is None and type(gate) in (AsyncBuiltinProbe, RuntimeExecutionGate):
                # Identity checks may take time; recheck the start budget and
                # delegated parent's cancellation at the consumption boundary.
                if self._clock() >= record.permit_deadline_at:
                    reason = "APPROVAL_EXPIRED"
                elif handoff is not None and (not self._host_worker(handoff) or self._parent_stop(handoff) is not False):
                    reason = "CANCELLED_BEFORE_ENTRY"
            if reason is None:
                record.permit_state = PERMIT_CONSUMED
                record.permit_consumed_at = self._clock()
                record.permit_gate = record.permit_args = record.permit_binding = None
                record.async_call = record.async_handoff = None
                self._count("permits_consumed")
                return checked[0], None
            self._count("gate_refused")
            if reason in ("LATE_DISPATCH_AFTER_ABANDON", "CANCELLED_BEFORE_ENTRY"):
                # 2026-11-08: a cancelled call's own dispatch: refused, recorded, the session stays open
                self._count("late_dispatch_after_abandon" if reason == "LATE_DISPATCH_AFTER_ABANDON"
                            else "cancelled_before_entry")
                record.gate_refusals += 1
                record.gate_last_reason = reason
                self._revoke(record, reason)
                self._anomaly(record, reason)
                self._decide(record)
                logger.info("CTRL+AI guard loop: Handler entry refused (%s) evaluation=%s", reason,
                            record.evaluation_id)
                self._cond.notify_all()
                return None, reason
            self._blocked.setdefault(ids[0], "GATE_" + reason)
            if record is not None:
                record.gate_refusals += 1
                record.gate_last_reason = reason
                self._revoke(record, reason)
                self._anomaly(record, "HANDLER_DISPATCH_REFUSED_" + reason, block=True)
                self._decide(record)
            logger.info("CTRL+AI guard loop: Handler entry refused (%s) evaluation=%s", reason,
                        None if record is None else record.evaluation_id)
            self._cond.notify_all()
            return None, reason

    # ------------------------------------------------------- observations
    def on_probe(self, kind, ids, registry_name):
        """HandlerProbe sink; runs on the Tool's own thread: memory only, no I/O."""
        if ids is None:
            with self._lock:
                self._count("probe_refused" if kind == "refused" else "probe_unlinked")
            return
        with self._lock:
            if self._closed:
                return
            record = self._records.get(ids)
            if record is None:
                self._count("probe_refused" if kind == "refused" else "probe_unlinked")
                return
            if kind == "refused":
                self._count("probe_refused")         # authorize_entry already recorded the refusal
                return
            self._count("probe_linked")
            if record.registry_name != registry_name:
                self._anomaly(record, "PROBE_TOOL_MISMATCH", block=True)
            if kind == "enter":
                record.entries += 1
                if record.entries > 1:
                    self._anomaly(record, "HANDLER_ENTERED_MORE_THAN_ONCE")
                if record.permitted is not True or record.watch_late_entry \
                        or record.execution in (NOT_EXECUTED, EXECUTION_UNKNOWN):
                    self._anomaly(record, "HANDLER_ENTRY_NOT_PERMITTED_OR_LATE", block=True)
                    if record.permitted is False:
                        self._withhold(record, "EXECUTION_CONTRADICTED_BY_HANDLER_ENTRY")
            else:
                record.exits += 1
                record.exit_kind = "return" if kind == "return" else "raise"
                record.exited_at = self._clock()
            self._decide(record)

    def on_post(self, payload):
        """POST Hook sink: link by exact ids, decide, send the callback (bounded)."""
        session_id, call_id = payload.get("session_id"), payload.get("tool_call_id")
        if not _text(session_id) or not _text(call_id):
            with self._lock:
                self._count("post_unlinked")
            return
        key = (session_id, call_id)
        with self._lock:
            if self._closed:
                return
            record = self._records.get(key)
            if record is None:
                self._count("post_unlinked")
                status = payload.get("status")
                if status in _ABANDON_STATUSES:
                    # 2026-11-08: Hermes abandoned this call before its PRE reached this table: its
                    # worker may still come; refuse that PRE (admit) instead of dropping the evidence
                    self._mark_abandoned(key, "POST_" + status.upper())
                    self._count("post_before_pre")
                    self._cond.notify_all()
                return
            if record.post_received:
                self._count("post_duplicate")
                self._anomaly(record, "POST_DUPLICATE")
                return
            record.post_received = True
            self._count("post_linked")
            status = payload.get("status")
            record.post_status = status if type(status) is str else "NOT_PROVIDED"
            error_type = payload.get("error_type")
            record.post_error_type = error_type if type(error_type) is str else None
            record.post_at = self._clock()
            if record.post_status in _ABANDON_STATUSES and record.cancel_reason is None:
                record.cancel_reason, record.cancel_at = "POST_" + record.post_status.upper(), record.post_at
            # Hermes is done with this call: a permit not consumed by now never will be
            self._revoke(record, "POST_BEFORE_ENTRY")
            needs_result = record.permitted is True and record.execution is None
            abandoned_before_entry = record.post_status in _ABANDON_STATUSES and not record.entries
            if record.permitted is False and record.post_status != "blocked" and not abandoned_before_entry:
                # (2026-11-08: Hermes abandoning a call this Adapter blocked is not a contradiction)
                self._anomaly(record, "POST_NOT_BLOCKED_FOR_BLOCKED_CALL", block=True)
                if not (record.gate_refusals and not record.entries):
                    # (2026-11-07) a refused dispatch explains the POST: the Handler was not
                    # entered, NOT_EXECUTED stays true and is delivered
                    self._withhold(record, "EXECUTION_CONTRADICTED_BY_POST")
        if needs_result:
            encoded, loss = _serialize_result(payload)        # outside the lock
            with self._lock:
                record.post_result_json, record.post_result_loss = encoded, loss
        with self._lock:
            self._decide(record)
            ready = record.callback_state in (CB_READY, CB_RETRY)
        if ready:
            self.drive(record, self._clock() + self.settings.callback_deadline)

    # ----------------------------------------------------------- decision
    def _withhold(self, record, reason):
        """Under the lock. Evidence that the Tool ran (or started) has arrived for a call this
        Adapter blocked (execution already decided NOT_EXECUTED at the block), while that callback
        is still undelivered: never deliver it.
        ARSF then keeps the call pending, which is the truthful state; the session is already
        blocked by the anomaly. A callback that was already acknowledged is never taken back
        (2026-11-05): the contradiction is recorded in the anomalies and the session block."""
        if record.callback_state in (CB_READY, CB_RETRY) and not record.sending:
            self._settle(record, CB_FAILED, reason)

    def _decide(self, record):
        """Under the lock. Sets execution + callback body once; never reverses."""
        if record.execution is not None or record.permitted is None:
            return
        now = self._clock()
        settle = self.settings.settle
        loss = None
        if record.permitted is False:
            execution, basis = NOT_EXECUTED, "ADAPTER_PRE_BLOCK"
            if record.cancel_reason is not None:
                basis = "ADAPTER_PRE_BLOCK_CANCELLED:" + record.cancel_reason
        elif record.gate_refusals and not record.entries and record.permit_state != PERMIT_CONSUMED:
            # 2026-11-07: Hermes dispatched this call and the execution gate refused it before
            # the Handler; its permit is revoked, so no later dispatch can enter either
            execution, basis = NOT_EXECUTED, "HANDLER_DISPATCH_REFUSED_BY_GATE"
            if record.gate_last_reason in ("LATE_DISPATCH_AFTER_ABANDON", "CANCELLED_BEFORE_ENTRY"):
                basis = "HANDLER_DISPATCH_REFUSED:" + record.gate_last_reason
        elif record.entries:
            if record.exits < record.entries:
                return                                  # running: never closed early
            execution = EXECUTED
            basis = "HANDLER_ENTRY_AND_EXIT_OBSERVED:" + str(record.exit_kind)
            if record.post_received:
                if record.post_status in ("ok", "error"):
                    loss = record.post_result_loss
                else:
                    loss = "POST_STATUS_" + str(record.post_status).upper()
            elif now - record.exited_at >= settle:
                loss = "POST_NOT_RECEIVED"
            else:
                return                                  # wait for the POST
        elif (record.post_received and record.post_status in _ABANDON_STATUSES
              and record.permit_state == PERMIT_REVOKED and record.permit_reason == "POST_BEFORE_ENTRY"):
            # 2026-11-08: Hermes abandoned the call while its permit was ISSUED and unconsumed; the POST
            # revoked it, so the Handler can no longer be entered through the gate: not executed
            execution = NOT_EXECUTED
            basis = "PERMIT_REVOKED_UNCONSUMED_AT_POST_" + record.post_status.upper()
        elif record.post_received:
            if record.post_status == "blocked":
                execution, basis = NOT_EXECUTED, "POST_BLOCKED_NO_HANDLER_ENTRY"
            elif record.post_status in ("ok", "error"):
                execution = EXECUTION_UNKNOWN
                basis = "POST_" + record.post_status.upper() + "_WITHOUT_HANDLER_OBSERVATION"
            elif now - record.post_at >= settle:
                execution = EXECUTION_UNKNOWN
                basis = "POST_" + str(record.post_status).upper() + "_NO_ENTRY_AFTER_SETTLE"
                record.watch_late_entry = True
            else:
                return
        else:
            return                                      # no POST yet: keep waiting
        record.execution, record.execution_basis = execution, basis
        self._revoke(record, "EXECUTION_DECIDED")
        result_json = None
        if execution == EXECUTED:
            result_json = record.post_result_json if loss is None else None
            if result_json is None and loss is None:
                loss = "RESULT_NOT_CAPTURED"
            record.result_delivered = result_json is not None
            record.result_loss = loss
        else:
            record.result_delivered = False
        record.post_result_json = None
        self._prepare_callback(record, result_json)

    def _prepare_callback(self, record, result_json=None):
        """Under the lock, execution already decided: settle without a callback, hold the call as
        RECEIPT_UNRESOLVED, or build the callback body once (never twice). `result_json` is the
        EXECUTED call's result bytes (None for NOT_EXECUTED / EXECUTION_UNKNOWN and for a
        recovered receipt, whose execution was decided NOT_EXECUTED at the block)."""
        if record.callback_state not in (CB_UNDECIDED, CB_UNRESOLVED):
            return
        execution = record.execution
        if execution != EXECUTED:
            result_json = None
        if record.evaluation_id is None:
            if record.receipt_uncertain and record.permitted is False:
                # ARSF may hold this call's evaluation (the receipt was lost in transit): the
                # session is NOT free until a re-send of the original bytes says what ARSF holds.
                intake = record.intake
                stage = getattr(intake, "transport_stage", None) if intake is not None else None
                if intake is not None and receipt_retry_class(intake) == "permanent":
                    # The answer named another call / evaluation, or ARSF refused explicitly after a
                    # send it may have stored: what it holds cannot be learned by re-sending -> the
                    # session is blocked rather than continued over an unknown pending call.
                    reason = ("RECEIPT_ID_MISMATCH" if stage == "id_mismatch"
                              else f"RECEIPT_REJECTED_HTTP_{intake.http_status}")
                    self._settle(record, CB_FAILED, reason)
                    return
                if record.callback_state != CB_UNRESOLVED:
                    record.callback_state = CB_UNRESOLVED
                    record.callback_reason = "RECEIPT_" + str(stage or f"HTTP_{getattr(intake, 'http_status', None)}").upper()
                    self._count("receipt_unresolved")
                    self._cond.notify_all()
                return
            self._settle(record, CB_NOT_REQUIRED, "NO_EVALUATION")
            return
        if record.receipt_status == "FAILED":
            self._settle(record, CB_NOT_REQUIRED, "EVALUATION_FAILED_AT_RECEIPT")
            return
        if record.receipt_status == "RESULT_RECORDED":
            # The receipt was a replay for an evaluation whose result is already recorded at ARSF
            # (guard_control blocks such a call): nothing is pending there for this call, and a
            # second callback could only conflict with the recorded one (2026-11-05).
            self._settle(record, CB_NOT_REQUIRED, "EVALUATION_ALREADY_SETTLED")
            return
        record.callback_request_id = str(uuid.uuid4())
        fields = {"request_id": record.callback_request_id, "session_id": record.session_id,
                  "call_id": record.call_id, "execution": execution}
        if record.user_decision == "once":
            fields["user_decision"] = "ALLOW"
        elif record.user_decision == "deny":
            # Older Hermes versions also return deny when an interrupt drains the UI queue.
            modal = sys.modules.get("hermes_cli.cli_modal_mixin")
            if getattr(modal, "DISTINCT_APPROVAL_INTERRUPT", False) is True:
                fields["user_decision"] = "DENY"
        head = json.dumps(fields, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        body = head[:-1] + b',"result":' + (result_json if result_json is not None else b"null") + b"}"
        if len(body) > MAX_CALLBACK_BODY_BYTES:
            record.result_delivered, record.result_loss = False, "RESULT_TOO_LARGE"
            body = head[:-1] + b',"result":null}'
        record.callback_body = body
        record.callback_state = CB_READY
        record.ready_at = self._clock()                     # the callback's lifetime starts here
        record.next_retry_at = record.ready_at
        self._cond.notify_all()

    # ----------------------------------------------------- receipt recovery
    def recover(self, record, deadline_at):
        """Re-send this record's ORIGINAL PRE bytes until ARSF's answer settles what it holds, the
        driving Hook's deadline passes, or the overall attempt bound is reached (session blocked).
        Only for RECEIPT_UNRESOLVED records; never reads /control, never changes `permitted`."""
        with self._lock:
            while record.sending:
                remaining = deadline_at - self._clock()
                if remaining <= 0:
                    return
                self._cond.wait(min(remaining, self.settings.poll))
            if (self._closed or record.callback_state != CB_UNRESOLVED or record.intake is None
                    or self.bindings is None):
                return
            record.sending = True
            intake = record.intake
        state, reason, delay, this_drive = None, None, 0.1, 0
        try:
            while True:
                remaining = deadline_at - self._clock()
                with self._lock:
                    if record.receipt_attempts >= self.settings.max_receipt_resends:
                        state, reason = CB_FAILED, "RECEIPT_RETRY_EXHAUSTED"
                        break
                    if remaining <= 0.05 or this_drive >= RECEIPT_RESENDS_PER_DRIVE:
                        break                                   # stays RECEIPT_UNRESOLVED
                    record.receipt_attempts += 1
                    this_drive += 1
                    self._count("receipt_resends")
                outcome = resend_pre_request(self.endpoint, self.bindings, intake, timeout=remaining)
                if outcome in (OUTCOME_ACCEPTED, OUTCOME_EVALUATION_FAILED):
                    state, reason = "recovered", outcome
                    break
                if outcome == OUTCOME_CONTINUITY_LOST:
                    state, reason = CB_FAILED, "RECEIPT_CONTINUITY_LOST"
                    break
                retry = receipt_retry_class(intake)
                if retry != "retry":
                    state = CB_FAILED
                    reason = ("RECEIPT_ID_MISMATCH" if intake.transport_stage == "id_mismatch"
                              else f"RECEIPT_REJECTED_HTTP_{intake.http_status}")
                    break
                remaining = deadline_at - self._clock()
                if remaining <= 0.05:
                    break
                self._sleep(min(delay, remaining))
                delay = min(delay * 2, 1.0)
        finally:
            with self._lock:
                record.sending = False
                if self._closed:
                    pass
                elif state == "recovered":
                    record.request_id = intake.request_id
                    record.evaluation_id = intake.evaluation_id
                    record.intake_outcome = intake.outcome
                    record.receipt_status = intake.status
                    self._count("receipt_recovered")
                    if record.entries and record.callback_state == CB_UNRESOLVED:
                        # The Handler was seen entering a call this Adapter blocked: the recovered
                        # evaluation must not be settled as NOT_EXECUTED (existing contradiction rule).
                        self._settle(record, CB_FAILED, "EXECUTION_CONTRADICTED_BY_HANDLER_ENTRY")
                    else:
                        self._prepare_callback(record)          # -> READY / NOT_REQUIRED
                elif state == CB_FAILED:
                    self._settle(record, CB_FAILED, reason)
                else:
                    record.callback_reason = "RECEIPT_" + str(intake.transport_stage or
                                                              f"HTTP_{intake.http_status}").upper()
                    self._cond.notify_all()
        logger.info("CTRL+AI guard loop: receipt recovery %s (%s) attempts=%d evaluation=%s",
                    record.callback_state, reason, record.receipt_attempts, record.evaluation_id)

    # ------------------------------------------------------------- callback
    def drive(self, record, deadline_at):
        """Send this record's callback (same bytes) until a valid ACK, a final refusal, or this
        drive's budget `deadline_at`. Retry policy (module doc): waits for `next_retry_at` inside
        the budget, counts only real sends, keeps the record RETRYABLE when the budget ends, and
        fails it only on a final refusal, `max_attempts` sends or `callback_lifetime` seconds."""
        with self._lock:
            while record.sending:
                remaining = deadline_at - self._clock()
                if remaining <= 0:
                    return
                self._cond.wait(min(remaining, self.settings.poll))
            if self._closed or record.callback_state not in (CB_READY, CB_RETRY):
                return
            record.sending = True
            body = record.callback_body
            path = f"{_PATH}/{record.evaluation_id}/result"
        headers = {"Authorization": f"Bearer {self.settings.token}"}
        state, reason, ack, http = None, None, None, None
        interrupted = None
        seq = None
        sent = 0
        try:
            while True:
                now = self._clock()
                remaining = deadline_at - now
                with self._lock:
                    if record.callback_state not in (CB_READY, CB_RETRY):
                        break                                   # settled meanwhile (contradiction / unload)
                    if record.ready_at is not None and now - record.ready_at >= self.settings.callback_lifetime:
                        state, reason = CB_FAILED, "RETRY_LIFETIME_EXHAUSTED"
                        self._count("lifetime_exhausted")
                        break
                    if record.callback_attempts >= self.settings.max_attempts:
                        state, reason = CB_FAILED, "RETRY_EXHAUSTED"
                        break
                    wait = (record.next_retry_at or now) - now
                    if wait > remaining - 0.05:
                        # the next send may not happen inside this drive's budget: leave the
                        # record as it is (no send, no attempt counted); a later drive continues
                        self._count("retry_waits")
                        break
                    if remaining <= 0.05:
                        break
                if wait > 0:
                    self._sleep(wait)
                    remaining = deadline_at - self._clock()
                    if remaining <= 0.05:
                        break
                with self._lock:
                    if record.callback_state not in (CB_READY, CB_RETRY):
                        break
                    if record.ready_at is not None and self._clock() - record.ready_at >= self.settings.callback_lifetime:
                        state, reason = CB_FAILED, "RETRY_LIFETIME_EXHAUSTED"   # the wait crossed the lifetime
                        self._count("lifetime_exhausted")
                        break
                    record.send_seq += 1
                    seq = record.send_seq
                    record.callback_attempts += 1
                    record.last_send_started_at = self._clock()
                    sent += 1
                    self._count("callback_attempts")
                try:
                    status, response = _exchange(self.endpoint, "POST", path, body,
                                                 headers=headers, timeout=remaining)
                except IntakeTransportError as exc:
                    # incl. a 200 whose body could not be read as JSON (truncated / corrupted answer):
                    # the same bytes are sent again and ARSF replays the recorded result. A 200 that
                    # parses but is not the contracted ACK is final (ACK_INVALID, _classify).
                    state, reason, http = CB_RETRY, "TRANSPORT_" + exc.stage.upper(), exc.http_status
                else:
                    http = status
                    state, reason, ack = self._classify(record, status, response)
                ended = self._clock()
                with self._lock:
                    record.last_send_ended_at = ended
                    record.last_error = None if state in (CB_ACKED, CB_NOT_REQUIRED) else reason
                    if len(record.send_log) >= SEND_LOG_ENTRIES:
                        del record.send_log[0]
                    record.send_log.append({"seq": seq, "started": record.last_send_started_at, "ended": ended,
                                            "outcome": state, "reason": reason, "http": http})
                    if state == CB_RETRY:
                        backoff = min(RETRY_INITIAL_SECONDS * (2 ** (record.callback_attempts - 1)),
                                      RETRY_MAX_SECONDS)
                        record.next_retry_at = ended + backoff
                        record.callback_reason = reason
                if state != CB_RETRY:
                    break
                # loop: the next send waits for next_retry_at inside the remaining budget
        except BaseException as exc:
            # Not a transport failure: the record stays RETRYABLE (below) and the exception
            # propagates exactly as before; only its TYPE is logged (2026-11-04).
            interrupted = type(exc).__name__
            raise
        finally:
            with self._lock:
                record.sending = False
                if state is None:
                    state, reason = CB_RETRY, record.callback_reason or ("INTERRUPTED" if interrupted else "DEADLINE")
                    if interrupted and record.next_retry_at is not None and record.next_retry_at <= self._clock():
                        record.next_retry_at = self._clock() + RETRY_INITIAL_SECONDS
                if self._closed or record.callback_state not in (CB_READY, CB_RETRY):
                    pass                                        # never overwrite a settled record
                elif state == CB_RETRY:
                    record.callback_state, record.callback_reason = CB_RETRY, reason
                    self._cond.notify_all()
                else:
                    if ack is not None:
                        record.ack = ack
                    self._settle(record, state, reason)
                if sent:
                    self._count("callbacks_sent")
            if interrupted is not None:
                logger.info("CTRL+AI guard loop: callback interrupted by %s, kept %s evaluation=%s "
                            "execution=%s", interrupted, record.callback_state, record.evaluation_id,
                            record.execution)
        logger.info("CTRL+AI guard loop: callback %s (%s) sends=%d attempts=%d evaluation=%s execution=%s",
                    record.callback_state, reason, sent, record.callback_attempts, record.evaluation_id,
                    record.execution)

    def _classify(self, record, status, body):
        code = None
        error = body.get("error") if type(body) is dict else None
        if type(error) is dict and type(error.get("code")) is str and len(error["code"]) <= 64:
            code = error["code"]
        if status == 200:
            ack = self._check_ack(record, body)
            if ack is None:
                return CB_FAILED, "ACK_INVALID", None
            return CB_ACKED, "RESULT_RECORDED", ack
        if status == 409 and code == "PEI_NOT_READY":
            return CB_RETRY, "PEI_NOT_READY", None
        if status == 409 and code == "EVALUATION_FAILED":
            return CB_NOT_REQUIRED, "EVALUATION_FAILED", None
        if status in (401, 403):
            return CB_FAILED, f"AUTH_{status}", None
        if status in RETRYABLE_HTTP:
            # 408 / 429 / 500 / 502 / 504: ARSF (or something in front of it) did not take the result
            # now; the same bytes are sent again later. Retry-After is not read (not supported).
            return CB_RETRY, f"HTTP_{status}", None
        # 400 and other 4xx (incl. 404 EVALUATION_NOT_FOUND after an EV restart, 409 STATE_CONFLICT /
        # IDENTITY_MISMATCH) and 503 RESULT_ENDPOINT_DISABLED: final -- the result is never
        # re-addressed to another evaluation or session, and a setting is not retried.
        return CB_FAILED, f"HTTP_{status}_{code or 'NO_CODE'}", None

    @staticmethod
    def _check_ack(record, body):
        if type(body) is not dict or set(body) != _ACK_KEYS:
            return None
        expected = {"request_id": record.callback_request_id,
                    "evaluation_id": record.evaluation_id, "session_id": record.session_id,
                    "call_id": record.call_id, "status": "RESULT_RECORDED",
                    "execution": record.execution}
        if any(type(body[k]) is not str or body[k] != v for k, v in expected.items()):
            return None
        summary = body["result_summary"]
        if (type(summary) is not dict
                or summary.get("result_present") is not bool(record.result_delivered)
                or type(body["call_index"]) is not int or type(body["next_state_index"]) is not int
                or body["next_state_index"] != body["call_index"] + 1):
            return None
        return {"call_index": body["call_index"], "next_state_index": body["next_state_index"],
                "result_summary": dict(summary)}

    # ---------------------------------------------------------------- unload
    def close(self):
        """Unload: stop all waits and sends; drop every record (unsent results are lost)."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            unsent = sum(1 for r in self._records.values() if r.callback_state not in _SETTLED)
            self._count("unsent_at_unload", unsent)
            self._records.clear()
            self._open.clear()
            self._cond.notify_all()
        if unsent:
            logger.info("CTRL+AI guard loop: unloaded with %d unsent result callback(s)", unsent)
