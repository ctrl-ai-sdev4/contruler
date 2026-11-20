"""guard_control: validated Guard control, gated execution and limited classic CLI approval.

Stage 2 of the Guard loop (2026-10-30). The Hook:

  1. sends the native-MCP PRE request exactly as `pre_intake` does (same
     request builder, same bounded IntakeStore, same 202 receipt checks, same
     idempotent re-send of the ORIGINAL bytes for a repeated call) and keeps
     the validated `evaluation_id`;
  2. reads `GET <arsf>/v1/runtime/evaluations/{evaluation_id}/control` with
     its own bearer token until the server says READY or FAILED, or until the
     Hook's OVERALL deadline (measured from before the PRE send) runs out;
  3. returns None (continue) when the control body is schema "1.0",
     READY, and its `result` is a valid ALLOW/CONTINUE whose tool_call
     (request_id / session_id / call_id) and evaluation_id are exactly the ones
     this Hook sent and received; a verified ESCALATE may also continue after
     the restricted approval flow below issues its one execution permit.

Control body, schema 1.0 (2026-11-02; replaces the 9-key body, which this
module no longer accepts): {control_schema_version, evaluation_id,
control_status, result, failure}. READY carries Enforcement's NORMAL result:
ALLOW/CONTINUE, DENY/BLOCK, ESCALATE/REQUEST_USER_DECISION + message,
TRANSFORM/REQUEST_REVISION + transform -- each with tool_call, decision_id and
evaluation_id. Each is validated (keys, pair, ids, message / transform
structure) and the validated result is kept in the IntakeRecord.

DENY blocks as a policy DENY. ESCALATE and TRANSFORM are accepted as normal
results (decision, directive, trace ids and message / transform stay unchanged).
ESCALATE approval supports verified controlled Registry built-ins and native MCP calls in
the classic CLI, with the loop and a current public tool_execution middleware frame.
Async built-ins also require that frame for ALLOW and enter on its original thread
or its explicitly verified Host worker;
coroutine preparation issues no execution observation or additional permit.
It reuses allow_hook's existing CLI lookup and input/display boundary, never the
policy response parser or TerminalResume's Handler override. Pending approval
issues no permit and decides no execution. Exact once plus revalidated call,
evaluation, arguments, probe, execution authority, cancellation and deadline
issues one LinkTable permit; Hermes dispatches normally through HandlerProbe.
Other choices and failures block; unavailable approval environments
keep user_decision_unsupported. TRANSFORM retains its existing blocking behavior.
Everything else blocks with its own
label: FAILED, still PENDING at the deadline, an unknown or missing schema
version, any id mismatch, contradictory pairs, unexpected keys, a malformed
result, non-200 answers, malformed bodies, transport failures, and every
intake failure.

Timing. `ctrlai_control_deadline_seconds` bounds PRE send, all control reads
and non-human work; `ctrlai_arsf_timeout_seconds` bounds each socket
operation; `ctrlai_control_poll_seconds` is the pause between PENDING reads
(no busy polling). Without approval the deadline must stay below Hermes' own
hook callback timeout. The existing classic CLI lookup requires the ALREADY
configured hook timeout=0 (caller thread/TLS); this Adapter changes no setting.
Only time in the verified CLI callback is excluded using human_wait_window(),
bounded by the Host's approvals.timeout / human_wait_ceiling(). After once, the
remaining non-human budget also bounds Handler entry; no fixed TTL is added.
A late ALLOW that arrives after the Hook has blocked is not used
by anyone: the Hook has already returned and nothing here runs, re-runs or
schedules a Tool.

The control token is trusted Plugin configuration, held in this closure only;
it is never logged and never written back to Hermes. It is NOT the ARSF PEI
read token nor the result callback token (the server refuses a shared value).

Guard loop (2026-11-03): when a result write token is configured, the router
also admits each call to its session's order, links it to its execution
observation and sends ARSF's result callback (guard_loop.py). Revision requests
to the agent remain unsupported.

Receipt recovery (2026-11-06, E6): when the PRE send fails in a way that
leaves it unknown whether ARSF stored the request (the answer was lost), the
Hook re-sends the SAME stored bytes within its remaining overall deadline
(bounded attempts, growing pauses). A recovered receipt continues the normal
flow (control read, one execution at most); when the deadline runs out the
Hook still blocks, and with the loop on the call is held RECEIPT_UNRESOLVED
so the session's next PRE first recovers and settles it (guard_loop.py). An
explicit refusal or an answer for another call is never retried.

Execution gate (2026-11-07, X1/X1_B): with the loop on, a verified
ALLOW/CONTINUE no longer just returns None. The verified entry's Handler
wrapper (hermes_registry.handler_gate) and the call's ONE execution permit
(guard_loop.LinkTable.permitted) are obtained first; only then does the Hook
continue. The wrapper calls the Handler only for a call holding that permit,
so a Hermes dispatcher that ignores this Hook's block (or skips it) cannot
run the Handler. Every Hook also (re)wraps all native-MCP entries first
(guard_registered_mcp_entries).

Cancellation (2026-11-08): with the loop on, the Hook checks for this call's
cancellation (Hermes' POST cancelled/timeout for it, or Hermes' stop bit on
this thread -- guard_loop.LinkTable.cancellation) after its session admitted
it and before the PRE is sent, between /control reads, and when the permit
would be issued. A cancelled call is blocked (`cancelled`, NOT_EXECUTED); a
call Hermes abandoned before it reached its session is refused in `admit`
(`loop_cancelled_before_pre`, nothing sent). An ALLOW read after the
cancellation is never used. Without the loop (no result token) only the stop
bit is checked, once, before a verified ALLOW is returned.
"""
import copy
import json
import logging
import math
import sys
import time
from contextvars import ContextVar
from threading import current_thread, get_ident

from .pre_intake import (ArsfEndpoint, IntakeConfigError, IntakeStore, IntakeTransportError,
                         OUTCOME_ACCEPTED, OUTCOME_CONTINUITY_LOST, OUTCOME_NOT_SENT, _PATH, _exchange,
                         intake_builtin_call, intake_mcp_call, receipt_retry_class, resend_pre_request)

logger = logging.getLogger(__name__)

#: The ONE control body version this module accepts (ARSF control schema 1.0).
CONTROL_SCHEMA_VERSION = "1.0"
_CONTROL_KEYS = frozenset({"control_schema_version", "evaluation_id", "control_status",
                           "result", "failure"})
#: decision -> (directive, conditional object). The only normal results.
_RESULT_SHAPES = {"ALLOW": ("CONTINUE", None), "DENY": ("BLOCK", None),
                  "ESCALATE": ("REQUEST_USER_DECISION", "message"),
                  "TRANSFORM": ("REQUEST_REVISION", "transform")}
_RESULT_COMMON = frozenset({"tool_call", "decision_id", "evaluation_id", "decision", "directive"})
_FAILURE_KEYS = frozenset({"code", "retryable", "stage"})
_STAGES = ("evaluation", "decision", "enforcement")
_DEFAULT_DEADLINE = 10.0
_DEFAULT_POLL = 0.25
#: 2026-11-06 receipt recovery inside the Hook: re-sends after the FIRST send (same bytes),
#: and the first pause between them (doubling, capped); all within the overall deadline.
_RECEIPT_RESENDS = 3
_RECEIPT_RESEND_PAUSE = 0.1
_MAX_TOKEN_LENGTH = 512

#: Control outcome labels (local diagnostics, not server codes). Only these
#: reach the Hook message; ids, arguments, tokens and bodies never do.
CONTROL_ALLOW = "allow"                       # READY + ALLOW/CONTINUE + ids verified -> continue
CONTROL_DENY = "deny"                         # READY + DENY/BLOCK (policy DENY)
CONTROL_ESCALATE = "escalate"                 # policy stays ESCALATE, even after user approval
CONTROL_USER_DENIED = "user_denied"
CONTROL_APPROVAL_FAILED = "user_decision_failed"
#: Unsupported approval environments / revision flow: accepted result, no execution.
CONTROL_USER_DECISION_UNSUPPORTED = "user_decision_unsupported"
CONTROL_REVISION_UNSUPPORTED = "revision_unsupported"
CONTROL_FAILED = "failed"                     # FAILED (evaluation / Decision source / Enforcement)
CONTROL_TIMEOUT = "timeout"                   # still PENDING at the overall deadline
CONTROL_REJECTED = "rejected"                 # non-200 answer (401/404/503/...)
CONTROL_TRANSPORT_FAILED = "transport_failed"  # connect/send/timeout/bad answer
CONTROL_STRUCTURE = "structure"               # keys/ids/pairs/result not as contracted
CONTROL_VERSION = "unsupported_version"       # control_schema_version missing or not "1.0"
CONTROL_INTAKE = "intake_"                    # prefix: intake outcome (not_sent, conflict, rejected, ...)
#: intake_continuity_lost (2026-11-05): ARSF no longer holds (or never held) the state this
#: session is bound to, so its continuity cannot be confirmed. Nothing was executed, nothing
#: was recovered, no new session was started on the caller's behalf (pre_intake module doc).
CONTROL_CONTINUITY_LOST = CONTROL_INTAKE + OUTCOME_CONTINUITY_LOST
#: The receipt says a result is ALREADY RECORDED for this evaluation (a replayed PRE for a call whose
#: one execution was settled). Its stored control result is never read again as permission (2026-11-05).
OUTCOME_ALREADY_SETTLED = "already_settled"
#: guard loop (2026-11-03): this call was not sent because of its session's order
#: (session_order_timeout, session_blocked, duplicate_call, link_capacity, ...)
LOOP_SESSION = "loop_"
#: ALLOW/CONTINUE was read, but the Handler probe could not be installed on the
#: verified entry, so the execution could not be observed -> not executed.
LOOP_OBSERVATION_UNAVAILABLE = "loop_observation_unavailable"
#: 2026-11-07 execution gate: ALLOW/CONTINUE was read but the call's one-time execution permit
#: could not be issued (deadline passed, a POST already arrived, session blocked / continuity
#: lost, ids or arguments not bindable) -> not executed.
LOOP_PERMIT_REFUSED = "loop_execution_permit_refused"
#: 2026-11-08: the call was cancelled (Hermes' POST cancelled/timeout for it, or Hermes' stop bit on the
#: Hook's thread) before its Handler -> not executed. An ALLOW read after that is not used.
CONTROL_CANCELLED = "cancelled"


def _thread_stop_requested():
    """2026-11-09: Hermes' stop bit for THIS thread (tools.interrupt.is_interrupted(), set by
    AIAgent.interrupt()), for the loop-less ALLOW path. The module is taken from sys.modules only:
    nothing is imported and no file is read on the Tool path (the 2026-11-08 version imported
    guard_loop here). True only when Hermes says so."""
    module = sys.modules.get("tools.interrupt")
    check = getattr(module, "is_interrupted", None) if module is not None else None
    if not callable(check):
        return False
    try:
        return check() is True
    except Exception:
        return False

_MESSAGE = ("CTRL+AI guard control: Tool not executed (no validated execution permission "
            "for this call). control=%s")
#: ESCALATE / TRANSFORM are normal results; say what was (not) done -- not that a
#: user is being asked or that a revision was requested. PD's text is not included.
_MESSAGES = {
    CONTROL_USER_DECISION_UNSUPPORTED: (
        "CTRL+AI guard control: Tool not executed (the control result requires a user "
        "decision; no approval workflow is available here, so no approval was requested "
        "and the call will not resume). control=%s"),
    CONTROL_REVISION_UNSUPPORTED: (
        "CTRL+AI guard control: Tool not executed (the control result requires a revised "
        "call; this Adapter has no revision workflow yet, so no revision was requested and "
        "the arguments were not changed). control=%s"),
    CONTROL_CONTINUITY_LOST: (
        "CTRL+AI guard control: Tool not executed (the evaluation server does not hold the "
        "session state this session is bound to -- its continuity could not be confirmed and "
        "was NOT recovered; the session stays blocked, and a new session must be started "
        "explicitly). control=%s"),
}


def _block(outcome):
    return {"action": "block", "message": _MESSAGES.get(outcome, _MESSAGE) % outcome}


def _number(value, low, high, setting):
    try:
        ok = type(value) in (int, float) and type(value) is not bool \
            and math.isfinite(value) and low <= value <= high
    except OverflowError:
        ok = False
    if not ok:
        raise IntakeConfigError(setting)
    return float(value)


class ControlSettings:
    """Validated guard_control settings from trusted Plugin configuration."""

    __slots__ = ("endpoint", "token", "deadline", "poll")

    def __init__(self, url, token, *, timeout=None, deadline=_DEFAULT_DEADLINE, poll=_DEFAULT_POLL):
        self.endpoint = ArsfEndpoint(url) if timeout is None else ArsfEndpoint(url, timeout=timeout)
        if (type(token) is not str or not token or token != token.strip()
                or len(token) > _MAX_TOKEN_LENGTH or not token.isascii() or not token.isprintable()
                or any(c.isspace() for c in token)):
            raise IntakeConfigError("ctrlai_control_token")
        self.token = token
        self.deadline = _number(deadline, 0.5, 60.0, "ctrlai_control_deadline_seconds")
        self.poll = _number(poll, 0.05, 5.0, "ctrlai_control_poll_seconds")
        if self.poll >= self.deadline:
            raise IntakeConfigError("ctrlai_control_poll_seconds")

    def describe(self):
        """Safe for logs: no token."""
        return (f"{self.endpoint.describe()} deadline={self.deadline}s poll={self.poll}s "
                f"socket={self.endpoint.timeout}s")


def _text(value):
    """An identifier: non-blank text."""
    return type(value) is str and bool(value.strip())


def _nonempty(value):
    """PD wording: at least one character (kept exactly as sent)."""
    return type(value) is str and len(value) >= 1


def _count(value):
    """A JSON integer >= 0: int, or a float without fraction; never bool."""
    if type(value) is int:
        return value >= 0
    if type(value) is float:
        return math.isfinite(value) and value.is_integer() and value >= 0
    return False


def _message_ok(m):
    return (type(m) is dict and _nonempty(m.get("title"))
            and all(type(m.get(k)) is list and all(_nonempty(i) for i in m[k])
                    for k in ("risks", "unchecked"))
            and bool(m["risks"] or m["unchecked"]))


def _transform_ok(t):
    return (type(t) is dict and t.get("operation") == "TARGETS_REDUCE"
            and "target" in t and (t["target"] is None or type(t["target"]) is str)
            and _count(t.get("max"))
            and (t.get("current") is None or _count(t["current"]))
            and _nonempty(t.get("instruction")))


def _result_ok(result, record):
    """A normal result for THIS record: exact keys, pair, ids, conditional object."""
    if type(result) is not dict:
        return False
    decision = result.get("decision")
    shape = _RESULT_SHAPES.get(decision) if type(decision) is str else None
    if shape is None:
        return False
    directive, extra = shape
    if set(result) != _RESULT_COMMON | ({extra} if extra else set()):
        return False
    if result["directive"] != directive:
        return False
    call = result["tool_call"]
    if (type(call) is not dict or set(call) != {"request_id", "session_id", "call_id"}
            or any(not _text(call[k]) or call[k] != getattr(record, k) for k in call)):
        return False
    if not _text(result["decision_id"]):
        return False
    if type(result["evaluation_id"]) is not str or result["evaluation_id"] != record.evaluation_id:
        return False
    if extra == "message" and not _message_ok(result["message"]):
        return False
    if extra == "transform" and not _transform_ok(result["transform"]):
        return False
    return True


def _interpret(body, record):
    """Classify ONE control body for THIS record. Returns (outcome, continue?)."""
    if type(body) is not dict:
        return CONTROL_STRUCTURE, False
    if body.get("control_schema_version") != CONTROL_SCHEMA_VERSION \
            or type(body.get("control_schema_version")) is not str:
        return CONTROL_VERSION, False          # incl. the earlier 9-key body (no version)
    if set(body) != _CONTROL_KEYS:
        return CONTROL_STRUCTURE, False
    evaluation_id = body["evaluation_id"]
    if type(evaluation_id) is not str or evaluation_id != record.evaluation_id:
        return CONTROL_STRUCTURE, False
    status, result, failure = body["control_status"], body["result"], body["failure"]
    if status == "PENDING":
        if result is not None or failure is not None:
            return CONTROL_STRUCTURE, False    # e.g. PENDING carrying an ALLOW
        return "pending", False
    if status == "FAILED":
        if (result is not None or type(failure) is not dict or set(failure) != _FAILURE_KEYS
                or not _text(failure["code"]) or type(failure["retryable"]) is not bool
                or failure["stage"] not in _STAGES):
            return CONTROL_STRUCTURE, False
        return CONTROL_FAILED, False
    if status != "READY" or failure is not None or not _result_ok(result, record):
        return CONTROL_STRUCTURE, False
    decision = result["decision"]
    if decision == "ALLOW":
        return CONTROL_ALLOW, True
    if decision == "DENY":
        return CONTROL_DENY, False
    if decision == "ESCALATE":
        return CONTROL_ESCALATE, False
    return CONTROL_REVISION_UNSUPPORTED, False


_ACCEPTED_RESULTS = (CONTROL_ALLOW, CONTROL_DENY, CONTROL_ESCALATE, CONTROL_USER_DECISION_UNSUPPORTED,
                     CONTROL_REVISION_UNSUPPORTED)


def _record_control(record, body, outcome, http_status=None):
    """Keep what this Hook acted on. The decision, ids, message / transform and the
    failure are kept ONLY from a body that passed validation."""
    record.control_outcome = outcome
    record.control_checked_at = time.time()
    record.control_decision = record.control_directive = record.control_decision_id = None
    record.control_message = record.control_transform = record.control_failure = None
    if type(body) is dict:
        version = body.get("control_schema_version")
        record.control_schema_version = version if type(version) is str else None
        status = body.get("control_status")
        record.control_status = status if type(status) is str else None
        if outcome in _ACCEPTED_RESULTS:
            result = body["result"]
            record.control_decision, record.control_directive = result["decision"], result["directive"]
            record.control_decision_id = result["decision_id"]
            record.control_message = copy.deepcopy(result.get("message"))
            record.control_transform = copy.deepcopy(result.get("transform"))
        elif outcome == CONTROL_FAILED:
            record.control_failure = dict(body["failure"])
    if http_status is not None:
        record.http_status = http_status


def read_control(settings, record, *, deadline_at, sleep=time.sleep, clock=time.monotonic, cancelled=None):
    """Poll the control result until READY/FAILED or the deadline. Returns the outcome label.

    Every exchange's socket timeout is capped by the remaining budget, and the
    pause between PENDING reads never exceeds it either, so the Hook returns by
    `deadline_at` plus at most one socket operation. `cancelled` (2026-11-08): a callable
    asked before every read; True ends the wait with CONTROL_CANCELLED (no further read).
    """
    path = f"{_PATH}/{record.evaluation_id}/control"
    headers = {"Authorization": f"Bearer {settings.token}"}
    reads = 0
    while True:
        if cancelled is not None and cancelled():
            _record_control(record, None, CONTROL_CANCELLED)
            logger.info("CTRL+AI guard control: call cancelled while reading control (reads=%d) evaluation=%s",
                        reads, record.evaluation_id)
            return CONTROL_CANCELLED
        remaining = deadline_at - clock()
        if remaining <= 0:
            _record_control(record, None, CONTROL_TIMEOUT)
            logger.info("CTRL+AI guard control: deadline reached (reads=%d) evaluation=%s",
                        reads, record.evaluation_id)
            return CONTROL_TIMEOUT
        reads += 1
        try:
            status, body = _exchange(settings.endpoint, "GET", path, headers=headers, timeout=remaining)
        except IntakeTransportError as exc:
            _record_control(record, None, CONTROL_TRANSPORT_FAILED, exc.http_status)
            logger.info("CTRL+AI guard control: transport failed at %s (http=%s) evaluation=%s",
                        exc.stage, exc.http_status, record.evaluation_id)
            return CONTROL_TRANSPORT_FAILED
        if status != 200:
            _record_control(record, body, CONTROL_REJECTED, status)
            logger.info("CTRL+AI guard control: ARSF answered HTTP %s evaluation=%s",
                        status, record.evaluation_id)
            return CONTROL_REJECTED
        outcome, _ = _interpret(body, record)
        if outcome == "pending":
            _record_control(record, body, "pending", status)   # last seen state, kept on timeout
            remaining = deadline_at - clock()
            if remaining <= 0:
                _record_control(record, body, CONTROL_TIMEOUT, status)
                logger.info("CTRL+AI guard control: deadline reached while PENDING (reads=%d) "
                            "evaluation=%s", reads, record.evaluation_id)
                return CONTROL_TIMEOUT
            sleep(min(settings.poll, remaining))
            continue
        _record_control(record, body, outcome, status)
        logger.info("CTRL+AI guard control: %s (reads=%d) evaluation=%s decision=%s directive=%s",
                    outcome, reads, record.evaluation_id, record.control_decision,
                    record.control_directive)
        return outcome


def _resend_within_deadline(settings, store, record, deadline_at, *, sleep, clock):
    """Receipt recovery inside the Hook (2026-11-06): the first send of this record ended without a
    usable receipt in a way that may be transient (transport failure, refused 202 body, 5xx/503).
    Re-send the SAME stored bytes up to _RECEIPT_RESENDS times, each inside the remaining overall
    deadline (socket timeout capped by it), with growing pauses; stop at the first accepted / FAILED
    receipt, at an explicit refusal, or when the budget is spent. Returns the latest outcome."""
    outcome, delay = record.outcome, _RECEIPT_RESEND_PAUSE
    for _ in range(_RECEIPT_RESENDS):
        remaining = deadline_at - clock()
        if remaining <= delay + 0.05:
            break
        sleep(delay)
        delay = min(delay * 2, 1.0)
        remaining = deadline_at - clock()
        if remaining <= 0.05:
            break
        outcome = resend_pre_request(settings.endpoint, store.bindings, record, timeout=remaining)
        logger.info("CTRL+AI guard control: PRE re-sent (attempt %d) -> %s evaluation=%s",
                    record.attempts, outcome, record.evaluation_id)
        if record.evaluation_id is not None or receipt_retry_class(record) != "retry":
            break
    return outcome


class ClassicApprovalScope:
    """The public tool_execution middleware's call frame; no Handler override or dispatch.

    Agent's middleware surrounds PRE; direct model_tools PRE runs before its
    execution middleware and cannot authorize ESCALATE or async built-in ALLOW.
    """

    def __init__(self, *, builtin=None, on_frame_exit=None):
        # Validated router settings: None disables built-in approval frames.
        self.builtin = builtin
        self.on_frame_exit = on_frame_exit
        self.current = ContextVar("contruler_guard_approval_call", default=None)

    def builtin_target(self, tool_name):
        """Only configured, currently verified Registry built-ins."""
        if (self.builtin is None or type(tool_name) is not str
                or (self.builtin[1] is not None and tool_name not in self.builtin[1])):
            return None
        from .hermes_registry import builtin_approval_target
        from .runtime_bridge import runtime_target
        return builtin_approval_target(tool_name) or runtime_target(tool_name)

    def middleware(self, *, tool_name, args, next_call, task_id="", session_id="",
                   tool_call_id="", turn_id="", api_request_id="", **kwargs):
        # MCP's prefix selects a candidate; its independent identity checks remain at PRE.
        is_mcp = type(tool_name) is str and tool_name.startswith("mcp__")
        target = None if is_mcp else self.builtin_target(tool_name)
        if not is_mcp and target is None:
            return next_call(args)
        frame = (get_ident(), tool_name, (task_id, session_id, tool_call_id, turn_id, api_request_id))
        if not is_mcp:
            frame += (target,)
        token = self.current.set(frame)
        try:
            return next_call(args)
        finally:
            try:
                if (self.on_frame_exit is not None and target is not None
                        and target[0].is_async):
                    self.on_frame_exit(self, frame)
            finally:
                self.current.reset(token)

    def capture(self, tool_name, ids):
        frame = self.current.get()
        if type(frame) is tuple and frame[:3] == (get_ident(), tool_name, ids):
            return frame
        return None

    def active(self, frame):
        if (type(frame) is not tuple or len(frame) not in (3, 4)
                or self.current.get() is not frame or frame[0] != get_ident()):
            return False
        if len(frame) == 3:
            return type(frame[1]) is str and frame[1].startswith("mcp__")
        return self._target_active(frame)

    def execution_active(self, frame, handoff=None):
        # Only LinkTable supplies a verified Host handoff here. Approval/UI checks
        # continue to call active(), which still requires the original thread.
        if handoff is None:
            return self.active(frame)
        if (type(frame) is not tuple or len(frame) != 4 or self.current.get() is not frame
                or frame[0] != handoff.parent.ident or handoff.worker is not current_thread()):
            return False
        return self._target_active(frame)

    def _target_active(self, frame):
        before = frame[3]
        if before[0].is_async:
            from .hermes_registry import async_builtin_target
            current = async_builtin_target(before[2])
        else:
            current = self.builtin_target(frame[1])
        return (current is not None and current[0] == before[0]
                and all(now is old for now, old in zip(current[1:], before[1:])))


def _classic_approval_gate(registry_name, ids, links, scope, frame, *, mcp_target=None):
    """Current dispatch context, registered probe and installed execution authority.

    These are point-in-time checks. Hermes can still replace a registration after
    our last hook; the existing main re-registration bypass is NOT fixed here.
    """
    from . import hermes_registry as bridge
    if (not scope.active(frame) or frame[1] != registry_name or frame[2][1:3] != ids
            or bridge._GATE != links.authorize_entry):
        return None
    if mcp_target is not None:
        current = bridge.mcp_approval_target(registry_name)
        if (current is None or current[0] != mcp_target[0]
                or any(now is not before for now, before in zip(current[1:], mcp_target[1:]))):
            return None
        return current[2]
    from .runtime_bridge import RuntimeExecutionGate
    target = scope.builtin_target(registry_name)
    if target is not None and type(target[2]) is RuntimeExecutionGate:
        return target[2]
    return bridge.builtin_handler_gate(bridge.observe_registry_builtin_identity(registry_name))


def _request_guard_user_decision(registry_name, args, record, link, links, deadline_at, clock, scope, frame):
    """Validated Guard ESCALATE -> existing CLI input -> one normal dispatch permit.

    Only the human callback time is excluded from the existing control budget.
    The Host bounds that wait with approvals.timeout and human_wait_ceiling();
    the budget left after Guard I/O also bounds entry after approval. No new TTL.
    """
    from .allow_hook import _current_classic_cli_callback, _request_user_decision
    from .hermes_registry import canonical_arguments
    is_mcp = type(registry_name) is str and registry_name.startswith("mcp__")
    if links is None or scope is None or frame is None:
        return CONTROL_USER_DECISION_UNSUPPORTED, None
    choice = None
    try:
        callback = _current_classic_cli_callback()
        if callback is None:
            return CONTROL_USER_DECISION_UNSUPPORTED, None
        ids = (record.session_id, record.call_id)
        request = json.loads(record.payload)
        gate_options, display_options = {}, {}
        if is_mcp:
            from .hermes_registry import mcp_approval_target
            target = mcp_approval_target(registry_name)
            if target is None:
                return CONTROL_APPROVAL_FAILED, None
            identity = target[0]
            tool = {"origin": "mcp", "tool_name": identity.original_tool_name,
                    "mcp_server_id": identity.server_name}
            if request["tool"] != tool:
                return CONTROL_APPROVAL_FAILED, None
            gate_options["mcp_target"] = target
            display_options["mcp_tool"] = tool
        else:
            target = scope.builtin_target(registry_name)
            if target is None or request["tool"] != {
                    "origin": "built_in", "tool_name": target[0].tool_name,
                    "agent_id": scope.builtin[0]}:
                return CONTROL_APPROVAL_FAILED, None
        gate = _classic_approval_gate(registry_name, ids, links, scope, frame, **gate_options)
        evaluated = request["arguments"]
        expected = canonical_arguments(evaluated)
        current = canonical_arguments(args)
        if gate is None or expected is None or current is None or current[1] != expected[1]:
            return CONTROL_APPROVAL_FAILED, None
        from tools.approval_human_wait import human_wait_ceiling
        ceiling = human_wait_ceiling()
        if type(ceiling) not in (int, float) or not math.isfinite(ceiling) or ceiling <= 0:
            return CONTROL_APPROVAL_FAILED, None
        approval = links.await_user_decision(link, record, gate=gate, deadline_at=deadline_at,
                                             scope=scope, frame=frame)
        choice, waited = _request_user_decision(
            copy.deepcopy(record.control_message), registry_name, evaluated, callback, clock=clock, **display_options)
        # Only exact once is approval; timeout/cancel/unknown values are failures.
        if type(choice) is not str or choice != "once":
            return (CONTROL_USER_DENIED, "deny") if type(choice) is str and choice == "deny" else (
                CONTROL_APPROVAL_FAILED, "failed")
        if not math.isfinite(waited) or not 0 <= waited <= ceiling:
            return CONTROL_APPROVAL_FAILED, "once"
        current = canonical_arguments(args)
        if (current is None or current[1] != expected[1]
                or _classic_approval_gate(registry_name, ids, links, scope, frame, **gate_options) is not gate):
            return CONTROL_APPROVAL_FAILED, "once"
        links.permitted(link, record, gate=gate, deadline_at=deadline_at + waited, approval=approval)
        return None, "once"
    except (Exception, SystemExit, KeyboardInterrupt):
        # Callback and Host errors never escape into Hermes' logs or Tool results.
        return CONTROL_APPROVAL_FAILED, "once" if type(choice) is str and choice == "once" else "failed"


def run_guard_control(*, registry_name, session_id, tool_call_id, args, settings, store,
                      sleep=time.sleep, clock=time.monotonic, links=None, builtin_agent_id=None,
                      approval_scope=None, approval_frame=None):
    """PRE + verified control; continue on ALLOW or validated once for a limited ESCALATE.

    Never dispatches a Tool. Approval needs the caller's active middleware frame;
    the router captures all five execution ids before the human is asked.

    With `links` (guard loop, 2026-11-03) the call is first admitted to its
    session's order -- the previous call's result callback must be ACKed (or
    not required) -- inside the same overall deadline; every block is recorded
    as NOT_EXECUTED for that exact call, and an ALLOW continues only once the
    Handler probe is installed on the verified entry.

    `builtin_agent_id` (2026-11-12): set ONLY by the router for a controlled Hermes built-in
    Tool. The PRE then names origin built_in + that agent_id (trusted Plugin setting), and the
    gate is the built-in entry's probe; everything else (order, control read, permit,
    settlement) is the same code as for an MCP call.
    """
    deadline_at = clock() + settings.deadline
    link = None
    if links is not None:
        try:
            link, refused = links.admit(session_id, tool_call_id, registry_name, deadline_at)
        except (Exception, SystemExit):
            link, refused = None, "admit_failed"
        if link is None:
            # Nothing was sent to ARSF: the session's previous state stays the one
            # ARSF holds; this call is not executed.
            return _block(LOOP_SESSION + refused)

    def cancelled():
        """2026-11-08: this call's cancellation (POST cancelled/timeout or the thread's stop bit)."""
        if link is None:
            return False
        try:
            return links.cancellation(link) is not None
        except (Exception, SystemExit):
            return False

    def blocked(outcome, record=None, *, user_decision=None):
        if link is not None:
            try:
                links.control_blocked(link, outcome, record, user_decision=user_decision)
            except (Exception, SystemExit):
                pass        # still a block; the record stays undecided -> session waits
        return _block(outcome)

    if cancelled():
        # cancelled after its session admitted it, before the PRE: nothing is sent to ARSF
        return blocked(CONTROL_CANCELLED)
    try:
        if builtin_agent_id is None:
            outcome, record = intake_mcp_call(
                registry_name=registry_name, session_id=session_id, tool_call_id=tool_call_id,
                args=args, endpoint=settings.endpoint, store=store)
        else:
            outcome, record = intake_builtin_call(
                tool_name=registry_name, agent_id=builtin_agent_id, session_id=session_id,
                tool_call_id=tool_call_id, args=args, endpoint=settings.endpoint, store=store)
        if record is not None and record.evaluation_id is None and receipt_retry_class(record) == "retry":
            outcome = _resend_within_deadline(settings, store, record, deadline_at, sleep=sleep, clock=clock)
    except (Exception, SystemExit):
        return blocked(CONTROL_INTAKE + OUTCOME_NOT_SENT)
    if record is None or outcome != OUTCOME_ACCEPTED or record.evaluation_id is None:
        # Nothing accepted (or the receipt already says FAILED): no control read.
        return blocked(CONTROL_INTAKE + outcome, record)
    if record.status == "RESULT_RECORDED":
        # A replayed PRE whose evaluation already holds a recorded result: that result settled the
        # ONE execution this evaluation may authorize. The stored ALLOW is not permission for a
        # second dispatch of the same (session_id, call_id); no control read, no execution.
        return blocked(CONTROL_INTAKE + OUTCOME_ALREADY_SETTLED, record)
    try:
        control = read_control(settings, record, deadline_at=deadline_at, sleep=sleep, clock=clock,
                               cancelled=cancelled if link is not None else None)
    except (Exception, SystemExit):
        _record_control(record, None, CONTROL_TRANSPORT_FAILED)
        return blocked(CONTROL_TRANSPORT_FAILED, record)
    if control == CONTROL_ESCALATE:
        outcome, choice = _request_guard_user_decision(
            registry_name, args, record, link, links, deadline_at, clock, approval_scope, approval_frame)
        if outcome is None:
            return None
        record.control_outcome = outcome
        return blocked(outcome, record, user_decision=choice)
    if control == CONTROL_ALLOW and record.control_outcome == CONTROL_ALLOW \
            and record.control_decision == "ALLOW" and record.control_directive == "CONTINUE":
        if link is None:
            if _thread_stop_requested():
                return _block(CONTROL_CANCELLED)          # 2026-11-08: stop requested before the ALLOW returns
            return None
        try:
            if builtin_agent_id is None:
                from .hermes_registry import handler_gate, observe_registered_mcp_identity
                gate = handler_gate(observe_registered_mcp_identity(registry_name))
            else:
                from .hermes_registry import builtin_handler_gate, observe_registry_builtin_identity
                from .runtime_bridge import runtime_target
                runtime = runtime_target(registry_name)
                gate = runtime[2] if runtime is not None else builtin_handler_gate(
                    observe_registry_builtin_identity(registry_name))
        except (Exception, SystemExit):
            gate = None
        if gate is None:
            # Without the probe this call's execution could not be observed (nor gated).
            return blocked(LOOP_OBSERVATION_UNAVAILABLE, record)
        try:
            from .hermes_registry import AsyncBuiltinProbe
            from .runtime_bridge import RuntimeExecutionGate
            entry_options = ({"execution_frame": (approval_scope, approval_frame)}
                             if type(gate) in (AsyncBuiltinProbe, RuntimeExecutionGate) and approval_scope is not None
                             and approval_frame is not None else {})
            links.permitted(link, record, gate=gate, deadline_at=deadline_at, **entry_options)
        except (Exception, SystemExit) as exc:
            # PermitRefused or anything unexpected: no permit, so the call cannot run
            if getattr(exc, "reason", None) == "CANCELLED":
                return blocked(CONTROL_CANCELLED, record)
            return blocked(LOOP_PERMIT_REFUSED, record)
        return None
    return blocked(control, record)


_MAX_AGENT_ID = 128
_MAX_BUILTIN_TOOLS = 512


def _builtin_settings(agent_id, tools, *, loop_on):
    """(agent_id, frozenset(tools) or None) or None when built-in control is off; IntakeConfigError
    otherwise (2026-11-12).

    `agent_id` (ctrlai_builtin_agent_id) turns built-in control on: the SPS HERMES_BUILTIN source id
    whose Catalogue ARSF must use (the same value as ARSF_BUILTIN_AGENT_ID on the server).
    `tools` (ctrlai_builtin_tools, optional): None = EVERY Registry-dispatched Hermes built-in this
    Adapter can identify and gate (hermes_registry.observe_builtin_identity); a list = only those
    names (a narrowing for staged roll-outs, never a fixed product list). Tools outside the set stay
    blocked without a PRE, as before. Built-ins need the guard loop: they only ever run through the
    execution gate."""
    if agent_id is None and tools is None:
        return None
    if (type(agent_id) is not str or not agent_id or len(agent_id) > _MAX_AGENT_ID
            or not agent_id.isascii() or not agent_id.isprintable() or any(c.isspace() for c in agent_id)):
        raise IntakeConfigError("ctrlai_builtin_agent_id: printable ASCII without spaces, 1..128")
    if tools is not None:
        from .hermes_registry import _BUILTIN_NAME
        if (type(tools) is not list or not tools or len(tools) > _MAX_BUILTIN_TOOLS
                or any(type(t) is not str or not _BUILTIN_NAME.fullmatch(t) or t.startswith("mcp__")
                       for t in tools)
                or len(set(tools)) != len(tools)):
            raise IntakeConfigError("ctrlai_builtin_tools: a non-empty list of distinct built-in Tool names")
        tools = frozenset(tools)
    if not loop_on:
        raise IntakeConfigError("built-in Tools need the guard loop (ctrlai_result_token)")
    return agent_id, tools


def make_control_router(url, token, *, timeout=None, deadline=_DEFAULT_DEADLINE, poll=_DEFAULT_POLL,
                        store=None, g3_disabled=lambda: True, result_token=None, loop=None,
                        owner_identity=None, builtin_agent_id=None, builtin_tools=None, receipt_dir=None):
    """Validate trusted settings once; return a Hook callback or None if refused.

    `result_token` (guard loop, 2026-11-03) turns on the loop: per-session order,
    PRE<->execution linking and the ARSF result callback (guard_loop.py). `loop`
    holds optional LoopSettings keywords. Without it the mode behaves as before.

    `builtin_agent_id` (+ optional `builtin_tools`, 2026-11-12): Hermes built-in Tools are sent to
    ARSF as origin built_in with that agent_id (see _builtin_settings). They need the loop (result
    token): a built-in call is only ever run through this Adapter's execution gate. Without
    `builtin_agent_id` every built-in stays blocked without a PRE, as before.

    `receipt_dir` (2026-11-12, optional): a local directory where every settled call of the loop
    appends one receipt line (receipts.py; ids, states, decision, ACK -- no arguments, results or
    tokens). Needs the loop; an unusable path refuses the router (fail closed like any setting).
    """
    try:
        settings = ControlSettings(url, token, timeout=timeout, deadline=deadline, poll=poll)
    except IntakeConfigError as exc:
        logger.info("CTRL+AI guard control: setting refused (%s)", exc)
        return None
    try:
        builtin = _builtin_settings(builtin_agent_id, builtin_tools, loop_on=result_token is not None)
    except IntakeConfigError as exc:
        logger.info("CTRL+AI guard control: built-in setting refused (%s)", exc)
        return None
    links = None
    if result_token is not None:
        from .guard_loop import LinkTable, LoopConfigError, LoopSettings
        try:
            loop_settings = LoopSettings(result_token, control_token=token, **(loop or {}))
        except (LoopConfigError, TypeError) as exc:
            logger.info("CTRL+AI guard loop: setting refused (%s)", exc)
            return None
    store = IntakeStore(owner_identity=owner_identity) if store is None else store
    if owner_identity is not None and store.owner_identity != owner_identity:
        raise ValueError("IntakeStore identity mismatch")
    receipt_log = None
    if receipt_dir is not None:
        from .receipts import ReceiptConfigError, ReceiptLog
        if result_token is None:
            logger.info("CTRL+AI guard control: receipt setting refused (receipts need the guard loop)")
            return None
        try:
            receipt_log = ReceiptLog(receipt_dir)
        except ReceiptConfigError as exc:
            logger.info("CTRL+AI guard control: receipt setting refused (%s)", exc)
            return None
    if result_token is not None:
        # receipt recovery (2026-11-06) applies this store's session-continuity bindings
        links = LinkTable(settings.endpoint, loop_settings, bindings=store.bindings,
                          receipt_sink=receipt_log.submit_record if receipt_log is not None else None)
        links.receipt_log = receipt_log
        logger.info("CTRL+AI guard loop: configured %s", loop_settings.describe())
    logger.info("CTRL+AI guard control: configured %s", settings.describe())

    def control_router(**payload):
        if links is not None:
            try:
                # 2026-11-07: (re)wrap every native-MCP entry before anything else
                from .hermes_registry import guard_registered_mcp_entries
                guard_registered_mcp_entries()
                if builtin is not None:
                    from .hermes_registry import guard_registered_builtin_entries
                    guard_registered_builtin_entries(builtin[1])     # None = every gateable built-in
                    guard_registered_builtin_entries(builtin[1], is_async=True)
            except (Exception, SystemExit):
                pass        # an unwrapped entry is reported by the gate stats, never continued here
        try:
            from . import adapter_entry
            adapter_entry(**{key: payload[key] for key in (
                "tool_name", "tool_call_id", "args", "task_id", "session_id",
                "turn_id", "api_request_id") if key in payload})
        except (Exception, SystemExit):
            pass  # Observation failure never turns into continuation.
        try:
            if not g3_disabled():
                return _block(CONTROL_INTAKE + OUTCOME_NOT_SENT)
            tool_name = payload.get("tool_name")
            if tool_name in ("tool_search", "tool_describe"):
                # Reserved discovery names select a candidate; only the Host's
                # current Agent frame grants local catalog access (no Permit).
                guard = control_router.discovery_guard
                if guard is not None and guard.authorize(payload):
                    return None
                return _block(CONTROL_INTAKE + OUTCOME_NOT_SENT)
            if (type(tool_name) is str and builtin is not None and not tool_name.startswith("mcp__")
                    and (builtin[1] is None or tool_name in builtin[1])):
                # 2026-11-12: a controlled built-in -> the same loop, origin built_in. Whether it is a
                # real Hermes built-in is decided from the Registry (observe_registry_builtin_identity), never
                # from the model's arguments; anything else is refused before the PRE.
                scope = control_router.approval_scope
                execution_ids = tuple(payload.get(k, "") for k in
                                      ("task_id", "session_id", "tool_call_id", "turn_id", "api_request_id"))
                frame = None if scope is None else scope.capture(tool_name, execution_ids)
                return run_guard_control(
                    registry_name=tool_name, session_id=payload.get("session_id"),
                    tool_call_id=payload.get("tool_call_id"), args=payload.get("args"),
                    settings=settings, store=store, links=links, builtin_agent_id=builtin[0],
                    approval_scope=scope, approval_frame=frame)
            if type(tool_name) is not str or not tool_name.startswith("mcp__"):
                # Other built-in Tools are outside this mode: no HTTP, no execution.
                return _block(CONTROL_INTAKE + OUTCOME_NOT_SENT)
            scope = control_router.approval_scope
            execution_ids = tuple(payload.get(k, "") for k in
                                  ("task_id", "session_id", "tool_call_id", "turn_id", "api_request_id"))
            frame = None if scope is None else scope.capture(tool_name, execution_ids)
            return run_guard_control(
                registry_name=tool_name, session_id=payload.get("session_id"),
                tool_call_id=payload.get("tool_call_id"), args=payload.get("args"),
                settings=settings, store=store, links=links,
                approval_scope=scope, approval_frame=frame)
        except (Exception, SystemExit):
            return _block(CONTROL_INTAKE + OUTCOME_NOT_SENT)

    control_router.settings = settings
    control_router.approval_scope = None
    control_router.discovery_guard = None
    control_router.builtin = builtin
    control_router.endpoint = settings.endpoint
    control_router.store = store
    control_router.links = links
    control_router.receipts = receipt_log
    return control_router
