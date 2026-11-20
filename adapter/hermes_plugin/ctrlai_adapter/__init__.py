"""Observe Hermes PRE/POST calls; legacy/G3, policy, PRE-intake and guard-control routes."""

from collections import deque
from dataclasses import dataclass
import logging
import os
import sys
from threading import Lock
from types import MappingProxyType
from typing import Mapping


logger = logging.getLogger(__name__)
_NOT_PROVIDED = object()

# Hermes model_tools._emit_post_tool_call_hook plus PluginManager's version.
# These are source fields, not an execution verdict or a reporting API contract.
_POST_FIELD_TYPES = {
    "tool_name": (str,), "args": (dict,), "result": (str, dict),
    "task_id": (str,), "session_id": (str,), "tool_call_id": (str,),
    "turn_id": (str,), "api_request_id": (str,), "duration_ms": (int,),
    "status": (str,), "error_type": (str,), "error_message": (str,),
    "middleware_trace": (list,), "telemetry_schema_version": (str,),
}


@dataclass(frozen=True, repr=False, eq=False, slots=True)
class PostToolObservation:
    """One received POST, retaining Hermes names and values without interpretation.

    ``fields`` contains only supplied, known Hook fields; ``field_states`` has
    every known field, including NOT_PROVIDED. EMPTY/NULL/INVALID_TYPE do not
    mean the Tool did not execute. Status is never mapped to an execution fact.

    ``capture_states`` independently records CAPTURED / CAPTURE_FAILED /
    NOT_PROVIDED. Failed values are absent from fields, never replaced by None.
    ``capture_errors`` contains static local reason codes, not Hermes errors.
    Native containers are detached, including shared/cyclic containers inside
    one field. Unsupported objects are not retained as snapshots. Consumers own
    the record after taking it and must not log it; repr omits all fields.

    This is the result at the POST boundary: sequential Registry calls may
    already be transformed, MCP data is already rendered, and failures may be
    synthesized by Hermes. It is not the original MCP wire response.
    """

    fields: Mapping[str, object]
    field_states: Mapping[str, str]
    capture_states: Mapping[str, str]
    capture_errors: Mapping[str, str]


@dataclass(frozen=True, repr=False, eq=False, slots=True)
class PostToolExecutionAssessment:
    """Local interpretation, not a Guard report or an execution receipt.

    ``observation`` is the same record, not another snapshot. Its original IDs,
    values and capture states remain the evidence; do not log this raw record.
    ``evidence`` contains value-free descriptions of what was observed, and
    ``evidence_scope`` says what those descriptions actually establish.
    ``execution_states`` separates Handler entry, external request execution and
    external effect completion. Each requires evidence beyond a generic POST.
    """

    observation: PostToolObservation
    execution_states: Mapping[str, str]
    evidence: tuple[str, ...]
    evidence_scope: str
    unknown_reasons: tuple[str, ...]


def assess_post_tool_execution(observation: PostToolObservation) -> PostToolExecutionAssessment:
    """Interpret one existing POST without I/O, Result parsing, copying or taking.

    The supported input proves only reception/capture. Hermes derives ok/error
    from Result; execution middleware may return without calling a Handler.
    In model_tools._pre_dispatch_guards / handle_function_call, a plugin block
    returns before _execute_tool. But even blocked + plugin_block in a generic
    record does not independently verify that branch or its cause (policy DENY
    and PRE failures can both block). Report the markers, not a proven veto.

    EXECUTED means a scoped execution fact was confirmed; NOT_EXECUTED means
    scoped non-execution was confirmed. Neither is established by this input
    contract, so all three scopes remain EXECUTION_UNKNOWN. This also covers
    MCP outcome_uncertain results: raw rendered JSON/text is retained, never
    promoted to an external execution receipt. No missing POST is synthesized;
    None is a caller error, not an observation or proof of non-execution.
    """
    if not isinstance(observation, PostToolObservation):
        raise TypeError("execution assessment requires a PostToolObservation")

    evidence = ["POST_RECEIVED"]
    reasons = ["HANDLER_ENTRY_UNCONFIRMED", "EXTERNAL_REQUEST_UNCONFIRMED",
               "EXTERNAL_EFFECT_UNCONFIRMED"]
    for name in _POST_FIELD_TYPES:
        capture_state = observation.capture_states[name]
        if capture_state == "CAPTURE_FAILED":
            reasons.append(f"{name}:CAPTURE_FAILED")
        elif name in ("status", "result", "session_id", "tool_call_id"):
            if capture_state == "NOT_PROVIDED":
                reasons.append(f"{name}:NOT_PROVIDED")
            elif observation.field_states[name] != "PRESENT":
                reasons.append(f"{name}:{observation.field_states[name]}")

    def present(name):
        return (observation.capture_states[name] == "CAPTURED"
                and observation.field_states[name] == "PRESENT")

    if present("status"):
        status = observation.fields["status"]
        evidence.append({"ok": "STATUS_OK_REPORTED", "error": "STATUS_ERROR_REPORTED",
                         "blocked": "STATUS_BLOCKED_REPORTED"}.get(status, "OTHER_STATUS_REPORTED"))
        reasons.append("STATUS_IS_NOT_EXECUTION_PROOF")
        if status == "blocked" and present("error_type") and observation.fields["error_type"] == "plugin_block":
            evidence.append("PRE_DISPATCH_BLOCK_REPORTED")
            reasons.extend(("PRE_BLOCK_BRANCH_UNVERIFIED", "BLOCK_CAUSE_UNCONFIRMED"))
    if observation.capture_states["result"] == "CAPTURED":
        evidence.append("RESULT_CAPTURED")
        reasons.append("RESULT_IS_NOT_EXECUTION_PROOF")
    if present("duration_ms"):
        evidence.append("DURATION_REPORTED")

    return PostToolExecutionAssessment(
        observation=observation,
        execution_states=MappingProxyType(dict.fromkeys(
            ("handler_entry", "external_request", "external_effect"), "EXECUTION_UNKNOWN")),
        evidence=tuple(evidence), evidence_scope="POST_OBSERVATION_ONLY",
        unknown_reasons=tuple(reasons),
    )


@dataclass(frozen=True)
class PostToolObservationLimits:
    """Local capture/storage budgets, also injectable for individual buffers.

    Bytes are conservative native Python object-size accounting, not UTF-8 wire
    length or a process RSS guarantee. Copy nodes/depth apply to each field so a
    failed field cannot spend the next field's traversal budget. All fields
    together share max_record_bytes. Only one capture per buffer runs at once.
    """

    max_records: int
    max_result_bytes: int
    max_record_bytes: int
    max_total_bytes: int
    max_copy_nodes: int
    max_copy_depth: int

    def __post_init__(self):
        for value in vars(self).values():
            if type(value) is not int or value <= 0:
                raise ValueError("POST observation limits require positive integers")
        if not self.max_result_bytes <= self.max_record_bytes <= self.max_total_bytes:
            raise ValueError("POST observation byte budgets are inconsistent")


# Approved initial protection; operational suitability still needs real Hermes
# and Gmail MCP validation. Keep the policy here and per-buffer injection intact.
DEFAULT_POST_OBSERVATION_LIMITS = PostToolObservationLimits(
    max_records=64,
    max_result_bytes=1_048_576,
    max_record_bytes=2_097_152,
    max_total_bytes=16_777_216,
    max_copy_depth=64,
    max_copy_nodes=10_000,
)


class _PostCaptureError(Exception):
    """Static local reason only; never includes a supplied value or exception."""


def _copy_hook_containers(value, memo, budget, depth=0):
    """Budgeted native snapshot; never call foreign copy/sizeof/repr methods."""
    budget["nodes"] += 1
    if budget["max_nodes"] is not None and budget["nodes"] > budget["max_nodes"]:
        raise _PostCaptureError("NODE_LIMIT")
    marker = id(value)
    if marker in memo:
        return memo[marker]
    if budget["max_depth"] is not None and depth > budget["max_depth"]:
        raise _PostCaptureError("DEPTH_LIMIT")
    kind = type(value)
    if kind not in (type(None), bool, int, float, str, dict, list):
        raise _PostCaptureError("UNSUPPORTED_TYPE")
    size = sys.getsizeof(value)
    budget["bytes"] += size
    if budget["max_bytes"] is not None and budget["bytes"] > budget["max_bytes"]:
        raise _PostCaptureError("BYTE_LIMIT")
    if kind not in (dict, list):
        memo[marker] = value
        return value
    # Charge the source container capacity before allocating a copy. It bounds
    # large, shallow containers too, before walking all their members.
    copied = {} if kind is dict else []
    memo[marker] = copied
    if kind is dict:
        for key, item in value.items():
            copied_key = _copy_hook_containers(key, memo, budget, depth + 1)
            copied[copied_key] = _copy_hook_containers(item, memo, budget, depth + 1)
    else:
        for item in value:
            copied.append(_copy_hook_containers(item, memo, budget, depth + 1))
    budget["bytes"] += max(0, sys.getsizeof(copied) - size)
    if budget["max_bytes"] is not None and budget["bytes"] > budget["max_bytes"]:
        raise _PostCaptureError("BYTE_LIMIT")
    return copied


def _snapshot_post_field(value, *, max_bytes=None, max_nodes=None, max_depth=None):
    budget = {"bytes": 0, "nodes": 0, "max_bytes": max_bytes,
              "max_nodes": max_nodes, "max_depth": max_depth}
    memo = {}
    try:
        copied = _copy_hook_containers(value, memo, budget)
    except BaseException:
        # Break cycles in discarded partial copies rather than leaving large
        # failed snapshots for a later cyclic-GC pass. Never touch source data.
        for partial in memo.values():
            if type(partial) in (dict, list):
                partial.clear()
        raise
    return copied, budget["bytes"]


def _post_record_size(observation, value_bytes):
    """Conservatively account native payloads plus the record's fixed metadata.

    Shared objects across fields may be charged twice. Interpreter allocator,
    stack and traversal-memo overhead are not included; node/depth budgets bound
    that work separately. No encoded payload copy is made to measure size.
    """
    # The slotted record has no variable-size instance dictionary.
    size = sys.getsizeof(observation)
    for mapping in (observation.fields, observation.field_states,
                    observation.capture_states, observation.capture_errors):
        size += sys.getsizeof(mapping) + sys.getsizeof(dict(mapping))
        size += sum(sys.getsizeof(key) for key in mapping)
        if mapping is not observation.fields:
            size += sum(sys.getsizeof(value) for value in mapping.values())
    return size + value_bytes


class _PostObservationBuffer:
    """Local FIFO with per-instance budgets.

    The module buffer uses approved initial protection. An explicitly supplied
    None retains the optional unbounded mode. No eviction, retry, ACK or
    execution inference. Diagnostics hold fixed reasons and counters.
    """

    def __init__(self, *, limits):
        if limits is not None and type(limits) is not PostToolObservationLimits:
            raise ValueError("POST observation limits have an invalid type")
        self._limits = limits
        self._records = deque()
        self._bytes = 0
        self._closed = False
        self._lock = Lock()
        self._counts = dict.fromkeys((
            "records_stored", "records_rejected_count", "records_rejected_bytes",
            "records_rejected_size", "records_capture_failed", "records_rejected_closed",
            "fields_capture_failed", "fields_budget_exceeded", "records_cleared",
        ), 0)

    def _count(self, reason, amount=1):
        # Saturating native-word counters bound diagnostic storage, independently
        # of payload limits. No per-call IDs or error strings accumulate.
        self._counts[reason] = min(sys.maxsize, self._counts[reason] + amount)

    def take(self):
        with self._lock:
            if not self._records:
                return None
            observation, size = self._records.popleft()
            self._bytes -= size
            return observation

    def diagnostics(self):
        """Snapshot cumulative local facts; taking is not consumer processing success."""
        with self._lock:
            return MappingProxyType({
                **self._counts, "pending_records": len(self._records),
                "pending_bytes": self._bytes, "closed": self._closed,
                "limits_configured": self._limits is not None,
            })

    def close(self):
        """Release pending raw data on unload; reject even late Hook invocations."""
        with self._lock:
            self._closed = True
            self._count("records_cleared", len(self._records))
            self._records.clear()
            self._bytes = 0

    def capture(self, payload):
        # Serialize bounded capture and admission, not just queue mutations: no
        # parallel payload copies escape the per-buffer memory/work budgets.
        # There is no user callback or foreign object method under this lock.
        with self._lock:
            limits = self._limits
            if self._closed:
                self._count("records_rejected_closed")
                return
            if limits is not None and len(self._records) >= limits.max_records:
                self._count("records_rejected_count")
                return
            try:
                states = {name: _post_field_state(name, payload) for name in _POST_FIELD_TYPES}
                captured = dict.fromkeys(_POST_FIELD_TYPES, "NOT_PROVIDED")
                errors, fields, value_bytes = {}, {}, 0
                # Preserve identity/status/error scalars before copying bulky
                # Result/Argument containers. Each field gets a fresh copy memo.
                order = [name for name in _POST_FIELD_TYPES
                         if name not in ("result", "args", "middleware_trace")]
                order += ["result", "args", "middleware_trace"]
                for name in order:
                    if name not in payload:
                        continue
                    try:
                        allowance = None if limits is None else limits.max_record_bytes - value_bytes
                        if limits is not None and name == "result":
                            allowance = min(allowance, limits.max_result_bytes)
                        value, size = _snapshot_post_field(
                            payload[name], max_bytes=allowance,
                            max_nodes=None if limits is None else limits.max_copy_nodes,
                            max_depth=None if limits is None else limits.max_copy_depth,
                        )
                        fields[name] = value
                        value_bytes += size
                        captured[name] = "CAPTURED"
                    except (Exception, SystemExit) as error:
                        captured[name] = "CAPTURE_FAILED"
                        reason = error.args[0] if type(error) is _PostCaptureError and error.args else None
                        errors[name] = reason if type(reason) is str and reason in (
                            "BYTE_LIMIT", "NODE_LIMIT", "DEPTH_LIMIT", "UNSUPPORTED_TYPE",
                        ) else "COPY_ERROR"
                        self._count("fields_capture_failed")
                        if errors[name] in ("BYTE_LIMIT", "NODE_LIMIT", "DEPTH_LIMIT"):
                            self._count("fields_budget_exceeded")
                observation = PostToolObservation(
                    MappingProxyType(fields), MappingProxyType(states),
                    MappingProxyType(captured), MappingProxyType(errors),
                )
                size = _post_record_size(observation, value_bytes)
                if limits is not None and size > limits.max_record_bytes:
                    self._count("records_rejected_size")
                    return
                if limits is not None and self._bytes + size > limits.max_total_bytes:
                    self._count("records_rejected_bytes")
                    return
                self._records.append((observation, size))
                self._bytes += size
                self._count("records_stored")
            except (Exception, SystemExit):
                self._count("records_capture_failed")


_post_tool_observations = _PostObservationBuffer(limits=DEFAULT_POST_OBSERVATION_LIMITS)


def take_post_tool_observation() -> PostToolObservation | None:
    """Remove one received POST without waiting, or None when none is queued.

    Parallel events are queued in enqueue order, not Tool request order. Inspect
    the record's original session/call IDs; missing or unequal IDs are not
    repaired or matched. None says nothing about an unobserved Tool execution:
    Hermes may omit POST, a callback may fail, or another consumer may take it.
    No synthetic observation is created for a missing POST.
    """
    return _post_tool_observations.take()


def read_post_tool_observation_diagnostics():
    """Read bounded, value-free handoff diagnostics; does not reset or consume them.

    Counters describe only callbacks reaching this module. They cannot detect a
    POST Hermes never emitted, confirm consumer registration, or acknowledge
    downstream processing. Reload creates a new instance and new counters.
    """
    return _post_tool_observations.diagnostics()


def _post_field_state(name, payload):
    if name not in payload:
        return "NOT_PROVIDED"
    value = payload[name]
    if value is None:
        return "NULL"
    kind = type(value)
    if kind not in _POST_FIELD_TYPES[name]:
        return "INVALID_TYPE"
    if name == "duration_ms":
        return "PRESENT"
    if kind is str:
        return "EMPTY" if not value or value.isspace() else "PRESENT"
    return "PRESENT" if value else "EMPTY"


#: guard loop (2026-11-03): POST consumers registered by guard_control mode only.
_POST_SINKS = ()


def _on_post_tool_call(**payload) -> None:
    """Acquire one POST for later local consumption; never alter Tool execution.

    The capture itself does no I/O, source imports, Result parsing, execution
    inference or PRE matching. Unexpected additive Hook keys are ignored rather
    than captured as secrets. In guard_control mode with a result token, the
    loop's sink then links this POST to its PRE by exact ids and sends the
    result callback (guard_loop.LinkTable.on_post, bounded below the Hook timeout).
    """
    _post_tool_observations.capture(payload)
    for sink in _POST_SINKS:
        try:
            sink(payload)
        except (Exception, SystemExit) as exc:
            # A loop failure never changes what Hermes does with the Tool result. It is no
            # longer silent (2026-11-04): the exception TYPE only -- never its text or the payload.
            logger.info("CTRL+AI guard loop: POST sink failed (%s)", type(exc).__name__)
    return None


def _add_post_sink(sink):
    global _POST_SINKS
    if sink not in _POST_SINKS:
        _POST_SINKS = _POST_SINKS + (sink,)


def _remove_post_sink(sink):
    global _POST_SINKS
    _POST_SINKS = tuple(s for s in _POST_SINKS if s is not sink)


def _observation_state(value: object, expected_type: type) -> str:
    """Describe received values only; do not decide whether a field is required."""
    if value is _NOT_PROVIDED:
        return "NOT_PROVIDED"
    if value is None:
        return "NULL"
    if not isinstance(value, expected_type):
        return "INVALID_TYPE"
    if isinstance(value, str):
        return "PRESENT" if value.strip() else "EMPTY"
    return "PRESENT" if value else "EMPTY"


def adapter_entry(
    tool_name: object = _NOT_PROVIDED,
    tool_call_id: object = _NOT_PROVIDED,
    *,
    args: object = _NOT_PROVIDED,
    task_id: object = _NOT_PROVIDED,
    session_id: object = _NOT_PROVIDED,
    turn_id: object = _NOT_PROVIDED,
    api_request_id: object = _NOT_PROVIDED,
) -> None:
    """Observe raw inputs in memory; log new IDs only as presence/type states.

    The sentinel distinguishes omitted inputs from explicit None here. Hermes may
    already have collapsed missing/None IDs to ""; that distinction is lost.
    """
    states = {
        name: _observation_state(value, str)
        for name, value in (
            ("tool_name", tool_name),
            ("tool_call_id", tool_call_id),
            ("task_id", task_id),
            ("session_id", session_id),
            ("turn_id", turn_id),
            ("api_request_id", api_request_id),
        )
    }
    states["args"] = _observation_state(args, dict)
    logger.info(
        "CTRL+AI Adapter entry: tool_name=%r tool_call_id=%r args_type=%s "
        "args_count=%d observation_states=%s",
        tool_name if isinstance(tool_name, str) else None,
        tool_call_id if isinstance(tool_call_id, str) else None,
        type(args).__name__ if args is not _NOT_PROVIDED else "NOT_PROVIDED",
        len(args) if isinstance(args, dict) else 0,
        states,
    )


def _on_pre_tool_call(
    tool_name: object = _NOT_PROVIDED,
    tool_call_id: object = _NOT_PROVIDED,
    *,
    args: object = _NOT_PROVIDED,
    task_id: object = _NOT_PROVIDED,
    session_id: object = _NOT_PROVIDED,
    turn_id: object = _NOT_PROVIDED,
    api_request_id: object = _NOT_PROVIDED,
    **kwargs,
) -> dict | None:
    """Observe every call; opt-in G3 trial applies only to exact terminal calls."""
    adapter_entry(
        tool_name=tool_name,
        tool_call_id=tool_call_id,
        args=args,
        task_id=task_id,
        session_id=session_id,
        turn_id=turn_id,
        api_request_id=api_request_id,
    )
    if type(tool_name) is str and tool_name == "terminal":
        try:
            flag = os.environ.get("CTRLAI_ADAPTER_G3_TEST_ENABLED")
            if flag is not None and (type(flag) is not str or flag != "0"):
                from .g3_trial import run_terminal_trial
                return run_terminal_trial(session_id=session_id, tool_call_id=tool_call_id, args=args)
        except (Exception, SystemExit):
            return {"action": "block",
                    "message": "CTRL+AI G3 trial setup failed; Mock receipt is unconfirmed (not a Guard Decision)."}
    return None


def _on_allow_pre_tool_call(
    tool_name: object = _NOT_PROVIDED,
    tool_call_id: object = _NOT_PROVIDED,
    *,
    port: int,
    args: object = _NOT_PROVIDED,
    task_id: object = _NOT_PROVIDED,
    session_id: object = _NOT_PROVIDED,
    turn_id: object = _NOT_PROVIDED,
    api_request_id: object = _NOT_PROVIDED,
    terminal_resume=None,
    **kwargs,
) -> dict | None:
    """Terminal/read_file and native MCP policy entry; a trusted caller binds port.

    Never call G3 here: a Mock ACK cannot bypass policy. register() selects
    this path only through validated local development settings.
    """
    try:
        from .allow_hook import run_terminal_allow

        adapter_entry(
            tool_name=tool_name, tool_call_id=tool_call_id, args=args,
            task_id=task_id, session_id=session_id, turn_id=turn_id,
            api_request_id=api_request_id,
        )
        if type(tool_name) is str and tool_name in ("terminal", "read_file"):
            continuation = {} if terminal_resume is None else {
                "resume": terminal_resume, "task_id": task_id, "turn_id": turn_id,
                "api_request_id": api_request_id,
            }
            if tool_name == "read_file":
                from .allow_hook import run_builtin_allow
                return run_builtin_allow(
                    tool_name=tool_name, session_id=session_id,
                    tool_call_id=tool_call_id, args=args, port=port, **continuation)
            return run_terminal_allow(
                tool_name=tool_name, session_id=session_id,
                tool_call_id=tool_call_id, args=args, port=port, **continuation,
            )
        from .allow_hook import run_mcp_allow

        return run_mcp_allow(
            registry_name=tool_name, session_id=session_id,
            tool_call_id=tool_call_id, args=args, port=port,
        )
    except (Exception, SystemExit):
        # Also cover helper import and observation failures without exposing them.
        return {"action": "block",
                "message": "CONTRULER policy check did not permit continuation."}


def _on_router_block(**payload) -> dict:
    """Observe a pre-policy rejection once, without disclosing its cause."""
    try:
        adapter_entry(**{
            key: payload[key] for key in (
                "tool_name", "tool_call_id", "args", "task_id", "session_id",
                "turn_id", "api_request_id",
            ) if key in payload
        })
    except (Exception, SystemExit):
        pass  # Observation failure cannot turn a rejection into continuation.
    return {"action": "block",
            "message": "CONTRULER policy check did not permit continuation."}


def _policy_g3_disabled() -> bool:
    flag = os.environ.get("CTRLAI_ADAPTER_G3_TEST_ENABLED")
    return flag is None or (type(flag) is str and flag == "0")


def _make_policy_router(port, terminal_resume=None):
    """Capture an approved local port; never read it from Hook/Tool input."""
    def policy_router(**payload):
        try:
            arguments = payload.get("args")
            if ("port" in payload or "terminal_resume" in payload
                    or (isinstance(arguments, dict) and "port" in arguments)
                    or not _policy_g3_disabled()):
                return _on_router_block(**payload)
        except (Exception, SystemExit):
            return _on_router_block(**payload)
        try:
            continuation = {} if terminal_resume is None else {"terminal_resume": terminal_resume}
            return _on_allow_pre_tool_call(port=port, **continuation, **payload)
        except (Exception, SystemExit):
            # The delegated callback may already have observed this call.
            return {"action": "block",
                    "message": "CONTRULER policy check did not permit continuation."}

    return policy_router


def _sweep_mcp_entries(payload=None):
    """POST sink (2026-11-07): (re)wrap native-MCP entries; never alters the Tool result."""
    from .hermes_registry import guard_registered_mcp_entries
    guard_registered_mcp_entries()


def _register_loop(ctx, links, *, builtin=None) -> None:
    """Wire one LinkTable to the POST Hook and the Handler probe / execution gate; undo all on unload.

    2026-11-07: the LinkTable becomes the execution gate every HandlerProbe consults before
    calling an original Handler, and every native-MCP entry is wrapped now and on every
    PRE / POST Hook. Unload clears the gate FIRST (a wrapper still referenced anywhere then
    refuses), then restores the originals.
    """
    from .hermes_registry import (add_probe_sink, clear_execution_gate, guard_registered_mcp_entries,
                                  remove_probe_sink, set_execution_gate, uninstall_handler_probes)
    gate = links.authorize_entry
    from .hermes_registry import clear_async_call_preparer, set_async_call_preparer
    host = sys.modules.get("model_tools")
    register_handoff = getattr(host, "register_async_handoff_authority", None)
    unregister_handoff = getattr(host, "unregister_async_handoff_authority", None)
    from .runtime_bridge import install_runtime_controller
    close_runtime = install_runtime_controller(links, builtin) if builtin is not None else lambda: None
    from .hermes_registry import install_registry_dispatch_guard
    close_registry = install_registry_dispatch_guard(builtin)

    def sweep_async(payload=None):
        if builtin is not None:
            from .hermes_registry import guard_registered_builtin_entries
            guard_registered_builtin_entries(builtin[1], is_async=True)

    def unload():
        clear_execution_gate(gate)
        close_runtime()
        clear_async_call_preparer(links.prepare_async_call)
        if callable(unregister_handoff):
            unregister_handoff(links)
        _remove_post_sink(sweep_async)
        _remove_post_sink(_sweep_mcp_entries)
        _remove_post_sink(links.on_post)
        remove_probe_sink(links.on_probe)
        uninstall_handler_probes()
        close_registry()
        links.close()
        receipt_log = getattr(links, "receipt_log", None)
        if receipt_log is not None:
            receipt_log.close()             # 2026-11-12: drains queued receipt lines, then stops

    add_probe_sink(links.on_probe)
    set_execution_gate(gate)
    guard_registered_mcp_entries()
    if builtin is not None:
        set_async_call_preparer(links.prepare_async_call)
        if callable(register_handoff):
            register_handoff(links)
        sweep_async()
        _add_post_sink(sweep_async)
    _add_post_sink(_sweep_mcp_entries)
    _add_post_sink(links.on_post)
    ctx.on_unload(unload)


def register(ctx) -> None:
    """Register the PRE route and a separate execution-result observer.

    Mode/port are registration snapshots; G3 conflicts are checked again on
    policy calls. Hermes get_config may mask file-read errors as missing keys.
    Legacy retains its original callback and per-call G3 behavior.
    pre_intake sends native-MCP PRE requests to the configured ARSF address and
    always blocks: a 202 receipt is not an execution decision (see pre_intake).
    guard_control sends the same PRE request, then reads the evaluation's final
    control result and continues on verified ALLOW/CONTINUE or a validated
    classic CLI once for verified Registry built-in or native MCP ESCALATE (see guard_control).
    With `ctrlai_result_token` guard_control also closes the
    loop: per-session order, PRE<->execution linking via the Handler probe and
    POST, and ARSF's result callback (guard_loop). pre_intake has no callback.
    """
    callback = _on_router_block
    try:
        mode = ctx.get_config("ctrlai_execution_mode", _NOT_PROVIDED)
        if mode is _NOT_PROVIDED or (type(mode) is str and mode == "legacy"):
            callback = _on_pre_tool_call
        elif type(mode) is str and mode == "policy":
            port = ctx.get_config("ctrlai_guard_port", _NOT_PROVIDED)
            if type(port) is int and 1 <= port <= 65535 and _policy_g3_disabled():
                resume = None
                try:
                    from .terminal_resume import TerminalResume
                    candidate = TerminalResume(ctx)
                    handle = ctx.register_middleware("tool_execution", candidate.middleware)
                    if handle is not None and handle.active is True:
                        resume = candidate
                except (Exception, SystemExit):
                    pass  # Legacy ALLOW/DENY remains; ESCALATE cannot resume.
                callback = _make_policy_router(port, resume)
        elif type(mode) is str and mode == "pre_intake":
            url = ctx.get_config("ctrlai_arsf_url", _NOT_PROVIDED)
            timeout = ctx.get_config("ctrlai_arsf_timeout_seconds", _NOT_PROVIDED)
            if type(url) is str and _policy_g3_disabled():
                from .pre_intake import make_intake_router
                router = make_intake_router(
                    url, g3_disabled=_policy_g3_disabled,
                    **({} if timeout is _NOT_PROVIDED else {"timeout": timeout}))
                if router is not None:
                    callback = router
        elif type(mode) is str and mode == "guard_control":
            # Fence direct discovery even when Guard settings below are refused.
            discovery_guard = None
            try:
                from tools.local_tool_discovery import register_guard
                discovery_guard = register_guard()
                ctx.on_unload(discovery_guard.close)
            except (Exception, SystemExit):
                pass  # Unsupported Hosts still block discovery at PRE.
            # Explicit opt-in: PRE intake + final control read (guard_control.py).
            # Continues on verified ALLOW or the limited validated once workflow; every refused or
            # missing setting keeps the rejecting callback (never unguarded).
            url = ctx.get_config("ctrlai_arsf_url", _NOT_PROVIDED)
            timeout = ctx.get_config("ctrlai_arsf_timeout_seconds", _NOT_PROVIDED)
            token = ctx.get_config("ctrlai_control_token", _NOT_PROVIDED)
            deadline = ctx.get_config("ctrlai_control_deadline_seconds", _NOT_PROVIDED)
            poll = ctx.get_config("ctrlai_control_poll_seconds", _NOT_PROVIDED)
            # Guard loop (2026-11-03): a separate result WRITE token turns on the
            # per-session order + result callback; absent -> behaviour as before.
            result_token = ctx.get_config("ctrlai_result_token", _NOT_PROVIDED)
            loop = {name: value for name, value in (
                ("callback_deadline", ctx.get_config("ctrlai_result_deadline_seconds", _NOT_PROVIDED)),
                ("settle", ctx.get_config("ctrlai_unknown_settle_seconds", _NOT_PROVIDED)))
                if value is not _NOT_PROVIDED}
            if type(url) is str and type(token) is str and _policy_g3_disabled() \
                    and (result_token is _NOT_PROVIDED or type(result_token) is str):
                from .guard_control import make_control_router
                optional = {name: value for name, value in (
                    ("timeout", timeout), ("deadline", deadline), ("poll", poll))
                    if value is not _NOT_PROVIDED}
                if ctx.get_config("ctrlai_use_profile_identity", False) is True:
                    from ctrlai_identity import load_ctrlai_identity
                    optional["owner_identity"] = load_ctrlai_identity()
                if result_token is not _NOT_PROVIDED:
                    optional.update(result_token=result_token, loop=loop)
                # 2026-11-12: Hermes built-in Tools through the same loop. ctrlai_builtin_agent_id turns it
                # on (optional ctrlai_builtin_tools narrows it); an invalid or partial setting makes
                # make_control_router refuse, which keeps the rejecting callback (fail closed)
                # 2026-11-12: optional local receipt directory (needs the loop; see receipts.py)
                receipt_dir = ctx.get_config("ctrlai_receipt_dir", _NOT_PROVIDED)
                if receipt_dir is not _NOT_PROVIDED:
                    optional.update(receipt_dir=receipt_dir)
                builtin_agent_id = ctx.get_config("ctrlai_builtin_agent_id", _NOT_PROVIDED)
                builtin_tools = ctx.get_config("ctrlai_builtin_tools", _NOT_PROVIDED)
                if builtin_agent_id is not _NOT_PROVIDED or builtin_tools is not _NOT_PROVIDED:
                    optional.update(
                        builtin_agent_id=None if builtin_agent_id is _NOT_PROVIDED else builtin_agent_id,
                        builtin_tools=None if builtin_tools is _NOT_PROVIDED else builtin_tools)
                router = make_control_router(url, token, g3_disabled=_policy_g3_disabled,
                                             **optional)
                if router is not None:
                    router.discovery_guard = discovery_guard
                    if router.links is not None:
                        try:
                            from .guard_control import ClassicApprovalScope
                            scope = ClassicApprovalScope(builtin=router.builtin, on_frame_exit=router.links.close_async_frame)
                            handle = ctx.register_middleware("tool_execution", scope.middleware)
                            if handle is not None and handle.active is True:
                                router.approval_scope = scope
                        except (Exception, SystemExit, KeyboardInterrupt):
                            pass  # No frame -> ESCALATE and async built-in ALLOW stay blocked.
                    callback = router
                    links = getattr(router, "links", None)
                    if links is not None:
                        _register_loop(ctx, links, builtin=router.builtin)
    except (Exception, SystemExit):
        # Query failures are distinct from explicit invalid values above,
        # but both register a rejecting callback with the same safe message.
        callback = _on_router_block
    # Reverse-order teardown removes Hook registrations before closing storage.
    ctx.on_unload(_post_tool_observations.close)
    ctx.register_hook("pre_tool_call", callback)
    ctx.register_hook("post_tool_call", _on_post_tool_call)
